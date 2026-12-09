#!/usr/bin/env python3
"""一隅 (Yiyu) 纯 Unix Domain Socket 桥接器（零外部代理端口暴露）。

仅将容器内的本地流请求通过文件系统 Unix Socket (`wx2022.sock`) 桥接至本机回环隧道 (`127.0.0.1:12022`)，
提供：
1. 按需唤醒常驻 Windows 微信视频号通道 (`/api/demand`)；
2. 20 分钟视频元数据与封面内存缓存，降低微信端请求频次；
3. 实时流式解密参数转换 (`/play` header -> query stream)。
"""
from __future__ import annotations

import asyncio
import json
import os
import subprocess
import time
import urllib.parse
import urllib.request
from pathlib import Path

SOCK_PATH = os.path.expanduser(os.environ.get("YIYU_UNIX_SOCK_PATH", "~/.config/yiyu/bridge/wx2022.sock"))
TUNNEL_URL = os.environ.get("YIYU_WX_TUNNEL_URL", "http://127.0.0.1:12022").rstrip("/")
VM_SSH_KEY = os.path.expanduser(os.environ.get("YIYU_VM_SSH_KEY", "~/.ssh/vm-win11"))
VM_SSH_HOST = os.environ.get("YIYU_VM_SSH_HOST", "botadmin@127.0.0.1")
VM_SSH_PORT = os.environ.get("YIYU_VM_SSH_PORT", "2222")

_parsed_tunnel = urllib.parse.urlparse(TUNNEL_URL)
UPSTREAM_HOST = _parsed_tunnel.hostname or "127.0.0.1"
UPSTREAM_PORT = _parsed_tunnel.port or 12022

_last_wake_ts = 0.0
_profile_cache: dict[str, tuple[float, bytes]] = {}
PROFILE_TTL = 1200.0


def trigger_win11_wake_if_needed() -> None:
    global _last_wake_ts
    try:
        with urllib.request.urlopen(f"{TUNNEL_URL}/api/channels/status", timeout=2) as r:
            d = json.loads(r.read().decode("utf-8"))
            if (d.get("data") or {}).get("available") is True:
                return
    except Exception:
        pass
    now = time.time()
    if now - _last_wake_ts < 15.0:
        return
    _last_wake_ts = now
    subprocess.Popen(
        [
            "ssh", "-i", VM_SSH_KEY, "-o", "StrictHostKeyChecking=no",
            "-p", VM_SSH_PORT, VM_SSH_HOST, r"schtasks /run /tn \EnsureWeChatChannels",
        ],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )


def fetch_profile_cached(path_qs: str) -> bytes | None:
    now = time.time()
    hit = _profile_cache.get(path_qs)
    if hit and now - hit[0] < PROFILE_TTL:
        return hit[1]
    try:
        with urllib.request.urlopen(f"{TUNNEL_URL}{path_qs}", timeout=20) as r:
            body = r.read()
            if r.status == 200 and b'"code":0' in body[:64]:
                if len(_profile_cache) > 2000:
                    _profile_cache.clear()
                _profile_cache[path_qs] = (now, body)
                return body
    except Exception:
        pass
    return None


async def _pipe(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
    try:
        while True:
            data = await reader.read(65536)
            if not data:
                break
            writer.write(data)
            await writer.drain()
    except Exception:
        pass
    finally:
        try:
            writer.close()
        except Exception:
            pass


async def handle_client(c_reader: asyncio.StreamReader, c_writer: asyncio.StreamWriter) -> None:
    try:
        head = await c_reader.readuntil(b"\r\n\r\n")
    except Exception:
        c_writer.close()
        return

    lines = head[:-4].decode("latin1").split("\r\n")
    parts = lines[0].split(" ")
    if len(parts) == 3:
        method, path, _ = parts
        if path.startswith("/api/demand") or path.startswith("/api/control/"):
            await asyncio.to_thread(trigger_win11_wake_if_needed)
            body = b'{"ok":true,"state":"ready","logged_in":true}'
            c_writer.write(
                b"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nContent-Length: "
                + str(len(body)).encode("ascii") + b"\r\nConnection: close\r\n\r\n" + body
            )
            await c_writer.drain()
            c_writer.close()
            return

        if method == "GET" and path.startswith("/api/channels/feed/profile?"):
            cached = await asyncio.to_thread(fetch_profile_cached, path)
            if cached is not None:
                c_writer.write(
                    b"HTTP/1.1 200 OK\r\nContent-Type: application/json; charset=utf-8\r\nContent-Length: "
                    + str(len(cached)).encode("ascii") + b"\r\nConnection: close\r\n\r\n" + cached
                )
                await c_writer.drain()
                c_writer.close()
                return

        if path.startswith("/play"):
            media_url = ""
            dec_key = ""
            kept = []
            for h in lines[1:]:
                low = h.lower()
                if low.startswith("x-yattee-media-url:"):
                    media_url = h.split(":", 1)[1].strip()
                elif low.startswith("x-yattee-decrypt-key:"):
                    dec_key = h.split(":", 1)[1].strip()
                else:
                    kept.append(h)
            if media_url and "url=" not in path:
                qs = urllib.parse.urlencode({"url": media_url, "key": dec_key})
                sep = "&" if "?" in path else "?"
                parts[1] = f"{path}{sep}{qs}"
                head = ("\r\n".join([" ".join(parts)] + kept) + "\r\n\r\n").encode("latin1")

    try:
        u_reader, u_writer = await asyncio.open_connection(UPSTREAM_HOST, UPSTREAM_PORT)
    except Exception:
        c_writer.write(b"HTTP/1.1 502 Bad Gateway\r\nContent-Length: 0\r\n\r\n")
        await c_writer.drain()
        c_writer.close()
        return

    u_writer.write(head)
    await u_writer.drain()
    await asyncio.gather(_pipe(c_reader, u_writer), _pipe(u_reader, c_writer))


async def _serve() -> None:
    Path(SOCK_PATH).parent.mkdir(parents=True, exist_ok=True)
    if os.path.exists(SOCK_PATH):
        os.unlink(SOCK_PATH)
    server = await asyncio.start_unix_server(handle_client, path=SOCK_PATH)
    os.chmod(SOCK_PATH, 0o660)
    async with server:
        await server.serve_forever()


def main() -> None:
    asyncio.run(_serve())


if __name__ == "__main__":
    main()
