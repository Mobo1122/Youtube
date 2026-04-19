"""SQLite connection helpers + additive migration runner."""
from __future__ import annotations

import sqlite3
import time
from pathlib import Path
from typing import Iterable

from src.studio._paths import MIGRATIONS_DIR


def connect(db_path: Path) -> sqlite3.Connection:
    """Open a connection with sane defaults for this app."""
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(db_path, isolation_level=None)  # autocommit
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    conn.execute("PRAGMA synchronous=NORMAL")
    conn.row_factory = sqlite3.Row
    return conn


def _applied_versions(conn: sqlite3.Connection) -> set[int]:
    cur = conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name='schema_version'"
    )
    if cur.fetchone() is None:
        return set()
    return {r[0] for r in conn.execute("SELECT version FROM schema_version")}


def _discover_migrations(migrations_dir: Path) -> list[tuple[int, Path]]:
    out: list[tuple[int, Path]] = []
    for path in sorted(migrations_dir.glob("*.sql")):
        # filename format: NNN_description.sql
        try:
            version = int(path.stem.split("_", 1)[0])
        except ValueError:
            continue
        out.append((version, path))
    return out


def migrate(db_path: Path, migrations_dir: Path | None = None) -> list[int]:
    """Apply any pending migrations. Returns the list of newly-applied versions."""
    migrations_dir = migrations_dir or MIGRATIONS_DIR
    conn = connect(db_path)
    try:
        applied = _applied_versions(conn)
        newly_applied: list[int] = []
        for version, path in _discover_migrations(migrations_dir):
            if version in applied:
                continue
            sql = path.read_text()
            conn.executescript(sql)
            conn.execute(
                "INSERT INTO schema_version (version, applied_at) VALUES (?, ?)",
                (version, int(time.time())),
            )
            newly_applied.append(version)
        return newly_applied
    finally:
        conn.close()
