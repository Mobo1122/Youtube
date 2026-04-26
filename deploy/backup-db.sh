#!/usr/bin/env bash
# Nightly backup of studio/state.db to /backups/
# Keeps 14 days of rotation. Uses sqlite3 .backup for crash-safe online copy.
set -euo pipefail

DB="/app/studio/state.db"
DEST_DIR="/app/backups"
STAMP=$(date +%F)
DEST="${DEST_DIR}/state-${STAMP}.db"

mkdir -p "$DEST_DIR"

if [ ! -f "$DB" ]; then
  echo "no database at $DB — nothing to back up"
  exit 0
fi

sqlite3 "$DB" ".backup '${DEST}'"
echo "backup: $DEST ($(du -h "$DEST" | cut -f1))"

# Rotate: keep 14 days
find "$DEST_DIR" -name "state-*.db" -type f -mtime +14 -delete || true
