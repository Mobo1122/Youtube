#!/bin/bash
set -e

echo "$(date) — Studio container started" >> /app/studio/logs/worker.log

# Continuous worker drains the planned queue indefinitely.
# Replaces the previous cron-every-4h model so a long-running production
# can't block the next iteration.
cd /app
exec python -m src.studio.manager worker >> /app/studio/logs/worker.log 2>&1
