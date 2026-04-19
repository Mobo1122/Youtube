"""Canonical studio-runtime paths. Resolved once, used everywhere."""
from __future__ import annotations

from pathlib import Path

# Project root = three parents up from this file (src/studio/_paths.py).
PROJECT_ROOT: Path = Path(__file__).resolve().parents[2]

STUDIO_DIR: Path = PROJECT_ROOT / "studio"
DB_PATH: Path = STUDIO_DIR / "state.db"
ACTIONS_DIR: Path = STUDIO_DIR / "actions"
ACTIONS_CONSUMED_DIR: Path = ACTIONS_DIR / "consumed"
LOGS_DIR: Path = STUDIO_DIR / "logs"
MIGRATIONS_DIR: Path = Path(__file__).resolve().parent / "migrations"


def ensure_studio_dirs() -> None:
    """Create studio runtime dirs if missing. Safe to call every startup."""
    for d in (STUDIO_DIR, ACTIONS_DIR, ACTIONS_CONSUMED_DIR, LOGS_DIR):
        d.mkdir(parents=True, exist_ok=True)
