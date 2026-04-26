#!/bin/bash
set -e

# Forward environment variables to cron (cron doesn't inherit them)
printenv | grep -E '^(ANTHROPIC_|ELEVENLABS_|OPENAI_|FAL_|SLACK_|PATH=)' > /etc/environment

echo "$(date) — Studio container started" >> /app/studio/logs/cron.log

# Run an initial check on startup
echo "$(date) — Running initial studio check..." >> /app/studio/logs/cron.log
cd /app && python -m src.studio.manager check >> /app/studio/logs/cron.log 2>&1 || true

# Start cron in foreground (keeps container alive)
echo "$(date) — Starting cron daemon" >> /app/studio/logs/cron.log
cron -f
