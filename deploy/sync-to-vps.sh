#!/bin/bash
# Auto-sync local Youtube folder to VPS on file changes
# Runs via fswatch, triggered by launchd

WATCH_DIR="$HOME/Youtube"
VPS_KEY="$HOME/.ssh/youtube_vps"
VPS_HOST="root@206.189.126.237"
VPS_PATH="/app/youtube"

EXCLUDES=(
    --exclude='.venv'
    --exclude='.git'
    --exclude='__pycache__'
    --exclude='*.pyc'
    --exclude='.pytest_cache'
    --exclude='output/*'
    --exclude='studio/logs/*'
    --exclude='.DS_Store'
    --exclude='com.youtube.studio.plist'
    --exclude='=1.30.0'
    --exclude='.claude'
)

fswatch -o -l 5 \
    --exclude='\.venv' \
    --exclude='\.git' \
    --exclude='__pycache__' \
    --exclude='output/' \
    --exclude='studio/logs' \
    "$WATCH_DIR" | while read -r; do
    rsync -az -e "ssh -i $VPS_KEY" \
        "${EXCLUDES[@]}" \
        "$WATCH_DIR/" "$VPS_HOST:$VPS_PATH/"
done
