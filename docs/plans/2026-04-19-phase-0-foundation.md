# Phase 0 — Foundation Implementation Plan

> **For Claude:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task.

**Goal:** Stand up the SQLite state-index DB, the `StateRecorder` helper that writes to it from the pipeline, a FastAPI skeleton exposing read-only endpoints, and a backfill script that populates the DB from existing `output/` artifacts — so the UI (Phase 1+) has a real data layer to read from.

**Architecture:** SQLite DB at `studio/state.db` (WAL mode) is a secondary index over the filesystem artifacts that remain the source of truth. A migration runner applies numbered `.sql` files idempotently. Thin repo classes wrap queries; `StateRecorder` exposes a high-level domain API to the pipeline. FastAPI reads from the same DB via the repos.

**Tech Stack:** Python 3.11, stdlib `sqlite3`, Pydantic 2 (already in project), FastAPI, Uvicorn, `sse-starlette`, pytest + pytest-asyncio (already in project).

**Working directory:** `/Users/mobo/Youtube/.worktrees/pipeline-ui` (branch `feat/pipeline-ui`).

**Baseline:** 155 tests passing at start. Each task must leave all tests passing.

**Done when:**
1. `curl localhost:8000/api/healthz` returns `200 OK`
2. `curl localhost:8000/api/runs` returns JSON list of historical runs after backfill
3. `curl localhost:8000/api/runs/<id>` returns full detail including stages + costs + artifacts list
4. All new code has unit tests; full suite is green
5. Running `python -m src.pipeline` still works unchanged — recorder is a pure addition

---

## Ground Rules

- **TDD:** failing test first, minimal impl to pass, refactor only with tests green.
- **Commit after every task.** Conventional commits prefix: `feat(p0):`, `test(p0):`, `chore(p0):`, `refactor(p0):`.
- **No touching `src/models.py` Pydantic classes.** The DB layer has its own dataclasses. Existing models stay source of truth for artifacts.
- **Use `pathlib.Path` everywhere.** No `os.path.join`.
- **Type-hint everything.** `from __future__ import annotations` at top of every new file.
- **Stage names are fixed strings** — match existing pipeline:
  `script_generation`, `audio_production`, `video_clip_generation`, `video_assembly`, `thumbnail_generation`, `youtube_upload`
- **Never write `.env`, `client_secret.json`, or `tokens/*.json` — treat as read-only inputs.**

---

## Task 1: Add dependencies

**Files:**
- Modify: `pyproject.toml`

**Step 1:** Edit `pyproject.toml` `[project.dependencies]` — append:

```
"fastapi>=0.115.0",
"uvicorn[standard]>=0.32.0",
"sse-starlette>=2.1.3",
```

**Step 2:** Install.

```bash
VIRTUAL_ENV=/Users/mobo/Youtube/.worktrees/pipeline-ui/.venv uv pip install "fastapi>=0.115.0" "uvicorn[standard]>=0.32.0" "sse-starlette>=2.1.3"
```
Expected: "Installed N packages" without errors.

**Step 3:** Run full suite.

```bash
.venv/bin/python -m pytest -x
```
Expected: 155 passed.

**Step 4:** Commit.

```bash
git add pyproject.toml
git commit -m "chore(p0): add FastAPI, uvicorn, sse-starlette deps"
```

---

## Task 2: Scaffold `src/studio/` package

**Files:**
- Create: `src/studio/__init__.py` (empty)
- Create: `src/studio/_paths.py`

**Step 1:** Create `src/studio/__init__.py` as empty file.

**Step 2:** Write `src/studio/_paths.py`:

```python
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
```

**Step 3:** Write test `tests/studio/__init__.py` (empty) and `tests/studio/test_paths.py`:

```python
from __future__ import annotations

from src.studio import _paths


def test_project_root_points_to_repo_root():
    assert (_paths.PROJECT_ROOT / "pyproject.toml").is_file()


def test_ensure_studio_dirs_is_idempotent(tmp_path, monkeypatch):
    studio = tmp_path / "studio"
    monkeypatch.setattr(_paths, "STUDIO_DIR", studio)
    monkeypatch.setattr(_paths, "ACTIONS_DIR", studio / "actions")
    monkeypatch.setattr(_paths, "ACTIONS_CONSUMED_DIR", studio / "actions" / "consumed")
    monkeypatch.setattr(_paths, "LOGS_DIR", studio / "logs")

    _paths.ensure_studio_dirs()
    _paths.ensure_studio_dirs()  # second call must not raise

    assert (studio / "actions" / "consumed").is_dir()
    assert (studio / "logs").is_dir()
```

**Step 4:** Run: `.venv/bin/python -m pytest tests/studio/ -v`
Expected: 2 passed.

**Step 5:** Commit.
```bash
git add src/studio/ tests/studio/
git commit -m "feat(p0): scaffold studio package with canonical paths"
```

---

## Task 3: Migration runner

**Files:**
- Create: `src/studio/migrations/__init__.py` (empty)
- Create: `src/studio/migrations/001_create_schema_version.sql`
- Create: `src/studio/db.py`
- Create: `tests/studio/test_db.py`

**Step 1:** Create `src/studio/migrations/001_create_schema_version.sql`:

```sql
CREATE TABLE IF NOT EXISTS schema_version (
    version INTEGER PRIMARY KEY,
    applied_at INTEGER NOT NULL
);
```

**Step 2:** Write failing test `tests/studio/test_db.py`:

```python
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
```

**Step 3:** Run: `.venv/bin/python -m pytest tests/studio/test_db.py -v`
Expected: FAIL — `ModuleNotFoundError: No module named 'src.studio.db'`.

**Step 4:** Write `src/studio/db.py`:

```python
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
```

**Step 5:** Run: `.venv/bin/python -m pytest tests/studio/test_db.py -v`
Expected: 3 passed.

**Step 6:** Run full suite: `.venv/bin/python -m pytest -x`
Expected: 158 passed.

**Step 7:** Commit.
```bash
git add src/studio/db.py src/studio/migrations/ tests/studio/test_db.py
git commit -m "feat(p0): add sqlite migration runner with WAL mode"
```

---

## Task 4: `runs` table + `RunRepo`

**Files:**
- Create: `src/studio/migrations/002_runs.sql`
- Create: `src/studio/repos.py`
- Create: `tests/studio/test_run_repo.py`

**Step 1:** Create `src/studio/migrations/002_runs.sql`:

```sql
CREATE TABLE IF NOT EXISTS runs (
    video_id          TEXT PRIMARY KEY,
    channel           TEXT NOT NULL,
    topic             TEXT NOT NULL,
    status            TEXT NOT NULL,
    created_at        INTEGER NOT NULL,
    started_at        INTEGER,
    finished_at       INTEGER,
    heartbeat_at      INTEGER,
    failed_stage      TEXT,
    failure_reason    TEXT,
    gate_blocked_on   TEXT,
    output_dir        TEXT NOT NULL,
    youtube_video_id  TEXT,
    total_cost_usd    REAL NOT NULL DEFAULT 0
);

CREATE INDEX IF NOT EXISTS idx_runs_channel_created ON runs(channel, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_runs_status ON runs(status);
```

**Step 2:** Write failing tests `tests/studio/test_run_repo.py`:

```python
from __future__ import annotations

from pathlib import Path

import pytest

from src.studio import db
from src.studio.repos import RunRepo, RunRecord


@pytest.fixture
def conn(tmp_path: Path):
    db_path = tmp_path / "state.db"
    db.migrate(db_path)
    c = db.connect(db_path)
    yield c
    c.close()


def test_insert_then_get_round_trips(conn):
    repo = RunRepo(conn)
    rec = RunRecord(
        video_id="vid_001",
        channel="reddit_sleep",
        topic="The Hotel Corridor",
        status="queued",
        created_at=1_700_000_000,
        output_dir="output/reddit_sleep/vid_001",
    )
    repo.insert(rec)

    got = repo.get("vid_001")
    assert got is not None
    assert got.video_id == "vid_001"
    assert got.channel == "reddit_sleep"
    assert got.status == "queued"


def test_get_missing_returns_none(conn):
    assert RunRepo(conn).get("nope") is None


def test_list_orders_by_created_desc_per_channel(conn):
    repo = RunRepo(conn)
    for ts, vid in [(100, "a"), (300, "b"), (200, "c")]:
        repo.insert(RunRecord(
            video_id=vid, channel="reddit_sleep", topic="t",
            status="completed", created_at=ts, output_dir="x",
        ))
    vids = [r.video_id for r in repo.list(channel="reddit_sleep")]
    assert vids == ["b", "c", "a"]


def test_list_filters_by_status(conn):
    repo = RunRepo(conn)
    repo.insert(RunRecord(video_id="a", channel="c1", topic="t", status="running",
                          created_at=1, output_dir="x"))
    repo.insert(RunRecord(video_id="b", channel="c1", topic="t", status="completed",
                          created_at=2, output_dir="x"))
    assert [r.video_id for r in repo.list(status="running")] == ["a"]


def test_update_status(conn):
    repo = RunRepo(conn)
    repo.insert(RunRecord(video_id="a", channel="c1", topic="t", status="running",
                          created_at=1, output_dir="x"))
    repo.update_status("a", status="failed", failed_stage="audio_production",
                       failure_reason="timeout")
    got = repo.get("a")
    assert got.status == "failed"
    assert got.failed_stage == "audio_production"
    assert got.failure_reason == "timeout"


def test_update_heartbeat(conn):
    repo = RunRepo(conn)
    repo.insert(RunRecord(video_id="a", channel="c1", topic="t", status="running",
                          created_at=1, output_dir="x"))
    repo.update_heartbeat("a", 1_700_000_500)
    assert repo.get("a").heartbeat_at == 1_700_000_500
```

**Step 3:** Run: `.venv/bin/python -m pytest tests/studio/test_run_repo.py -v`
Expected: FAIL — `ModuleNotFoundError: No module named 'src.studio.repos'`.

**Step 4:** Write `src/studio/repos.py` (runs section only — we'll append more later):

```python
"""Repository classes wrapping SQL for the studio state DB."""
from __future__ import annotations

import sqlite3
from dataclasses import asdict, dataclass, field
from typing import Optional


# ---- Runs ---------------------------------------------------------------

@dataclass
class RunRecord:
    video_id: str
    channel: str
    topic: str
    status: str
    created_at: int
    output_dir: str
    started_at: Optional[int] = None
    finished_at: Optional[int] = None
    heartbeat_at: Optional[int] = None
    failed_stage: Optional[str] = None
    failure_reason: Optional[str] = None
    gate_blocked_on: Optional[str] = None
    youtube_video_id: Optional[str] = None
    total_cost_usd: float = 0.0


class RunRepo:
    def __init__(self, conn: sqlite3.Connection):
        self._conn = conn

    def insert(self, rec: RunRecord) -> None:
        self._conn.execute(
            """
            INSERT INTO runs (
                video_id, channel, topic, status, created_at, started_at,
                finished_at, heartbeat_at, failed_stage, failure_reason,
                gate_blocked_on, output_dir, youtube_video_id, total_cost_usd
            ) VALUES (
                :video_id, :channel, :topic, :status, :created_at, :started_at,
                :finished_at, :heartbeat_at, :failed_stage, :failure_reason,
                :gate_blocked_on, :output_dir, :youtube_video_id, :total_cost_usd
            )
            """,
            asdict(rec),
        )

    def get(self, video_id: str) -> Optional[RunRecord]:
        row = self._conn.execute(
            "SELECT * FROM runs WHERE video_id = ?", (video_id,)
        ).fetchone()
        return RunRecord(**dict(row)) if row else None

    def list(
        self,
        channel: Optional[str] = None,
        status: Optional[str] = None,
        limit: int = 200,
    ) -> list[RunRecord]:
        sql = "SELECT * FROM runs WHERE 1=1"
        params: list = []
        if channel is not None:
            sql += " AND channel = ?"
            params.append(channel)
        if status is not None:
            sql += " AND status = ?"
            params.append(status)
        sql += " ORDER BY created_at DESC LIMIT ?"
        params.append(limit)
        return [RunRecord(**dict(r)) for r in self._conn.execute(sql, params)]

    def update_status(
        self,
        video_id: str,
        status: str,
        failed_stage: Optional[str] = None,
        failure_reason: Optional[str] = None,
        finished_at: Optional[int] = None,
    ) -> None:
        self._conn.execute(
            """
            UPDATE runs SET status = ?, failed_stage = ?, failure_reason = ?,
                            finished_at = COALESCE(?, finished_at)
            WHERE video_id = ?
            """,
            (status, failed_stage, failure_reason, finished_at, video_id),
        )

    def update_heartbeat(self, video_id: str, timestamp: int) -> None:
        self._conn.execute(
            "UPDATE runs SET heartbeat_at = ? WHERE video_id = ?",
            (timestamp, video_id),
        )

    def update_gate(self, video_id: str, gate: Optional[str]) -> None:
        self._conn.execute(
            "UPDATE runs SET gate_blocked_on = ? WHERE video_id = ?",
            (gate, video_id),
        )
```

**Step 5:** Run tests. Expected: 6 passed.
**Step 6:** Run full suite. Expected: 164 passed.

**Step 7:** Commit.
```bash
git add src/studio/migrations/002_runs.sql src/studio/repos.py tests/studio/test_run_repo.py
git commit -m "feat(p0): runs table + RunRepo with insert/get/list/update"
```

---

## Task 5: `stages` table + `StageRepo`

**Files:**
- Create: `src/studio/migrations/003_stages.sql`
- Modify: `src/studio/repos.py` (append)
- Create: `tests/studio/test_stage_repo.py`

**Step 1:** Migration:

```sql
CREATE TABLE IF NOT EXISTS stages (
    video_id      TEXT NOT NULL,
    name          TEXT NOT NULL,
    status        TEXT NOT NULL,
    started_at    INTEGER,
    finished_at   INTEGER,
    progress      REAL NOT NULL DEFAULT 0,
    message       TEXT,
    PRIMARY KEY (video_id, name),
    FOREIGN KEY (video_id) REFERENCES runs(video_id) ON DELETE CASCADE
);
```

**Step 2:** Test:

```python
# tests/studio/test_stage_repo.py
from __future__ import annotations
from pathlib import Path
import pytest
from src.studio import db
from src.studio.repos import RunRepo, RunRecord, StageRepo, StageRecord


@pytest.fixture
def conn_with_run(tmp_path: Path):
    db_path = tmp_path / "state.db"
    db.migrate(db_path)
    c = db.connect(db_path)
    RunRepo(c).insert(RunRecord(
        video_id="vid", channel="c", topic="t", status="running",
        created_at=1, output_dir="x",
    ))
    yield c
    c.close()


def test_upsert_inserts_then_updates(conn_with_run):
    repo = StageRepo(conn_with_run)
    repo.upsert(StageRecord(video_id="vid", name="script_generation", status="running"))
    repo.upsert(StageRecord(
        video_id="vid", name="script_generation", status="completed",
        progress=1.0, finished_at=100,
    ))
    stages = repo.list("vid")
    assert len(stages) == 1
    assert stages[0].status == "completed"
    assert stages[0].progress == 1.0


def test_list_returns_in_insertion_order(conn_with_run):
    repo = StageRepo(conn_with_run)
    for name in ["script_generation", "audio_production", "video_clip_generation"]:
        repo.upsert(StageRecord(video_id="vid", name=name, status="pending"))
    names = [s.name for s in repo.list("vid")]
    assert names == ["script_generation", "audio_production", "video_clip_generation"]


def test_update_progress(conn_with_run):
    repo = StageRepo(conn_with_run)
    repo.upsert(StageRecord(video_id="vid", name="audio_production", status="running"))
    repo.update_progress("vid", "audio_production", 0.42, "chunk 12/27")
    stages = repo.list("vid")
    assert stages[0].progress == 0.42
    assert stages[0].message == "chunk 12/27"
```

**Step 3:** Run: fails — `ImportError: cannot import name 'StageRepo'`.

**Step 4:** Append to `src/studio/repos.py`:

```python
# ---- Stages -------------------------------------------------------------

@dataclass
class StageRecord:
    video_id: str
    name: str
    status: str
    started_at: Optional[int] = None
    finished_at: Optional[int] = None
    progress: float = 0.0
    message: Optional[str] = None


class StageRepo:
    # insertion-order preserved by maintaining an ordinal column? No — we
    # rely on ROWID ordering which is insertion-order for SQLite rowid tables
    # and sufficient for our fixed stage list.
    def __init__(self, conn: sqlite3.Connection):
        self._conn = conn

    def upsert(self, rec: StageRecord) -> None:
        self._conn.execute(
            """
            INSERT INTO stages (video_id, name, status, started_at,
                                finished_at, progress, message)
            VALUES (:video_id, :name, :status, :started_at,
                    :finished_at, :progress, :message)
            ON CONFLICT(video_id, name) DO UPDATE SET
                status      = excluded.status,
                started_at  = COALESCE(excluded.started_at, stages.started_at),
                finished_at = COALESCE(excluded.finished_at, stages.finished_at),
                progress    = excluded.progress,
                message     = excluded.message
            """,
            asdict(rec),
        )

    def list(self, video_id: str) -> list[StageRecord]:
        rows = self._conn.execute(
            "SELECT * FROM stages WHERE video_id = ? ORDER BY rowid", (video_id,)
        ).fetchall()
        return [StageRecord(**dict(r)) for r in rows]

    def update_progress(
        self, video_id: str, name: str, progress: float, message: str | None = None
    ) -> None:
        self._conn.execute(
            "UPDATE stages SET progress = ?, message = ? WHERE video_id = ? AND name = ?",
            (progress, message, video_id, name),
        )
```

**Step 5:** Run tests. Expected: 3 passed.
**Step 6:** Full suite: 167 passed.
**Step 7:** Commit.
```bash
git add src/studio/migrations/003_stages.sql src/studio/repos.py tests/studio/test_stage_repo.py
git commit -m "feat(p0): stages table + StageRepo with upsert + progress"
```

---

## Task 6: `costs` table + `CostRepo`

**Files:**
- Create: `src/studio/migrations/004_costs.sql`
- Modify: `src/studio/repos.py`
- Create: `tests/studio/test_cost_repo.py`

**Step 1:** Migration:

```sql
CREATE TABLE IF NOT EXISTS costs (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    video_id      TEXT NOT NULL,
    stage         TEXT NOT NULL,
    provider      TEXT NOT NULL,
    units         REAL NOT NULL,
    unit_type     TEXT NOT NULL,
    cost_usd      REAL NOT NULL,
    occurred_at   INTEGER NOT NULL,
    FOREIGN KEY (video_id) REFERENCES runs(video_id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS idx_costs_video ON costs(video_id);
CREATE INDEX IF NOT EXISTS idx_costs_time ON costs(occurred_at);
```

**Step 2:** Tests:

```python
# tests/studio/test_cost_repo.py
from __future__ import annotations
from pathlib import Path
import pytest
from src.studio import db
from src.studio.repos import CostRepo, CostRecord, RunRepo, RunRecord


@pytest.fixture
def conn(tmp_path: Path):
    dbp = tmp_path / "state.db"
    db.migrate(dbp)
    c = db.connect(dbp)
    RunRepo(c).insert(RunRecord(
        video_id="v", channel="reddit_sleep", topic="t",
        status="running", created_at=1, output_dir="x",
    ))
    yield c
    c.close()


def test_record_and_sum_by_run(conn):
    repo = CostRepo(conn)
    repo.record(CostRecord(video_id="v", stage="audio_production",
                           provider="elevenlabs", units=1000, unit_type="chars",
                           cost_usd=0.30, occurred_at=100))
    repo.record(CostRecord(video_id="v", stage="audio_production",
                           provider="elevenlabs", units=2000, unit_type="chars",
                           cost_usd=0.60, occurred_at=200))
    assert repo.sum_for_run("v") == pytest.approx(0.90)


def test_sum_by_channel_month(conn):
    repo = CostRepo(conn)
    # April 2026
    repo.record(CostRecord(video_id="v", stage="s", provider="p", units=1,
                           unit_type="u", cost_usd=1.0,
                           occurred_at=1_712_000_000))
    rows = repo.sum_by_channel_month(month="2024-04")
    # Note: timestamp 1_712_000_000 is 2024-04-01, not 2026-04
    assert rows[0]["channel"] == "reddit_sleep"
    assert rows[0]["total_usd"] == pytest.approx(1.0)
```

**Step 3:** Run: fails on import.

**Step 4:** Append to repos.py:

```python
# ---- Costs --------------------------------------------------------------

@dataclass
class CostRecord:
    video_id: str
    stage: str
    provider: str
    units: float
    unit_type: str
    cost_usd: float
    occurred_at: int


class CostRepo:
    def __init__(self, conn: sqlite3.Connection):
        self._conn = conn

    def record(self, rec: CostRecord) -> None:
        self._conn.execute(
            """
            INSERT INTO costs (video_id, stage, provider, units, unit_type,
                                cost_usd, occurred_at)
            VALUES (:video_id, :stage, :provider, :units, :unit_type,
                    :cost_usd, :occurred_at)
            """,
            asdict(rec),
        )
        # keep runs.total_cost_usd in sync
        self._conn.execute(
            "UPDATE runs SET total_cost_usd = total_cost_usd + ? WHERE video_id = ?",
            (rec.cost_usd, rec.video_id),
        )

    def sum_for_run(self, video_id: str) -> float:
        row = self._conn.execute(
            "SELECT COALESCE(SUM(cost_usd), 0.0) FROM costs WHERE video_id = ?",
            (video_id,),
        ).fetchone()
        return float(row[0])

    def sum_by_channel_month(self, month: str) -> list[dict]:
        """`month` format: 'YYYY-MM'."""
        rows = self._conn.execute(
            """
            SELECT r.channel AS channel,
                   SUM(c.cost_usd) AS total_usd,
                   COUNT(DISTINCT c.video_id) AS runs
            FROM costs c
            JOIN runs r ON r.video_id = c.video_id
            WHERE strftime('%Y-%m', c.occurred_at, 'unixepoch') = ?
            GROUP BY r.channel
            ORDER BY total_usd DESC
            """,
            (month,),
        ).fetchall()
        return [dict(r) for r in rows]
```

**Step 5:** Run tests. Expected: 2 passed.
**Step 6:** Full suite: 169 passed.
**Step 7:** Commit.
```bash
git add src/studio/migrations/004_costs.sql src/studio/repos.py tests/studio/test_cost_repo.py
git commit -m "feat(p0): costs ledger + CostRepo with per-run and per-month sums"
```

---

## Task 7: `gate_decisions` table + `GateRepo`

**Files:**
- Create: `src/studio/migrations/005_gate_decisions.sql`
- Modify: `src/studio/repos.py`
- Create: `tests/studio/test_gate_repo.py`

**Step 1:** Migration:

```sql
CREATE TABLE IF NOT EXISTS gate_decisions (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    video_id    TEXT NOT NULL,
    gate        TEXT NOT NULL,
    decision    TEXT NOT NULL,
    notes       TEXT,
    decided_at  INTEGER NOT NULL,
    FOREIGN KEY (video_id) REFERENCES runs(video_id)
);
CREATE INDEX IF NOT EXISTS idx_gates_lookup ON gate_decisions(video_id, gate, decided_at DESC);
```

**Step 2:** Tests — validate that `peek_latest` returns the most recent decision, which is what the pipeline poll loop needs.

```python
# tests/studio/test_gate_repo.py
from __future__ import annotations
from pathlib import Path
import pytest
from src.studio import db
from src.studio.repos import GateRepo, RunRepo, RunRecord


@pytest.fixture
def conn(tmp_path: Path):
    dbp = tmp_path / "state.db"
    db.migrate(dbp)
    c = db.connect(dbp)
    RunRepo(c).insert(RunRecord(
        video_id="v", channel="c", topic="t", status="paused",
        created_at=1, output_dir="x",
    ))
    yield c
    c.close()


def test_peek_returns_none_when_no_decision(conn):
    assert GateRepo(conn).peek_latest("v", "script_approval") is None


def test_record_and_peek_latest(conn):
    repo = GateRepo(conn)
    repo.record("v", "script_approval", "regenerate", notes="too dark", decided_at=100)
    repo.record("v", "script_approval", "approve", notes=None, decided_at=200)
    latest = repo.peek_latest("v", "script_approval")
    assert latest["decision"] == "approve"
    assert latest["decided_at"] == 200


def test_peek_scoped_by_gate(conn):
    repo = GateRepo(conn)
    repo.record("v", "thumbnail_approval", "approve", notes=None, decided_at=100)
    assert repo.peek_latest("v", "script_approval") is None
```

**Step 3:** Run: fails on import.
**Step 4:** Append to repos.py:

```python
# ---- Gates --------------------------------------------------------------

class GateRepo:
    def __init__(self, conn: sqlite3.Connection):
        self._conn = conn

    def record(
        self, video_id: str, gate: str, decision: str,
        notes: Optional[str], decided_at: int,
    ) -> None:
        self._conn.execute(
            """
            INSERT INTO gate_decisions (video_id, gate, decision, notes, decided_at)
            VALUES (?, ?, ?, ?, ?)
            """,
            (video_id, gate, decision, notes, decided_at),
        )

    def peek_latest(self, video_id: str, gate: str) -> Optional[dict]:
        row = self._conn.execute(
            """
            SELECT decision, notes, decided_at FROM gate_decisions
            WHERE video_id = ? AND gate = ?
            ORDER BY decided_at DESC LIMIT 1
            """,
            (video_id, gate),
        ).fetchone()
        return dict(row) if row else None
```

**Step 5–7:** Run tests → 3 passed. Full suite: 172 passed. Commit:

```bash
git add src/studio/migrations/005_gate_decisions.sql src/studio/repos.py tests/studio/test_gate_repo.py
git commit -m "feat(p0): gate_decisions table + GateRepo peek_latest"
```

---

## Task 8: `actions` table + `ActionRepo`

**Files:**
- Create: `src/studio/migrations/006_actions.sql`
- Modify: `src/studio/repos.py`
- Create: `tests/studio/test_action_repo.py`

**Step 1:** Migration:

```sql
CREATE TABLE IF NOT EXISTS actions (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    action_type   TEXT NOT NULL,
    payload_json  TEXT NOT NULL,
    created_at    INTEGER NOT NULL,
    consumed_at   INTEGER,
    result        TEXT,
    error         TEXT
);
CREATE INDEX IF NOT EXISTS idx_actions_pending ON actions(consumed_at) WHERE consumed_at IS NULL;
```

**Step 2:** Tests:

```python
# tests/studio/test_action_repo.py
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
```

**Step 3:** Run: fails.
**Step 4:** Append to repos.py:

```python
# ---- Actions ------------------------------------------------------------

import json as _json


class ActionRepo:
    def __init__(self, conn: sqlite3.Connection):
        self._conn = conn

    def insert(self, action_type: str, payload: dict, created_at: int) -> int:
        cur = self._conn.execute(
            """
            INSERT INTO actions (action_type, payload_json, created_at)
            VALUES (?, ?, ?)
            """,
            (action_type, _json.dumps(payload), created_at),
        )
        return int(cur.lastrowid)

    def list_pending(self) -> list[dict]:
        rows = self._conn.execute(
            "SELECT * FROM actions WHERE consumed_at IS NULL ORDER BY id"
        ).fetchall()
        out: list[dict] = []
        for r in rows:
            d = dict(r)
            d["payload"] = _json.loads(d.pop("payload_json"))
            out.append(d)
        return out

    def mark_consumed(
        self, action_id: int, result: str,
        error: Optional[str], consumed_at: int,
    ) -> None:
        self._conn.execute(
            """
            UPDATE actions SET consumed_at = ?, result = ?, error = ?
            WHERE id = ?
            """,
            (consumed_at, result, error, action_id),
        )
```

**Step 5–7:** Tests pass (3). Full suite: 175. Commit:
```bash
git add src/studio/migrations/006_actions.sql src/studio/repos.py tests/studio/test_action_repo.py
git commit -m "feat(p0): actions audit table + ActionRepo"
```

---

## Task 9: `yt_metrics_daily` table + minimal repo

**Files:**
- Create: `src/studio/migrations/007_yt_metrics.sql`
- Modify: `src/studio/repos.py`
- Create: `tests/studio/test_metrics_repo.py`

**Step 1:** Migration:

```sql
CREATE TABLE IF NOT EXISTS yt_metrics_daily (
    youtube_video_id    TEXT NOT NULL,
    date                TEXT NOT NULL,
    views               INTEGER,
    watch_time_min      REAL,
    avg_view_duration   REAL,
    impressions         INTEGER,
    ctr                 REAL,
    subs_gained         INTEGER,
    PRIMARY KEY (youtube_video_id, date)
);
```

**Step 2:** Tests — upsert-or-replace semantics (daily re-pulls overwrite):

```python
# tests/studio/test_metrics_repo.py
from __future__ import annotations
from pathlib import Path
import pytest
from src.studio import db
from src.studio.repos import YoutubeMetricsRepo, YtDaily


@pytest.fixture
def conn(tmp_path: Path):
    dbp = tmp_path / "state.db"
    db.migrate(dbp)
    c = db.connect(dbp)
    yield c
    c.close()


def test_upsert_then_replace(conn):
    repo = YoutubeMetricsRepo(conn)
    repo.upsert(YtDaily(youtube_video_id="yt1", date="2026-04-18",
                        views=1000, watch_time_min=500.0, avg_view_duration=30.0,
                        impressions=10000, ctr=0.10, subs_gained=5))
    repo.upsert(YtDaily(youtube_video_id="yt1", date="2026-04-18",
                        views=1500, watch_time_min=700.0, avg_view_duration=28.0,
                        impressions=12000, ctr=0.125, subs_gained=7))
    rows = repo.for_video("yt1")
    assert len(rows) == 1
    assert rows[0].views == 1500
```

**Step 3:** Run: fails.
**Step 4:** Append to repos.py:

```python
# ---- YouTube metrics ----------------------------------------------------

@dataclass
class YtDaily:
    youtube_video_id: str
    date: str
    views: Optional[int] = None
    watch_time_min: Optional[float] = None
    avg_view_duration: Optional[float] = None
    impressions: Optional[int] = None
    ctr: Optional[float] = None
    subs_gained: Optional[int] = None


class YoutubeMetricsRepo:
    def __init__(self, conn: sqlite3.Connection):
        self._conn = conn

    def upsert(self, rec: YtDaily) -> None:
        self._conn.execute(
            """
            INSERT INTO yt_metrics_daily
                (youtube_video_id, date, views, watch_time_min,
                 avg_view_duration, impressions, ctr, subs_gained)
            VALUES (:youtube_video_id, :date, :views, :watch_time_min,
                    :avg_view_duration, :impressions, :ctr, :subs_gained)
            ON CONFLICT(youtube_video_id, date) DO UPDATE SET
                views = excluded.views,
                watch_time_min = excluded.watch_time_min,
                avg_view_duration = excluded.avg_view_duration,
                impressions = excluded.impressions,
                ctr = excluded.ctr,
                subs_gained = excluded.subs_gained
            """,
            asdict(rec),
        )

    def for_video(self, youtube_video_id: str) -> list[YtDaily]:
        rows = self._conn.execute(
            "SELECT * FROM yt_metrics_daily WHERE youtube_video_id = ? ORDER BY date",
            (youtube_video_id,),
        ).fetchall()
        return [YtDaily(**dict(r)) for r in rows]
```

**Step 5–7:** Tests pass (1). Full: 176. Commit.

---

## Task 10: `StateRecorder` — pipeline-facing domain API

**Files:**
- Create: `src/studio/recorder.py`
- Create: `tests/studio/test_recorder.py`

**Step 1:** Tests first — `StateRecorder` wraps repos into a clean API for the pipeline to call:

```python
# tests/studio/test_recorder.py
from __future__ import annotations
from pathlib import Path
import pytest
from src.studio import db
from src.studio.recorder import StateRecorder


@pytest.fixture
def recorder(tmp_path: Path):
    dbp = tmp_path / "state.db"
    db.migrate(dbp)
    return StateRecorder(db_path=dbp)


def test_run_started_inserts_run(recorder):
    recorder.run_started(
        video_id="v", channel="reddit_sleep", topic="The Hotel",
        output_dir="output/reddit_sleep/v",
    )
    run = recorder.get_run("v")
    assert run.status == "running"
    assert run.topic == "The Hotel"


def test_stage_started_then_completed(recorder):
    recorder.run_started(video_id="v", channel="c", topic="t", output_dir="x")
    recorder.stage_started("v", "script_generation")
    recorder.stage_completed("v", "script_generation")
    stages = recorder.list_stages("v")
    assert stages[0].status == "completed"
    assert stages[0].finished_at is not None


def test_stage_failed_marks_run_failed(recorder):
    recorder.run_started(video_id="v", channel="c", topic="t", output_dir="x")
    recorder.stage_failed("v", "audio_production", reason="401 from elevenlabs")
    run = recorder.get_run("v")
    assert run.status == "failed"
    assert run.failed_stage == "audio_production"
    assert run.failure_reason == "401 from elevenlabs"


def test_record_cost_updates_total(recorder):
    recorder.run_started(video_id="v", channel="c", topic="t", output_dir="x")
    recorder.record_cost("v", "audio_production", "elevenlabs", 1000, "chars", 0.30)
    recorder.record_cost("v", "audio_production", "elevenlabs", 2000, "chars", 0.60)
    run = recorder.get_run("v")
    assert run.total_cost_usd == pytest.approx(0.90)


def test_gate_block_and_decision(recorder):
    recorder.run_started(video_id="v", channel="c", topic="t", output_dir="x")
    recorder.gate_blocked("v", "script_approval")
    assert recorder.get_run("v").gate_blocked_on == "script_approval"
    assert recorder.peek_gate_decision("v", "script_approval") is None

    recorder.gate_decided("v", "script_approval", "approve", notes=None)
    latest = recorder.peek_gate_decision("v", "script_approval")
    assert latest["decision"] == "approve"

    recorder.gate_unblocked("v")
    assert recorder.get_run("v").gate_blocked_on is None


def test_heartbeat(recorder):
    recorder.run_started(video_id="v", channel="c", topic="t", output_dir="x")
    recorder.heartbeat("v")
    assert recorder.get_run("v").heartbeat_at is not None
```

**Step 2:** Run: fails (no module).

**Step 3:** Implement `src/studio/recorder.py`:

```python
"""High-level recorder API used by the pipeline. One instance per run."""
from __future__ import annotations

import time
from pathlib import Path
from typing import Optional

from src.studio import db
from src.studio.repos import (
    ActionRepo,
    CostRecord,
    CostRepo,
    GateRepo,
    RunRecord,
    RunRepo,
    StageRecord,
    StageRepo,
)


def _now() -> int:
    return int(time.time())


class StateRecorder:
    """Writes pipeline state transitions to the studio SQLite index.

    All methods are idempotent-friendly and safe to call from the pipeline
    without fearing that a DB hiccup will crash the run — callers should
    still wrap in try/except if that becomes a concern.
    """

    def __init__(self, db_path: Path):
        self._db_path = db_path
        self._conn = db.connect(db_path)
        self.runs = RunRepo(self._conn)
        self.stages = StageRepo(self._conn)
        self.costs = CostRepo(self._conn)
        self.gates = GateRepo(self._conn)
        self.actions = ActionRepo(self._conn)

    # ---- Run lifecycle ---------------------------------------------------

    def run_started(
        self, video_id: str, channel: str, topic: str, output_dir: str,
    ) -> None:
        now = _now()
        self.runs.insert(RunRecord(
            video_id=video_id, channel=channel, topic=topic,
            status="running", created_at=now, started_at=now,
            output_dir=output_dir, heartbeat_at=now,
        ))

    def run_completed(self, video_id: str, youtube_video_id: str | None = None) -> None:
        now = _now()
        self.runs.update_status(video_id, status="completed", finished_at=now)
        if youtube_video_id:
            self._conn.execute(
                "UPDATE runs SET youtube_video_id = ? WHERE video_id = ?",
                (youtube_video_id, video_id),
            )

    def run_cancelled(self, video_id: str, reason: str = "cancelled") -> None:
        self.runs.update_status(video_id, status="cancelled",
                                failure_reason=reason, finished_at=_now())

    # ---- Stages ----------------------------------------------------------

    def stage_started(self, video_id: str, name: str) -> None:
        self.stages.upsert(StageRecord(
            video_id=video_id, name=name, status="running",
            started_at=_now(), progress=0.0,
        ))

    def stage_progress(
        self, video_id: str, name: str, progress: float, message: str | None = None,
    ) -> None:
        self.stages.update_progress(video_id, name, progress, message)

    def stage_completed(self, video_id: str, name: str) -> None:
        self.stages.upsert(StageRecord(
            video_id=video_id, name=name, status="completed",
            finished_at=_now(), progress=1.0,
        ))

    def stage_failed(self, video_id: str, name: str, reason: str) -> None:
        self.stages.upsert(StageRecord(
            video_id=video_id, name=name, status="failed",
            finished_at=_now(),
        ))
        self.runs.update_status(video_id, status="failed",
                                failed_stage=name, failure_reason=reason,
                                finished_at=_now())

    # ---- Costs -----------------------------------------------------------

    def record_cost(
        self, video_id: str, stage: str, provider: str,
        units: float, unit_type: str, cost_usd: float,
    ) -> None:
        self.costs.record(CostRecord(
            video_id=video_id, stage=stage, provider=provider,
            units=units, unit_type=unit_type, cost_usd=cost_usd,
            occurred_at=_now(),
        ))

    # ---- Gates -----------------------------------------------------------

    def gate_blocked(self, video_id: str, gate: str) -> None:
        self.runs.update_gate(video_id, gate)
        self.runs.update_status(video_id, status="paused")

    def gate_unblocked(self, video_id: str) -> None:
        self.runs.update_gate(video_id, None)
        self.runs.update_status(video_id, status="running")

    def gate_decided(
        self, video_id: str, gate: str, decision: str, notes: str | None,
    ) -> None:
        self.gates.record(video_id, gate, decision, notes, _now())

    def peek_gate_decision(self, video_id: str, gate: str) -> Optional[dict]:
        return self.gates.peek_latest(video_id, gate)

    # ---- Heartbeat -------------------------------------------------------

    def heartbeat(self, video_id: str) -> None:
        self.runs.update_heartbeat(video_id, _now())

    # ---- Reads (used by UI + tests) --------------------------------------

    def get_run(self, video_id: str) -> Optional[RunRecord]:
        return self.runs.get(video_id)

    def list_stages(self, video_id: str) -> list[StageRecord]:
        return self.stages.list(video_id)

    def close(self) -> None:
        self._conn.close()
```

**Step 4:** Run tests. Expected: 6 passed.
**Step 5:** Full suite: 182 passed.
**Step 6:** Commit.
```bash
git add src/studio/recorder.py tests/studio/test_recorder.py
git commit -m "feat(p0): StateRecorder domain API wrapping studio repos"
```

---

## Task 11: Hook recorder into `src/pipeline.py`

This is the one non-TDD task — we're instrumenting an existing code path without changing its observable behavior. The safety net is: (a) the existing pipeline tests must still pass, (b) we add a new integration-style test that asserts recorder sees the lifecycle.

**Files:**
- Modify: `src/pipeline.py` (add recorder calls at ~12 callsites)
- Create: `tests/studio/test_pipeline_integration.py`

**Step 1:** Open `src/pipeline.py`. Add import at top:

```python
from src.studio import db as studio_db
from src.studio._paths import DB_PATH, ensure_studio_dirs
from src.studio.recorder import StateRecorder
```

**Step 2:** In `_run_pipeline`, immediately after `video_id = resume_id or generate_video_id()` and before stage 1:

```python
    ensure_studio_dirs()
    studio_db.migrate(DB_PATH)
    recorder = StateRecorder(DB_PATH)
    try:
        if recorder.get_run(video_id) is None:
            recorder.run_started(
                video_id=video_id, channel=channel_name, topic=topic,
                output_dir=str(root_dir),
            )
```

**Step 3:** At each of the 6 stage blocks (`script_generation`, `audio_production`, `video_clip_generation`, `video_assembly`, `thumbnail_generation`, `youtube_upload`), wrap the stage body. Pattern for each stage — example for `script_generation`:

```python
        # ---- Stage 1: Script Generation ----
        if not _stage_completed(state, "script_generation"):
            click.echo("Stage 1/5: Script generation...")
            _mark_stage(state, "script_generation", StageStatus.RUNNING)
            save_pipeline_state(state, root_dir)
            recorder.stage_started(video_id, "script_generation")
            try:
                # ... existing stage body unchanged ...
                _mark_stage(state, "script_generation", StageStatus.COMPLETED)
                save_pipeline_state(state, root_dir)
                recorder.stage_completed(video_id, "script_generation")
                click.echo("  Script generation complete.")
            except Exception as e:
                recorder.stage_failed(video_id, "script_generation", str(e))
                raise
```

Apply the same wrap to all 6 stages. For the optional `youtube_upload` stage, also call `recorder.run_completed(video_id, youtube_video_id=upload_result.video_id)` after success.

**Step 4:** At function exit (in `finally:` of the outer try), close the recorder:

```python
    finally:
        recorder.close()
```

**Step 5:** Integration test `tests/studio/test_pipeline_integration.py`:

```python
from __future__ import annotations

from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest

from src.config import ChannelConfig, PipelineConfig
from src.models import (
    AudioAssets, PipelineState, ScriptSegment, ThumbnailVariant,
    VideoAssets, VideoClip, VideoScript,
)
from src.pipeline import _run_pipeline
from src.studio import db as studio_db
from src.studio._paths import DB_PATH
from src.studio.recorder import StateRecorder


@pytest.mark.asyncio
async def test_pipeline_run_is_recorded_to_studio_db(tmp_path, monkeypatch):
    # Redirect studio DB to a tmp location
    test_db = tmp_path / "state.db"
    monkeypatch.setattr("src.studio._paths.DB_PATH", test_db)
    monkeypatch.setattr("src.pipeline.DB_PATH", test_db)
    studio_db.migrate(test_db)

    # Minimal fake script + assets
    script = VideoScript(
        title="t", description="d", tags=[],
        script_segments=[ScriptSegment(
            segment_index=0, segment_type="content",
            narration_text="hi", visual_description="x",
            duration_estimate_seconds=5.0,
        )],
        thumbnail_concept="c", estimated_total_duration=5.0,
    )

    # Patch each stage to return fake data, bypassing real API calls
    with patch("src.pipeline.ScriptGenerator") as sg, \
         patch("src.pipeline.AudioProducer") as ap, \
         patch("src.pipeline.VideoGenerator") as vg, \
         patch("src.pipeline.VideoAssembler") as va, \
         patch("src.pipeline.ThumbnailGenerator") as tg:
        sg.return_value.generate_script = AsyncMock(return_value=script)
        sg.return_value.save_script = lambda s, p: None
        ap.return_value.produce = AsyncMock(return_value=AudioAssets(
            narration_path=tmp_path / "n.mp3",
            narration_segment_paths=[], music_path=tmp_path / "m.mp3",
            sfx_paths=[], subtitle_path=tmp_path / "s.srt",
            total_duration_seconds=5.0,
        ))
        vg.return_value.generate_all_clips = AsyncMock(return_value=[VideoClip(
            segment_index=0, clip_path=tmp_path / "c.mp4", duration_seconds=5.0,
        )])
        va.return_value.assemble = AsyncMock(return_value=VideoAssets(
            assembled_path=tmp_path / "final.mp4", total_duration_seconds=5.0,
        ))
        tg.return_value.generate = AsyncMock(return_value=[ThumbnailVariant(
            variant_index=0, path=tmp_path / "thumb.png",
        )])

        config = PipelineConfig.model_construct(output_dir=tmp_path / "output")
        channel = ChannelConfig.model_construct(
            name="test_channel", video_length_minutes=5,
        )
        await _run_pipeline(
            topic="test", channel_name="test_channel",
            config=config, channel=channel, upload=False,
        )

    rec = StateRecorder(test_db)
    runs = rec.runs.list(channel="test_channel")
    assert len(runs) == 1
    stages = [s.name for s in rec.list_stages(runs[0].video_id) if s.status == "completed"]
    assert "script_generation" in stages
    assert "audio_production" in stages
    rec.close()
```

**Step 6:** Run all pipeline tests: `.venv/bin/python -m pytest tests/test_pipeline.py tests/studio/ -v`
Expected: pre-existing 8 pipeline tests still pass + the new integration test passes.

**Step 7:** Full suite: 183 passed.
**Step 8:** Commit.
```bash
git add src/pipeline.py tests/studio/test_pipeline_integration.py
git commit -m "feat(p0): hook StateRecorder into pipeline stage lifecycle"
```

> **Note for implementer:** if the integration test is too brittle against the pipeline's current internals, reduce it to asserting only that `run_started` was called + at least one stage row exists. Goal is proving the wiring holds, not exhaustive coverage.

---

## Task 12: `scripts/backfill_db.py`

Backfill historical runs from `output/` dirs so the UI has real data on first launch.

**Files:**
- Create: `scripts/backfill_db.py`
- Create: `tests/studio/test_backfill.py`

**Step 1:** Tests:

```python
# tests/studio/test_backfill.py
from __future__ import annotations
from pathlib import Path
import json
import pytest
from src.studio import db
from src.studio.recorder import StateRecorder
from scripts.backfill_db import backfill_from_output


@pytest.fixture
def output_tree(tmp_path: Path):
    # Fake output/ layout: output/{channel}/{video_id}/metadata.json
    vid_dir = tmp_path / "reddit_sleep" / "20260415_120000_abc123"
    vid_dir.mkdir(parents=True)
    (vid_dir / "metadata.json").write_text(json.dumps({
        "video_id": "20260415_120000_abc123",
        "channel_name": "reddit_sleep",
        "topic": "The Hotel",
        "stages": {
            "script_generation": "completed",
            "audio_production": "completed",
            "video_clip_generation": "failed",
        },
        "total_cost_usd": 1.42,
    }))
    return tmp_path


def test_backfill_inserts_run_and_stages(output_tree, tmp_path: Path):
    dbp = tmp_path / "state.db"
    db.migrate(dbp)
    stats = backfill_from_output(output_dir=output_tree, db_path=dbp)
    assert stats["runs_inserted"] == 1

    rec = StateRecorder(dbp)
    runs = rec.runs.list()
    assert len(runs) == 1
    assert runs[0].status == "failed"  # derived from failed stage
    assert runs[0].failed_stage == "video_clip_generation"
    stage_names = {s.name: s.status for s in rec.list_stages(runs[0].video_id)}
    assert stage_names["script_generation"] == "completed"
    assert stage_names["video_clip_generation"] == "failed"
    rec.close()


def test_backfill_is_idempotent(output_tree, tmp_path: Path):
    dbp = tmp_path / "state.db"
    db.migrate(dbp)
    backfill_from_output(output_dir=output_tree, db_path=dbp)
    backfill_from_output(output_dir=output_tree, db_path=dbp)
    rec = StateRecorder(dbp)
    assert len(rec.runs.list()) == 1
    rec.close()
```

**Step 2:** Implement `scripts/backfill_db.py` (also create `scripts/__init__.py` as empty):

```python
"""Populate the studio state DB from existing output/{channel}/{video_id}/metadata.json files."""
from __future__ import annotations

import json
from pathlib import Path

from src.studio import db as studio_db
from src.studio._paths import DB_PATH, PROJECT_ROOT
from src.studio.recorder import StateRecorder


def _derive_status(stages: dict[str, str]) -> tuple[str, str | None]:
    if any(v == "failed" for v in stages.values()):
        failed_stage = next(k for k, v in stages.items() if v == "failed")
        return "failed", failed_stage
    if all(v == "completed" for v in stages.values()) and stages:
        return "completed", None
    return "incomplete", None


def backfill_from_output(output_dir: Path, db_path: Path) -> dict:
    runs_inserted = 0
    stages_inserted = 0
    rec = StateRecorder(db_path)
    try:
        for channel_dir in sorted(output_dir.iterdir()):
            if not channel_dir.is_dir():
                continue
            channel = channel_dir.name
            for vid_dir in sorted(channel_dir.iterdir()):
                meta = vid_dir / "metadata.json"
                if not meta.is_file():
                    continue
                data = json.loads(meta.read_text())
                video_id = data.get("video_id") or vid_dir.name
                if rec.get_run(video_id) is not None:
                    continue  # idempotent

                stages = data.get("stages", {})
                status, failed_stage = _derive_status(stages)

                rec.runs.insert(_construct_run_record(
                    video_id=video_id, channel=channel,
                    topic=data.get("topic", ""),
                    status=status, failed_stage=failed_stage,
                    output_dir=str(vid_dir),
                    total_cost_usd=float(data.get("total_cost_usd", 0.0)),
                ))
                runs_inserted += 1
                for name, stat in stages.items():
                    rec.stages.upsert(_construct_stage_record(
                        video_id=video_id, name=name, status=stat,
                    ))
                    stages_inserted += 1
    finally:
        rec.close()
    return {"runs_inserted": runs_inserted, "stages_inserted": stages_inserted}


def _construct_run_record(**kwargs):
    # Thin wrapper keeps imports within the function so tests patching
    # RunRecord constructor (future-proof) still work.
    from src.studio.repos import RunRecord
    import time
    return RunRecord(created_at=int(time.time()), **kwargs)


def _construct_stage_record(video_id: str, name: str, status: str):
    from src.studio.repos import StageRecord
    return StageRecord(video_id=video_id, name=name, status=status)


def main() -> None:
    studio_db.migrate(DB_PATH)
    stats = backfill_from_output(PROJECT_ROOT / "output", DB_PATH)
    print(f"Backfill complete: {stats}")


if __name__ == "__main__":
    main()
```

**Step 3:** Run: `.venv/bin/python -m pytest tests/studio/test_backfill.py -v`
Expected: 2 passed.

**Step 4:** Full suite: 185 passed.

**Step 5:** Commit.
```bash
git add scripts/ tests/studio/test_backfill.py
git commit -m "feat(p0): backfill_db script to import historical runs from output/"
```

---

## Task 13: FastAPI scaffold + `/api/healthz` + `/api/channels`

**Files:**
- Create: `src/ui_api/__init__.py` (empty)
- Create: `src/ui_api/main.py`
- Create: `src/ui_api/deps.py`
- Create: `tests/ui_api/__init__.py` (empty)
- Create: `tests/ui_api/test_healthz.py`
- Create: `tests/ui_api/test_channels.py`

**Step 1:** Tests:

```python
# tests/ui_api/test_healthz.py
from fastapi.testclient import TestClient
from src.ui_api.main import app

client = TestClient(app)

def test_healthz_returns_ok():
    r = client.get("/api/healthz")
    assert r.status_code == 200
    assert r.json()["status"] == "ok"
```

```python
# tests/ui_api/test_channels.py
from pathlib import Path
from fastapi.testclient import TestClient
from src.ui_api.main import app


def test_channels_reads_from_yaml_directory(tmp_path, monkeypatch):
    channels_dir = tmp_path / "channels"
    channels_dir.mkdir()
    (channels_dir / "reddit_sleep.yaml").write_text(
        "name: reddit_sleep\ndisplay_name: Midnight Redditor\n"
        "video_length_minutes: 150\n"
    )
    (channels_dir / "example.yaml").write_text("name: example\n")  # excluded

    monkeypatch.setattr("src.ui_api.main.CHANNELS_DIR", channels_dir)
    r = TestClient(app).get("/api/channels")
    assert r.status_code == 200
    names = [c["name"] for c in r.json()]
    assert "reddit_sleep" in names
    assert "example" not in names
```

**Step 2:** Implement scaffold.

`src/ui_api/deps.py`:

```python
"""FastAPI dependencies — DB connections with proper lifecycle."""
from __future__ import annotations

import sqlite3
from typing import Generator

from src.studio import db
from src.studio._paths import DB_PATH


def get_conn() -> Generator[sqlite3.Connection, None, None]:
    conn = db.connect(DB_PATH)
    try:
        yield conn
    finally:
        conn.close()
```

`src/ui_api/main.py`:

```python
"""FastAPI app for the Midnight Control UI."""
from __future__ import annotations

from pathlib import Path

import yaml
from fastapi import FastAPI

from src.studio._paths import PROJECT_ROOT

CHANNELS_DIR: Path = PROJECT_ROOT / "channels"

app = FastAPI(title="Midnight Control API", version="0.1.0")


@app.get("/api/healthz")
def healthz() -> dict:
    return {"status": "ok"}


@app.get("/api/channels")
def list_channels() -> list[dict]:
    out: list[dict] = []
    for yaml_path in sorted(CHANNELS_DIR.glob("*.yaml")):
        if yaml_path.stem == "example":
            continue
        data = yaml.safe_load(yaml_path.read_text()) or {}
        out.append({
            "name": data.get("name", yaml_path.stem),
            "display_name": data.get("display_name", yaml_path.stem),
            "video_length_minutes": data.get("video_length_minutes"),
        })
    return out
```

**Step 3:** Run: `.venv/bin/python -m pytest tests/ui_api/ -v`
Expected: 2 passed.

**Step 4:** Full suite: 187.

**Step 5:** Smoke-test by running the server:

```bash
.venv/bin/uvicorn src.ui_api.main:app --port 8000 &
sleep 1
curl -s localhost:8000/api/healthz
curl -s localhost:8000/api/channels
kill %1
```
Expected: `{"status":"ok"}` and a JSON list (may be empty if no channel yaml files).

**Step 6:** Commit.
```bash
git add src/ui_api/ tests/ui_api/
git commit -m "feat(p0): FastAPI scaffold with healthz + channels endpoints"
```

---

## Task 14: `/api/runs` (list) + `/api/runs/{video_id}` (detail)

**Files:**
- Modify: `src/ui_api/main.py`
- Create: `src/ui_api/schemas.py`
- Create: `tests/ui_api/test_runs.py`

**Step 1:** Pydantic schemas `src/ui_api/schemas.py`:

```python
"""Response schemas for UI API. Pydantic v2 BaseModels."""
from __future__ import annotations

from typing import Optional

from pydantic import BaseModel


class RunSummary(BaseModel):
    video_id: str
    channel: str
    topic: str
    status: str
    created_at: int
    finished_at: Optional[int]
    failed_stage: Optional[str]
    gate_blocked_on: Optional[str]
    total_cost_usd: float
    youtube_video_id: Optional[str]


class StageInfo(BaseModel):
    name: str
    status: str
    started_at: Optional[int]
    finished_at: Optional[int]
    progress: float
    message: Optional[str]


class CostLine(BaseModel):
    provider: str
    stage: str
    cost_usd: float
    occurred_at: int


class RunDetail(RunSummary):
    stages: list[StageInfo]
    costs: list[CostLine]
    artifacts: list[str]
```

**Step 2:** Tests `tests/ui_api/test_runs.py`:

```python
from __future__ import annotations
import pytest
from fastapi.testclient import TestClient
from src.studio import db as studio_db
from src.studio.recorder import StateRecorder
from src.ui_api.main import app
from src.ui_api import deps


@pytest.fixture
def client_with_data(tmp_path, monkeypatch):
    dbp = tmp_path / "state.db"
    studio_db.migrate(dbp)
    rec = StateRecorder(dbp)
    rec.run_started(video_id="v1", channel="reddit_sleep", topic="Hotel",
                    output_dir=str(tmp_path / "output" / "v1"))
    rec.stage_started("v1", "script_generation")
    rec.stage_completed("v1", "script_generation")
    rec.record_cost("v1", "script_generation", "anthropic", 5000, "tokens", 0.07)
    rec.close()

    def override():
        conn = studio_db.connect(dbp)
        try: yield conn
        finally: conn.close()
    app.dependency_overrides[deps.get_conn] = override
    yield TestClient(app)
    app.dependency_overrides.clear()


def test_list_runs_returns_all(client_with_data):
    r = client_with_data.get("/api/runs")
    assert r.status_code == 200
    data = r.json()
    assert len(data) == 1
    assert data[0]["video_id"] == "v1"
    assert data[0]["channel"] == "reddit_sleep"


def test_list_runs_filters_by_channel(client_with_data):
    r = client_with_data.get("/api/runs?channel=horror_sleep")
    assert r.json() == []


def test_run_detail_includes_stages_and_costs(client_with_data):
    r = client_with_data.get("/api/runs/v1")
    assert r.status_code == 200
    data = r.json()
    assert data["video_id"] == "v1"
    assert any(s["name"] == "script_generation" and s["status"] == "completed"
               for s in data["stages"])
    assert any(c["provider"] == "anthropic" for c in data["costs"])


def test_run_detail_404_when_missing(client_with_data):
    assert client_with_data.get("/api/runs/nope").status_code == 404
```

**Step 3:** Run: fails (endpoints not implemented).

**Step 4:** Append to `src/ui_api/main.py`:

```python
import sqlite3
from fastapi import Depends, HTTPException
from pathlib import Path as _P

from src.studio.repos import CostRepo, RunRepo, StageRepo
from src.ui_api.deps import get_conn
from src.ui_api.schemas import CostLine, RunDetail, RunSummary, StageInfo


@app.get("/api/runs", response_model=list[RunSummary])
def list_runs(
    channel: str | None = None,
    status: str | None = None,
    limit: int = 200,
    conn: sqlite3.Connection = Depends(get_conn),
) -> list[RunSummary]:
    rows = RunRepo(conn).list(channel=channel, status=status, limit=limit)
    return [_run_to_summary(r) for r in rows]


@app.get("/api/runs/{video_id}", response_model=RunDetail)
def run_detail(
    video_id: str,
    conn: sqlite3.Connection = Depends(get_conn),
) -> RunDetail:
    run = RunRepo(conn).get(video_id)
    if run is None:
        raise HTTPException(status_code=404, detail="run not found")
    stages = StageRepo(conn).list(video_id)
    costs = conn.execute(
        "SELECT provider, stage, cost_usd, occurred_at FROM costs WHERE video_id = ? ORDER BY id",
        (video_id,),
    ).fetchall()
    return RunDetail(
        **_run_to_summary(run).model_dump(),
        stages=[StageInfo(**{k: getattr(s, k) for k in
                              ["name", "status", "started_at", "finished_at", "progress", "message"]})
                for s in stages],
        costs=[CostLine(**dict(c)) for c in costs],
        artifacts=_list_artifacts(run.output_dir),
    )


def _run_to_summary(r) -> RunSummary:
    return RunSummary(
        video_id=r.video_id, channel=r.channel, topic=r.topic,
        status=r.status, created_at=r.created_at, finished_at=r.finished_at,
        failed_stage=r.failed_stage, gate_blocked_on=r.gate_blocked_on,
        total_cost_usd=r.total_cost_usd, youtube_video_id=r.youtube_video_id,
    )


def _list_artifacts(output_dir: str) -> list[str]:
    p = _P(output_dir)
    if not p.is_dir():
        return []
    return sorted(str(f.relative_to(p)) for f in p.rglob("*") if f.is_file())
```

**Step 5:** Run tests: 4 passed.
**Step 6:** Full suite: 191.
**Step 7:** Smoke test:
```bash
.venv/bin/python -m scripts.backfill_db   # populate from your actual output/ if any
.venv/bin/uvicorn src.ui_api.main:app --port 8000 &
sleep 1
curl -s localhost:8000/api/runs | head -c 500
kill %1
```
**Step 8:** Commit.
```bash
git add src/ui_api/ tests/ui_api/test_runs.py
git commit -m "feat(p0): /api/runs list + /api/runs/{id} detail endpoints"
```

---

## Done-check

After Task 14:

1. `.venv/bin/python -m pytest` → **all green, ≥ 191 tests**
2. `.venv/bin/uvicorn src.ui_api.main:app --port 8000` → responds on `/api/healthz`, `/api/channels`, `/api/runs`, `/api/runs/{id}`
3. `python -m src.pipeline run --channel <name> --topic <t>` works identically to before, AND `curl /api/runs` now shows the run with live stage updates
4. `git log --oneline feat/pipeline-ui ^main` shows ~14 well-scoped commits
5. Phase 0 complete — ready to start Phase 1 (Next.js scaffold + dashboard)

---

## Rollback procedure (if Phase 0 is abandoned)

```bash
git checkout main
git worktree remove .worktrees/pipeline-ui
git branch -D feat/pipeline-ui
```
Pipeline code is unchanged in the `main` tree; nothing to revert.
