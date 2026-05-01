"""Tests for the daily cost kill switch in studio/manager.py.

Covers two layers:
  - CostRepo.sum_for_today reads only today's UTC costs from the ledger.
  - _produce_next early-returns (and fires a throttled Slack alert) when
    today's spend has crossed config.studio.daily_cost_hard_limit_usd.
"""
from __future__ import annotations

import asyncio
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import AsyncMock

import pytest

from src.config import (
    AnthropicConfig,
    ElevenLabsConfig,
    FalConfig,
    PipelineConfig,
    StudioConfig,
)
from src.studio import db, manager as manager_module
from src.studio.calendar import CalendarEntry, ContentCalendar
from src.studio.notifier import SlackNotifier
from src.studio.repos import (
    CostRecord,
    CostRepo,
    RunRecord,
    RunRepo,
)


# ---------- helpers ----------

def _seed_run(conn, *, video_id: str = "v1") -> None:
    RunRepo(conn).insert(RunRecord(
        video_id=video_id,
        channel="philosophy_sleep",
        topic="t",
        status="running",
        created_at=int(time.time()),
        output_dir="x",
    ))


def _record_cost_today(conn, *, amount: float, video_id: str = "v1") -> None:
    """Record a cost row dated 'now' so it lands in 'today' UTC."""
    CostRepo(conn).record(CostRecord(
        video_id=video_id,
        stage="audio_production",
        provider="openai",
        units=1,
        unit_type="chars",
        cost_usd=amount,
        occurred_at=int(time.time()),
    ))


def _record_cost_yesterday(conn, *, amount: float, video_id: str = "v1") -> None:
    """Record a cost row dated 26h ago so it lands outside 'today'."""
    yesterday = int((datetime.now(timezone.utc) - timedelta(hours=26)).timestamp())
    CostRepo(conn).record(CostRecord(
        video_id=video_id,
        stage="audio_production",
        provider="openai",
        units=1,
        unit_type="chars",
        cost_usd=amount,
        occurred_at=yesterday,
    ))


@pytest.fixture
def temp_db(tmp_path: Path, monkeypatch):
    """Migrate a temp SQLite DB and redirect DB_PATH to it."""
    dbp = tmp_path / "state.db"
    db.migrate(dbp)
    monkeypatch.setattr(manager_module, "DB_PATH", dbp)
    # Some helpers also import DB_PATH from _paths — keep both pointing at temp
    from src.studio import _paths as paths_module
    monkeypatch.setattr(paths_module, "DB_PATH", dbp)
    return dbp


@pytest.fixture
def cfg() -> PipelineConfig:
    return PipelineConfig(
        anthropic=AnthropicConfig(api_key="k"),
        elevenlabs=ElevenLabsConfig(api_key="k"),
        fal=FalConfig(api_key="k"),
        studio=StudioConfig(
            daily_cost_alert_usd=50.0,
            daily_cost_hard_limit_usd=100.0,
        ),
    )


# ---------- sum_for_today ----------

def test_sum_for_today_sums_only_today(temp_db):
    conn = db.connect(temp_db)
    try:
        _seed_run(conn)
        _record_cost_today(conn, amount=12.34)
        _record_cost_today(conn, amount=7.66)
        _record_cost_yesterday(conn, amount=999.99)  # must not count
        assert CostRepo(conn).sum_for_today() == pytest.approx(20.00)
    finally:
        conn.close()


def test_sum_for_today_returns_zero_when_no_costs(temp_db):
    conn = db.connect(temp_db)
    try:
        _seed_run(conn)
        assert CostRepo(conn).sum_for_today() == pytest.approx(0.0)
    finally:
        conn.close()


# ---------- helper layer ----------

def test_today_spend_exceeds_hard_limit_true_when_over(temp_db, cfg):
    conn = db.connect(temp_db)
    try:
        _seed_run(conn)
        _record_cost_today(conn, amount=101.00)  # > $100 limit
    finally:
        conn.close()
    assert manager_module._today_spend_exceeds_hard_limit(cfg) is True


def test_today_spend_exceeds_hard_limit_false_when_under(temp_db, cfg):
    conn = db.connect(temp_db)
    try:
        _seed_run(conn)
        _record_cost_today(conn, amount=99.99)  # < $100 limit
    finally:
        conn.close()
    assert manager_module._today_spend_exceeds_hard_limit(cfg) is False


def test_today_spend_returns_zero_on_missing_db(tmp_path, monkeypatch, cfg):
    """If DB doesn't exist (e.g. fresh deploy), helper must not crash."""
    missing = tmp_path / "does_not_exist.db"
    monkeypatch.setattr(manager_module, "DB_PATH", missing)
    # Helper opens connect(), which creates the file but no tables.
    # Should still return 0.0 cleanly via except branch.
    assert manager_module._today_spend_exceeds_hard_limit(cfg) is False


# ---------- _produce_next short-circuits ----------

def test_produce_next_short_circuits_when_over_limit(temp_db, cfg, monkeypatch):
    """When today's spend >= hard limit, _produce_next must return early
    without calling _run_production, and must fire one Slack alert."""
    conn = db.connect(temp_db)
    try:
        _seed_run(conn)
        _record_cost_today(conn, amount=150.00)  # well over $100
    finally:
        conn.close()

    # Reset alert throttle so the assertion is deterministic.
    manager_module._alert_state.pop("cost_kill", None)

    # If _produce_next does NOT short-circuit, it would try _run_production
    # and crash the test (unmocked dependencies). Spy on it to verify.
    spy_run = AsyncMock()
    monkeypatch.setattr(manager_module, "_run_production", spy_run)

    notifier = SlackNotifier(webhook_url="")
    notifier.notify = AsyncMock()  # type: ignore[method-assign]

    cal = ContentCalendar(entries=[
        CalendarEntry(
            entry_id="e1",
            channel="philosophy_sleep",
            topic="t",
            status="planned",
            scheduled_publish_date="2026-05-02T14:00:00",
        ),
    ])

    asyncio.run(manager_module._produce_next(cfg, cal, [], notifier))

    spy_run.assert_not_awaited()
    notifier.notify.assert_awaited_once()
    event, payload = notifier.notify.await_args.args
    assert event == "video_failed"
    assert payload["channel"] == "system"
    assert "Cost kill switch" in payload["topic"]


def test_produce_next_alert_throttled_to_once_per_hour(temp_db, cfg, monkeypatch):
    """Two back-to-back trips fire only one alert (the second is throttled)."""
    conn = db.connect(temp_db)
    try:
        _seed_run(conn)
        _record_cost_today(conn, amount=150.00)
    finally:
        conn.close()

    manager_module._alert_state.pop("cost_kill", None)
    monkeypatch.setattr(manager_module, "_run_production", AsyncMock())

    notifier = SlackNotifier(webhook_url="")
    notifier.notify = AsyncMock()  # type: ignore[method-assign]

    cal = ContentCalendar(entries=[
        CalendarEntry(
            entry_id="e1",
            channel="philosophy_sleep",
            topic="t",
            status="planned",
            scheduled_publish_date="2026-05-02T14:00:00",
        ),
    ])

    asyncio.run(manager_module._produce_next(cfg, cal, [], notifier))
    asyncio.run(manager_module._produce_next(cfg, cal, [], notifier))

    assert notifier.notify.await_count == 1
