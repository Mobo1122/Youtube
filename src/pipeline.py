from __future__ import annotations

import asyncio
import contextlib
import json
import logging
from pathlib import Path
from typing import Dict, List, Optional

import click

from src.audio_producer import AudioProducer
from src.config import ChannelConfig, PipelineConfig, load_channel_config, load_config
from src.description_builder import build_description
from src.models import (
    AudioAssets,
    PipelineState,
    StageStatus,
    ThumbnailVariant,
    VideoAssets,
    VideoClip,
    VideoScript,
)
from src.script_generator import ScriptGenerator
from src.studio import db as studio_db
from src.studio._paths import DB_PATH, ensure_studio_dirs
from src.studio.recorder import StateRecorder
from src.thumbnail_generator import ThumbnailGenerator
from src.utils import (
    ensure_output_dirs,
    generate_video_id,
    load_pipeline_state,
    save_pipeline_state,
    setup_logging,
)
from src.video_assembler import VideoAssembler
from src.video_generator import VideoGenerator
from src.youtube_uploader import YouTubeUploader

logger = logging.getLogger(__name__)

# Ordered list of pipeline stage names
STAGES = [
    "script_generation",
    "audio_production",
    "video_clip_generation",
    "video_assembly",
    "thumbnail_generation",
    "youtube_upload",
]


class PipelineCancelled(Exception):
    """Raised when a pipeline run is cooperatively cancelled via the action queue."""


async def _heartbeat_loop(recorder: StateRecorder, video_id: str, interval_s: int = 10) -> None:
    """Background task: tick recorder.heartbeat(video_id) every interval_s seconds."""
    while True:
        try:
            recorder.heartbeat(video_id)
        except Exception:
            logger.exception("heartbeat write failed")
        await asyncio.sleep(interval_s)


def _mark_calendar_entry_done(
    channel_name: str, topic: str, upload_result, video_id: str,
) -> None:
    """Mark the matching calendar entry as scheduled+completed so the studio
    orchestrator doesn't re-pick the same topic on its next planning tick.

    Best-effort: if the calendar isn't present, or the entry isn't found,
    we just log and continue — the upload itself already succeeded.
    """
    try:
        from src.studio._paths import STUDIO_DIR
        import json
        from datetime import datetime, timezone

        cal_path = STUDIO_DIR / "calendar.json"
        if not cal_path.is_file():
            return
        data = json.loads(cal_path.read_text())
        now_iso = datetime.now(timezone.utc).isoformat()
        matched = 0
        for e in data.get("entries", []):
            if (
                e.get("channel") == channel_name
                and e.get("topic") == topic
                and e.get("status") not in ("scheduled", "archived")
            ):
                e["status"] = "scheduled"
                e["completed_at"] = now_iso
                e["video_id"] = video_id
                e["youtube_url"] = upload_result.url
                matched += 1
        if matched:
            tmp = cal_path.with_suffix(".tmp")
            tmp.write_text(json.dumps(data, indent=2))
            tmp.rename(cal_path)
            logger.info("Marked %d calendar entries as scheduled (channel=%s)", matched, channel_name)
    except Exception:
        logger.exception("Could not update calendar after upload (non-fatal)")


def _check_for_cancel(video_id: str) -> bool:
    """Return True if a cancel action targeting this video_id is pending.

    Consumes the action file when it matches. Non-matching cancel actions are
    left in place for other runs to pick up.
    """
    from src.studio import actions as actions_module
    for path in actions_module.list_pending():
        try:
            data = actions_module.read_action(path)
        except Exception:
            logger.exception(f"failed to read action file {path}")
            continue
        if data.get("action_type") != "cancel":
            continue
        if data.get("payload", {}).get("video_id") != video_id:
            continue
        actions_module.mark_consumed(path, result="cancelled")
        return True
    return False


def _stage_completed(state: PipelineState, stage_name: str) -> bool:
    """Check whether a stage is already marked as completed in the pipeline state."""
    return state.stages.get(stage_name) == StageStatus.COMPLETED


def _mark_stage(state: PipelineState, stage_name: str, status: StageStatus) -> None:
    """Update the status of a stage in the pipeline state."""
    state.stages[stage_name] = status


def _wait_for_gate_decision(
    video_id: str, gate: str, recorder: StateRecorder,
) -> str:
    """Block until a gate_decisions row appears for (video_id, gate).

    Returns the decision string: 'approve' | 'reject' | 'regenerate'.

    Checks every 2s. Also checks for cancel actions — if cancelled, raises
    PipelineCancelled.
    """
    import time as _t

    recorder.gate_blocked(video_id, gate)
    click.echo(f"  ⏸  paused at gate: {gate} (awaiting UI decision)")
    while True:
        if _check_for_cancel(video_id):
            recorder.gate_unblocked(video_id)
            raise PipelineCancelled()
        latest = recorder.peek_gate_decision(video_id, gate)
        if latest is not None and latest.get("decision"):
            decision = latest["decision"]
            recorder.gate_unblocked(video_id)
            click.echo(f"  ▶  gate {gate} decision: {decision}")
            return decision
        _t.sleep(2)


async def _run_pipeline(
    topic: str,
    channel_name: str,
    config: PipelineConfig,
    channel: ChannelConfig,
    upload: bool = False,
    resume_id: str | None = None,
) -> PipelineState:
    """Execute the full video production pipeline for a single topic.

    Handles resume by checking PipelineState for previously completed stages.

    Args:
        topic: The video topic string.
        channel_name: Channel name (used for directory structure).
        config: The loaded pipeline configuration.
        channel: The loaded channel configuration.
        upload: Whether to upload to YouTube at the end.
        resume_id: Optional video ID to resume a previous run.

    Returns:
        The final PipelineState after all stages complete.
    """
    video_id = resume_id or generate_video_id()
    dirs = ensure_output_dirs(config.output_dir, channel_name, video_id)
    root_dir = dirs["root"]

    # Check for existing state (resume support)
    state = load_pipeline_state(root_dir)
    if state is not None:
        click.echo(f"Resuming pipeline for video {state.video_id}")
    else:
        state = PipelineState(
            video_id=video_id,
            channel_name=channel_name,
            topic=topic,
        )

    # Studio DB recording: mirror stage lifecycle to the state index.
    ensure_studio_dirs()
    studio_db.migrate(DB_PATH)
    recorder = StateRecorder(DB_PATH)
    heartbeat_task: asyncio.Task | None = None
    try:
        if recorder.get_run(video_id) is None:
            recorder.run_started(
                video_id=video_id,
                channel=channel_name,
                topic=topic,
                output_dir=str(root_dir),
            )

        # Kick off background heartbeat loop (cancelled in finally).
        heartbeat_task = asyncio.create_task(_heartbeat_loop(recorder, video_id))

        # Preflight: check TTS quota *before* spending on script generation.
        # Resume runs that already finished audio production skip this.
        if not _stage_completed(state, "audio_production"):
            import inspect as _inspect
            _ap = AudioProducer(config, video_id=video_id)
            _pf = getattr(_ap, "preflight", None)
            if callable(_pf):
                _result = _pf()
                if _inspect.iscoroutine(_result):
                    await _result

        # ---- Stage 1: Script Generation ----
        if not _stage_completed(state, "script_generation"):
            if _check_for_cancel(video_id):
                raise PipelineCancelled()
            click.echo("Stage 1/5: Script generation...")
            _mark_stage(state, "script_generation", StageStatus.RUNNING)
            save_pipeline_state(state, root_dir)
            recorder.stage_started(video_id, "script_generation")
            try:
                if getattr(channel, "reddit_sourcing", None):
                    # Reddit-sourced script generation
                    from src.reddit_sourcer import RedditSourcer
                    from src.reddit_script_generator import RedditScriptGenerator

                    click.echo("  Sourcing real Reddit stories...")
                    sourcer = RedditSourcer(
                        min_words=channel.reddit_sourcing.get("min_story_words", 200),
                        min_score=channel.reddit_sourcing.get("min_score", 50),
                    )
                    exclude_ids = RedditSourcer.load_used_post_ids(
                        config.output_dir, channel_name,
                    )
                    stories = await sourcer.fetch_stories(
                        theme=topic,
                        target_word_count=int(channel.video_length_minutes * 130),
                        exclude_ids=exclude_ids,
                        channel_config_subs=channel.reddit_sourcing,
                    )
                    sourcer.save_stories(stories, root_dir / "reddit_stories.json")
                    click.echo(f"  Sourced {len(stories)} Reddit stories.")

                    reddit_gen = RedditScriptGenerator(config, video_id=video_id)
                    script = await reddit_gen.generate_reddit_script(stories, channel)

                    # Save used post IDs for deduplication
                    new_ids = [s.post_id for s in stories]
                    RedditSourcer.save_used_post_ids(config.output_dir, channel_name, new_ids)
                else:
                    # Standard script generation (all other channels)
                    script_gen = ScriptGenerator(config, video_id=video_id)
                    script = await script_gen.generate_script(topic, channel)

                ScriptGenerator(config).save_script(script, root_dir / "script.json")
                state.script = script

                _mark_stage(state, "script_generation", StageStatus.COMPLETED)
                save_pipeline_state(state, root_dir)
                recorder.stage_completed(video_id, "script_generation")
                click.echo("  Script generation complete.")
            except Exception as e:
                recorder.stage_failed(video_id, "script_generation", str(e))
                raise
        else:
            click.echo("Stage 1/5: Script generation (skipped - already completed)")

        script = state.script
        if script is None:
            raise click.ClickException("No script available. Cannot proceed.")

        # ---- Gate: Script Approval ----
        # Pause for UI approval after script exists, before audio begins.
        if state.script is not None and not _stage_completed(state, "audio_production"):
            decision = _wait_for_gate_decision(
                video_id, "script_approval", recorder,
            )
            if decision == "reject":
                recorder.run_cancelled(video_id, reason="script rejected at gate")
                raise PipelineCancelled()
            if decision == "regenerate":
                # Clear the completed marker so the next invocation regenerates.
                _mark_stage(state, "script_generation", StageStatus.PENDING)
                state.script = None
                save_pipeline_state(state, root_dir)
                click.echo("  ↻ script regenerate requested — exiting for retry.")
                recorder.run_cancelled(
                    video_id, reason="script regenerate requested",
                )
                raise PipelineCancelled()

        # ---- Stage 2: Audio Production ----
        if not _stage_completed(state, "audio_production"):
            if _check_for_cancel(video_id):
                raise PipelineCancelled()
            click.echo("Stage 2/5: Audio production...")
            _mark_stage(state, "audio_production", StageStatus.RUNNING)
            save_pipeline_state(state, root_dir)
            recorder.stage_started(video_id, "audio_production")
            try:
                audio_prod = AudioProducer(config, video_id=video_id)
                audio = await audio_prod.produce(script, dirs, channel)
                state.audio = audio

                _mark_stage(state, "audio_production", StageStatus.COMPLETED)
                save_pipeline_state(state, root_dir)
                recorder.stage_completed(video_id, "audio_production")
                click.echo("  Audio production complete.")
            except Exception as e:
                recorder.stage_failed(video_id, "audio_production", str(e))
                raise
        else:
            click.echo("Stage 2/5: Audio production (skipped - already completed)")

        audio = state.audio
        if audio is None:
            raise click.ClickException("No audio assets available. Cannot proceed.")

        # ---- Stage 3: Video Clip Generation ----
        if not _stage_completed(state, "video_clip_generation"):
            if _check_for_cancel(video_id):
                raise PipelineCancelled()
            click.echo("Stage 3/5: Video clip generation...")
            _mark_stage(state, "video_clip_generation", StageStatus.RUNNING)
            save_pipeline_state(state, root_dir)
            recorder.stage_started(video_id, "video_clip_generation")
            try:
                video_gen = VideoGenerator(config, video_id=video_id)
                clips = await video_gen.generate_all_clips(script, dirs)
                state.video_clips = clips

                _mark_stage(state, "video_clip_generation", StageStatus.COMPLETED)
                save_pipeline_state(state, root_dir)
                recorder.stage_completed(video_id, "video_clip_generation")
                click.echo("  Video clip generation complete.")
            except Exception as e:
                recorder.stage_failed(video_id, "video_clip_generation", str(e))
                raise
        else:
            click.echo("Stage 3/5: Video clip generation (skipped - already completed)")

        clips = state.video_clips

        # ---- Stage 4: Video Assembly ----
        if not _stage_completed(state, "video_assembly"):
            if _check_for_cancel(video_id):
                raise PipelineCancelled()
            click.echo("Stage 4/5: Video assembly...")
            _mark_stage(state, "video_assembly", StageStatus.RUNNING)
            save_pipeline_state(state, root_dir)
            recorder.stage_started(video_id, "video_assembly")
            try:
                assembler = VideoAssembler(config)
                video_assets = await assembler.assemble(clips, audio, dirs)
                state.video_assets = video_assets

                _mark_stage(state, "video_assembly", StageStatus.COMPLETED)
                save_pipeline_state(state, root_dir)
                recorder.stage_completed(video_id, "video_assembly")
                click.echo("  Video assembly complete.")
            except Exception as e:
                recorder.stage_failed(video_id, "video_assembly", str(e))
                raise
        else:
            click.echo("Stage 4/5: Video assembly (skipped - already completed)")

        # ---- Stage 5: Thumbnail Generation ----
        if not _stage_completed(state, "thumbnail_generation"):
            if _check_for_cancel(video_id):
                raise PipelineCancelled()
            click.echo("Stage 5/5: Thumbnail generation...")
            _mark_stage(state, "thumbnail_generation", StageStatus.RUNNING)
            save_pipeline_state(state, root_dir)
            recorder.stage_started(video_id, "thumbnail_generation")
            try:
                thumb_gen = ThumbnailGenerator(config, video_id=video_id)
                thumbnails = await thumb_gen.generate(script, dirs, channel)
                state.thumbnails = thumbnails

                _mark_stage(state, "thumbnail_generation", StageStatus.COMPLETED)
                save_pipeline_state(state, root_dir)
                recorder.stage_completed(video_id, "thumbnail_generation")
                click.echo("  Thumbnail generation complete.")
            except Exception as e:
                recorder.stage_failed(video_id, "thumbnail_generation", str(e))
                raise
        else:
            click.echo("Stage 5/5: Thumbnail generation (skipped - already completed)")

        # ---- Optional: YouTube Upload ----
        if upload and not _stage_completed(state, "youtube_upload"):
            if _check_for_cancel(video_id):
                raise PipelineCancelled()
            click.echo("Uploading to YouTube...")
            _mark_stage(state, "youtube_upload", StageStatus.RUNNING)
            save_pipeline_state(state, root_dir)
            recorder.stage_started(video_id, "youtube_upload")
            try:
                if state.video_assets is None:
                    raise click.ClickException("No video assets available for upload.")

                # Build rich description with chapters, affiliates, and cross-promo
                description = build_description(
                    script, channel,
                    actual_segment_durations=audio.segment_durations if audio.segment_durations else None,
                )

                uploader = YouTubeUploader(config, channel=channel)
                upload_result = uploader.upload(
                    video_path=state.video_assets.assembled_path,
                    title=script.title,
                    description=description,
                    tags=script.tags,
                    category_id=config.youtube.default_category_id,
                    privacy=config.youtube.default_privacy,
                    thumbnail_path=state.thumbnails[0].path if state.thumbnails else None,
                )
                state.upload_result = upload_result
                click.echo(f"  Upload complete: {upload_result.url}")

                # Upload Shorts version if available
                if state.video_assets.shorts_path and channel.shorts_enabled:
                    click.echo("  Uploading Shorts version...")
                    shorts_title = f"{script.title} #shorts"
                    if len(shorts_title) > 100:
                        shorts_title = f"{script.title[:90]}... #shorts"
                    shorts_result = uploader.upload(
                        video_path=state.video_assets.shorts_path,
                        title=shorts_title,
                        description=(
                            f"{script.description}\n\n"
                            f"Watch the full story: https://youtu.be/{upload_result.video_id}"
                        ),
                        tags=script.tags + ["shorts", "sleep story short"],
                        category_id=config.youtube.default_category_id,
                        privacy=config.youtube.default_privacy,
                    )
                    click.echo(f"  Shorts upload complete: {shorts_result.url}")

                _mark_stage(state, "youtube_upload", StageStatus.COMPLETED)
                save_pipeline_state(state, root_dir)
                recorder.stage_completed(video_id, "youtube_upload")
                click.echo(f"  All uploads complete.")
            except Exception as e:
                recorder.stage_failed(video_id, "youtube_upload", str(e))
                raise

        # Final save
        save_pipeline_state(state, root_dir)

        # Mark run complete; include YouTube video ID when available.
        if state.upload_result is not None:
            recorder.run_completed(video_id, youtube_video_id=state.upload_result.video_id)
            _mark_calendar_entry_done(channel_name, topic, state.upload_result, video_id)
        else:
            recorder.run_completed(video_id)

        return state
    except PipelineCancelled:
        # Preserve any more-specific reason already recorded (e.g. gate reject).
        existing = recorder.get_run(video_id)
        reason = (
            existing.failure_reason
            if existing is not None and existing.failure_reason
            else "cancelled by user"
        )
        recorder.run_cancelled(video_id, reason=reason)
        click.echo("Pipeline cancelled.")
        return state
    finally:
        if heartbeat_task is not None:
            heartbeat_task.cancel()
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await asyncio.wait_for(heartbeat_task, timeout=1.0)
        recorder.close()


def _load_topics_from_file(topics_path: Path) -> List[str]:
    """Load topics from a CSV (one per line) or JSON array file.

    Args:
        topics_path: Path to the topics file (.csv or .json).

    Returns:
        List of topic strings.

    Raises:
        click.ClickException: If the file format is unsupported or unreadable.
    """
    if not topics_path.exists():
        raise click.ClickException(f"Topics file not found: {topics_path}")

    suffix = topics_path.suffix.lower()

    if suffix == ".json":
        try:
            data = json.loads(topics_path.read_text())
            if isinstance(data, list):
                return [str(t).strip() for t in data if str(t).strip()]
            else:
                raise click.ClickException("JSON topics file must contain an array of strings.")
        except json.JSONDecodeError as e:
            raise click.ClickException(f"Invalid JSON in topics file: {e}")
    else:
        # Treat as CSV / plain text: one topic per line
        lines = topics_path.read_text().strip().splitlines()
        return [line.strip() for line in lines if line.strip()]


def _print_cost_summary(state: PipelineState) -> None:
    """Print a cost summary for a completed pipeline run."""
    click.echo("")
    click.echo("=" * 50)
    click.echo("Cost Summary")
    click.echo("=" * 50)
    click.echo(f"  Video ID:    {state.video_id}")
    click.echo(f"  Topic:       {state.topic}")
    click.echo(f"  Total Cost:  ${state.total_cost_usd:.2f}")
    click.echo("=" * 50)


# ---------------------------------------------------------------------------
# Click CLI
# ---------------------------------------------------------------------------

@click.group()
def cli() -> None:
    """YouTube video production pipeline CLI."""
    pass


@cli.command()
@click.option("--topic", required=True, help="Video topic to produce.")
@click.option("--channel", required=True, help="Channel name (must match a channels/<name>.yaml file).")
@click.option("--config", "config_path", default="config.yaml", help="Path to pipeline config YAML.")
@click.option("--upload", is_flag=True, default=False, help="Upload the finished video to YouTube.")
@click.option("--resume", "resume_id", default=None, help="Resume a previous run by video ID (e.g. 20260306_134457_5e1ce4).")
def run(topic: str, channel: str, config_path: str, upload: bool, resume_id: str | None) -> None:
    """Run the full single-video pipeline for a given topic."""
    config = load_config(Path(config_path))
    setup_logging(config.log_level)

    channel_path = Path(config_path).parent / "channels" / f"{channel}.yaml"
    channel_cfg = load_channel_config(channel_path)

    click.echo(f"Starting pipeline for topic: {topic}")
    click.echo(f"Channel: {channel}")

    state = asyncio.run(_run_pipeline(
        topic, channel, config, channel_cfg, upload=upload, resume_id=resume_id,
    ))

    _print_cost_summary(state)
    click.echo("Pipeline complete.")


@cli.command()
@click.option("--topics", required=True, type=click.Path(exists=True), help="Path to CSV or JSON file with topics.")
@click.option("--channel", required=True, help="Channel name.")
@click.option("--config", "config_path", default="config.yaml", help="Path to pipeline config YAML.")
@click.option("--upload", is_flag=True, default=False, help="Upload each finished video to YouTube.")
def batch(topics: str, channel: str, config_path: str, upload: bool) -> None:
    """Run the pipeline for multiple topics from a CSV or JSON file."""
    config = load_config(Path(config_path))
    setup_logging(config.log_level)

    channel_path = Path(config_path).parent / "channels" / f"{channel}.yaml"
    channel_cfg = load_channel_config(channel_path)

    topic_list = _load_topics_from_file(Path(topics))
    click.echo(f"Loaded {len(topic_list)} topics from {topics}")

    total_cost = 0.0
    for i, topic in enumerate(topic_list, 1):
        click.echo(f"\n{'=' * 50}")
        click.echo(f"Video {i}/{len(topic_list)}: {topic}")
        click.echo(f"{'=' * 50}")

        state = asyncio.run(_run_pipeline(topic, channel, config, channel_cfg, upload=upload))
        total_cost += state.total_cost_usd
        _print_cost_summary(state)

    click.echo(f"\nBatch complete. {len(topic_list)} videos processed.")
    click.echo(f"Total batch cost: ${total_cost:.2f}")


@cli.command()
@click.argument("stage_name")
@click.option("--input", "input_path", required=True, type=click.Path(exists=True), help="Path to input JSON file.")
@click.option("--config", "config_path", default="config.yaml", help="Path to pipeline config YAML.")
def stage(stage_name: str, input_path: str, config_path: str) -> None:
    """Run a single pipeline stage with the given input file.

    STAGE_NAME is the stage to run (e.g. script_generation, audio_production).
    """
    config = load_config(Path(config_path))
    setup_logging(config.log_level)

    input_data = json.loads(Path(input_path).read_text())

    if stage_name == "script_generation":
        topic = input_data.get("topic", "")
        channel_name = input_data.get("channel", "default")
        channel_path = Path(config_path).parent / "channels" / f"{channel_name}.yaml"
        channel_cfg = load_channel_config(channel_path)

        async def _run_script_gen() -> None:
            sg = ScriptGenerator(config)
            script = await sg.generate_script(topic, channel_cfg)
            click.echo(f"Generated script: {script.title}")
            output = input_data.get("output", "script.json")
            sg.save_script(script, Path(output))
            click.echo(f"Script saved to {output}")

        asyncio.run(_run_script_gen())

    elif stage_name == "audio_production":
        script = VideoScript(**input_data["script"])
        channel_name = input_data.get("channel", "default")
        channel_path = Path(config_path).parent / "channels" / f"{channel_name}.yaml"
        channel_cfg = load_channel_config(channel_path)
        dirs_raw = input_data.get("dirs", {})
        dirs = {k: Path(v) for k, v in dirs_raw.items()}

        async def _run_audio() -> None:
            ap = AudioProducer(config)
            audio = await ap.produce(script, dirs, channel_cfg)
            click.echo(f"Audio production complete: {audio.narration_path}")

        asyncio.run(_run_audio())

    elif stage_name == "video_clip_generation":
        script = VideoScript(**input_data["script"])
        dirs_raw = input_data.get("dirs", {})
        dirs = {k: Path(v) for k, v in dirs_raw.items()}

        async def _run_video_gen() -> None:
            vg = VideoGenerator(config)
            clips = await vg.generate_all_clips(script, dirs)
            click.echo(f"Generated {len(clips)} video clips.")

        asyncio.run(_run_video_gen())

    elif stage_name == "video_assembly":
        clips = [VideoClip(**c) for c in input_data["clips"]]
        audio = AudioAssets(**input_data["audio"])
        dirs_raw = input_data.get("dirs", {})
        dirs = {k: Path(v) for k, v in dirs_raw.items()}

        async def _run_assembly() -> None:
            va = VideoAssembler(config)
            assets = await va.assemble(clips, audio, dirs)
            click.echo(f"Assembly complete: {assets.assembled_path}")

        asyncio.run(_run_assembly())

    elif stage_name == "thumbnail_generation":
        script = VideoScript(**input_data["script"])
        channel_name = input_data.get("channel", "default")
        channel_path = Path(config_path).parent / "channels" / f"{channel_name}.yaml"
        channel_cfg = load_channel_config(channel_path)
        dirs_raw = input_data.get("dirs", {})
        dirs = {k: Path(v) for k, v in dirs_raw.items()}

        async def _run_thumbnails() -> None:
            tg = ThumbnailGenerator(config)
            thumbs = await tg.generate(script, dirs, channel_cfg)
            click.echo(f"Generated {len(thumbs)} thumbnail variants.")

        asyncio.run(_run_thumbnails())

    else:
        raise click.ClickException(
            f"Unknown stage: {stage_name}. "
            f"Available stages: {', '.join(STAGES)}"
        )


@cli.command("setup-channel")
@click.option("--name", required=True, help="Channel name to create/configure.")
def setup_channel(name: str) -> None:
    """Interactive channel configuration wizard."""
    import yaml

    click.echo(f"Setting up channel: {name}")
    click.echo("-" * 40)

    niche = click.prompt("Channel niche", default="technology")
    target_audience = click.prompt("Target audience", default="general audience")
    tone = click.prompt("Content tone", default="informative")
    video_length = click.prompt("Target video length (minutes)", default=8, type=int)
    voice_id = click.prompt("ElevenLabs voice ID (or blank for default)", default="")
    music_style = click.prompt("Background music style", default="ambient")
    thumbnail_style = click.prompt("Thumbnail style description", default="")
    shorts_enabled = click.confirm("Enable YouTube Shorts?", default=True)
    sfx_enabled = click.confirm("Enable sound effects?", default=True)

    channel_data = {
        "name": name,
        "niche": niche,
        "target_audience": target_audience,
        "tone": tone,
        "video_length_minutes": video_length,
        "music_style": music_style,
        "thumbnail_style": thumbnail_style,
        "shorts_enabled": shorts_enabled,
        "sfx_enabled": sfx_enabled,
    }
    if voice_id:
        channel_data["voice_id"] = voice_id

    channels_dir = Path("channels")
    channels_dir.mkdir(parents=True, exist_ok=True)
    channel_path = channels_dir / f"{name}.yaml"
    channel_path.write_text(yaml.dump(channel_data, default_flow_style=False))

    click.echo(f"\nChannel config saved to {channel_path}")


@cli.command("cost-report")
@click.option("--output-dir", default="output", help="Base output directory containing video outputs.")
def cost_report(output_dir: str) -> None:
    """Aggregate and display costs from all metadata.json files."""
    output_path = Path(output_dir)
    if not output_path.exists():
        raise click.ClickException(f"Output directory not found: {output_path}")

    # Find all metadata.json files recursively
    metadata_files = list(output_path.rglob("metadata.json"))

    if not metadata_files:
        click.echo("No metadata.json files found.")
        return

    total_cost = 0.0
    video_costs: List[Dict] = []

    for mf in sorted(metadata_files):
        try:
            state = PipelineState.model_validate_json(mf.read_text())
            video_costs.append({
                "video_id": state.video_id,
                "channel": state.channel_name,
                "topic": state.topic,
                "cost": state.total_cost_usd,
                "path": str(mf.parent),
            })
            total_cost += state.total_cost_usd
        except Exception as e:
            click.echo(f"Warning: Could not parse {mf}: {e}")

    click.echo("")
    click.echo("=" * 60)
    click.echo("Cost Report")
    click.echo("=" * 60)

    for vc in video_costs:
        click.echo(f"  {vc['video_id']}  {vc['channel']:20s}  ${vc['cost']:.2f}  {vc['topic']}")

    click.echo("-" * 60)
    click.echo(f"  Total: ${total_cost:.2f}  ({len(video_costs)} videos)")
    click.echo("=" * 60)


if __name__ == "__main__":
    cli()
