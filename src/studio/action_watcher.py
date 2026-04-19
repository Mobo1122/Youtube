"""Action watcher daemon.

Polls studio/actions/ for trigger_run / retry_stage actions and spawns pipeline
subprocesses to fulfill them. Also runs heartbeat reconciliation: any run in
status='running' whose heartbeat is stale > 60s gets marked failed.

Runs as a long-lived process alongside the pipeline cron in the yt-studio
container. NOT responsible for cancel / gate decisions — those are polled
inline by the running pipeline process via src.studio.actions.
"""
from __future__ import annotations

import logging
import subprocess
import sys
import time
from pathlib import Path

from src.studio import actions as actions_module
from src.studio import db as studio_db
from src.studio._paths import DB_PATH, PROJECT_ROOT, ensure_studio_dirs
from src.studio.recorder import StateRecorder

logger = logging.getLogger(__name__)

POLL_INTERVAL_S = 2
RECONCILE_INTERVAL_S = 30
HEARTBEAT_TIMEOUT_S = 60


def _spawn_pipeline(channel: str, topic: str, resume_id: str | None = None) -> None:
    """Launch `python -m src.pipeline run ...` as a detached subprocess."""
    cmd = [sys.executable, "-m", "src.pipeline", "run",
           "--channel", channel, "--topic", topic, "--upload"]
    if resume_id:
        cmd += ["--resume", resume_id]
    logger.info(f"Spawning pipeline: {cmd}")
    subprocess.Popen(cmd, cwd=PROJECT_ROOT, start_new_session=True)


def _handle_action(path: Path) -> None:
    try:
        data = actions_module.read_action(path)
    except Exception as e:
        logger.exception(f"Failed to read action {path}")
        actions_module.mark_consumed(path, result="error", error=str(e))
        return

    action_type = data.get("action_type")
    payload = data.get("payload", {})

    try:
        if action_type == "trigger_run":
            channel = payload["channel"]
            topic = payload["topic"]
            _spawn_pipeline(channel, topic)
            actions_module.mark_consumed(path, result="ok")
        elif action_type == "retry_stage":
            channel = payload["channel"]
            topic = payload["topic"]
            resume_id = payload["video_id"]
            _spawn_pipeline(channel, topic, resume_id=resume_id)
            actions_module.mark_consumed(path, result="ok")
        elif action_type in {"cancel", "approve_gate", "reject_gate", "regenerate_gate"}:
            # Pipeline processes consume these inline; ignore in the watcher
            return
        else:
            logger.warning(f"Unknown action_type {action_type!r} in {path}")
            actions_module.mark_consumed(path, result="error", error=f"unknown action_type {action_type}")
    except Exception as e:
        logger.exception(f"Error handling {path}")
        actions_module.mark_consumed(path, result="error", error=str(e))


def _reconcile_heartbeats() -> None:
    """Mark runs whose heartbeat is stale as failed."""
    now = int(time.time())
    conn = studio_db.connect(DB_PATH)
    try:
        stale = conn.execute(
            """
            SELECT video_id FROM runs
            WHERE status = 'running' AND heartbeat_at IS NOT NULL
                  AND heartbeat_at < ?
            """,
            (now - HEARTBEAT_TIMEOUT_S,),
        ).fetchall()
        for row in stale:
            conn.execute(
                """UPDATE runs SET status = 'failed',
                          failure_reason = 'heartbeat timeout',
                          finished_at = ?
                   WHERE video_id = ?""",
                (now, row["video_id"]),
            )
            logger.warning(f"Marked {row['video_id']} failed: heartbeat timeout")
    finally:
        conn.close()


def run_forever() -> None:
    ensure_studio_dirs()
    studio_db.migrate(DB_PATH)
    last_reconcile = time.time()
    logger.info("action_watcher started")
    while True:
        for path in actions_module.list_pending():
            _handle_action(path)
        if time.time() - last_reconcile > RECONCILE_INTERVAL_S:
            _reconcile_heartbeats()
            last_reconcile = time.time()
        time.sleep(POLL_INTERVAL_S)


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    run_forever()
