import json
import os
import uuid
from datetime import UTC, datetime

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.main import app
from app.models import (
    AuthorType,
    Message,
    Ticket,
    TicketCategory,
    TicketEvaluation,
    TicketStatus,
)
from app.rag.hybrid import RetrievedChunk
from app.settings import settings
from app.support_bus import cdc
from app.support_eval import raven, store
from app.support_eval.questions import QUESTIONS, questions_for_pages
from app.support_eval.raven import (
    Decisions,
    EvaluationError,
    clean_quote,
    parse_decisions,
    request_decisions,
)
from app.support_eval.trajectory import build_trajectory, mask_text, url_path

client = TestClient(app)

RECORD = {
    "id": "t1",
    "user_id": "user-1",
    "category": "bug",
    "status": "closed",
    "url_path": "/quizzes/abc",
    "closed_at": "2026-12-18T10:00:00+00:00",
    "closed_by": "staff-1",
    "staff_context": {
        "ticket_id": "t1",
        "triage": {
            "category": "billing",
            "confidence": "high",
            "title": "Charged twice this month",
            "reason": "Mentions a double charge.",
            "user_category": "bug",
        },
        "snapshot": {
            "subscription_status": "active",
            "usage_limits_setup_id": "setup-secret-7f3k",
            "included_credits": 8000,
        },
        "billing_evidence": {"status": "available", "periods": []},
        "article_titles": ["Billing basics"],
        "no_draft_reason": None,
        "langsmith_run_id": "run-123",
    },
    "suggested_reply": "Sorry about the double charge.",
    "messages": [
        {"author": "user", "body": "I was charged twice, mail me at a@b.co"},
        {"author": "staff", "body": "We refunded one charge."},
        {"author": "user", "body": "Thanks!"},
    ],
}


def _labels_by_role(trajectory):
    return list(zip(trajectory.labels, trajectory.messages, strict=True))


def test_mask_text_hides_emails_cards_and_url_queries() -> None:
    text = (
        "Mail me at jo.doe+x@example.com, card 4111 1111 1111 1111, "
        "see https://app.test/billing?session=abc#top please"
    )
    masked = mask_text(text)
    assert "example.com" not in masked
    assert "4111" not in masked
    assert "session=abc" not in masked
    assert "https://app.test/billing please" in masked
    assert "[email]" in masked and "[number]" in masked


def test_mask_text_hides_record_ids_in_text() -> None:
    masked = mask_text("usage limits setup: PpeHYjdX7dCkbDBi4oHD, quiz page")
    assert masked == "usage limits setup: [id], quiz page"
    assert mask_text("internationalization 2026-12-18") == (
        "internationalization 2026-12-18"
    )


def test_mask_text_keeps_amounts_and_cuts_long_text() -> None:
    assert mask_text("I paid $12.50 for 3,000 credits") == (
        "I paid $12.50 for 3,000 credits"
    )
    assert mask_text("x" * 5000).endswith(" [cut]")


def test_url_path_drops_host_and_query() -> None:
    assert url_path("https://app.test/quizzes/1?token=x#a") == "/quizzes/1"
    assert url_path("https://app.test") == "/"
    assert url_path(None) is None


def test_trajectory_orders_steps_and_labels_every_message() -> None:
    trajectory = build_trajectory(RECORD)
    assert trajectory.labels == [
        "ticket",
        "user message 1",
        "triage call",
        "triage",
        "account snapshot call",
        "account snapshot",
        "billing evidence call",
        "billing evidence",
        "suggested reply call",
        "suggested reply",
        "staff reply 1",
        "user message 2",
        "close call",
        "close",
    ]
    roles = [message["role"] for message in trajectory.messages]
    assert roles[:4] == ["system", "user", "assistant", "tool"]
    assert trajectory.messages[10]["content"] == "Staff reply: We refunded one charge."
    # Every tool result answers the call right before it.
    for index, message in enumerate(trajectory.messages):
        if message["role"] == "tool":
            call = trajectory.messages[index - 1]["tool_calls"][0]
            assert call["id"] == message["tool_call_id"]
            assert call["type"] == "function"


def test_trajectory_leaves_out_ids_and_emails() -> None:
    sent = json.dumps(build_trajectory(RECORD).messages)
    assert "setup-secret-7f3k" not in sent
    assert "run-123" not in sent
    assert "user-1" not in sent
    assert "a@b.co" not in sent
    assert "Charged twice this month" in sent
    assert "Sorry about the double charge." in sent
    trajectory = build_trajectory(RECORD)
    snapshot = trajectory.messages[trajectory.labels.index("account snapshot")]
    assert json.loads(snapshot["content"]) == {
        "subscription_status": "active",
        "included_credits": 8000,
    }


def test_trajectory_marks_who_closed_the_ticket() -> None:
    by_user = build_trajectory({**RECORD, "closed_by": "user-1"})
    assert json.loads(by_user.messages[-1]["content"])["closed_by"] == "user"
    by_staff = build_trajectory(RECORD)
    assert json.loads(by_staff.messages[-1]["content"])["closed_by"] == "staff"


def test_trajectory_without_context_still_has_every_step() -> None:
    trajectory = build_trajectory(
        {
            "category": "bug",
            "status": "open",
            "staff_context": None,
            "suggested_reply": None,
            "messages": [{"author": "user", "body": "It broke"}],
        }
    )
    assert "billing evidence" not in trajectory.labels
    assert "close" not in trajectory.labels
    assert trajectory.labels[-1] == "suggested reply"


def test_help_messages_before_the_report_stay_first() -> None:
    trajectory = build_trajectory(
        {
            **RECORD,
            "messages": [
                {"author": "system", "body": "Try the reset button."},
                {"author": "user", "body": "That did not work."},
            ],
        }
    )
    assert trajectory.labels[1:3] == ["help assistant 1", "user message 1"]


def test_questions_fit_raven_limits() -> None:
    assert QUESTIONS
    for question in QUESTIONS.values():
        assert question["type"] == "choice"
        assert 2 <= len(question["criteria"]) <= 16
        # 500 tokens per question; four characters per token is generous.
        assert len(json.dumps(question)) < 1600


def _body(answers, usage=None):
    return {"answers": answers, "usage": usage or {"input_tokens": 812}}


def test_parse_decisions_maps_evidence_to_messages() -> None:
    trajectory = build_trajectory(RECORD)
    decisions = parse_decisions(
        _body(
            {
                "resolved": {
                    "choice": "resolved",
                    "confidence": 0.91,
                    "probabilities": {"resolved": 0.91, "unclear": 0.09},
                    "evidence": [
                        {
                            "text": "We refunded one charge.",
                            "score": 0.8,
                            "sources": [{"path": [10, "content"]}],
                        },
                        {
                            "text": "out of range",
                            "score": 0.9,
                            "sources": [{"path": [99, "content"]}],
                        },
                        {"text": "no source", "score": 0.95},
                    ],
                },
                "title_quality": {"choice": "made_up_option", "confidence": 0.5},
            }
        ),
        trajectory,
        QUESTIONS,
    )
    assert decisions.input_tokens == 812
    assert set(decisions.answers) == {"resolved"}
    answer = decisions.answers["resolved"]
    assert answer["choice"] == "resolved"
    assert answer["confidence"] == 0.91
    assert answer["probabilities"] == {"resolved": 0.91, "unclear": 0.09}
    assert answer["evidence"] == [
        {"text": "We refunded one charge.", "score": 0.8, "sources": ["staff reply 1"]}
    ]


def test_quotes_lose_speaker_and_tool_prefixes() -> None:
    assert clean_quote("USER: [Eval] Shuffle works now") == "[Eval] Shuffle works now"
    assert clean_quote("AGENT: Staff reply: We fixed it.") == "We fixed it."
    assert clean_quote('RESULT draft_reply: {"a": 1}') == '{"a": 1}'
    assert clean_quote("CALL close_ticket() RESULT close_ticket: {}") == "{}"
    assert clean_quote("Plain quote") == "Plain quote"


def test_trajectory_includes_the_help_search_before_the_draft() -> None:
    trajectory = build_trajectory(
        {
            **RECORD,
            "help_search": {
                "source": "knowledge base search at evaluation time",
                "excerpts": [{"article_title": "Flashcards", "text": "Shuffle..."}],
            },
        }
    )
    index = trajectory.labels.index("help search")
    assert trajectory.labels[index + 1] == "suggested reply call"
    assert json.loads(trajectory.messages[index]["content"])["excerpts"] == [
        {"article_title": "Flashcards", "text": "Shuffle..."}
    ]


def test_help_search_uses_the_first_user_message(monkeypatch) -> None:
    queries = []

    def search(query, limit):
        queries.append((query, limit))
        return [
            RetrievedChunk(
                text="x" * 2000, article_title="Flashcards", article_id="a", score=1.0
            )
        ]

    monkeypatch.setattr(store, "hybrid_search", search)
    result = store.help_search_for(RECORD)
    assert queries == [("I was charged twice, mail me at a@b.co", 5)]
    assert result["source"] == "knowledge base search at evaluation time"
    assert result["excerpts"][0]["article_title"] == "Flashcards"
    assert len(result["excerpts"][0]["text"]) == 1500


def test_help_search_falls_back_to_copilot_excerpts(monkeypatch) -> None:
    def broken(_query, limit):
        raise RuntimeError("no database")

    monkeypatch.setattr(store, "hybrid_search", broken)
    record = {
        **RECORD,
        "staff_context": {
            "snippets": [
                {"chunk_id": "c1", "article_title": "Billing", "text": "Plans"}
            ]
        },
    }
    result = store.help_search_for(record)
    assert result == {
        "source": "copilot search at ticket creation",
        "excerpts": [{"article_title": "Billing", "text": "Plans"}],
    }


def test_every_question_has_a_page_title() -> None:
    pages = questions_for_pages()
    assert {item["id"] for item in pages} == set(QUESTIONS)
    for item in pages:
        names = {option["name"] for option in item["options"]}
        assert set(item["flag"]) <= names


def test_evaluation_pages_render() -> None:
    for path in ["/staff/evaluations", f"/staff/evaluations/{uuid.uuid4()}"]:
        response = client.get(path)
        assert response.status_code == 200
        assert 'id="evaluation-questions"' in response.text
        assert 'href="/staff/evaluations"' in response.text


def test_parse_decisions_without_usable_answers_is_an_error() -> None:
    trajectory = build_trajectory(RECORD)
    with pytest.raises(EvaluationError):
        parse_decisions({"answers": {}}, trajectory, QUESTIONS)
    with pytest.raises(EvaluationError):
        parse_decisions({"error": "x"}, trajectory, QUESTIONS)


def test_request_decisions_posts_state_and_questions(monkeypatch) -> None:
    monkeypatch.setattr(settings, "openrouter_api_key", "sk-test")
    sent = {}

    def fake_post(url, *, headers, json, timeout):
        sent.update(url=url, headers=headers, json=json, timeout=timeout)
        return httpx.Response(
            200,
            json=_body({"resolved": {"choice": "unclear", "confidence": 0.6}}),
            request=httpx.Request("POST", url),
        )

    monkeypatch.setattr(raven.httpx, "post", fake_post)
    trajectory = build_trajectory(RECORD)
    questions = {"resolved": QUESTIONS["resolved"]}
    decisions = request_decisions(trajectory, questions)
    assert sent["url"] == "https://openrouter.ai/api/v1/decisions"
    assert sent["headers"]["Authorization"] == "Bearer sk-test"
    assert sent["json"]["model"] == "langchain/raven-1"
    assert sent["json"]["state"] == trajectory.messages
    assert sent["json"]["questions"] == questions
    assert decisions.answers["resolved"]["choice"] == "unclear"


def test_request_decisions_batches_ten_questions_at_a_time(monkeypatch) -> None:
    monkeypatch.setattr(settings, "openrouter_api_key", "sk-test")
    batches = []

    def fake_post(url, *, headers, json, timeout):
        batches.append(list(json["questions"]))
        answers = {
            question_id: {"choice": next(iter(QUESTIONS[question_id]["criteria"]))}
            for question_id in json["questions"]
        }
        return httpx.Response(
            200,
            json=_body(answers, {"input_tokens": 100}),
            request=httpx.Request("POST", url),
        )

    monkeypatch.setattr(raven.httpx, "post", fake_post)
    decisions = request_decisions(build_trajectory(RECORD), QUESTIONS)
    assert len(QUESTIONS) > 10
    assert [len(batch) for batch in batches] == [10, len(QUESTIONS) - 10]
    assert sum(batches, []) == list(QUESTIONS)
    assert set(decisions.answers) == set(QUESTIONS)
    assert decisions.input_tokens == 200


def test_request_decisions_reports_http_errors(monkeypatch) -> None:
    monkeypatch.setattr(settings, "openrouter_api_key", "sk-test")
    monkeypatch.setattr(
        raven.httpx,
        "post",
        lambda url, **_kwargs: httpx.Response(
            404, text="model not found", request=httpx.Request("POST", url)
        ),
    )
    with pytest.raises(EvaluationError, match="404"):
        request_decisions(build_trajectory(RECORD), QUESTIONS)


def test_request_decisions_needs_a_key(monkeypatch) -> None:
    monkeypatch.setattr(settings, "openrouter_api_key", "")
    with pytest.raises(EvaluationError, match="OPENROUTER_API_KEY"):
        request_decisions(build_trajectory(RECORD), QUESTIONS)


def test_newly_closed_skips_without_key_or_when_off(monkeypatch) -> None:
    lookup = []
    monkeypatch.setattr(
        store,
        "closed_tickets_without_evaluation",
        lambda ids: lookup.append(ids) or [],
    )
    monkeypatch.setattr(settings, "openrouter_api_key", "")
    assert store.evaluate_newly_closed(["t1"]) == []
    monkeypatch.setattr(settings, "openrouter_api_key", "sk-test")
    monkeypatch.setattr(settings, "ticket_evaluation_on_close", False)
    assert store.evaluate_newly_closed(["t1"]) == []
    assert lookup == []


def test_newly_closed_never_raises(monkeypatch) -> None:
    monkeypatch.setattr(settings, "openrouter_api_key", "sk-test")
    monkeypatch.setattr(settings, "ticket_evaluation_on_close", True)
    monkeypatch.setattr(
        store, "closed_tickets_without_evaluation", lambda ids: ["t1", "t2"]
    )

    def evaluate(ticket_id):
        if ticket_id == "t1":
            raise RuntimeError("database went away")
        return {"status": "done"}

    monkeypatch.setattr(store, "evaluate_ticket", evaluate)
    assert store.evaluate_newly_closed(["t1", "t2"]) == ["t2"]

    def broken_lookup(_ids):
        raise RuntimeError("no database")

    monkeypatch.setattr(store, "closed_tickets_without_evaluation", broken_lookup)
    assert store.evaluate_newly_closed(["t1"]) == []


def test_cdc_publishes_then_evaluates_and_survives_a_crash(monkeypatch) -> None:
    record = {
        "read_method": "postgres-cdc-wal",
        "table": "tickets",
        "change_type": "UPDATE",
        "payload": {"id": "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa"},
    }
    monkeypatch.setattr(
        cdc,
        "_download_gcs_object",
        lambda bucket, name: (json.dumps(record) + "\n").encode("utf-8"),
    )
    order = []
    monkeypatch.setattr(
        cdc,
        "publish_ticket_from_postgres",
        lambda ticket_id: order.append(("publish", ticket_id)) or "msg-1",
    )

    def crash(ticket_ids):
        order.append(("evaluate", ticket_ids))
        raise RuntimeError("evaluator down")

    monkeypatch.setattr(cdc, "evaluate_newly_closed", crash)
    response = client.post(
        "/__eventarc/publish",
        headers={"ce-type": "google.cloud.storage.object.v1.finalized"},
        content=json.dumps({"bucket": "b", "name": "support-cdc/x"}),
    )
    assert response.status_code == 204
    assert order == [
        ("publish", "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa"),
        ("evaluate", ["aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa"]),
    ]


def _staff(monkeypatch) -> dict:
    monkeypatch.setattr(
        "app.auth.verify_id_token",
        lambda _token: {"uid": "staff-1", "email": "s@example.test", "role": "admin"},
    )
    return {"Authorization": "Bearer fixture"}


def test_evaluate_endpoint_refuses_open_tickets(monkeypatch) -> None:
    headers = _staff(monkeypatch)
    monkeypatch.setattr(
        "app.api.routes.get_ticket_for_staff", lambda _id: {"status": "open"}
    )
    called = []
    monkeypatch.setattr(
        "app.api.routes.evaluate_ticket", lambda *a, **k: called.append(a)
    )
    response = client.post(f"/api/tickets/{uuid.uuid4()}/evaluate", headers=headers)
    assert response.status_code == 409
    assert called == []


def test_evaluate_endpoint_reruns_a_closed_ticket(monkeypatch) -> None:
    headers = _staff(monkeypatch)
    monkeypatch.setattr(
        "app.api.routes.get_ticket_for_staff", lambda _id: {"status": "closed"}
    )
    monkeypatch.setattr("app.api.routes.evaluation_configured", lambda: True)
    calls = []

    def evaluate(ticket_id, *, force=False):
        calls.append((ticket_id, force))
        return {"status": "done", "answers": {}}

    monkeypatch.setattr("app.api.routes.evaluate_ticket", evaluate)
    ticket_id = uuid.uuid4()
    response = client.post(f"/api/tickets/{ticket_id}/evaluate", headers=headers)
    assert response.status_code == 200
    assert calls == [(str(ticket_id), True)]


def test_evaluation_endpoints_are_staff_only(monkeypatch) -> None:
    monkeypatch.setattr(
        "app.auth.verify_id_token",
        lambda _token: {"uid": "user-1", "email": "u@example.test"},
    )
    headers = {"Authorization": "Bearer fixture"}
    for path in [f"/api/tickets/{uuid.uuid4()}/evaluate", "/api/evaluations/backfill"]:
        assert client.post(path, headers=headers).status_code == 403
    assert client.get("/api/evaluations", headers=headers).status_code == 403


@pytest.fixture
def evaluation_db(monkeypatch):
    database_url = os.environ.get("TICKET_CLOSURE_TEST_DATABASE_URL")
    if not database_url:
        pytest.skip("Set TICKET_CLOSURE_TEST_DATABASE_URL to an isolated Postgres DB")
    engine = create_engine(database_url)
    Ticket.__table__.create(engine, checkfirst=True)
    Message.__table__.create(engine, checkfirst=True)
    TicketEvaluation.__table__.create(engine, checkfirst=True)
    session = sessionmaker(bind=engine)
    monkeypatch.setattr(store, "SessionLocal", session)
    monkeypatch.setattr(store, "hybrid_search", lambda _query, limit: [])
    monkeypatch.setattr(settings, "openrouter_api_key", "sk-test")
    return session


def _closed_ticket(session, *, closed_by: str = "staff-1") -> str:
    ticket_id = uuid.uuid4()
    with session() as db:
        db.add(
            Ticket(
                id=ticket_id,
                user_id="user-1",
                user_email="user@example.test",
                category=TicketCategory.bug,
                status=TicketStatus.closed,
                title="Quiz will not load",
                url="https://app.test/quizzes/1?token=x",
                closed_at=datetime.now(UTC),
                closed_by=closed_by,
                staff_context={"article_titles": ["Quizzes"]},
                suggested_reply="Try reloading.",
            )
        )
        db.flush()
        db.add_all(
            [
                Message(
                    ticket_id=ticket_id,
                    author_type=AuthorType.user,
                    author_id="user-1",
                    body="The quiz will not load",
                    created_at=datetime(2026, 12, 18, 9, tzinfo=UTC),
                ),
                Message(
                    ticket_id=ticket_id,
                    author_type=AuthorType.staff,
                    author_id="staff-1",
                    body="Fixed now.",
                    created_at=datetime(2026, 12, 18, 9, 5, tzinfo=UTC),
                ),
            ]
        )
        db.commit()
    return str(ticket_id)


def test_evaluation_is_stored_once_and_replaced_on_force(
    evaluation_db, monkeypatch
) -> None:
    ticket_id = _closed_ticket(evaluation_db)
    seen = []

    def decide(trajectory, _questions):
        seen.append(trajectory)
        return Decisions(
            answers={"resolved": {"choice": "resolved", "evidence": []}},
            input_tokens=100 + len(seen),
        )

    monkeypatch.setattr(store, "request_decisions", decide)
    assert ticket_id in store.closed_tickets_without_evaluation([ticket_id])
    first = store.evaluate_ticket(ticket_id)
    assert first["status"] == "done"
    assert first["input_tokens"] == 101
    assert seen[0].labels[:2] == ["ticket", "user message 1"]
    assert "help search" in seen[0].labels
    assert "token=x" not in json.dumps(seen[0].messages)
    assert store.closed_tickets_without_evaluation([ticket_id]) == []

    again = store.evaluate_ticket(ticket_id)
    assert again["input_tokens"] == 101
    assert len(seen) == 1

    forced = store.evaluate_ticket(ticket_id, force=True)
    assert forced["input_tokens"] == 102
    assert forced["created_at"] > first["created_at"]
    exported = [
        item for item in store.list_evaluations() if item["ticket_id"] == ticket_id
    ]
    assert exported[0]["answers"] == {
        "resolved": {"choice": "resolved", "confidence": None}
    }


def test_failed_evaluation_is_retried(evaluation_db, monkeypatch) -> None:
    ticket_id = _closed_ticket(evaluation_db)

    def fail(_trajectory, _questions):
        raise EvaluationError("OpenRouter decisions failed (404): no access")

    monkeypatch.setattr(store, "request_decisions", fail)
    failed = store.evaluate_ticket(ticket_id)
    assert failed["status"] == "failed"
    assert "404" in failed["error"]
    assert ticket_id in store.closed_tickets_without_evaluation([ticket_id])

    monkeypatch.setattr(
        store,
        "request_decisions",
        lambda _t, _q: Decisions(
            answers={"resolved": {"choice": "resolved"}}, input_tokens=5
        ),
    )
    assert store.evaluate_newly_closed([ticket_id]) == [ticket_id]
    assert store.get_evaluation(ticket_id)["status"] == "done"


def test_cohen_kappa_and_agreement_report() -> None:
    from app.support_eval.agreement import agreement, cohen_kappa

    assert cohen_kappa([]) is None
    assert cohen_kappa([("yes", "yes"), ("yes", "yes")]) is None
    assert cohen_kappa([("yes", "yes"), ("no", "no")]) == 1.0
    assert cohen_kappa([("yes", "no"), ("no", "yes")]) == -1.0
    report = agreement(
        {
            "t1": {"resolved": "resolved", "user_frustration": "no"},
            "t2": {"resolved": "not_resolved"},
            "t3": {"resolved": "resolved"},
        },
        [
            {
                "ticket_id": "t1",
                "status": "done",
                "answers": {
                    "resolved": {"choice": "resolved"},
                    "user_frustration": {"choice": "yes"},
                },
            },
            {
                "ticket_id": "t2",
                "status": "done",
                "answers": {"resolved": {"choice": "not_resolved"}},
            },
            {"ticket_id": "t3", "status": "failed", "answers": {}},
        ],
    )
    assert report["resolved"]["tickets"] == 2
    assert report["resolved"]["agreement"] == 1.0
    assert report["user_frustration"]["disagreements"] == [
        {"human": "no", "raven": "yes"}
    ]
    assert report["title_quality"]["tickets"] == 0
