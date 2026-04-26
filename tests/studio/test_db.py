from __future__ import annotations

from pathlib import Path

import pytest

from src.studio import db


def test_connect_sets_all_required_pragmas(tmp_path: Path):
    conn = db.connect(tmp_path / "state.db")
    assert conn.execute("PRAGMA journal_mode").fetchone()[0].lower() == "wal"
    assert conn.execute("PRAGMA foreign_keys").fetchone()[0] == 1
    # synchronous: 0=OFF, 1=NORMAL, 2=FULL
    assert conn.execute("PRAGMA synchronous").fetchone()[0] == 1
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


def test_multi_statement_migration_applies_atomically(tmp_path: Path):
    mdir = tmp_path / "mig"
    mdir.mkdir()
    # Copy migration 001 so schema_version table exists
    (mdir / "001_base.sql").write_text(
        "CREATE TABLE IF NOT EXISTS schema_version ("
        "version INTEGER PRIMARY KEY, applied_at INTEGER NOT NULL);"
    )
    (mdir / "002_multi.sql").write_text(
        "CREATE TABLE foo (id INTEGER PRIMARY KEY);\n"
        "CREATE INDEX idx_foo ON foo(id);\n"
    )
    dbp = tmp_path / "state.db"
    applied = db.migrate(dbp, migrations_dir=mdir)
    assert applied == [1, 2]

    conn = db.connect(dbp)
    tables = {r[0] for r in conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table'"
    )}
    indexes = {r[0] for r in conn.execute(
        "SELECT name FROM sqlite_master WHERE type='index' AND name NOT LIKE 'sqlite_%'"
    )}
    conn.close()
    assert "foo" in tables
    assert "idx_foo" in indexes


def test_failed_migration_rolls_back(tmp_path: Path):
    mdir = tmp_path / "mig"
    mdir.mkdir()
    (mdir / "001_base.sql").write_text(
        "CREATE TABLE IF NOT EXISTS schema_version ("
        "version INTEGER PRIMARY KEY, applied_at INTEGER NOT NULL);"
    )
    # valid first stmt + invalid second stmt
    (mdir / "002_broken.sql").write_text(
        "CREATE TABLE bar (id INTEGER);\n"
        "CREATE TABLE bar (id INTEGER);\n"  # duplicate -> fails
    )
    dbp = tmp_path / "state.db"
    with pytest.raises(Exception):
        db.migrate(dbp, migrations_dir=mdir)

    conn = db.connect(dbp)
    tables = {r[0] for r in conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table'"
    )}
    versions = {r[0] for r in conn.execute("SELECT version FROM schema_version")}
    conn.close()
    assert "bar" not in tables  # rolled back
    assert 2 not in versions    # did NOT record the failed migration
    assert 1 in versions        # base migration DID succeed
