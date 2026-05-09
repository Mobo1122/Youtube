"""Stage scaffolding shared by ``src/pipeline.py`` (CLI) and
``src/studio/manager.py`` (autonomous worker).

Both callers used to embed the same five-stage flow inline. The plumbing —
skip-if-completed / mark-RUNNING / save-state / recorder events / failure
handling — drifted between them, and bug fixes had to be applied twice.

This module owns the plumbing. Callers supply *policy* via hooks:

* ``produce_script`` (required): how to build the script for this run —
  the standard generator, the Reddit-sourced flow, or the studio's
  quality-gated retry loop.
* ``produce_thumbs`` (required): how to build thumbnails — single-shot
  generation or the studio's best-of-N retry loop.
* ``after_script`` (optional): post-script policy — typically the CLI's
  gate-decision wait or the studio's calendar quality-score write.
* ``cancel_check`` (optional): called before each stage; should raise
  :class:`PipelineCancelled` if the run was cancelled externally.
* ``on_log`` (optional): per-stage progress logger (``click.echo`` for the
  CLI, ``logger.info`` for the worker).

Upload is intentionally *not* included — the CLI has an opt-in ``--upload``
flag with no calendar, and the worker uploads with ``publish_at`` set from
the calendar entry. Each caller handles its own upload.
"""
from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass
from pathlib import Path
from typing import Awaitable, Callable, Dict, List, Optional

from src.audio_producer import AudioProducer
from src.config import ChannelConfig, PipelineConfig
from src.models import (
    PipelineState,
    StageStatus,
    ThumbnailVariant,
    VideoScript,
)
from src.script_generator import ScriptGenerator
from src.studio.recorder import StateRecorder
from src.utils import save_pipeline_state
from src.video_assembler import VideoAssembler
from src.video_generator import VideoGenerator

logger = logging.getLogger(__name__)


async def _heartbeat_loop(
    recorder: StateRecorder, video_id: str, interval_s: float = 10,
) -> None:
    """Background task: tick ``recorder.heartbeat(video_id)`` every
    ``interval_s`` seconds. Exceptions from a single tick are logged and
    swallowed so a transient DB error doesn't kill the whole run."""
    while True:
        try:
            recorder.heartbeat(video_id)
        except Exception:
            logger.exception("heartbeat write failed")
        await asyncio.sleep(interval_s)


class PipelineCancelled(Exception):
    """Raised when a pipeline run is cooperatively cancelled — gate rejected,
    regenerate requested, or external cancel signal."""


@dataclass
class StageContext:
    """Per-run state and dependencies that every stage may need."""

    config: PipelineConfig
    channel: ChannelConfig
    state: PipelineState
    dirs: Dict[str, Path]
    recorder: StateRecorder
    root_dir: Path
    video_id: str


# Hook type aliases — kept readable for callers wiring them up.
ProduceScriptHook = Callable[["StageContext", str], Awaitable[VideoScript]]
AfterScriptHook = Callable[["StageContext", VideoScript], Awaitable[None]]
ProduceThumbsHook = Callable[["StageContext"], Awaitable[List[ThumbnailVariant]]]
CancelCheckHook = Callable[[], None]  # raises PipelineCancelled if cancelled
LogHook = Callable[[str], None]


def _stage_completed(state: PipelineState, name: str) -> bool:
    return state.stages.get(name) == StageStatus.COMPLETED


def _mark_stage(state: PipelineState, name: str, status: StageStatus) -> None:
    state.stages[name] = status


async def _stage(
    ctx: StageContext,
    name: str,
    cancel_check: Optional[CancelCheckHook],
    log: Optional[LogHook],
    fn: Callable[[], Awaitable[None]],
    log_prefix: str,
) -> bool:
    """Run ``fn`` as a stage.

    Returns ``True`` if the stage executed, ``False`` if it was skipped
    because ``state.stages[name]`` is already ``COMPLETED`` (resume).

    Critical: ``CancelledError`` / ``PipelineCancelled`` / ``KeyboardInterrupt``
    are re-raised *before* the recorder writes ``stage_failed`` so a SIGTERM
    mid-stage doesn't get treated as a normal failure (which would trigger
    the studio's soft-retry path on next worker tick).
    """
    if _stage_completed(ctx.state, name):
        if log is not None:
            log(f"{log_prefix} (skipped - already completed)")
        return False

    if cancel_check is not None:
        cancel_check()  # may raise PipelineCancelled

    if log is not None:
        log(log_prefix)

    _mark_stage(ctx.state, name, StageStatus.RUNNING)
    save_pipeline_state(ctx.state, ctx.root_dir)
    ctx.recorder.stage_started(ctx.video_id, name)

    try:
        await fn()
    except (asyncio.CancelledError, PipelineCancelled, KeyboardInterrupt):
        raise
    except Exception as exc:
        ctx.recorder.stage_failed(ctx.video_id, name, str(exc))
        raise

    _mark_stage(ctx.state, name, StageStatus.COMPLETED)
    save_pipeline_state(ctx.state, ctx.root_dir)
    ctx.recorder.stage_completed(ctx.video_id, name)
    return True


async def run_pipeline_stages(
    ctx: StageContext,
    topic: str,
    *,
    produce_script: ProduceScriptHook,
    produce_thumbs: ProduceThumbsHook,
    after_script: Optional[AfterScriptHook] = None,
    cancel_check: Optional[CancelCheckHook] = None,
    on_log: Optional[LogHook] = None,
    interval_s: float = 10,
) -> PipelineState:
    """Run the five-stage pipeline: script → audio → clips → assembly → thumbnails.

    Updates ``ctx.state`` in place and returns it. Stages that are already
    marked ``COMPLETED`` in ``ctx.state.stages`` are skipped (resume).

    The ``after_script`` hook runs after script generation — but only if a
    script now exists *and* audio hasn't already been produced. This mirrors
    the existing pipeline.py gate behavior: on resume past the audio stage,
    we don't re-block on the gate.

    A background heartbeat task is spawned for the duration of the run so the
    studio's stale-run reaper doesn't mark long stages as orphaned. The task
    is always cancelled and awaited on exit (success, ``PipelineCancelled``,
    or any other exception) — heartbeat teardown is wrapped in its own
    try/finally so cancellation is independent of the user-visible exception
    flow.
    """

    heartbeat_task = asyncio.create_task(
        _heartbeat_loop(ctx.recorder, ctx.video_id, interval_s),
    )

    try:
        # ---- Stage 1: Script Generation ----
        async def _script_step() -> None:
            script = await produce_script(ctx, topic)
            ScriptGenerator(ctx.config).save_script(script, ctx.root_dir / "script.json")
            ctx.state.script = script

        await _stage(
            ctx, "script_generation", cancel_check, on_log,
            _script_step, "Stage 1/5: Script generation...",
        )

        if ctx.state.script is None:
            raise RuntimeError("No script available after script_generation stage")

        # ---- Optional after-script policy (gate decision, quality scoring, etc.)
        if (
            after_script is not None
            and not _stage_completed(ctx.state, "audio_production")
        ):
            await after_script(ctx, ctx.state.script)

        # ---- Stage 2: Audio Production ----
        async def _audio_step() -> None:
            audio_prod = AudioProducer(ctx.config, video_id=ctx.video_id)
            audio = await audio_prod.produce(ctx.state.script, ctx.dirs, ctx.channel)
            ctx.state.audio = audio

        await _stage(
            ctx, "audio_production", cancel_check, on_log,
            _audio_step, "Stage 2/5: Audio production...",
        )

        if ctx.state.audio is None:
            raise RuntimeError("No audio available after audio_production stage")

        # ---- Stage 3: Video Clip Generation ----
        async def _clips_step() -> None:
            video_gen = VideoGenerator(ctx.config, video_id=ctx.video_id)
            clips = await video_gen.generate_all_clips(ctx.state.script, ctx.dirs)
            ctx.state.video_clips = clips

        await _stage(
            ctx, "video_clip_generation", cancel_check, on_log,
            _clips_step, "Stage 3/5: Video clip generation...",
        )

        # ---- Stage 4: Video Assembly ----
        async def _assembly_step() -> None:
            assembler = VideoAssembler(ctx.config)
            video_assets = await assembler.assemble(
                ctx.state.video_clips, ctx.state.audio, ctx.dirs,
            )
            ctx.state.video_assets = video_assets

        await _stage(
            ctx, "video_assembly", cancel_check, on_log,
            _assembly_step, "Stage 4/5: Video assembly...",
        )

        # ---- Stage 5: Thumbnail Generation ----
        async def _thumbs_step() -> None:
            thumbnails = await produce_thumbs(ctx)
            ctx.state.thumbnails = thumbnails

        await _stage(
            ctx, "thumbnail_generation", cancel_check, on_log,
            _thumbs_step, "Stage 5/5: Thumbnail generation...",
        )

        save_pipeline_state(ctx.state, ctx.root_dir)
        return ctx.state
    finally:
        # Heartbeat teardown is isolated from any user exception flow:
        # cancellation must not be swallowed by the user's except blocks,
        # and a broken heartbeat must not mask the original failure.
        try:
            heartbeat_task.cancel()
            await asyncio.gather(heartbeat_task, return_exceptions=True)
        except Exception:
            logger.exception("heartbeat task teardown failed")
