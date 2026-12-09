"""单元测试：验证默认仅启用私域视频号适配器、拒绝未适配外网源，且支持无端口进程内扩展。"""
from pathlib import Path
import pytest

from yiyu.adapters import (
    MediaArtifact,
    WeChatChannelsAdapter,
    register_adapter,
    resolve_adapter,
)
from yiyu.pipeline import fmt_mmss, fmt_srt_ts, gc_old_tasks


def test_default_wechat_channels_routing() -> None:
    adapter = resolve_adapter("https://weixin.qq.com/sph/AbCTVR4u6d")
    assert isinstance(adapter, WeChatChannelsAdapter)
    assert adapter.can_handle("https://channels.weixin.qq.com/web/pages/feed")


def test_youtube_not_builtin_by_default() -> None:
    with pytest.raises(ValueError, match="未适配该链接"):
        resolve_adapter("https://www.youtube.com/watch?v=dQw4w9WgXcQ")


def test_in_process_custom_adapter_extension(tmp_path: Path) -> None:
    class DummyInternalAdapter:
        name = "internal_archive"

        def can_handle(self, url: str) -> bool:
            return url.startswith("https://media.internal.example/")

        def fetch_media(self, url: str, task_dir: Path, slug: str) -> MediaArtifact:
            mp4 = task_dir / "00_source" / "video.mp4"
            mp4.parent.mkdir(parents=True, exist_ok=True)
            mp4.write_bytes(b"dummy")
            return MediaArtifact("internal_archive", "Demo", "Team", "Desc", mp4)

    register_adapter(DummyInternalAdapter())
    resolved = resolve_adapter("https://media.internal.example/v/101")
    assert resolved.name == "internal_archive"


def test_time_formatters_and_gc(tmp_path: Path) -> None:
    assert fmt_mmss(125.4) == "02:05"
    assert fmt_srt_ts(3661.5) == "01:01:01,500"

    stale = tmp_path / "video_old"
    stale.mkdir()
    removed = gc_old_tasks(tmp_path, max_age_hours=-1.0)
    assert "video_old" in removed
    assert not stale.exists()
