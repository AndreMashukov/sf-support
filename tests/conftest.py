import pytest

from app.support_bus import cdc, worker


@pytest.fixture(autouse=True)
def no_live_ticket_triage(monkeypatch):
    """A local .env may hold a real model key: worker tests never call it.

    Tests of triage itself patch worker.triage_ticket again with their own fake.
    """
    monkeypatch.setattr(worker, "triage_ticket", lambda **_kwargs: None)


@pytest.fixture(autouse=True)
def no_live_ticket_evaluation(monkeypatch):
    """CDC tests never send tickets to raven-1; evaluation tests patch again."""
    monkeypatch.setattr(cdc, "evaluate_newly_closed", lambda _ticket_ids: [])
