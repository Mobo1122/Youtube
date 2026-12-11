"""Subtitles must follow the real narration, not the script's length estimates."""
from __future__ import annotations

import re
from unittest.mock import AsyncMock, patch

from src.audio_producer import AudioProducer
from src.models import ScriptSegment, VideoScript


def _seg(i: int, text: str, est: float) -> ScriptSegment:
    return ScriptSegment(
        segment_index=i, narration_text=text, visual_description="v",
        duration_estimate_seconds=est,
    )


def _cues(srt: str) -> list[tuple[str, str, str]]:
    out = []
    for block in srt.strip().split("\n\n"):
        lines = block.split("\n")
        start, end = lines[1].split(" --> ")
        out.append((start, end, " ".join(lines[2:])))
    return out


def _secs(ts: str) -> float:
    h, m, rest = ts.split(":")
    s, ms = rest.split(",")
    return int(h) * 3600 + int(m) * 60 + int(s) + int(ms) / 1000


def test_measured_durations_replace_estimates(base_config):
    ap = AudioProducer(base_config)
    segs = [_seg(0, "First part.", 360.0), _seg(1, "Second part.", 360.0)]

    cues = _cues(ap._generate_srt(segs, durations=[200.0, 150.5]))

    assert cues[0][:2] == ("00:00:00,000", "00:03:20,000")
    assert cues[1][:2] == ("00:03:20,000", "00:05:50,500")


def test_long_segment_is_split_into_sentence_cues(base_config):
    ap = AudioProducer(base_config)
    text = ("The harbour was quiet. " * 6).strip()  # 6 sentences, equal length
    srt = ap._generate_srt([_seg(0, text, 10.0)], durations=[60.0])
    cues = _cues(srt)

    assert len(cues) > 1
    assert all(len(c[2]) <= 120 for c in cues)
    # Cues are contiguous and the last one ends exactly at the segment end.
    for prev, nxt in zip(cues, cues[1:]):
        assert prev[1] == nxt[0]
    assert cues[0][0] == "00:00:00,000"
    assert cues[-1][1] == "00:01:00,000"
    # Equal-length text gets equal time.
    lengths = [_secs(e) - _secs(s) for s, e, _ in cues]
    assert max(lengths) - min(lengths) < 0.01
    # Numbered 1..N.
    assert re.findall(r"^(\d+)$", srt, re.M) == [str(i) for i in range(1, len(cues) + 1)]
    # No narration lost.
    assert " ".join(c[2] for c in cues) == text


def test_very_long_sentence_is_wrapped_on_word_boundaries(base_config):
    ap = AudioProducer(base_config)
    text = " ".join(["drifting"] * 60) + "."
    cues = _cues(ap._generate_srt([_seg(0, text, 10.0)], durations=[30.0]))

    assert len(cues) > 1
    assert all(len(c[2]) <= 120 for c in cues)
    assert " ".join(c[2] for c in cues) == text


async def test_produce_times_subtitles_from_probed_segments(base_config, sample_channel, tmp_path):
    ap = AudioProducer(base_config)
    script = VideoScript(
        title="t", description="d", tags=[], thumbnail_concept="c",
        estimated_total_duration=720.0,
        script_segments=[_seg(0, "One.", 360.0), _seg(1, "Two.", 360.0)],
    )
    dirs = {k: tmp_path / k for k in ("audio", "audio_segments", "audio_sfx")}
    for d in dirs.values():
        d.mkdir()
    seg_paths = [dirs["audio_segments"] / f"s{i}.mp3" for i in range(2)]
    probed = {str(seg_paths[0]): 100.0, str(seg_paths[1]): 50.0}

    async def probe(path):
        return probed.get(str(path), 150.0)

    with patch.object(ap, "_produce_narration", new_callable=AsyncMock, return_value=seg_paths), \
         patch.object(ap, "_produce_music", new_callable=AsyncMock, return_value=tmp_path / "m.mp3"), \
         patch.object(ap, "_produce_sfx", new_callable=AsyncMock, return_value=[]), \
         patch.object(ap, "_concatenate_audio_files", new_callable=AsyncMock), \
         patch.object(ap, "_probe_audio_duration", side_effect=probe):
        assets = await ap.produce(script, dirs, sample_channel)

    cues = _cues(assets.subtitle_path.read_text())
    assert cues[-1][1] == "00:02:30,000"  # 100 + 50 s, not 720 s of estimates
