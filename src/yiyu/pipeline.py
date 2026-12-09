#!/usr/bin/env python3
"""一隅 (Yiyu) 统一视频拆解流水线 CLI。

负责纯本地确定性处理：
1. 路由至已注册的私域视频源适配器（默认仅微信视频号，零外网代理端口）；
2. 本地离线 `faster-whisper` 语音转写（`HF_HUB_OFFLINE=1`，0 云端 API 消耗）；
3. `ffmpeg` 智能提取关键帧供多模态识图与选品核验；
4. 中间音轨阅后即删 + 72h / 10GB 容量封顶滚动回收。
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import re
import shutil
import subprocess
import sys
import time
import urllib.parse
import wave
from pathlib import Path

from yiyu.adapters import resolve_adapter

os.environ.setdefault("HF_HUB_OFFLINE", "1")
os.environ.setdefault("TOKENIZERS_PARALLELISM", "false")


def gc_old_tasks(tasks_root: Path, max_age_hours: float = 72.0, max_total_gb: float = 10.0) -> list[str]:
    removed: list[str] = []
    if not tasks_root.exists():
        return removed
    cutoff = time.time() - max_age_hours * 3600.0
    entries: list[tuple[float, int, Path]] = []
    for p in tasks_root.iterdir():
        if not p.is_dir():
            continue
        try:
            mtime = p.stat().st_mtime
            if mtime < cutoff:
                shutil.rmtree(p, ignore_errors=True)
                removed.append(p.name)
                continue
            size = sum(f.stat().st_size for f in p.rglob("*") if f.is_file())
            entries.append((mtime, size, p))
        except Exception:
            continue

    max_bytes = int(max_total_gb * (1024**3))
    total_bytes = sum(sz for _, sz, _ in entries)
    if total_bytes > max_bytes:
        for _, sz, p in sorted(entries, key=lambda x: x[0]):
            if total_bytes <= max_bytes:
                break
            shutil.rmtree(p, ignore_errors=True)
            removed.append(p.name)
            total_bytes -= sz
    return removed


def probe_video(video_path: Path, meta_dir: Path) -> float:
    proc = subprocess.run(
        ["ffprobe", "-v", "error", "-print_format", "json", "-show_format", "-show_streams", str(video_path)],
        check=True,
        capture_output=True,
        text=True,
    )
    (meta_dir / "ffprobe.json").write_text(proc.stdout, encoding="utf-8")
    data = json.loads(proc.stdout)
    return float((data.get("format") or {}).get("duration") or 0.0)


def fmt_mmss(sec: float) -> str:
    return f"{int(sec // 60):02d}:{int(sec % 60):02d}"


def fmt_srt_ts(sec: float) -> str:
    h = int(sec // 3600)
    m = int((sec % 3600) // 60)
    s = int(sec % 60)
    ms = min(999, int(round((sec - int(sec)) * 1000)))
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


def transcribe_offline(video_path: Path, task_dir: Path, model_name: str = "base") -> tuple[Path, Path, str, str]:
    import numpy as np
    from faster_whisper import WhisperModel

    wav_path = task_dir / "02_audio" / "audio.wav"
    out_dir = task_dir / "05_transcript"
    txt_path = out_dir / "transcript.txt"
    srt_path = out_dir / "transcript.srt"

    subprocess.run(
        ["ffmpeg", "-y", "-v", "error", "-i", str(video_path), "-vn", "-ac", "1", "-ar", "16000", str(wav_path)],
        check=True,
    )

    try:
        with wave.open(str(wav_path), "rb") as w:
            raw = w.readframes(w.getnframes())
        audio = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0

        model = WhisperModel(model_name, device="cpu", compute_type="int8", local_files_only=True)
        segments, info = model.transcribe(audio, beam_size=5, vad_filter=True)
        segs = list(segments)

        txt_lines: list[str] = []
        srt_blocks: list[str] = []
        for idx, seg in enumerate(segs, 1):
            t = seg.text.strip()
            if not t:
                continue
            txt_lines.append(f"[{fmt_mmss(seg.start)}] {t}")
            srt_blocks.append(f"{idx}\n{fmt_srt_ts(seg.start)} --> {fmt_srt_ts(seg.end)}\n{t}\n")

        full_txt = "\n".join(txt_lines)
        txt_path.write_text(full_txt + ("\n" if full_txt else ""), encoding="utf-8")
        srt_path.write_text("\n".join(srt_blocks), encoding="utf-8")
        return txt_path, srt_path, full_txt, getattr(info, "language", "unknown")
    finally:
        if wav_path.exists():
            wav_path.unlink()


def extract_keyframes(video_path: Path, frames_dir: Path, duration: float, max_frames: int = 8) -> list[str]:
    if duration <= 0.5:
        timestamps = [0.0]
    else:
        count = min(max_frames, max(4, int(duration // 10) + 1))
        step = (duration * 0.90) / max(1, count - 1) if count > 1 else 0.0
        start = duration * 0.05
        timestamps = [round(start + i * step, 2) for i in range(count)]

    frames: list[str] = []
    for idx, ts in enumerate(timestamps, 1):
        out_jpg = frames_dir / f"frame_{idx:02d}_{int(ts):04d}s.jpg"
        proc = subprocess.run(
            [
                "ffmpeg", "-y", "-v", "error", "-ss", str(ts), "-i", str(video_path),
                "-frames:v", "1", "-vf", "scale='min(1280,iw)':-2", "-q:v", "3", str(out_jpg),
            ],
            capture_output=True,
        )
        if proc.returncode == 0 and out_jpg.exists():
            frames.append(str(out_jpg))
    return frames


def main() -> int:
    parser = argparse.ArgumentParser(description="一隅 (Yiyu) 统一私域视频拆解流水线")
    parser.add_argument("--url", required=True, help="私域视频分享链接（如 https://weixin.qq.com/sph/...）")
    parser.add_argument("--max-frames", type=int, default=8, help="最大关键帧抽取数量 (默认: 8)")
    parser.add_argument("--ttl-hours", type=float, default=float(os.environ.get("YIYU_TTL_HOURS", "72")))
    args = parser.parse_args()

    tasks_root = Path(os.path.expanduser(os.environ.get("YIYU_TASKS_ROOT", "~/.yiyu/video_tasks")))
    archive_root = Path(os.path.expanduser(os.environ.get("YIYU_ARCHIVE_ROOT", "~/video-archive")))
    sourcing_root = archive_root / "sourcing"
    max_gb = float(os.environ.get("YIYU_MAX_CACHE_GB", "10"))
    whisper_model = os.environ.get("YIYU_WHISPER_MODEL", "base")

    tasks_root.mkdir(parents=True, exist_ok=True)
    archive_root.mkdir(parents=True, exist_ok=True)
    sourcing_root.mkdir(parents=True, exist_ok=True)

    gc_removed = gc_old_tasks(tasks_root, max_age_hours=args.ttl_hours, max_total_gb=max_gb)

    utc_stamp = dt.datetime.now(dt.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    slug = re.sub(r"[^A-Za-z0-9_-]+", "", Path(urllib.parse.urlparse(args.url).path).name)[:24] or "vid"
    task_dir = tasks_root / f"video_{utc_stamp}_{slug}"
    for sub in ("00_source", "01_metadata", "02_audio", "03_frames", "05_transcript"):
        (task_dir / sub).mkdir(parents=True, exist_ok=True)

    t0 = time.time()
    try:
        adapter = resolve_adapter(args.url)
        artifact = adapter.fetch_media(args.url, task_dir, slug)
        duration = probe_video(artifact.video_path, task_dir / "01_metadata")
        txt_path, srt_path, transcript_text, lang = transcribe_offline(
            artifact.video_path, task_dir, model_name=whisper_model
        )
        frames = extract_keyframes(artifact.video_path, task_dir / "03_frames", duration, max_frames=args.max_frames)

        payload = {
            "status": "ok",
            "url": args.url,
            "task_id": task_dir.name,
            "task_dir": str(task_dir),
            "platform": artifact.platform,
            "title": artifact.title,
            "author": artifact.author,
            "description": artifact.description,
            "duration_sec": round(duration, 2),
            "language": lang,
            "video_path": str(artifact.video_path),
            "transcript_txt_path": str(txt_path),
            "transcript_srt_path": str(srt_path),
            "transcript_text": transcript_text,
            "keyframes": frames,
            "archive_dir": str(archive_root),
            "sourcing_dir": str(sourcing_root),
            "latest_sourcing_link": str(sourcing_root / "latest_sourcing.md"),
            "cleaned_vm_files": artifact.cleaned_remote_temp,
            "gc_removed_tasks": gc_removed,
            "elapsed_sec": round(time.time() - t0, 2),
        }
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        return 0
    except Exception as exc:
        print(
            json.dumps(
                {"status": "error", "url": args.url, "task_dir": str(task_dir), "error": str(exc)},
                ensure_ascii=False,
                indent=2,
            )
        )
        return 1


if __name__ == "__main__":
    sys.exit(main())
