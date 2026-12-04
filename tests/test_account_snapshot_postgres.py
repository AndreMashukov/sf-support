"""Opt-in real Postgres checks; each run creates and removes its own database."""

from __future__ import annotations

import os
import uuid
from datetime import UTC, datetime

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import sessionmaker

from app import db
from app.support_bus import postgres_copy


@pytest.fixture
def snapshot_db(monkeypatch):
    raw_url = os.environ.get("SNAPSHOT_TEST_DATABASE_URL")
    if not raw_url:
        pytest.skip("Set SNAPSHOT_TEST_DATABASE_URL to a local Postgres URL")
    url = make_url(raw_url)
    if url.host not in {"127.0.0.1", "localhost", "::1"}:
        pytest.fail("Snapshot integration tests require loopback Postgres")
    name = f"snapshot_test_{uuid.uuid4().hex}"
    control = create_engine(url, isolation_level="AUTOCOMMIT")
    with control.connect() as connection:
        connection.execute(text(f'CREATE DATABASE "{name}"'))
    engine = create_engine(url.set(database=name))
    sessions = sessionmaker(bind=engine)
    monkeypatch.setattr(db, "engine", engine)
    monkeypatch.setattr(postgres_copy, "SessionLocal", sessions)
    try:
        yield engine
    finally:
        engine.dispose()
        with control.connect() as connection:
            connection.execute(text(f'DROP DATABASE "{name}" WITH (FORCE)'))
        control.dispose()


def test_upgrade_preserves_legacy_snapshot(snapshot_db):
    db.ensure_schema()
    with snapshot_db.begin() as connection:
        connection.execute(text("ALTER TABLE account_snapshots DROP COLUMN period_key"))
        connection.execute(
            text("""
            INSERT INTO account_snapshots
                (user_id, subscription_status, billing_status, usage_limits_setup_id,
                 current_period_end, cancel_at_period_end, pay_as_you_go_enabled,
                 included_credits, spent_credits, updated_at)
            VALUES ('legacy', 'active', 'active', 'plan', NULL, false, false,
                    150, 140, '2026-11-28T09:12:00Z')
        """)
        )
    db.ensure_schema()
    db.ensure_schema()
    snapshot = postgres_copy.get_account_snapshot("legacy")
    assert snapshot["period_key"] is None
    assert snapshot["spend_is_current"] is False
    assert snapshot["spent_credits"] == 140


def test_round_trip_ordering_and_rollover_without_a_write(snapshot_db, monkeypatch):
    db.ensure_schema()
    monkeypatch.setattr(
        postgres_copy, "_utc_now", lambda: datetime(2026, 12, 31, tzinfo=UTC)
    )
    event = {
        "user_id": "rollover",
        "updated_at": "2026-12-30T12:00:00Z",
        "period_key": "2026-12",
        "included_credits": 150,
        "spent_credits": 12,
    }
    assert postgres_copy.upsert_account_snapshot(event)
    assert postgres_copy.get_account_snapshot("rollover")["spend_is_current"] is True
    assert not postgres_copy.upsert_account_snapshot({**event, "spent_credits": 999})
    assert not postgres_copy.upsert_account_snapshot(
        {
            **event,
            "updated_at": "2026-11-30T12:00:00Z",
            "period_key": "2026-11",
        }
    )
    monkeypatch.setattr(
        postgres_copy, "_utc_now", lambda: datetime(2027, 1, 1, tzinfo=UTC)
    )
    snapshot = postgres_copy.get_account_snapshot("rollover")
    assert snapshot["spend_is_current"] is False
    assert snapshot["period_key"] == "2026-12"
    assert snapshot["spent_credits"] == 12
