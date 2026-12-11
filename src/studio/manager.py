"""Production Studio Manager — autonomous video production orchestrator.

This is the cron entry point. Every run:
1. Acquires a file lock (exits if another instance is running)
2. Plans topics for unfilled publish slots (if needed)
3. Produces the next planned video with quality gating
4. Uploads with scheduled publish dates
5. Sends weekly digest on Sundays
"""

from __future__ import annotations

import asyncio
import json
import logging
import shutil
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import List, Optional

import click

from src.audio_producer import AudioProducer
from src.studio import db as studio_db
from src.studio._paths import DB_PATH, ensure_studio_dirs
from src.studio.recorder import StateRecorder
from src.config import (
    ChannelConfig,
    PipelineConfig,
    load_channel_config,
    load_config,
)
from src.description_builder import build_description
from src.models import PipelineState, StageStatus
from src.script_generator import ScriptGenerator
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

from src.studio.calendar import CalendarEntry, ContentCalendar
from src.studio.lockfile import StudioLock
from src.studio.notifier import SlackNotifier
from src.studio.quality_agent import (
    generate_script_with_quality_gate,
    review_thumbnails,
)
from src.studio.topic_agent import plan_topics

logger = logging.getLogger(__name__)

# Paths relative to project root
CALENDAR_PATH = Path("studio/calendar.json")
LOCK_PATH = Path("studio/.lock")
CHANNELS_DIR = Path("channels")
CONFIG_PATH = Path("config.yaml")
TOKENS_DIR = Path("tokens")

MIN_DISK_GB = 20

# Production retry policy. Failures up to MAX_RETRIES leave the entry
# ``planned`` with a backoff timestamp so the worker reuses any artifacts
# already on disk via the resume path. After MAX_RETRIES we give up and
# mark the entry ``failed``.
MAX_RETRIES = 3
_RETRY_BACKOFF_MIN = [10, 30, 120]  # minutes per attempt: 10m, 30m, 2h

# Per-process throttle for repeated alerts (e.g. the worker polls every ~5s
# but we want at most one Slack alert per hour for the same condition).
_alert_state: dict[str, float] = {}


def _load_all_channels() -> List[ChannelConfig]:
    """Load enabled channel configs from the channels directory.

    Channels with ``enabled: false`` in their YAML are skipped entirely
    — neither planning nor production picks them up. Use this to pause
    a channel without deleting its config (e.g. ``reddit_sleep`` while
    Reddit API access is pending).
    """
    channels = []
    for path in sorted(CHANNELS_DIR.glob("*.yaml")):
        try:
            ch = load_channel_config(path)
        except Exception as e:
            logger.warning("Failed to load channel %s: %s", path.name, e)
            continue
        if not ch.enabled:
            logger.info("Channel %s is disabled, skipping", ch.name)
            continue
        channels.append(ch)
    return channels


def _channel_has_token(channel: ChannelConfig) -> bool:
    """Check if a channel has an OAuth token file."""
    return (TOKENS_DIR / f"{channel.name}.json").exists()


# Files to KEEP after a successful upload — everything else under the
# run dir is intermediate (clips, audio segments, assembled.mp4, concat.mp4,
# duration_fixed.mp4, mixed.mp4, shorts.mp4, …). An allowlist is more
# robust than a denylist because the assembler keeps adding new
# intermediate file types (e.g. shorts.mp4 was added later) and a
# denylist silently drifts: the purge runs but frees nothing.
#
# Kept files are tiny — useful for audit + cheap to re-render scripts /
# re-upload the chosen thumbnail without re-paying Anthropic / FAL.
_KEEP_PATHS = (
    "metadata.json",
    "script.json",
)
_KEEP_DIRS = (
    "thumbnails",      # 4-5 small images, useful for re-upload
)


def _topic_already_uploaded(
    channel_name: str, topic: str, output_dir: Path,
) -> Optional[str]:
    """Return the YouTube video_id of a previously-uploaded run for this
    topic on this channel, or ``None``.

    Defends against duplicate production when the calendar's per-entry
    state gets desynced from on-disk reality (e.g. concurrent writers
    via ``calendar.save(merge=True)``, container kills mid-flight,
    planner re-suggesting an already-uploaded topic). Cheap on-disk scan
    of ``metadata.json`` files — no YouTube API call needed because we
    keep ``metadata.json`` indefinitely (allowlist post-upload purge).

    Topic match is case-insensitive after whitespace strip. We don't
    need fuzzy semantic matching here because the on-disk topic strings
    come from the same calendar entries we'd be re-running — exact
    matches are the realistic failure mode.
    """
    channel_dir = Path(output_dir) / channel_name
    if not channel_dir.exists():
        return None
    norm = topic.strip().lower()
    for run_dir in sorted(channel_dir.iterdir()):
        if not run_dir.is_dir():
            continue
        meta_path = run_dir / "metadata.json"
        if not meta_path.exists():
            continue
        try:
            meta = json.loads(meta_path.read_text())
        except Exception:
            continue
        if (meta.get("topic") or "").strip().lower() != norm:
            continue
        upload = meta.get("upload_result") or {}
        yt_id = upload.get("video_id")
        if yt_id:
            return yt_id
    return None


def _purge_run_artifacts(root_dir: Path) -> int:
    """Remove heavy intermediate files for a successfully-uploaded run.

    Allowlist semantics: keeps ``metadata.json``, ``script.json``, and
    ``thumbnails/``; deletes everything else under the run dir. Quiet on
    missing paths — partial-failure cleanup shouldn't cascade.

    Returns the number of bytes freed.
    """
    if not root_dir.exists():
        return 0
    freed = 0
    keep_paths = {root_dir / p for p in _KEEP_PATHS}
    keep_dirs = {root_dir / d for d in _KEEP_DIRS}

    def is_kept(path: Path) -> bool:
        if path in keep_paths:
            return True
        return any(path == d or d in path.parents for d in keep_dirs)

    for child in root_dir.iterdir():
        if is_kept(child):
            continue
        try:
            if child.is_dir():
                size = sum(f.stat().st_size for f in child.rglob("*") if f.is_file())
                shutil.rmtree(child)
            else:
                size = child.stat().st_size
                child.unlink()
            freed += size
        except Exception as exc:
            logger.warning("Failed to purge %s: %s", child, exc)
    return freed


def _stage_completed(state: PipelineState, stage_name: str) -> bool:
    return state.stages.get(stage_name) == StageStatus.COMPLETED


def _mark_stage(state: PipelineState, stage_name: str, status: StageStatus) -> None:
    state.stages[stage_name] = status


# ---- Helpers ----

def _today_spend_usd() -> float:
    """Sum of all costs recorded since UTC midnight today (live, includes
    in-flight runs). Returns 0.0 if the costs table doesn't exist yet."""
    from src.studio.repos import CostRepo

    try:
        conn = studio_db.connect(DB_PATH)
    except Exception:
        return 0.0
    try:
        return CostRepo(conn).sum_for_today()
    except Exception:
        # Table may not exist on a brand-new DB before migrations run.
        return 0.0
    finally:
        conn.close()


def _today_spend_exceeds_hard_limit(config: PipelineConfig) -> bool:
    return _today_spend_usd() >= config.studio.daily_cost_hard_limit_usd


# ---- Core Logic ----

async def _do_planning(
    config: PipelineConfig,
    calendar: ContentCalendar,
    channels: List[ChannelConfig],
    notifier: SlackNotifier,
) -> None:
    """Plan topics for unfilled slots if last planning run was >24h ago."""
    now = datetime.now(timezone.utc)

    if calendar.last_planning_run:
        try:
            last = datetime.fromisoformat(calendar.last_planning_run)
            if last.tzinfo is None:
                last = last.replace(tzinfo=timezone.utc)
            hours_since = (now - last).total_seconds() / 3600
            if hours_since < 24:
                logger.info("Planning ran %.1fh ago, skipping", hours_since)
                return
        except ValueError:
            pass

    # Only plan for channels with OAuth tokens
    plannable = [ch for ch in channels if _channel_has_token(ch)]
    if not plannable:
        logger.warning("No channels have OAuth tokens, skipping planning")
        return

    logger.info("Running topic planning for %d channels", len(plannable))
    new_entries = await plan_topics(config, calendar, plannable)

    for entry in new_entries:
        calendar.add_entry(entry)

    calendar.last_planning_run = now.isoformat()
    calendar.save(CALENDAR_PATH)

    if new_entries:
        channel_set = set(e.channel for e in new_entries)
        await notifier.notify("planning_complete", {
            "count": len(new_entries),
            "channels": len(channel_set),
        })
        logger.info("Planned %d new videos", len(new_entries))


def _requeue_orphaned(calendar: ContentCalendar) -> None:
    """Put entries left in 'generating' by a restart back in the queue.

    Only for the always-on worker, which produces one entry at a time: at the
    top of its loop nothing can legitimately be generating, so such an entry
    was cut off mid-production (deploy, container restart, crash). It keeps
    its video_id so the runner resumes from the stages already finished.
    Counts as a retry so a video that crashes the worker can't loop forever.
    """
    changed = False
    for entry in calendar.get_entries_by_status("generating"):
        new_count = (entry.retry_count or 0) + 1
        if new_count >= MAX_RETRIES:
            logger.warning("Entry %s interrupted again, out of retries: failed", entry.entry_id)
            calendar.update_entry(
                entry.entry_id, status="failed", retry_count=new_count,
                error_message="Interrupted by worker restart too many times",
            )
        else:
            logger.info(
                "Entry %s was interrupted mid-production, resuming (attempt %d/%d)",
                entry.entry_id, new_count, MAX_RETRIES,
            )
            calendar.update_entry(
                entry.entry_id, status="planned", retry_count=new_count, retry_after=None,
            )
        changed = True
    if changed:
        calendar.save(CALENDAR_PATH)


async def _detect_stuck(
    calendar: ContentCalendar,
    notifier: SlackNotifier,
    stuck_hours: float = 2.0,
) -> None:
    """Mark entries stuck in 'generating' for too long as failed."""
    now = datetime.now(timezone.utc)
    generating = calendar.get_entries_by_status("generating")

    for entry in generating:
        if not entry.created_at:
            continue
        try:
            started = datetime.fromisoformat(entry.created_at)
            if started.tzinfo is None:
                started = started.replace(tzinfo=timezone.utc)
            hours = (now - started).total_seconds() / 3600
        except ValueError:
            continue

        if hours > stuck_hours:
            logger.warning(
                "Entry %s stuck in generating for %.1fh, marking as failed",
                entry.entry_id, hours,
            )
            calendar.update_entry(
                entry.entry_id,
                status="failed",
                error_message=f"Stuck in generating for {hours:.0f} hours",
            )
            await notifier.notify("video_failed", {
                "channel": entry.channel,
                "topic": entry.topic,
                "error": f"Stuck for {hours:.0f}h (likely crashed)",
            })

    calendar.save(CALENDAR_PATH)


async def _produce_next(
    config: PipelineConfig,
    calendar: ContentCalendar,
    channels: List[ChannelConfig],
    notifier: SlackNotifier,
) -> None:
    """Produce the next planned video with quality gating."""
    # Hard cost kill switch. Reads the costs ledger directly so in-flight
    # spend counts. Alert fires from _check_daily_cost; this is the brake.
    if _today_spend_exceeds_hard_limit(config):
        spent = _today_spend_usd()
        logger.warning(
            "Cost kill switch: $%.2f >= $%.2f (skipping production)",
            spent, config.studio.daily_cost_hard_limit_usd,
        )
        now = time.time()
        if now - _alert_state.get("cost_kill", 0.0) > 3600:
            await notifier.notify("video_failed", {
                "channel": "system",
                "topic": "Cost kill switch tripped",
                "error": (
                    f"Daily spend ${spent:.2f} >= hard limit "
                    f"${config.studio.daily_cost_hard_limit_usd:.2f}; "
                    "production paused until UTC midnight."
                ),
            })
            _alert_state["cost_kill"] = now
        return

    # Check disk space. The worker calls this every ~5s, so throttle the
    # Slack alert to once per hour (cron only ran every 4h, so this never
    # mattered before).
    disk = shutil.disk_usage(".")
    free_gb = disk.free / (1024 ** 3)
    if free_gb < MIN_DISK_GB:
        logger.warning("Low disk space: %.1f GB free (need %d GB)", free_gb, MIN_DISK_GB)
        now = time.time()
        if now - _alert_state.get("disk_low", 0.0) > 3600:
            await notifier.notify("video_failed", {
                "channel": "system",
                "topic": "Disk space check",
                "error": f"Only {free_gb:.1f} GB free, need {MIN_DISK_GB} GB",
            })
            _alert_state["disk_low"] = now
        return

    entry = calendar.get_next_planned()
    if entry is None:
        logger.info("No planned videos to produce")
        return

    # Skip if this channel already has an active run
    if calendar.has_active_run(entry.channel):
        logger.info("Channel %s already has an active run, skipping", entry.channel)
        return

    # Find the channel config
    channel = None
    for ch in channels:
        if ch.name == entry.channel:
            channel = ch
            break
    if channel is None:
        logger.error("Channel config not found for %s", entry.channel)
        return

    # Check token
    if not _channel_has_token(channel):
        logger.warning("No OAuth token for %s, skipping", channel.name)
        return

    logger.info("Starting production: %s / %s", entry.channel, entry.topic)
    calendar.update_entry(entry.entry_id, status="generating")
    calendar.save(CALENDAR_PATH)

    await notifier.notify("video_started", {
        "channel": entry.channel,
        "topic": entry.topic,
        "publish_date": entry.scheduled_publish_date,
    })

    try:
        await _run_production(config, channel, entry, calendar, notifier)
    except Exception as e:
        logger.error("Production failed for %s: %s", entry.entry_id, e, exc_info=True)
        # Refresh the entry from the calendar object — _run_production may
        # have assigned a video_id and persisted state to disk; we want to
        # keep that around so the next attempt resumes from where we stopped.
        live_entry = calendar.get_entry(entry.entry_id) or entry
        new_count = (live_entry.retry_count or 0) + 1

        if new_count >= MAX_RETRIES:
            logger.warning(
                "Entry %s exceeded MAX_RETRIES=%d, marking failed",
                entry.entry_id, MAX_RETRIES,
            )
            calendar.update_entry(
                entry.entry_id,
                status="failed",
                retry_count=new_count,
                error_message=str(e)[:500],
            )
        else:
            # Soft retry: leave as planned, keep video_id (so resume kicks
            # in next iteration), back off for a bit so we don't hot-loop
            # on the same failing entry.
            backoff_min = _RETRY_BACKOFF_MIN[min(new_count - 1, len(_RETRY_BACKOFF_MIN) - 1)]
            retry_after = (
                datetime.utcnow() + timedelta(minutes=backoff_min)
            ).isoformat()
            logger.info(
                "Entry %s soft-failed (attempt %d/%d), retry_after=%s",
                entry.entry_id, new_count, MAX_RETRIES, retry_after,
            )
            calendar.update_entry(
                entry.entry_id,
                status="planned",
                retry_count=new_count,
                retry_after=retry_after,
                error_message=str(e)[:500],
            )
        calendar.save(CALENDAR_PATH)
        # Mirror failure into the dashboard recorder, if a video_id was assigned.
        if entry.video_id:
            try:
                rec = StateRecorder(DB_PATH)
                try:
                    state = load_pipeline_state(
                        config.output_dir / entry.channel / entry.video_id,
                    )
                    failed_stage = None
                    if state is not None:
                        for name, status in state.stages.items():
                            if status == StageStatus.RUNNING:
                                failed_stage = name
                                break
                    if failed_stage:
                        rec.stage_failed(entry.video_id, failed_stage, str(e)[:500])
                    else:
                        rec.runs.update_status(
                            entry.video_id, status="failed",
                            failure_reason=str(e)[:500],
                            finished_at=int(__import__("time").time()),
                        )
                finally:
                    rec.close()
            except Exception:
                logger.exception("Could not mirror failure to recorder")
        await notifier.notify("video_failed", {
            "channel": entry.channel,
            "topic": entry.topic,
            "error": str(e)[:200],
        })


async def _run_production(
    config: PipelineConfig,
    channel: ChannelConfig,
    entry: CalendarEntry,
    calendar: ContentCalendar,
    notifier: SlackNotifier,
) -> None:
    """Execute the full pipeline for a single calendar entry with quality gating."""
    # Bail out early if this topic was already uploaded for this channel —
    # a defensive guard against the duplicate-production class of bugs we
    # saw with Monastic Life. Cheap on-disk scan; runs before any API work.
    existing_yt = _topic_already_uploaded(
        entry.channel, entry.topic, config.output_dir,
    )
    if existing_yt:
        logger.warning(
            "Entry %s topic %r already uploaded as %s — marking scheduled "
            "and skipping production",
            entry.entry_id, entry.topic[:60], existing_yt,
        )
        calendar.update_entry(
            entry.entry_id,
            status="scheduled",
            completed_at=datetime.now(timezone.utc).isoformat(),
        )
        calendar.save(CALENDAR_PATH)
        await notifier.notify("video_skipped_duplicate", {
            "channel": entry.channel,
            "topic": entry.topic,
            "existing_video_id": existing_yt,
        })
        return

    video_id = entry.video_id or generate_video_id()
    dirs = ensure_output_dirs(config.output_dir, entry.channel, video_id)
    root_dir = dirs["root"]

    # Per-run log file — the dashboard's /api/runs/{video_id}/logs/stream
    # endpoint tails this file. Without it the Live Log panel sits forever
    # at "awaiting log output…". The handler is attached for the whole
    # production and removed in finally so worker iterations don't leak
    # handlers across runs.
    from src.studio._paths import LOGS_DIR
    run_log_dir = LOGS_DIR / entry.channel
    run_log_dir.mkdir(parents=True, exist_ok=True)
    run_log_path = run_log_dir / f"{video_id}.log"
    run_log_handler = logging.FileHandler(run_log_path, mode="a", encoding="utf-8")
    run_log_handler.setFormatter(logging.Formatter(
        "%(asctime)s [%(levelname)s] %(name)s: %(message)s"
    ))
    logging.getLogger().addHandler(run_log_handler)

    # Resume support
    state = load_pipeline_state(root_dir)
    if state is not None:
        logger.info("Resuming production for %s", state.video_id)
    else:
        state = PipelineState(
            video_id=video_id,
            channel_name=entry.channel,
            topic=entry.topic,
        )

    calendar.update_entry(entry.entry_id, video_id=video_id)

    # Studio DB recording — surfaces this run on the dashboard.
    # We don't wrap each stage in try/except here; the outer caller
    # (_produce_next) catches and we mark failure there via the recorder.
    ensure_studio_dirs()
    studio_db.migrate(DB_PATH)
    recorder = StateRecorder(DB_PATH)
    if recorder.get_run(video_id) is None:
        recorder.run_started(
            video_id=video_id, channel=entry.channel,
            topic=entry.topic, output_dir=str(root_dir),
        )
    else:
        recorder.runs.update_status(video_id, status="running")

    try:
        await _run_production_body(
            config, channel, entry, calendar, notifier,
            video_id, dirs, root_dir, state, recorder,
        )
    finally:
        logging.getLogger().removeHandler(run_log_handler)
        run_log_handler.close()


async def _run_production_body(
    config: PipelineConfig,
    channel: ChannelConfig,
    entry: CalendarEntry,
    calendar: ContentCalendar,
    notifier: SlackNotifier,
    video_id: str,
    dirs,
    root_dir,
    state,
    recorder,
) -> None:
    """The actual stage runner — split out so ``_run_production`` can wrap
    it in the per-run-log try/finally without re-indenting hundreds of lines.

    Delegates the 5-stage flow to :func:`src.runner.run_pipeline_stages` and
    supplies studio-specific policy (quality-gated script gen, best-of-N
    thumbnails, calendar quality-score writes) via hooks. Upload and final
    calendar/recorder bookkeeping stay inline because they depend on
    ``entry.scheduled_publish_date`` and the calendar API, neither of which
    the runner knows about.
    """
    from src.runner import StageContext, run_pipeline_stages

    # Preflight: fail fast if the TTS provider is out of quota / misconfigured.
    # Skip if we're resuming past the audio stage.
    if not _stage_completed(state, "audio_production"):
        import inspect as _inspect
        _ap = AudioProducer(config, video_id=video_id)
        _pf = getattr(_ap, "preflight", None)
        if callable(_pf):
            _result = _pf()
            if _inspect.iscoroutine(_result):
                await _result

    # ---- Hooks: studio-specific policy -----------------------------------

    async def _produce_script(ctx, run_topic: str):
        """Studio script policy: reddit-sourced channels skip the quality
        gate (their content is sourced), every other channel goes through
        ``generate_script_with_quality_gate`` which retries up to
        ``quality_max_attempts``."""
        if getattr(ctx.channel, "reddit_sourcing", None):
            from src.reddit_sourcer import RedditSourcer
            from src.reddit_script_generator import RedditScriptGenerator

            sourcer = RedditSourcer(
                min_words=ctx.channel.reddit_sourcing.get("min_story_words", 200),
                min_score=ctx.channel.reddit_sourcing.get("min_score", 50),
            )
            exclude_ids = RedditSourcer.load_used_post_ids(
                ctx.config.output_dir, entry.channel,
            )
            stories = await sourcer.fetch_stories(
                theme=run_topic,
                target_word_count=int(ctx.channel.video_length_minutes * 130),
                exclude_ids=exclude_ids,
                channel_config_subs=ctx.channel.reddit_sourcing,
            )
            sourcer.save_stories(stories, ctx.root_dir / "reddit_stories.json")

            reddit_gen = RedditScriptGenerator(ctx.config)
            script = await reddit_gen.generate_reddit_script(stories, ctx.channel)
            score = 0.8

            new_ids = [s.post_id for s in stories]
            RedditSourcer.save_used_post_ids(
                ctx.config.output_dir, entry.channel, new_ids,
            )
        else:
            script, score, _feedback = await generate_script_with_quality_gate(
                ctx.config, ctx.channel, run_topic,
                max_attempts=ctx.config.studio.quality_max_attempts,
                min_score=ctx.config.studio.quality_min_score,
            )

        # Persist the quality score on the calendar entry so the dashboard
        # has it before audio starts.
        calendar.update_entry(
            entry.entry_id,
            quality_scores=entry.quality_scores.model_copy(update={
                "script_score": score,
                "script_attempts": ctx.config.studio.quality_max_attempts,
            }),
        )
        logger.info("Script generation complete (score=%.2f)", score)
        return script

    async def _produce_thumbs(ctx):
        """Studio thumbnail policy: best-of-N across
        ``quality_max_attempts``. Returns the highest-scoring batch."""
        best_thumbs: list = []
        best_thumb_score = 0.0
        last_attempt = 0

        for attempt in range(1, ctx.config.studio.quality_max_attempts + 1):
            last_attempt = attempt
            thumb_gen = ThumbnailGenerator(ctx.config)
            thumbnails = await thumb_gen.generate(
                ctx.state.script, ctx.dirs, ctx.channel,
            )
            thumb_score, thumb_feedback = review_thumbnails(thumbnails)

            if not best_thumbs or thumb_score > best_thumb_score:
                best_thumbs, best_thumb_score = thumbnails, thumb_score

            if thumb_score >= ctx.config.studio.quality_min_score:
                logger.info(
                    "Thumbnails passed on attempt %d (score=%.2f)",
                    attempt, thumb_score,
                )
                break

            if attempt < ctx.config.studio.quality_max_attempts:
                logger.info(
                    "Thumbnail attempt %d scored %.2f: %s — retrying",
                    attempt, thumb_score, thumb_feedback,
                )

        calendar.update_entry(
            entry.entry_id,
            quality_scores=entry.quality_scores.model_copy(update={
                "thumbnail_score": best_thumb_score,
                "thumbnail_attempts": last_attempt,
            }),
        )
        logger.info(
            "Thumbnail generation complete (score=%.2f)", best_thumb_score,
        )
        return best_thumbs

    ctx = StageContext(
        config=config,
        channel=channel,
        state=state,
        dirs=dirs,
        recorder=recorder,
        root_dir=root_dir,
        video_id=video_id,
    )

    def _cancel_check() -> None:
        from src.studio import actions as _actions
        from src.runner import PipelineCancelled
        if _actions.consume_cancel(video_id):
            raise PipelineCancelled()

    await run_pipeline_stages(
        ctx,
        topic=entry.topic,
        produce_script=_produce_script,
        produce_thumbs=_produce_thumbs,
        cancel_check=_cancel_check,
        on_log=logger.info,
    )

    # Pull final assets back out of state for the upload block below.
    script = state.script
    audio = state.audio
    if script is None:
        raise RuntimeError("No script available after stage 1")
    if audio is None:
        raise RuntimeError("No audio available after stage 2")

    # ---- Upload to YouTube ----
    if not _stage_completed(state, "youtube_upload"):
        logger.info("Uploading to YouTube...")
        _mark_stage(state, "youtube_upload", StageStatus.RUNNING)
        save_pipeline_state(state, root_dir)
        recorder.stage_started(video_id, "youtube_upload")

        if state.video_assets is None:
            raise RuntimeError("No video assets for upload")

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
            privacy=channel.upload_schedule.privacy or config.youtube.default_privacy,
            thumbnail_path=state.thumbnails[0].path if state.thumbnails else None,
            publish_at=entry.scheduled_publish_date,
        )
        state.upload_result = upload_result

        _mark_stage(state, "youtube_upload", StageStatus.COMPLETED)
        save_pipeline_state(state, root_dir)
        recorder.stage_completed(video_id, "youtube_upload")

        await notifier.notify("upload_complete", {
            "channel": entry.channel,
            "title": script.title,
            "publish_date": entry.scheduled_publish_date,
            "url": upload_result.url,
        })
        logger.info("Upload complete: %s", upload_result.url)

    # ---- Finalize ----
    # Write the calendar's `scheduled` status BEFORE the recorder's
    # run_completed so a worker crash between these two points can't
    # leave a successful upload looking like a stuck `generating` row to
    # the 2h stuck-detector (Step 1 of this hardening). Calendar truth
    # wins; recorder catches up on the next iteration if needed.
    now = datetime.now(timezone.utc).isoformat()
    calendar.update_entry(
        entry.entry_id,
        status="scheduled",
        cost_usd=state.total_cost_usd,
        completed_at=now,
    )
    calendar.save(CALENDAR_PATH)

    if state.upload_result is not None:
        recorder.run_completed(
            video_id, youtube_video_id=state.upload_result.video_id,
        )
    else:
        recorder.run_completed(video_id)
    recorder.close()

    await notifier.notify("video_completed", {
        "channel": entry.channel,
        "topic": entry.topic,
        "script_score": entry.quality_scores.script_score,
        "cost": state.total_cost_usd,
    })

    save_pipeline_state(state, root_dir)

    # Free disk now that the video is on YouTube. The 48 GB VPS fills in
    # ~10 successful runs without this; the artifact cleanup keeps free
    # space well above MIN_DISK_GB. metadata.json, script.json, and the
    # selected thumbnail stay on disk for audit / re-upload.
    if state.upload_result is not None:
        freed_bytes = _purge_run_artifacts(root_dir)
        if freed_bytes:
            logger.info(
                "Purged %.2f GB of post-upload artifacts from %s",
                freed_bytes / (1024 ** 3), root_dir,
            )

    logger.info("Production complete for %s", entry.entry_id)


async def _maybe_send_digest(
    calendar: ContentCalendar,
    notifier: SlackNotifier,
) -> None:
    """Send weekly digest on Sundays (at most once per week)."""
    now = datetime.now(timezone.utc)
    if now.weekday() != 6:  # 6 = Sunday
        return

    today_str = now.strftime("%Y-%m-%d")
    if calendar.last_digest_date == today_str:
        logger.info("Digest already sent today, skipping")
        return

    await notifier.send_weekly_digest(calendar)
    calendar.last_digest_date = today_str
    calendar.save(CALENDAR_PATH)
    logger.info("Weekly digest sent")


async def _cleanup_calendar(
    config: PipelineConfig,
    calendar: ContentCalendar,
) -> None:
    """Archive old entries, expire stale plans, and prepare for cost check."""
    # Mark stale planned entries as skipped before archiving — otherwise
    # an entry whose publish date passed days ago will sit at the top of
    # the planned queue indefinitely (sort-by-date) and the worker will
    # keep producing it instead of newer slots.
    now_iso = datetime.utcnow().isoformat()
    stale_cutoff = (datetime.utcnow() - timedelta(days=2)).isoformat()
    skipped_count = 0
    for e in calendar.entries:
        if e.status == "planned" and e.scheduled_publish_date < stale_cutoff:
            e.status = "skipped"
            e.error_message = (
                f"missed scheduled slot ({e.scheduled_publish_date[:10]} "
                f"is more than 2 days past)"
            )
            e.completed_at = now_iso
            skipped_count += 1
    if skipped_count:
        logger.info("Marked %d stale planned entries as skipped", skipped_count)

    # Archive completed entries older than threshold
    archived = calendar.archive_old_entries(config.studio.archive_after_days)
    if archived:
        # Save archived entries to history file
        history_path = Path("studio/history.json")
        existing = []
        if history_path.exists():
            try:
                existing = json.loads(history_path.read_text())
            except (json.JSONDecodeError, Exception):
                existing = []
        existing.extend([e.model_dump() for e in archived])
        history_path.write_text(json.dumps(existing, indent=2, default=str))
        logger.info("Archived %d old calendar entries", len(archived))

    # Always save (merge=False) so skipped/archived state isn't undone by
    # a stale in-memory copy from another writer.
    if skipped_count or archived:
        calendar.save(CALENDAR_PATH, merge=False)

    # Periodic disk sweep — the post-upload hook in _run_production catches
    # the happy path, but failed/skipped runs accumulate artifacts forever
    # without this. Targets every entry whose terminal status means we'll
    # never re-produce it (no point keeping clips/audio/final.mp4 on disk).
    # Failed entries that haven't exhausted retries are left alone so resume
    # can reuse their artifacts.
    swept_bytes = 0
    swept_count = 0
    for e in calendar.entries:
        if not e.video_id:
            continue
        # Always purgeable: terminal-success and terminal-skipped.
        eligible = e.status in ("scheduled", "published", "skipped")
        # Failed runs only after retries are exhausted (otherwise resume
        # would have to re-pay for clips).
        if e.status == "failed" and (e.retry_count or 0) >= MAX_RETRIES:
            eligible = True
        if not eligible:
            continue
        run_dir = Path(config.output_dir) / e.channel / e.video_id
        if not run_dir.exists():
            continue
        # Skip if already purged — only keep-listed children remain.
        kept_only = all(
            child.name in _KEEP_PATHS or child.name in _KEEP_DIRS
            for child in run_dir.iterdir()
        )
        if kept_only:
            continue
        freed = _purge_run_artifacts(run_dir)
        if freed:
            swept_bytes += freed
            swept_count += 1
    if swept_count:
        logger.info(
            "Periodic disk sweep: purged %.2f GB across %d runs",
            swept_bytes / (1024 ** 3), swept_count,
        )


async def _check_daily_cost(
    config: PipelineConfig,
    calendar: ContentCalendar,
    notifier: SlackNotifier,
) -> None:
    """Alert if today's cost exceeds threshold."""
    today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    today_cost = sum(
        e.cost_usd for e in calendar.entries
        if e.completed_at and e.completed_at.startswith(today)
    )
    if today_cost > config.studio.daily_cost_alert_usd:
        logger.warning("Daily cost alert: $%.2f exceeds $%.2f",
                       today_cost, config.studio.daily_cost_alert_usd)
        await notifier.notify("video_failed", {
            "channel": "system",
            "topic": "Cost alert",
            "error": f"Daily cost ${today_cost:.2f} exceeds ${config.studio.daily_cost_alert_usd:.2f} limit",
        })


async def _run_check(config: PipelineConfig) -> None:
    """Main studio check — called by cron every 4 hours."""
    calendar = ContentCalendar.load(CALENDAR_PATH)
    channels = _load_all_channels()
    notifier = SlackNotifier(config.studio.slack_webhook_url)

    await _cleanup_calendar(config, calendar)
    await _do_planning(config, calendar, channels, notifier)
    await _detect_stuck(calendar, notifier)
    await _check_daily_cost(config, calendar, notifier)
    await _produce_next(config, calendar, channels, notifier)
    await _maybe_send_digest(calendar, notifier)


# Heartbeat threshold for declaring a "running" DB row orphaned.
# The pipeline ticks heartbeats between stages, but a long Anthropic call
# inside a stage can run 90+ seconds without one — pick a threshold that
# absorbs that without false-positives. 10 minutes is conservative; if a
# stage genuinely hangs for 10m the user sees a stuck card and can act.
_HEARTBEAT_ORPHAN_THRESHOLD_S = 600


def _reconcile_orphan_runs() -> None:
    """Mark DB ``runs`` rows whose heartbeat is too stale as failed.

    The action_watcher daemon used to do this in the cron-era setup but
    isn't part of the worker entrypoint, so we run it inline. Without
    this, killed/orphaned containers leave perpetual ``running`` rows
    that confuse the dashboard.
    """
    try:
        import sqlite3
        from src.studio._paths import DB_PATH as _DB_PATH

        now = int(time.time())
        cutoff = now - _HEARTBEAT_ORPHAN_THRESHOLD_S
        conn = sqlite3.connect(_DB_PATH)
        try:
            n = conn.execute(
                """UPDATE runs
                   SET status = 'failed',
                       failure_reason = 'heartbeat orphan (worker auto-cleanup)',
                       finished_at = ?
                   WHERE status = 'running'
                     AND (heartbeat_at IS NULL OR heartbeat_at < ?)""",
                (now, cutoff),
            ).rowcount
            conn.commit()
            if n:
                logger.warning("Reconciled %d orphan running rows", n)
        finally:
            conn.close()
    except Exception:
        logger.exception("Failed to reconcile orphan runs")


async def _run_worker(config: PipelineConfig) -> None:
    """Continuous worker — replaces cron.

    Drains the planned queue as fast as `_produce_next` can run them,
    sleeping briefly between iterations and longer when the queue is
    empty. Periodic maintenance (cleanup, planning, digest) runs on
    its own time-based cadence rather than every iteration.
    """
    notifier = SlackNotifier(config.studio.slack_webhook_url)
    last_planning = 0.0
    last_cleanup = 0.0
    last_digest_check = 0.0
    last_heartbeat_check = 0.0

    logger.info("Worker started")

    while True:
        try:
            calendar = ContentCalendar.load(CALENDAR_PATH)
            channels = _load_all_channels()
            now = time.time()

            if now - last_cleanup > 3600:  # hourly
                await _cleanup_calendar(config, calendar)
                last_cleanup = now

            if now - last_planning > 24 * 3600:  # daily
                await _do_planning(config, calendar, channels, notifier)
                last_planning = now

            if now - last_heartbeat_check > 60:  # every minute
                _reconcile_orphan_runs()
                last_heartbeat_check = now

            _requeue_orphaned(calendar)
            await _check_daily_cost(config, calendar, notifier)

            if now - last_digest_check > 3600:  # hourly check (gated to Sunday)
                await _maybe_send_digest(calendar, notifier)
                last_digest_check = now

            entry = calendar.get_next_planned()
            if entry is None:
                logger.debug("Queue empty, sleeping 60s")
                await asyncio.sleep(60)
                continue

            await _produce_next(config, calendar, channels, notifier)
            # Brief gap so we don't immediately bang on a freshly-failed entry.
            await asyncio.sleep(5)
        except asyncio.CancelledError:
            logger.info("Worker cancelled, exiting")
            raise
        except Exception:
            logger.exception("Worker iteration failed; sleeping 60s before retry")
            await asyncio.sleep(60)


# ---- CLI ----

@click.group("ytstudio")
def studio_cli():
    """YouTube Production Studio — autonomous video pipeline."""
    pass


@studio_cli.command()
def check():
    """Run the studio check (normal cron entry point)."""
    config = load_config(CONFIG_PATH)
    setup_logging(config.log_level)

    lock = StudioLock(LOCK_PATH)
    if not lock.acquire():
        click.echo("Another studio instance is running. Exiting.")
        return

    try:
        asyncio.run(_run_check(config))
    except Exception as e:
        logger.error("Studio check failed: %s", e, exc_info=True)
        click.echo(f"Error: {e}")
    finally:
        lock.release()


@studio_cli.command()
def worker():
    """Run the studio worker (continuous queue drainer; replaces cron)."""
    config = load_config(CONFIG_PATH)
    setup_logging(config.log_level)

    lock = StudioLock(LOCK_PATH)
    if not lock.acquire():
        click.echo("Another studio instance is running. Exiting.")
        return

    try:
        asyncio.run(_run_worker(config))
    except Exception as e:
        logger.error("Studio worker failed: %s", e, exc_info=True)
        click.echo(f"Error: {e}")
    finally:
        lock.release()


@studio_cli.command()
def plan():
    """Force topic planning for all channels (ignores 24h cooldown)."""
    config = load_config(CONFIG_PATH)
    setup_logging(config.log_level)

    calendar = ContentCalendar.load(CALENDAR_PATH)
    channels = _load_all_channels()
    notifier = SlackNotifier(config.studio.slack_webhook_url)

    # Reset last_planning_run to force re-planning
    calendar.last_planning_run = None

    async def _plan():
        await _do_planning(config, calendar, channels, notifier)

    asyncio.run(_plan())
    click.echo("Planning complete.")


@studio_cli.command()
def status():
    """Print current calendar status."""
    calendar = ContentCalendar.load(CALENDAR_PATH)

    if not calendar.entries:
        click.echo("Calendar is empty. Run 'ytstudio plan' to generate topics.")
        return

    # Group by status
    for st in ("planned", "generating", "uploading", "scheduled", "published", "failed"):
        entries = calendar.get_entries_by_status(st)
        if not entries:
            continue
        click.echo(f"\n{st.upper()} ({len(entries)}):")
        for e in sorted(entries, key=lambda x: x.scheduled_publish_date):
            score = ""
            if e.quality_scores.script_score is not None:
                score = f" [q={e.quality_scores.script_score:.2f}]"
            cost = f" ${e.cost_usd:.2f}" if e.cost_usd else ""
            click.echo(
                f"  {e.scheduled_publish_date[:10]} | {e.channel:<20} | "
                f"{e.topic[:50]}{score}{cost}"
            )

    # Summary
    total_cost = sum(e.cost_usd for e in calendar.entries)
    click.echo(f"\nTotal entries: {len(calendar.entries)} | Total cost: ${total_cost:.2f}")


@studio_cli.command()
def digest():
    """Send the weekly digest now."""
    config = load_config(CONFIG_PATH)
    setup_logging(config.log_level)

    calendar = ContentCalendar.load(CALENDAR_PATH)
    notifier = SlackNotifier(config.studio.slack_webhook_url)

    if not notifier.enabled:
        click.echo("Slack webhook not configured. Set studio.slack_webhook_url in config.yaml")
        return

    asyncio.run(notifier.send_weekly_digest(calendar))
    click.echo("Weekly digest sent.")


if __name__ == "__main__":
    studio_cli()
