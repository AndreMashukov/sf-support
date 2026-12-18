from datetime import UTC, datetime, timedelta
from unittest.mock import MagicMock
from uuid import UUID

import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.models import AuthorType, Message, Ticket, TicketCategory, TicketStatus
from app.support_bus.postgres_copy import get_ticket_for_staff

client = TestClient(app)
TICKET_ID = UUID("11111111-1111-4111-8111-111111111111")


def test_staff_ticket_includes_ordered_conversation(monkeypatch) -> None:
    opened = datetime(2026, 12, 6, 10, tzinfo=UTC)
    ticket = Ticket(
        id=TICKET_ID,
        user_id="user-1",
        user_email="user@example.test",
        title="A billing question",
        category=TicketCategory.billing,
        status=TicketStatus.open,
        url="https://example.test/usage",
        created_at=opened,
        staff_context=None,
        suggested_reply=None,
        suggested_citations=[],
    )
    ticket.messages = [
        Message(
            id=UUID("22222222-2222-4222-8222-222222222222"),
            author_type=AuthorType.staff,
            author_id="staff-1",
            body="Thanks, I'm checking.",
            created_at=opened + timedelta(minutes=1),
        ),
        Message(
            id=UUID("33333333-3333-4333-8333-333333333333"),
            author_type=AuthorType.user,
            author_id="user-1",
            body="<script>untrusted ticket text</script>",
            created_at=opened,
        ),
    ]
    db = MagicMock()
    db.get.return_value = ticket
    monkeypatch.setattr("app.support_bus.postgres_copy.SessionLocal", lambda: db)
    monkeypatch.setattr(
        "app.support_bus.postgres_copy.get_account_snapshot", lambda _: None
    )

    result = get_ticket_for_staff(str(TICKET_ID))

    assert result is not None
    assert result["user_email"] == "user@example.test"
    assert result["created_at"] == opened.isoformat()
    assert result["url"] == "https://example.test/usage"
    assert [message["author_type"] for message in result["messages"]] == [
        "user",
        "staff",
    ]
    assert result["messages"][0]["body"] == "<script>untrusted ticket text</script>"
    assert "options" in db.get.call_args.kwargs
    db.close.assert_called_once()


@pytest.mark.parametrize(
    "context,latest,should_read_latest",
    [
        (
            {"snapshot_missing": True, "snapshot": None},
            {"included_credits": 2000},
            True,
        ),
        ({"snapshot_missing": True, "snapshot": None}, None, True),
        (
            {"snapshot_missing": False, "snapshot": {"included_credits": 1500}},
            {"included_credits": 2000},
            False,
        ),
        (None, {"included_credits": 2000}, True),
    ],
)
def test_later_snapshot_does_not_rewrite_original_context(
    monkeypatch, context, latest, should_read_latest
) -> None:
    ticket = Ticket(
        id=TICKET_ID,
        user_id="ticket-owner",
        user_email="owner@example.test",
        title="A billing question",
        category=TicketCategory.billing,
        status=TicketStatus.open,
        staff_context=context,
        suggested_reply="Original draft",
        suggested_citations=[],
    )
    ticket.messages = []
    db = MagicMock()
    db.get.return_value = ticket
    read_latest = MagicMock(return_value=latest)
    monkeypatch.setattr("app.support_bus.postgres_copy.SessionLocal", lambda: db)
    monkeypatch.setattr(
        "app.support_bus.postgres_copy.get_account_snapshot", read_latest
    )

    result = get_ticket_for_staff(str(TICKET_ID))

    assert result["staff_context"] == (context or {})
    assert result["latest_account_snapshot"] == (latest if should_read_latest else None)
    assert result["suggested_reply"] == "Original draft"
    assert ticket.staff_context == context
    db.commit.assert_not_called()
    if should_read_latest:
        read_latest.assert_called_once_with("ticket-owner")
    else:
        read_latest.assert_not_called()


def test_conversation_is_not_exposed_to_non_staff(monkeypatch) -> None:
    monkeypatch.setattr(
        "app.auth.verify_id_token",
        lambda _token: {"uid": "user-1", "email": "user@example.test"},
    )
    read = MagicMock()
    monkeypatch.setattr("app.api.routes.get_ticket_for_staff", read)
    response = client.get(
        f"/api/tickets/{TICKET_ID}", headers={"Authorization": "Bearer fixture"}
    )
    assert response.status_code == 403
    read.assert_not_called()


def test_staff_can_read_the_conversation(monkeypatch) -> None:
    monkeypatch.setattr(
        "app.auth.verify_id_token",
        lambda _token: {
            "uid": "staff-1",
            "email": "staff@example.test",
            "role": "admin",
        },
    )
    payload = {
        "id": str(TICKET_ID),
        "messages": [{"author_type": "user", "body": "A question"}],
    }
    monkeypatch.setattr("app.api.routes.get_ticket_for_staff", lambda _id: payload)
    monkeypatch.setattr("app.api.routes.get_evaluation", lambda _id: None)
    response = client.get(
        f"/api/tickets/{TICKET_ID}", headers={"Authorization": "Bearer fixture"}
    )
    assert response.status_code == 200
    assert response.json() == {**payload, "evaluation": None}


def test_ui_assets_are_local_and_templates_share_shell() -> None:
    for path in ["/", "/staff", f"/staff/tickets/{TICKET_ID}"]:
        response = client.get(path)
        assert response.status_code == 200
        assert "/static/support.css" in response.text
        assert 'href="/static/support.css"' in response.text
        assert 'id="sidebar"' in response.text
        assert 'id="auth-dialog"' in response.text
        assert "cdn.tailwindcss.com" not in response.text
    response = client.get("/static/support.css")
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/css")
    assert client.get("/static/ticket.js").status_code == 200
