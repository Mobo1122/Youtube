from __future__ import annotations
from pathlib import Path
import pytest
from src.studio import db
from src.studio.repos import ActionRepo


@pytest.fixture
def conn(tmp_path: Path):
    dbp = tmp_path / "state.db"
    db.migrate(dbp)
    c = db.connect(dbp)
    yield c
    c.close()


def test_insert_returns_id(conn):
    aid = ActionRepo(conn).insert("cancel", {"video_id": "v"}, created_at=100)
    assert aid > 0


def test_list_pending_excludes_consumed(conn):
    repo = ActionRepo(conn)
    a = repo.insert("cancel", {"video_id": "v1"}, created_at=100)
    b = repo.insert("trigger_run", {"channel": "c"}, created_at=200)
    repo.mark_consumed(a, result="ok", error=None, consumed_at=150)
    pending = repo.list_pending()
    assert [p["id"] for p in pending] == [b]


def test_mark_consumed_records_error(conn):
    repo = ActionRepo(conn)
    a = repo.insert("cancel", {}, created_at=100)
    repo.mark_consumed(a, result="error", error="run not found", consumed_at=150)
    row = conn.execute("SELECT result, error FROM actions WHERE id = ?", (a,)).fetchone()
    assert row["result"] == "error"
    assert row["error"] == "run not found"
