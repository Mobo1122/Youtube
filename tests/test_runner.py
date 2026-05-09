"""Tests for src/runner.py — the shared 5-stage pipeline scaffolding.

Covers:
  - Happy path: all 5 stages run, state transitions saved, recorder events fire.
  - Resume: stages already COMPLETED in state are skipped without re-recording.
  - after_script hook runs only when audio hasn't completed yet.
  - PipelineCancelled re-raises cleanly without recording stage_failed.
  - cancel_check fires before each stage.
  - Generic exceptions in stages call recorder.stage_failed and propagate.
"""
from __future__ import annotations

from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import pytest

from src import runner as runner_module
from src.runner import (
    PipelineCancelled,
    StageContext,
    run_pipeline_stages,
)
from src.config import (
    AnthropicConfig,
    ChannelConfig,
    ElevenLabsConfig,
    FalConfig,
    PipelineConfig,
)
from src.models import (
    AudioAssets,
    PipelineState,
    ScriptSegment,
    StageStatus,
    ThumbnailVariant,
    VideoAssets,
    VideoClip,
    VideoScript,
)
from src.studio import db as studio_db
from src.studio.recorder import StateRecorder


# ---------- fixtures ----------

def _script(title: str = "t") -> VideoScript:
    return VideoScript(
        title=title,
        description="d",
        tags=[],
        script_segments=[
            ScriptSegment(
                segment_index=0,
                segment_type="content",
                narration_text="hello",
                visual_description="vd",
                duration_estimate_seconds=5.0,
            ),
        ],
        thumbnail_concept="c",
        estimated_total_duration=5.0,
    )


def _channel() -> ChannelConfig:
    return ChannelConfig(
        name="test_channel",
        niche="n",
        target_audience="a",
        tone="t",
        video_length_minutes=5,
        voice_id="v",
        openai_voice="alloy",
    )


@pytest.fixture
def temp_recorder(tmp_path: Path):
    dbp = tmp_path / "state.db"
    studio_db.migrate(dbp)
    rec = StateRecorder(dbp)
    rec.run_started(
        video_id="vid1",
        channel="test_channel",
        topic="topic",
        output_dir=str(tmp_path),
    )
    yield rec
    rec.close()


@pytest.fixture
def context(tmp_path: Path, temp_recorder) -> StageContext:
    dirs = {
        "root": tmp_path,
        "audio": tmp_path / "audio",
        "audio_segments": tmp_path / "audio" / "segments",
        "audio_sfx": tmp_path / "audio" / "sfx",
        "video": tmp_path / "video",
    }
    for p in dirs.values():
        p.mkdir(parents=True, exist_ok=True)
    cfg = PipelineConfig(
        anthropic=AnthropicConfig(api_key="k"),
        elevenlabs=ElevenLabsConfig(api_key="k"),
        fal=FalConfig(api_key="k"),
    )
    state = PipelineState(
        video_id="vid1",
        channel_name="test_channel",
        topic="topic",
    )
    return StageContext(
        config=cfg,
        channel=_channel(),
        state=state,
        dirs=dirs,
        recorder=temp_recorder,
        root_dir=tmp_path,
        video_id="vid1",
    )


@pytest.fixture
def stub_producers(monkeypatch, tmp_path):
    """Stub all the heavy producers used by the runner (audio/clips/assembly).

    The test supplies its own produce_script / produce_thumbs hooks; this
    fixture handles the stages that the runner calls directly.
    """
    audio = AudioAssets(
        narration_path=tmp_path / "n.mp3",
        narration_segment_paths=[],
        music_path=tmp_path / "m.mp3",
        sfx_paths=[],
        subtitle_path=tmp_path / "s.srt",
        total_duration_seconds=5.0,
    )
    clip = VideoClip(
        segment_index=0,
        clip_path=tmp_path / "c.mp4",
        duration_seconds=5.0,
    )
    assets = VideoAssets(
        assembled_path=tmp_path / "final.mp4",
        total_duration_seconds=5.0,
    )

    fake_audio = MagicMock()
    fake_audio.produce = AsyncMock(return_value=audio)
    monkeypatch.setattr(
        runner_module, "AudioProducer", MagicMock(return_value=fake_audio),
    )

    fake_video = MagicMock()
    fake_video.generate_all_clips = AsyncMock(return_value=[clip])
    monkeypatch.setattr(
        runner_module, "VideoGenerator", MagicMock(return_value=fake_video),
    )

    fake_assembler = MagicMock()
    fake_assembler.assemble = AsyncMock(return_value=assets)
    monkeypatch.setattr(
        runner_module, "VideoAssembler", MagicMock(return_value=fake_assembler),
    )

    # ScriptGenerator is only used for save_script; stub it cheaply.
    fake_sg = MagicMock()
    fake_sg.save_script = lambda script, path: None
    monkeypatch.setattr(
        runner_module, "ScriptGenerator", MagicMock(return_value=fake_sg),
    )

    return {"audio": audio, "clip": clip, "assets": assets}


# ---------- happy path ----------

@pytest.mark.asyncio
async def test_runs_all_five_stages_in_order(context, stub_producers):
    """Default flow: every stage runs, state stages all marked COMPLETED."""
    produce_script = AsyncMock(return_value=_script())
    produce_thumbs = AsyncMock(return_value=[
        ThumbnailVariant(variant_index=0, path=context.root_dir / "thumb.png"),
    ])

    state = await run_pipeline_stages(
        context,
        topic="my topic",
        produce_script=produce_script,
        produce_thumbs=produce_thumbs,
    )

    assert state.stages["script_generation"] == StageStatus.COMPLETED
    assert state.stages["audio_production"] == StageStatus.COMPLETED
    assert state.stages["video_clip_generation"] == StageStatus.COMPLETED
    assert state.stages["video_assembly"] == StageStatus.COMPLETED
    assert state.stages["thumbnail_generation"] == StageStatus.COMPLETED
    produce_script.assert_awaited_once()
    produce_thumbs.assert_awaited_once()
    assert state.script is not None
    assert state.audio is not None
    assert state.video_clips
    assert state.video_assets is not None
    assert state.thumbnails


# ---------- resume ----------

@pytest.mark.asyncio
async def test_skips_completed_stages_on_resume(context, stub_producers):
    """If state already has stage1+stage2 COMPLETED, those hooks aren't called."""
    context.state.stages["script_generation"] = StageStatus.COMPLETED
    context.state.stages["audio_production"] = StageStatus.COMPLETED
    # Pre-populate downstream-required state so subsequent stages can run.
    context.state.script = _script()
    context.state.audio = stub_producers["audio"]

    produce_script = AsyncMock(return_value=_script())
    produce_thumbs = AsyncMock(return_value=[
        ThumbnailVariant(variant_index=0, path=context.root_dir / "thumb.png"),
    ])

    state = await run_pipeline_stages(
        context,
        topic="my topic",
        produce_script=produce_script,
        produce_thumbs=produce_thumbs,
    )

    produce_script.assert_not_awaited()  # already completed → skipped
    produce_thumbs.assert_awaited_once()  # not yet completed → ran
    assert state.stages["thumbnail_generation"] == StageStatus.COMPLETED


# ---------- after_script hook ----------

@pytest.mark.asyncio
async def test_after_script_runs_when_audio_not_completed(context, stub_producers):
    produce_script = AsyncMock(return_value=_script())
    produce_thumbs = AsyncMock(return_value=[])
    after_script = AsyncMock()

    await run_pipeline_stages(
        context,
        topic="x",
        produce_script=produce_script,
        produce_thumbs=produce_thumbs,
        after_script=after_script,
    )

    after_script.assert_awaited_once()


@pytest.mark.asyncio
async def test_after_script_skipped_when_resuming_past_audio(context, stub_producers):
    """Mirrors the existing pipeline.py gate behavior — once audio has run,
    don't re-block on script approval."""
    context.state.stages["script_generation"] = StageStatus.COMPLETED
    context.state.stages["audio_production"] = StageStatus.COMPLETED
    context.state.script = _script()
    context.state.audio = stub_producers["audio"]

    after_script = AsyncMock()
    await run_pipeline_stages(
        context,
        topic="x",
        produce_script=AsyncMock(return_value=_script()),
        produce_thumbs=AsyncMock(return_value=[]),
        after_script=after_script,
    )

    after_script.assert_not_awaited()


# ---------- cancellation ----------

@pytest.mark.asyncio
async def test_pipeline_cancelled_propagates_without_stage_failed(context, stub_producers):
    """A hook raising PipelineCancelled must not get recorded as a failure."""
    context.recorder.stage_failed = MagicMock()  # type: ignore[method-assign]

    async def _gate_reject(ctx, script):
        raise PipelineCancelled("rejected")

    with pytest.raises(PipelineCancelled):
        await run_pipeline_stages(
            context,
            topic="x",
            produce_script=AsyncMock(return_value=_script()),
            produce_thumbs=AsyncMock(return_value=[]),
            after_script=_gate_reject,
        )

    # after_script ran *between* script and audio stages — neither stage
    # should have been marked failed.
    context.recorder.stage_failed.assert_not_called()


@pytest.mark.asyncio
async def test_cancel_check_fires_before_each_stage(context, stub_producers):
    calls = {"n": 0}

    def _cancel_check():
        calls["n"] += 1

    await run_pipeline_stages(
        context,
        topic="x",
        produce_script=AsyncMock(return_value=_script()),
        produce_thumbs=AsyncMock(return_value=[]),
        cancel_check=_cancel_check,
    )

    # Five stages → five cancel checks (one per stage that actually executes).
    assert calls["n"] == 5


@pytest.mark.asyncio
async def test_cancel_check_raising_aborts_run(context, stub_producers):
    def _cancel_now():
        raise PipelineCancelled("external cancel")

    with pytest.raises(PipelineCancelled):
        await run_pipeline_stages(
            context,
            topic="x",
            produce_script=AsyncMock(return_value=_script()),
            produce_thumbs=AsyncMock(return_value=[]),
            cancel_check=_cancel_now,
        )

    # No stages should have transitioned to RUNNING.
    assert context.state.stages.get("script_generation") in (None, StageStatus.PENDING)


# ---------- generic exception handling ----------

@pytest.mark.asyncio
async def test_generic_exception_in_stage_records_stage_failed(context, stub_producers):
    context.recorder.stage_failed = MagicMock()  # type: ignore[method-assign]

    async def _boom(ctx, topic):
        raise RuntimeError("script gen blew up")

    with pytest.raises(RuntimeError, match="script gen blew up"):
        await run_pipeline_stages(
            context,
            topic="x",
            produce_script=_boom,
            produce_thumbs=AsyncMock(return_value=[]),
        )

    context.recorder.stage_failed.assert_called_once()
    args = context.recorder.stage_failed.call_args.args
    assert args[1] == "script_generation"


# ---------- log hook ----------

@pytest.mark.asyncio
async def test_on_log_called_per_stage(context, stub_producers):
    logs: list[str] = []

    await run_pipeline_stages(
        context,
        topic="x",
        produce_script=AsyncMock(return_value=_script()),
        produce_thumbs=AsyncMock(return_value=[]),
        on_log=logs.append,
    )

    # 5 stages × 1 log each at start = 5 logs (skipped paths add a "skipped" log)
    assert len(logs) == 5
    assert any("Stage 1/5" in m for m in logs)
    assert any("Stage 5/5" in m for m in logs)


@pytest.mark.asyncio
async def test_on_log_emits_skip_message_on_resume(context, stub_producers):
    context.state.stages["script_generation"] = StageStatus.COMPLETED
    context.state.script = _script()
    logs: list[str] = []

    await run_pipeline_stages(
        context,
        topic="x",
        produce_script=AsyncMock(return_value=_script()),
        produce_thumbs=AsyncMock(return_value=[]),
        on_log=logs.append,
    )

    assert any("skipped" in m for m in logs)


# ---------- heartbeat ----------
#
# The runner owns a background heartbeat task for the duration of the run.
# These tests verify it ticks during a slow stage, gets cancelled cleanly on
# completion, and gets cancelled cleanly on exception (without masking the
# original error).

import asyncio  # noqa: E402  (local to this section for clarity)


def _mock_recorder_context(tmp_path: Path) -> StageContext:
    """Build a StageContext backed by a MagicMock recorder so heartbeat
    counts are observable without writing to SQLite.

    The mock recorder is a no-op for every recorder method the runner calls,
    so stage lifecycle events don't blow up.
    """
    dirs = {
        "root": tmp_path,
        "audio": tmp_path / "audio",
        "audio_segments": tmp_path / "audio" / "segments",
        "audio_sfx": tmp_path / "audio" / "sfx",
        "video": tmp_path / "video",
    }
    for p in dirs.values():
        p.mkdir(parents=True, exist_ok=True)
    cfg = PipelineConfig(
        anthropic=AnthropicConfig(api_key="k"),
        elevenlabs=ElevenLabsConfig(api_key="k"),
        fal=FalConfig(api_key="k"),
    )
    state = PipelineState(
        video_id="vid_hb",
        channel_name="test_channel",
        topic="topic",
    )
    mock_rec = MagicMock(spec=StateRecorder)
    mock_rec.heartbeat = MagicMock()
    return StageContext(
        config=cfg,
        channel=_channel(),
        state=state,
        dirs=dirs,
        recorder=mock_rec,
        root_dir=tmp_path,
        video_id="vid_hb",
    )


@pytest.mark.asyncio
async def test_heartbeat_ticks_during_run(tmp_path, stub_producers):
    """With ``interval_s=0.05`` and a stage that sleeps ~0.2s, the heartbeat
    should fire several times during the run."""
    ctx = _mock_recorder_context(tmp_path)

    async def _slow_script(_ctx, _topic):
        # Sleep long enough that the heartbeat (interval 0.05s) fires
        # multiple times while we're in this stage.
        await asyncio.sleep(0.2)
        return _script()

    await run_pipeline_stages(
        ctx,
        topic="t",
        produce_script=_slow_script,
        produce_thumbs=AsyncMock(return_value=[]),
        interval_s=0.05,
    )

    assert ctx.recorder.heartbeat.call_count >= 2
    # All ticks were for the right video_id.
    for call in ctx.recorder.heartbeat.call_args_list:
        assert call.args[0] == "vid_hb"


@pytest.mark.asyncio
async def test_heartbeat_cancelled_on_completion(tmp_path, stub_producers):
    """After a successful run the heartbeat task must be cancelled and
    awaited — no leaked task remains alive."""
    ctx = _mock_recorder_context(tmp_path)

    # Snapshot tasks alive before the run so we can detect leaks.
    before = {t for t in asyncio.all_tasks() if not t.done()}

    await run_pipeline_stages(
        ctx,
        topic="t",
        produce_script=AsyncMock(return_value=_script()),
        produce_thumbs=AsyncMock(return_value=[]),
        interval_s=0.05,
    )

    # Yield once so any pending cancellation can settle.
    await asyncio.sleep(0)

    after = {t for t in asyncio.all_tasks() if not t.done()}
    leaked = after - before
    assert not leaked, f"heartbeat task leaked: {leaked}"


@pytest.mark.asyncio
async def test_heartbeat_cancelled_on_exception(tmp_path, stub_producers):
    """If a stage raises, the original exception propagates *and* the
    heartbeat task is cancelled cleanly (no leak, no masking)."""
    ctx = _mock_recorder_context(tmp_path)

    async def _boom(_ctx, _topic):
        raise RuntimeError("script blew up")

    before = {t for t in asyncio.all_tasks() if not t.done()}

    with pytest.raises(RuntimeError, match="script blew up"):
        await run_pipeline_stages(
            ctx,
            topic="t",
            produce_script=_boom,
            produce_thumbs=AsyncMock(return_value=[]),
            interval_s=0.05,
        )

    await asyncio.sleep(0)

    after = {t for t in asyncio.all_tasks() if not t.done()}
    leaked = after - before
    assert not leaked, f"heartbeat task leaked after exception: {leaked}"
