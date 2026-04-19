#!/usr/bin/env bash
# yt-studio entrypoint: runs cron for scheduled pipeline invocations
# and the action_watcher daemon for reactive trigger_run / retry_stage actions.
set -euo pipefail

# Ensure studio dirs exist and DB is migrated before anything else boots.
python -c "from src.studio import db; from src.studio._paths import DB_PATH, ensure_studio_dirs; ensure_studio_dirs(); db.migrate(DB_PATH)"

# Start action_watcher in the background.
python -m src.studio.action_watcher 2>&1 | tee -a /app/studio/logs/action_watcher.log &
WATCHER_PID=$!

# If the main repo has a pre-existing cron entrypoint, invoke it here.
# (Adjust to match the main repo's actual cron script name.)
if [ -f /app/deploy/entrypoint.sh ]; then
  exec /app/deploy/entrypoint.sh
else
  # Fallback: wait forever on the watcher.
  wait $WATCHER_PID
fi
