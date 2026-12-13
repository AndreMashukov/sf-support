import base64
import json
from copy import deepcopy

import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.rag import billing_reply
from app.support_bus import consumer, worker

TITLE = "Plan changes and pay-as-you-go"
POLICY = "Pay-as-you-go usage accrued before an upgrade is billed separately."
QUESTION = (
    "I upgraded from Standard to Pro. Why are 9,999 overage credits and $99.99 "
    "still showing? Was I charged?"
)
DECEMBER = {
    "period_key": "2026-12",
    "included_allowance": 8000,
    "included_credits_used": 2000,
    "included_credits_remaining": 6000,
    "overage_credits": 2596,
    "accrued_cents": 6490,
    "collected_cents": 0,
    "collection_status": "outstanding",
    "upgrade": {
        "from_plan": "Standard",
        "to_plan": "Pro",
        "effective_at": "2026-12-13T04:38:45.000Z",
        "pre_upgrade_overage_credits": 2596,
        "pre_upgrade_overage_cents": 6490,
    },
}


@pytest.fixture
def evidence(monkeypatch):
    monkeypatch.setattr(billing_reply, "get_account_snapshot", lambda _: None)
    monkeypatch.setattr(billing_reply, "_published_policy", lambda: (TITLE, POLICY))
    return {
        "v": 1,
        "status": "available",
        "as_of": "2026-12-13T04:40:00.000Z",
        "current_period_key": "2026-12",
        "periods": [deepcopy(DECEMBER)],
    }


def draft(question, evidence):
    return billing_reply.prepare_billing_reply(
        query=question, user_id="fixture", ticket_id="ticket", billing_evidence=evidence
    )


def test_billing_ticket_creates_only_a_staff_draft_and_ignores_customer_amounts(
    monkeypatch, evidence
):
    saved_tickets = {}
    saved_drafts = []

    def persist(**kwargs):
        return saved_tickets.setdefault(kwargs["ticket_id"], kwargs) is kwargs

    def fail_model(**_kwargs):
        pytest.fail("Billing ticket reached the model path")

    monkeypatch.setattr(worker, "persist_ticket", persist)
    monkeypatch.setattr(worker, "ticket_copilot_already_ran", lambda _: False)
    monkeypatch.setattr(
        worker, "save_ticket_copilot", lambda **kw: saved_drafts.append(kw)
    )
    monkeypatch.setattr(worker, "run_ticket_copilot", fail_model)
    monkeypatch.setattr(worker, "publish_event", fail_model)
    command = {
        "event_type": "command.submitted",
        "type": "CreateTicket",
        "command_id": "11111111-1111-4111-8111-111111111111",
        "user_id": "fixture",
        "billing_evidence": evidence,
        "payload": {"category": "billing", "query": QUESTION},
    }

    assert worker.handle_support_event(command) is None
    assert worker.handle_support_event(command) is None
    assert len(saved_drafts) == 1
    ticket = next(iter(saved_tickets.values()))
    assert [message["author_type"] for message in ticket["messages"]] == ["user"]
    staff = saved_drafts[0]
    assert staff["suggested_citations"] == [TITLE]
    assert staff["staff_context"]["billing_evidence"]["current_period_key"] == "2026-12"
    content = staff["suggested_reply"]
    assert "Standard to Pro" in content
    assert "2,596 pay-as-you-go credits" in content
    assert "$64.90" in content and "pending" in content
    assert "6,000 included credits remaining" in content
    assert "9,999" not in content and "$99.99" not in content


@pytest.mark.parametrize(
    ("state", "paid", "expected"),
    [
        ("collected", 6490, "$64.90 collected"),
        ("in_progress", 0, "collection in progress"),
        ("outstanding", 1000, "$54.90 in pay-as-you-go charges"),
    ],
)
def test_january_ticket_makes_december_collection_status_explicit(
    evidence, state, paid, expected
):
    evidence.update(as_of="2027-01-02T04:00:00Z", current_period_key="2027-01")
    evidence["periods"] = [
        {
            **DECEMBER,
            "included_credits_remaining": None,
            "collected_cents": paid,
            "collection_status": state,
        }
    ]
    result = draft("Was last month's pay-as-you-go charge paid?", evidence)
    content = result["suggested_reply"]
    assert expected in content
    assert "For 2026-12" in content and "2027-01-02 04:00 UTC" in content
    assert "6,000" not in content


@pytest.mark.parametrize(
    ("payment", "paid", "expected"),
    [
        ("collected", 6490, "$64.90 collected"),
        ("in_progress", 0, "collection in progress"),
        ("outstanding", 0, "collection pending"),
    ],
)
def test_undated_charge_uses_the_previous_month_after_rollover(
    evidence, payment, paid, expected
):
    evidence.update(as_of="2027-01-02T04:00:00Z", current_period_key="2027-01")
    evidence["periods"] = [
        {
            **DECEMBER,
            "period_key": "2027-01",
            "included_credits_used": 0,
            "overage_credits": 0,
            "accrued_cents": 0,
            "collection_status": "none",
            "upgrade": None,
        },
        {
            **DECEMBER,
            "included_credits_remaining": None,
            "collected_cents": paid,
            "collection_status": payment,
        },
    ]
    content = draft("Why was I charged for pay-as-you-go?", evidence)["suggested_reply"]
    assert expected in content
    assert "For 2026-12" in content
    assert "no pay-as-you-go charge" not in content
    current = draft("What is my pay-as-you-go charge this month?", evidence)
    assert "For 2027-01" in current["suggested_reply"]


@pytest.mark.parametrize(
    ("month_name", "captured_at", "current", "requested"),
    [
        ("Nov", "2026-12-13T04:40:00Z", "2026-12", "2026-11"),
        ("Nov. 2026", "2026-12-13T04:40:00Z", "2026-12", "2026-11"),
        ("Sep", "2026-10-13T04:40:00Z", "2026-10", "2026-09"),
        ("Sept", "2026-10-13T04:40:00Z", "2026-10", "2026-09"),
        ("May", "2026-06-13T04:40:00Z", "2026-06", "2026-05"),
    ],
)
def test_named_usage_month_accepts_abbreviations(
    evidence, month_name, captured_at, current, requested
):
    evidence.update(as_of=captured_at, current_period_key=current)
    evidence["periods"] = [{**DECEMBER, "period_key": requested, "upgrade": None}]
    assert (
        f"For {requested}"
        in draft(f"{month_name} overage?", evidence)["suggested_reply"]
    )


def test_may_as_a_verb_does_not_select_a_usage_month(evidence):
    result = draft("May I ask why I was charged for pay-as-you-go?", evidence)
    assert "For 2026-12" in result["suggested_reply"]


def test_missing_and_older_evidence_produce_only_policy_and_staff_review(evidence):
    for query, data in [
        (QUESTION, None),
        ("Was my October overage charged?", evidence),
    ]:
        result = draft(query, data)
        assert result["suggested_reply"] == POLICY
        assert result["staff_context"]["billing_review"]


def test_unverified_plan_change_and_unpublished_help(evidence, monkeypatch):
    result = draft("I upgraded from Plus to Pro. What about the overage?", evidence)
    assert "Your upgrade from" not in result["suggested_reply"]
    assert result["staff_context"]["billing_review"]
    monkeypatch.setattr(billing_reply, "_published_policy", lambda: None)
    result = draft(QUESTION, evidence)
    assert result["suggested_reply"] is None
    assert result["staff_context"]["billing_evidence"]


def test_pubsub_ingress_requires_the_configured_push_identity(monkeypatch, evidence):
    monkeypatch.setattr(consumer.settings, "support_events_backend", " PubSub ")
    monkeypatch.setattr(consumer.settings, "gcp_project_id", " ")
    monkeypatch.setattr(consumer.settings, "firebase_project_id", "fixture-project")
    monkeypatch.setattr(consumer.settings, "support_push_audience", "fixture-audience")
    commands = []
    monkeypatch.setattr(consumer, "handle_support_event", commands.append)

    def verify(token, _request, *, audience):
        assert audience == "fixture-audience"
        service = "sfs-bus-push" if token == "trusted" else "other"
        return {
            "email": f"{service}@fixture-project.iam.gserviceaccount.com",
            "email_verified": True,
        }

    monkeypatch.setattr(consumer, "verify_oauth2_token", verify)
    event = {
        "event_type": "command.submitted",
        "type": "CreateTicket",
        "command_id": "fixture",
        "billing_evidence": evidence,
    }
    data = base64.b64encode(json.dumps(event).encode()).decode()
    client = TestClient(app)

    def push(headers=None):
        return client.post(
            "/pubsub/push", headers=headers, json={"message": {"data": data}}
        )

    assert push().status_code == 403
    assert push({"Authorization": "Bearer unrelated"}).status_code == 403
    assert commands == []
    assert push({"Authorization": "Bearer trusted"}).status_code == 204
    assert commands == [event]


@pytest.mark.parametrize(
    ("project", "audience", "error"),
    [
        ("", "fixture-audience", "GCP_PROJECT_ID or FIREBASE_PROJECT_ID"),
        ("fixture-project", "", "SUPPORT_PUSH_AUDIENCE"),
    ],
)
def test_pubsub_startup_rejects_incomplete_configuration(
    monkeypatch, project, audience, error
):
    monkeypatch.setattr(consumer.settings, "support_events_backend", "pubsub")
    monkeypatch.setattr(consumer.settings, "gcp_project_id", "")
    monkeypatch.setattr(consumer.settings, "firebase_project_id", project)
    monkeypatch.setattr(consumer.settings, "support_push_audience", audience)
    with pytest.raises(RuntimeError, match=error), TestClient(app):
        pytest.fail("The application started with incomplete Pub/Sub settings")
