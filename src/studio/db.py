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


def _execute_migration(conn: sqlite3.Connection, sql: str) -> None:
    """Execute each SQL statement individually so they share a transaction.

    sqlite3.Connection.executescript() issues an implicit COMMIT before running,
    which would break atomicity. Splitting on ';' is safe for our migrations
    (no BEGIN/COMMIT in SQL files, no semicolons inside string literals).
    """
    for stmt in (s.strip() for s in sql.split(";")):
        if stmt:
            conn.execute(stmt)


def migrate(db_path: Path, migrations_dir: Path | None = None) -> list[int]:
    """Apply any pending migrations. Returns the list of newly-applied versions.

    Each migration runs inside an explicit BEGIN/COMMIT so that partial failures
    (e.g., a CREATE TABLE succeeding but a follow-up CREATE INDEX failing) roll
    back completely and don't leave the schema in an inconsistent state.
    """
    migrations_dir = migrations_dir or MIGRATIONS_DIR
    conn = connect(db_path)
    try:
        applied = _applied_versions(conn)
        newly_applied: list[int] = []
        for version, path in _discover_migrations(migrations_dir):
            if version in applied:
                continue
            sql = path.read_text()
            conn.execute("BEGIN")
            try:
                _execute_migration(conn, sql)
                conn.execute(
                    "INSERT INTO schema_version (version, applied_at) VALUES (?, ?)",
                    (version, int(time.time())),
                )
                conn.execute("COMMIT")
            except Exception:
                conn.execute("ROLLBACK")
                raise
            newly_applied.append(version)
        return newly_applied
    finally:
        conn.close()
