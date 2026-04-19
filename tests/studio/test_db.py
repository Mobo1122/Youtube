from __future__ import annotations

from pathlib import Path

from src.studio import db


def test_connect_enables_wal_mode(tmp_path: Path):
    conn = db.connect(tmp_path / "state.db")
    mode = conn.execute("PRAGMA journal_mode").fetchone()[0]
    assert mode.lower() == "wal"
    conn.close()


def test_migrate_applies_all_migrations(tmp_path: Path):
    db_path = tmp_path / "state.db"
    db.migrate(db_path)

    conn = db.connect(db_path)
    versions = [r[0] for r in conn.execute("SELECT version FROM schema_version ORDER BY version")]
    assert versions == sorted(versions)
    assert len(versions) >= 1
    conn.close()


def test_migrate_is_idempotent(tmp_path: Path):
    db_path = tmp_path / "state.db"
    db.migrate(db_path)
    db.migrate(db_path)  # second call must not re-apply or error
    conn = db.connect(db_path)
    count = conn.execute("SELECT COUNT(*) FROM schema_version").fetchone()[0]
    conn.close()

    db.migrate(db_path)  # third call
    conn = db.connect(db_path)
    new_count = conn.execute("SELECT COUNT(*) FROM schema_version").fetchone()[0]
    conn.close()
    assert count == new_count
