"""可插拔视频源适配器协议 (Pluggable Video Source Adapter Protocol).

设计原则：
1. 默认仅内置 `WeChatChannelsAdapter`（私域微信视频号流），所有通信均通过本机回环或 Unix Domain Socket 完成，
   不内置第三方公网视频平台（如 YouTube），不预设、不开启也不留出任何外部代理端口。
2. 如需在本地环境扩展其他合规视频源（例如企业内部培训库、播客 RSS、Bilibili 等），
   只需在进程内实现 `VideoSourceAdapter` 协议并调用 `register_adapter()`，无需暴露任何额外网络端口。
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
import time
import urllib.parse
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol


@dataclass(frozen=True)
class MediaArtifact:
    """标准化本地媒体拉取产物，供后续离线转写与关键帧抽取统一消费。"""

    platform: str
    title: str
    author: str
    description: str
    video_path: Path
    cleaned_remote_temp: bool = True


class VideoSourceAdapter(Protocol):
    """第三方视频源扩展协议（进程内调用，零端口暴露）。"""

    name: str

    def can_handle(self, url: str) -> bool:
        """判断当前适配器是否负责处理该 URL。"""
        ...

    def fetch_media(self, url: str, task_dir: Path, slug: str) -> MediaArtifact:
        """将目标视频安全拉取/解密至 `task_dir / '00_source' / 'video.mp4'` 并返回元数据。"""
        ...


class WeChatChannelsAdapter:
    """基于唯一常驻 Windows 微信实例的视频号抓取与 ISAAC64 原地解密适配器。"""

    name = "wechat_channels"

    def __init__(
        self,
        tunnel_base: str | None = None,
        vm_ssh_key: str | None = None,
        vm_host: str | None = None,
        vm_port: str | None = None,
    ) -> None:
        self.tunnel_base = (tunnel_base or os.environ.get("YIYU_WX_TUNNEL_URL", "http://127.0.0.1:12022")).rstrip("/")
        self.vm_ssh_key = os.path.expanduser(vm_ssh_key or os.environ.get("YIYU_VM_SSH_KEY", "~/.ssh/vm-win11"))
        self.vm_host = vm_host or os.environ.get("YIYU_VM_SSH_HOST", "botadmin@127.0.0.1")
        self.vm_port = vm_port or os.environ.get("YIYU_VM_SSH_PORT", "2222")

    def can_handle(self, url: str) -> bool:
        host = (urllib.parse.urlparse(url).hostname or "").lower()
        return host == "weixin.qq.com" or host.endswith(".weixin.qq.com")

    def _http_json(self, method: str, url: str, payload: dict | None = None, timeout: int = 45) -> dict:
        data = json.dumps(payload).encode("utf-8") if payload is not None else None
        headers = {"Content-Type": "application/json"} if payload is not None else {}
        req = urllib.request.Request(url, data=data, headers=headers, method=method)
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.loads(r.read().decode("utf-8"))

    def _vm_ssh(self, cmd: str, timeout: int = 180) -> subprocess.CompletedProcess:
        return subprocess.run(
            ["ssh", "-i", self.vm_ssh_key, "-o", "StrictHostKeyChecking=no", "-p", self.vm_port, self.vm_host, cmd],
            capture_output=True,
            text=True,
            timeout=timeout,
        )

    def _vm_scp(self, src: str, dst: str, timeout: int = 180) -> None:
        subprocess.run(
            ["scp", "-i", self.vm_ssh_key, "-o", "StrictHostKeyChecking=no", "-P", self.vm_port, src, dst],
            check=True,
            capture_output=True,
            text=True,
            timeout=timeout,
        )

    def ensure_ready(self) -> None:
        try:
            st = self._http_json("GET", f"{self.tunnel_base}/api/channels/status", timeout=6)
            if (st.get("data") or {}).get("available") is True:
                return
        except Exception:
            pass

        self._vm_ssh(r"schtasks /run /tn \EnsureWeChatChannels", timeout=20)
        deadline = time.time() + 40
        while time.time() < deadline:
            time.sleep(3)
            try:
                st = self._http_json("GET", f"{self.tunnel_base}/api/channels/status", timeout=6)
                if (st.get("data") or {}).get("available") is True:
                    return
            except Exception:
                continue
        raise RuntimeError("常驻微信视频号通道未就绪，自愈唤醒超时。")

    def fetch_media(self, url: str, task_dir: Path, slug: str) -> MediaArtifact:
        self.ensure_ready()
        resp = self._http_json(
            "POST",
            f"{self.tunnel_base}/api/scraper/fetch",
            {"url": url, "platform": "wxchannels", "force_refresh": True},
            timeout=60,
        )
        job_id = (resp.get("data") or {}).get("id") or resp.get("id")
        if not job_id:
            raise RuntimeError(f"创建视频号抓取任务失败: {resp}")

        final = None
        for _ in range(30):
            time.sleep(4)
            jd = self._http_json("GET", f"{self.tunnel_base}/api/scraper/job?id={urllib.parse.quote(str(job_id))}", timeout=30)
            data = jd.get("data", jd)
            st = data.get("status")
            if st in ("completed", "done", "success"):
                final = data
                break
            if st in ("failed", "error", "interrupted"):
                raise RuntimeError(f"视频号抓取任务失败: {data}")
        if final is None:
            raise RuntimeError(f"视频号抓取任务超时 (job_id={job_id})")

        job_json = task_dir / "01_metadata" / "scraper_job.json"
        job_json.write_text(json.dumps(final, ensure_ascii=False, indent=2), encoding="utf-8")

        out_mp4 = task_dir / "00_source" / "video.mp4"
        vm_job_win = rf"C:\Users\botadmin\scraper_{slug}.json"
        vm_enc_win = rf"C:\Users\botadmin\{slug}.enc.mp4"
        vm_mp4_win = rf"C:\Users\botadmin\{slug}.mp4"
        vm_log_win = rf"C:\Users\botadmin\dl_{slug}.log"

        try:
            self._vm_scp(str(job_json), f"{self.vm_host}:C:/Users/botadmin/scraper_{slug}.json")
            dl_proc = self._vm_ssh(
                f"python C:\\Users\\botadmin\\dl_generic.py {vm_job_win} {vm_enc_win} {vm_mp4_win} {slug}",
                timeout=240,
            )
            if dl_proc.returncode != 0:
                raise RuntimeError(f"VM 解密下载失败 (rc={dl_proc.returncode}): {dl_proc.stdout}\n{dl_proc.stderr}")

            md5_proc = self._vm_ssh(f"certutil -hashfile {vm_mp4_win} MD5", timeout=30)
            m = re.search(r"(?im)^([0-9a-f]{32})\s*$", md5_proc.stdout.replace(" ", ""))
            vm_md5 = m.group(1).lower() if m else ""

            self._vm_scp(f"{self.vm_host}:C:/Users/botadmin/{slug}.mp4", str(out_mp4))
            local_md5 = hashlib.md5(out_mp4.read_bytes()).hexdigest()
            if vm_md5 and vm_md5 != local_md5:
                raise RuntimeError(f"解密文件 MD5 校验不一致: VM={vm_md5} != Local={local_md5}")
        finally:
            # 严格零残留：拉回后当场销毁虚拟机侧全部临时文件
            self._vm_ssh(f"del /q {vm_job_win} {vm_enc_win} {vm_mp4_win} {vm_log_win} 2>nul", timeout=20)

        content = final.get("content") or {}
        author = ""
        if isinstance(content.get("author"), dict):
            author = content["author"].get("nickname") or content["author"].get("name") or ""
        elif isinstance(content.get("author"), str):
            author = content["author"]

        return MediaArtifact(
            platform=self.name,
            title=content.get("title") or content.get("description") or slug,
            author=author or content.get("nickname") or "",
            description=content.get("description") or content.get("title") or "",
            video_path=out_mp4,
            cleaned_remote_temp=True,
        )


_ADAPTERS: list[VideoSourceAdapter] = [WeChatChannelsAdapter()]


def register_adapter(adapter: VideoSourceAdapter) -> None:
    """在进程内注册自定义视频源适配器（不开启任何网络端口）。"""
    _ADAPTERS.insert(0, adapter)


def resolve_adapter(url: str) -> VideoSourceAdapter:
    for adapter in _ADAPTERS:
        if adapter.can_handle(url):
            return adapter
    supported = ", ".join(a.name for a in _ADAPTERS)
    raise ValueError(
        f"当前仅启用私域视频流适配器 ({supported})，未适配该链接: {url}。"
        "如需接入其他视频源，请参见 README「扩展与源适配建议」实现 VideoSourceAdapter。"
    )
