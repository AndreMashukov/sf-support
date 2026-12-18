import json
import os
from uuid import uuid4

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.models import Message, Ticket
from app.rag import ticket_triage
from app.rag.ticket_triage import TicketTriage, clean_title, parse_triage
from app.support_bus import postgres_copy, ticket_publish, worker

TICKET_ID = "cccccccc-cccc-4ccc-8ccc-cccccccccccc"
BILLING_QUERY = (
    "I was charged twice for my December credits, can you check what happened "
    "with my card payment?"
)


class FakeResponse:
    def __init__(self, content: str) -> None:
        self.content = content


def fake_model(answer: dict, seen: list):
    class FakeModel:
        def invoke(self, messages):
            seen.append(messages)
            return FakeResponse(json.dumps(answer))

    def build(**kwargs):
        seen.append(kwargs)
        return FakeModel()

    return build


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ('"Charged twice for December credits."', "Charged twice for December credits"),
        ("  quiz   won't\nload after upload!  ", "Quiz won't load after upload"),
        ("**Charged twice**", "Charged twice"),
        ("Refund for jane@example.com", None),
        ("Card 4242 4242 4242 4242 charged twice", None),
        ("See https://example.com/x", None),
        ("", None),
        (None, None),
    ],
)
def test_clean_title(raw, expected):
    assert clean_title(raw, BILLING_QUERY) == expected


def test_clean_title_cuts_long_titles_at_a_word():
    raw = "Charged twice for December credits after upgrading the plan " * 3
    title = clean_title(raw, raw)
    assert title is not None
    assert len(title) <= ticket_triage.TITLE_MAX_CHARS
    assert raw.startswith(title)
    assert not title.endswith(" ")


def test_title_longer_than_the_report_keeps_the_users_words():
    assert clean_title("Charged twice for December credits", "Charged twice") is None


def test_parse_triage_rejects_values_outside_the_schema():
    assert parse_triage(None, BILLING_QUERY) is None
    assert (
        parse_triage(
            {
                "category": "how_it_works",
                "confidence": "high",
                "title": "",
                "reason": "",
            },
            BILLING_QUERY,
        )
        is None
    )
    assert (
        parse_triage(
            {"category": "billing", "confidence": "sure", "title": "", "reason": ""},
            BILLING_QUERY,
        )
        is None
    )


def test_triage_sends_only_the_report_and_page_path(monkeypatch):
    seen: list = []
    answer = {
        "category": "billing",
        "confidence": "high",
        "title": "Charged twice for December credits",
        "reason": "The user reports a duplicate card charge.",
    }
    monkeypatch.setattr(ticket_triage.rag_chat, "chat_configured", lambda: True)
    monkeypatch.setattr(ticket_triage.rag_chat, "_chat_model", fake_model(answer, seen))

    triage = ticket_triage.triage_ticket(
        query=BILLING_QUERY,
        url="https://app.example/settings/billing?token=secret#x",
    )

    assert triage == TicketTriage(
        category="billing",
        confidence="high",
        title="Charged twice for December credits",
        reason="The user reports a duplicate card charge.",
    )
    options, messages = seen
    assert options["timeout"] == ticket_triage.TRIAGE_TIMEOUT_SECONDS
    assert options["response_format"]["json_schema"]["strict"] is True
    prompt = messages[1].content
    assert BILLING_QUERY in prompt
    assert "/settings/billing" in prompt
    assert "secret" not in prompt


def test_triage_is_skipped_without_a_model_and_survives_errors(monkeypatch):
    monkeypatch.setattr(ticket_triage.rag_chat, "chat_configured", lambda: False)
    assert ticket_triage.triage_ticket(query=BILLING_QUERY) is None

    def broken(**_kwargs):
        raise TimeoutError("model timed out")

    monkeypatch.setattr(ticket_triage.rag_chat, "chat_configured", lambda: True)
    monkeypatch.setattr(ticket_triage.rag_chat, "_chat_model", broken)
    assert ticket_triage.triage_ticket(query=BILLING_QUERY) is None


@pytest.mark.parametrize(
    ("switch", "confidence", "expected"),
    [
        (False, "high", "bug"),
        (True, "low", "bug"),
        (True, "high", "billing"),
    ],
)
def test_draft_category(monkeypatch, switch, confidence, expected):
    monkeypatch.setattr(ticket_triage.settings, "ticket_triage_switches_draft", switch)
    triage = TicketTriage("billing", confidence, None, "")
    assert ticket_triage.draft_category("bug", triage) == expected
    assert ticket_triage.draft_category("bug", None) == "bug"


EVIDENCE = {
    "v": 1,
    "status": "available",
    "as_of": "2026-12-13T04:40:00.000Z",
    "current_period_key": "2026-12",
    "periods": [
        {
            "period_key": "2026-12",
            "included_allowance": 8000,
            "included_credits_used": 2000,
            "included_credits_remaining": 6000,
            "overage_credits": 2596,
            "accrued_cents": 6490,
            "collected_cents": 0,
            "collection_status": "outstanding",
            "upgrade": None,
        }
    ],
}


@pytest.fixture
def create_ticket(monkeypatch):
    calls: dict = {"titles": [], "drafts": [], "saved": []}

    monkeypatch.setattr(worker, "persist_ticket", lambda **_kwargs: True)
    monkeypatch.setattr(worker, "ticket_copilot_already_ran", lambda _id: False)
    monkeypatch.setattr(
        worker, "save_ticket_title", lambda **kwargs: calls["titles"].append(kwargs)
    )
    monkeypatch.setattr(
        worker, "save_ticket_copilot", lambda **kwargs: calls["saved"].append(kwargs)
    )

    def bug_draft(*, query, user_id, ticket_id):
        calls["drafts"].append("bug")
        return {"staff_context": {"ticket_id": ticket_id}, "suggested_reply": "Bug"}

    def billing_draft(*, query, user_id, ticket_id, billing_evidence):
        calls["drafts"].append("billing")
        return {
            "staff_context": {"billing_evidence": billing_evidence},
            "suggested_reply": "Billing",
        }

    monkeypatch.setattr(worker, "run_ticket_copilot", bug_draft)
    monkeypatch.setattr(worker, "prepare_billing_reply", billing_draft)

    def run(triage: TicketTriage | None) -> dict:
        monkeypatch.setattr(worker, "triage_ticket", lambda **_kwargs: triage)
        worker.handle_command(
            {
                "type": "CreateTicket",
                "command_id": TICKET_ID,
                "user_id": "u1",
                "user_email": "u@x.y",
                "billing_evidence": EVIDENCE,
                "payload": {"category": "bug", "query": BILLING_QUERY},
            }
        )
        return calls

    return run


BILLING_TRIAGE = TicketTriage(
    category="billing",
    confidence="high",
    title="Charged twice for December credits",
    reason="Duplicate card charge.",
)


def test_mislabelled_ticket_is_titled_and_flagged_without_switching(create_ticket):
    calls = create_ticket(BILLING_TRIAGE)

    assert calls["titles"] == [
        {
            "ticket_id": TICKET_ID,
            "title": "Charged twice for December credits",
            "expected_title": BILLING_QUERY,
        }
    ]
    assert calls["drafts"] == ["bug"]
    context = calls["saved"][0]["staff_context"]
    assert context["billing_evidence"]["periods"][0]["accrued_cents"] == 6490
    triage = context["triage"]
    assert triage == {
        "category": "billing",
        "confidence": "high",
        "title": "Charged twice for December credits",
        "reason": "Duplicate card charge.",
        "user_category": "bug",
        "draft_category": "bug",
    }


def test_switch_drafts_the_billing_letter_with_the_tickets_evidence(
    monkeypatch, create_ticket
):
    monkeypatch.setattr(ticket_triage.settings, "ticket_triage_switches_draft", True)
    calls = create_ticket(BILLING_TRIAGE)

    assert calls["drafts"] == ["billing"]
    context = calls["saved"][0]["staff_context"]
    assert context["billing_evidence"] == EVIDENCE
    assert context["triage"]["draft_category"] == "billing"


def test_failed_triage_keeps_the_ticket_as_filed(create_ticket):
    calls = create_ticket(None)

    assert calls["titles"] == []
    assert calls["drafts"] == ["bug"]
    assert calls["saved"][0]["staff_context"]["triage"] is None
    assert "billing_evidence" not in calls["saved"][0]["staff_context"]


def test_untitled_triage_keeps_the_users_words(create_ticket):
    calls = create_ticket(
        TicketTriage(category="bug", confidence="high", title=None, reason="")
    )

    assert calls["titles"] == []
    assert calls["saved"][0]["staff_context"]["triage"]["category"] == "bug"


def test_triage_title_and_flag_reach_postgres_and_the_staff_queue(monkeypatch):
    database_url = os.environ.get("TICKET_CLOSURE_TEST_DATABASE_URL")
    if not database_url:
        pytest.skip("Set TICKET_CLOSURE_TEST_DATABASE_URL to an isolated Postgres DB")
    engine = create_engine(database_url)
    Ticket.__table__.create(engine, checkfirst=True)
    Message.__table__.create(engine, checkfirst=True)
    session = sessionmaker(bind=engine)
    monkeypatch.setattr(postgres_copy, "SessionLocal", session)
    monkeypatch.setattr(ticket_publish, "SessionLocal", session)
    monkeypatch.setattr(worker, "triage_ticket", lambda **_kwargs: BILLING_TRIAGE)
    monkeypatch.setattr(
        worker,
        "run_ticket_copilot",
        lambda **kwargs: {
            "staff_context": {"ticket_id": kwargs["ticket_id"]},
            "suggested_reply": "Draft",
        },
    )
    creation_write_ids: list[str] = []
    persist = postgres_copy.persist_ticket

    def persist_and_record(**kwargs):
        creation_write_ids.append(kwargs["write_id"])
        return persist(**kwargs)

    monkeypatch.setattr(worker, "persist_ticket", persist_and_record)
    ticket_id = uuid4()
    try:
        worker.handle_command(
            {
                "type": "CreateTicket",
                "command_id": str(ticket_id),
                "user_id": "user-1",
                "user_email": "user-1@example.test",
                "payload": {"category": "bug", "query": BILLING_QUERY},
            }
        )
        event = ticket_publish.load_ticket_event(str(ticket_id))
        assert event["title"] == "Charged twice for December credits"
        assert event["category"] == "bug"
        assert event["write_id"] not in ("", creation_write_ids[0])

        # A second triage never overwrites a title that already changed.
        assert not postgres_copy.save_ticket_title(
            ticket_id=str(ticket_id), title="Other", expected_title=BILLING_QUERY
        )
        listed = next(
            item
            for item in postgres_copy.list_staff_tickets(limit=200)
            if item["id"] == str(ticket_id)
        )
        assert listed["triage"] == {"category": "billing", "confidence": "high"}
        staff = postgres_copy.get_ticket_for_staff(str(ticket_id))
        assert staff["staff_context"]["triage"]["user_category"] == "bug"
    finally:
        with session() as db:
            db.query(Message).filter(Message.ticket_id == ticket_id).delete()
            db.query(Ticket).filter(Ticket.id == ticket_id).delete()
            db.commit()
