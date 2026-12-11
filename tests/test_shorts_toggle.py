"""Shorts are only rendered for channels that upload them."""
from __future__ import annotations

from unittest.mock import AsyncMock, patch

from src.video_assembler import VideoAssembler
from tests.test_video_assembler import _make_audio_assets, _make_clips, _make_dirs


async def _assemble(base_config, tmp_path, **kw):
    va = VideoAssembler(base_config)
    dirs = _make_dirs(tmp_path)
    with patch.object(va, "_concatenate_clips", new_callable=AsyncMock), \
         patch.object(va, "_probe_video_duration", new_callable=AsyncMock, return_value=14.0), \
         patch.object(va, "_mix_audio", new_callable=AsyncMock), \
         patch.object(va, "_burn_subtitles", new_callable=AsyncMock), \
         patch.object(va, "_create_shorts_version", new_callable=AsyncMock) as shorts:
        result = await va.assemble(
            _make_clips(tmp_path, count=3, duration=5.0),
            _make_audio_assets(tmp_path, total_duration=14.0), dirs, **kw,
        )
    return result, shorts


async def test_shorts_skipped_when_disabled(base_config, tmp_path):
    result, shorts = await _assemble(base_config, tmp_path, make_shorts=False)
    shorts.assert_not_called()
    assert result.shorts_path is None


async def test_shorts_still_made_by_default(base_config, tmp_path):
    _, shorts = await _assemble(base_config, tmp_path)
    shorts.assert_called_once()
