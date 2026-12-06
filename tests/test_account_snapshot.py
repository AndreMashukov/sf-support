from __future__ import annotations

from datetime import UTC, datetime

import pytest

from app.models import AccountSnapshot
from app.rag.snapshot_text import snapshot_lines
from app.rag.ticket_graph import _no_draft
from app.support_bus import postgres_copy

NOW = datetime(2026, 12, 3, 12, 0, tzinfo=UTC)


class FakeSession:
    def __init__(self, rows: dict) -> None:
        self.rows = rows

    def get(self, _model, key):
        return self.rows.get(key)

    def add(self, row) -> None:
        self.rows[row.user_id] = row

    def commit(self) -> None:
        pass

    def close(self) -> None:
        pass


def _use_rows(monkeypatch) -> dict:
    rows: dict = {}
    monkeypatch.setattr(postgres_copy, "SessionLocal", lambda: FakeSession(rows))
    return rows


def _event(updated_at: str, **extra) -> dict:
    return {"user_id": "u1", "updated_at": updated_at, "spent_credits": 5, **extra}


def test_upsert_stores_period_key_and_rejects_older_events(monkeypatch) -> None:
    rows = _use_rows(monkeypatch)
    newer = _event("2026-12-02T00:00:00Z", period_key="2026-12")
    assert postgres_copy.upsert_account_snapshot(newer) is True
    assert rows["u1"].period_key == "2026-12"
    older = _event("2026-12-01T00:00:00Z", period_key="2026-11")
    assert postgres_copy.upsert_account_snapshot(older) is False
    assert rows["u1"].period_key == "2026-12"


def test_upsert_without_period_key_stores_none(monkeypatch) -> None:
    rows = _use_rows(monkeypatch)
    postgres_copy.upsert_account_snapshot(_event("2026-12-02T00:00:00Z"))
    assert rows["u1"].period_key is None


@pytest.mark.parametrize("period", ["2026-00", "2026-13", "2026-1", "bad", 202612])
def test_upsert_with_invalid_period_stores_none(monkeypatch, period) -> None:
    rows = _use_rows(monkeypatch)
    postgres_copy.upsert_account_snapshot(
        _event("2026-12-02T00:00:00Z", period_key=period)
    )
    assert rows["u1"].period_key is None


def test_current_period_key_uses_utc() -> None:
    assert postgres_copy.current_period_key(NOW) == "2026-12"
    local = datetime.fromisoformat("2026-12-01T03:00:00+08:00")
    assert postgres_copy.current_period_key(local) == "2026-11"


def test_get_account_snapshot_marks_spend_currency(monkeypatch) -> None:
    rows = _use_rows(monkeypatch)
    current = postgres_copy.current_period_key()
    for period, expected in ((current, True), ("2000-01", False), (None, False)):
        rows["u1"] = AccountSnapshot(
            user_id="u1", included_credits=1, spent_credits=1, period_key=period
        )
        snapshot = postgres_copy.get_account_snapshot("u1")
        assert snapshot["period_key"] == period
        assert snapshot["spend_is_current"] is expected


def _snapshot(period_key: str | None, spent: int) -> dict:
    return {
        "included_credits": 150,
        "spent_credits": spent,
        "period_key": period_key,
        "updated_at": "2026-12-03T09:12:00+00:00",
    }


def test_snapshot_lines_current_spend() -> None:
    lines = snapshot_lines(_snapshot("2026-12", 12), NOW)
    assert lines[0] == "Account data (not a help article), as of 2026-12-03 09:12 UTC:"
    assert lines[-1] == "spent credits (2026-12): 12"


def test_snapshot_lines_stale_spend() -> None:
    lines = snapshot_lines(_snapshot("2026-11", 140), NOW)
    assert lines[-2:] == [
        "spent credits (2026-12): not recorded for this period",
        "  (last recorded: 140 in 2026-11)",
    ]


def test_no_draft_brief_with_stale_snapshot() -> None:
    reply = _no_draft({"snapshot": _snapshot("2000-01", 140)})["suggested_reply"]
    assert "not recorded for this period" in reply
    assert [line for line in reply.splitlines() if "140" in line] == [
        "  (last recorded: 140 in 2000-01)"
    ]
