"""The shared support event contract, as sf-support produces and receives it.

Fixtures under tests/fixtures/support-events are vendored from
sf-workspace/contracts/support-events. StudyForge runs the same fixtures
through its own validator, so both sides accept and reject the same events.
"""

import base64
import json
import uuid
from datetime import UTC, datetime
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from pydantic import BaseModel

from app.main import app
from app.models import AuthorType, Message, Ticket, TicketCategory, TicketStatus
from app.rag.billing_reply import BillingEvidence, BillingPeriod, ConfirmedUpgrade
from app.support_bus import bus, consumer, worker
from app.support_bus.contract import contract_errors, load_contract
from app.support_bus.events import ticket_updated_payload
from app.support_bus.ticket_publish import _ticket_event

FIXTURES = Path(__file__).parent / "fixtures" / "support-events"


def _load(kind: str) -> list[tuple[str, dict]]:
    return [
        (path.name, json.loads(path.read_text(encoding="utf-8")))
        for path in sorted((FIXTURES / kind).glob("*.json"))
    ]


def _fixture(name: str) -> dict:
    return json.loads((FIXTURES / "valid" / name).read_text(encoding="utf-8"))


def test_fixtures_cover_every_event_type() -> None:
    names = [name for name, _ in _load("valid")]
    for prefix in (
        "command-submitted",
        "account-snapshot-updated",
        "ask-completed",
        "ticket-updated",
    ):
        assert any(name.startswith(prefix) for name in names), prefix
    assert _load("invalid")


@pytest.mark.parametrize(("name", "event"), _load("valid"))
def test_accepts_valid_fixture_exactly_as_written(name: str, event: dict) -> None:
    assert contract_errors(event, strict=True) == []


@pytest.mark.parametrize(("name", "event"), _load("invalid"))
def test_rejects_invalid_fixture(name: str, event: dict) -> None:
    assert contract_errors(event) != []


def test_unknown_field_is_tolerated_at_runtime_but_not_in_strict_mode() -> None:
    event = {**_fixture("account-snapshot-updated.json"), "new_field": 1}
    assert contract_errors(event) == []
    assert contract_errors(event, strict=True) == [
        "/ Additional properties are not allowed ('new_field' was unexpected)"
    ]


def test_ticket_updated_from_postgres_matches_the_contract() -> None:
    created = datetime(2026, 12, 18, 2, 0, tzinfo=UTC)
    ticket = Ticket(
        id=uuid.uuid4(),
        user_id="uid-learner-1",
        user_email="learner@example.com",
        category=TicketCategory.billing,
        status=TicketStatus.closed,
        title="Overage after upgrade",
        url=None,
        created_at=created,
        closed_at=created,
        closed_by="uid-staff-1",
        write_id="1765958500000-c9d0e1f2",
    )
    ticket.messages = [
        Message(
            id=uuid.uuid4(),
            author_type=AuthorType.staff,
            author_id="uid-staff-1",
            body="The overage was from usage before your upgrade.",
            created_at=created,
        )
    ]
    assert (
        contract_errors(ticket_updated_payload(_ticket_event(ticket)), strict=True)
        == []
    )


def test_ask_completed_from_the_worker_matches_the_contract(monkeypatch) -> None:
    monkeypatch.setattr(
        worker,
        "run_how_it_works",
        lambda query, user_id, **_kwargs: {
            "enough_context": True,
            "answer": "Each generation spends credits.",
            "citations": ["Credits and usage"],
            "no_answer_reason": None,
        },
    )
    monkeypatch.setattr(worker, "persist_ask_run_from_result", lambda *args: None)
    monkeypatch.setattr(worker, "append_ask_message", lambda **_kwargs: {"id": "m1"})
    monkeypatch.setattr(worker, "get_rag_run_for_user", lambda *_args: None)
    monkeypatch.setattr(
        worker,
        "list_ask_messages",
        lambda *_args: _fixture("ask-completed.json")["messages"],
    )

    event = worker.handle_command(_fixture("command-submitted.ask.json"))

    assert event is not None
    assert contract_errors(event, strict=True) == []


@pytest.mark.parametrize(
    ("model", "definition"),
    [
        (BillingEvidence, "billingEvidence"),
        (BillingPeriod, "billingPeriod"),
        (ConfirmedUpgrade, "confirmedUpgrade"),
    ],
)
def test_billing_evidence_models_read_the_contract_fields(
    model: type[BaseModel], definition: str
) -> None:
    schema = load_contract()["$defs"][definition]
    assert set(model.model_fields) == set(schema["properties"])
    assert {
        name for name, field in model.model_fields.items() if field.is_required()
    } == set(schema["required"])


@pytest.mark.parametrize(
    "name",
    [
        "command-submitted.billing-ticket.json",
        "command-submitted.billing-ticket-evidence-unavailable.json",
    ],
)
def test_billing_evidence_models_accept_the_contract_fixtures(name: str) -> None:
    BillingEvidence.model_validate(_fixture(name)["billing_evidence"])


def _push(event: dict):
    data = base64.b64encode(json.dumps(event).encode()).decode()
    return TestClient(app).post("/pubsub/push", json={"message": {"data": data}})


@pytest.mark.parametrize(
    "name", ["command-submitted.ask.json", "account-snapshot-updated.json"]
)
def test_push_handles_a_conforming_event(monkeypatch, name: str) -> None:
    handled = []
    monkeypatch.setattr(consumer.settings, "support_events_backend", "memory")
    monkeypatch.setattr(consumer, "handle_support_event", handled.append)
    event = _fixture(name)

    assert _push(event).status_code == 204
    assert handled == [event]


@pytest.mark.parametrize(
    "name",
    [
        "command-submitted.unknown-command-type.json",
        "command-submitted.negative-overage-credits.json",
        "account-snapshot-updated.bad-period-key.json",
    ],
)
def test_push_rejects_a_violating_event_for_dead_lettering(
    monkeypatch, name: str
) -> None:
    handled = []
    monkeypatch.setattr(consumer.settings, "support_events_backend", "memory")
    monkeypatch.setattr(consumer, "handle_support_event", handled.append)
    event = json.loads((FIXTURES / "invalid" / name).read_text(encoding="utf-8"))

    assert _push(event).status_code == 400
    assert handled == []


def test_push_ignores_events_it_does_not_consume(monkeypatch) -> None:
    handled = []
    monkeypatch.setattr(consumer.settings, "support_events_backend", "memory")
    monkeypatch.setattr(consumer, "handle_support_event", handled.append)

    assert _push(_fixture("ticket-updated.json")).status_code == 204
    assert handled == []


def test_publishing_a_violating_event_logs_and_still_publishes(
    monkeypatch, caplog
) -> None:
    monkeypatch.setattr(bus.settings, "support_events_backend", "memory")
    bus.reset_memory()
    event = {**_fixture("ticket-updated.json"), "status": "pending"}

    assert bus.publish_event(event)
    assert [message["payload"] for message in bus.memory_messages()] == [event]
    assert "violates the support event contract" in caplog.text
