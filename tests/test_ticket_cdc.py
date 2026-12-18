import base64
import json
import os
from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.main import app
from app.models import Message, Ticket
from app.support_bus import bus, cdc, postgres_copy, ticket_publish, worker

client = TestClient(app)

TICKET_ID = "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa"


def test_create_ticket_does_not_publish(monkeypatch) -> None:
    monkeypatch.setattr(worker, "persist_ticket", lambda **kwargs: None)
    result = worker.handle_command(
        {
            "type": "CreateTicket",
            "command_id": TICKET_ID,
            "user_id": "u1",
            "user_email": "u@x.y",
            "payload": {"category": "bug", "query": "broken"},
        }
    )
    assert result is None


def test_gcs_datastream_publishes_ticket_updated(monkeypatch) -> None:
    record = {
        "read_method": "postgres-cdc-wal",
        "table": "tickets",
        "change_type": "INSERT",
        "payload": {"id": TICKET_ID},
    }
    monkeypatch.setattr(
        cdc,
        "_download_gcs_object",
        lambda bucket, name: (json.dumps(record) + "\n").encode("utf-8"),
    )
    monkeypatch.setattr(
        cdc,
        "publish_ticket_from_postgres",
        lambda ticket_id: "msg-1" if ticket_id == TICKET_ID else None,
    )
    bus.reset_memory()
    response = client.post(
        "/__eventarc/publish",
        headers={"ce-type": "google.cloud.storage.object.v1.finalized"},
        content=json.dumps({"bucket": "proj-sf-support-cdc", "name": "support-cdc/x"}),
    )
    assert response.status_code == 204


def test_gcs_publish_failure_returns_500(monkeypatch) -> None:
    record = {
        "read_method": "postgres-cdc-wal",
        "table": "tickets",
        "change_type": "INSERT",
        "payload": {"id": TICKET_ID},
    }
    monkeypatch.setattr(
        cdc,
        "_download_gcs_object",
        lambda bucket, name: json.dumps(record).encode("utf-8"),
    )
    monkeypatch.setattr(cdc, "publish_ticket_from_postgres", lambda ticket_id: None)
    response = client.post(
        "/__eventarc/publish",
        headers={"ce-type": "google.cloud.storage.object.v1.finalized"},
        content=json.dumps({"bucket": "b", "name": "n"}),
    )
    assert response.status_code == 500


def test_ticket_reply_then_close_through_cdc(monkeypatch) -> None:
    database_url = os.environ.get("TICKET_CLOSURE_TEST_DATABASE_URL")
    if not database_url:
        pytest.skip("Set TICKET_CLOSURE_TEST_DATABASE_URL to an isolated Postgres DB")
    engine = create_engine(database_url)
    Ticket.__table__.create(engine, checkfirst=True)
    Message.__table__.create(engine, checkfirst=True)
    session = sessionmaker(bind=engine)
    monkeypatch.setattr(postgres_copy, "SessionLocal", session)
    monkeypatch.setattr(ticket_publish, "SessionLocal", session)
    monkeypatch.setattr(bus.settings, "support_events_backend", "memory")
    monkeypatch.setattr(cdc.settings, "support_cdc_gcs_bucket", "")
    monkeypatch.setattr(worker, "_run_copilot_once", lambda **kwargs: None)
    monkeypatch.setattr(
        "app.auth.verify_id_token",
        lambda token: {
            "uid": token,
            "email": f"{token}@example.test",
            "role": "admin" if token.startswith("staff-") else None,
        },
    )
    ticket_id = uuid4()
    path = f"/api/tickets/{ticket_id}"
    owner = {"Authorization": "Bearer user-1"}
    staff = {"Authorization": "Bearer staff-1"}

    def command(command_type, command_id, payload):
        data = json.dumps(
            {
                "v": 1,
                "event_type": "command.submitted",
                "write_id": "",
                "type": command_type,
                "command_id": str(command_id),
                "user_id": "user-1",
                "user_email": "user-1@example.test",
                "payload": payload,
            }
        )
        return client.post(
            "/pubsub/push",
            json={"message": {"data": base64.b64encode(data.encode()).decode()}},
        )

    try:
        created = command(
            "CreateTicket", ticket_id, {"category": "bug", "query": "Quiz failed"}
        )
        assert created.status_code == 204
        assert client.post(f"{path}/close", headers=owner).status_code == 403
        assert (
            client.post(f"/api/tickets/{uuid4()}/close", headers=staff).status_code
            == 404
        )
        replied = client.post(
            f"{path}/messages", headers=staff, json={"body": "Quiz fixed"}
        )
        assert replied.status_code == 200
        with session() as db:
            open_write_id = db.get(Ticket, ticket_id).write_id

        def close_as(token):
            return client.post(
                f"{path}/close", headers={"Authorization": f"Bearer {token}"}
            )

        with ThreadPoolExecutor(max_workers=2) as pool:
            first, second = pool.map(close_as, ["staff-1", "staff-2"])
        assert first.status_code == second.status_code == 200
        closed = first.json()
        assert closed == second.json()
        assert closed["status"] == "closed"
        assert closed["closed_at"]
        assert closed["closed_by"] in {"staff-1", "staff-2"}
        with session() as db:
            assert db.get(Ticket, ticket_id).write_id != open_write_id

        assert (
            client.post(
                f"{path}/messages", headers=staff, json={"body": "Late staff reply"}
            ).status_code
            == 409
        )
        assert (
            command(
                "AppendMessage",
                uuid4(),
                {"ticketId": str(ticket_id), "body": "Late reply"},
            ).status_code
            == 204
        )
        monkeypatch.setattr(
            cdc,
            "_download_gcs_object",
            lambda *_: json.dumps(
                {
                    "read_method": "postgres-cdc-wal",
                    "table": "tickets",
                    "change_type": "UPDATE",
                    "payload": {"id": str(ticket_id)},
                }
            ).encode(),
        )
        bus.reset_memory()
        eventarc = client.post(
            "/__eventarc/publish",
            headers={"ce-type": cdc.GCS_FINALIZED},
            json={"bucket": "local", "name": "ticket-update.jsonl"},
        )
        assert eventarc.status_code == 204
        [event] = bus.memory_messages()
        payload = event["payload"]
        assert payload["event_type"] == "ticket.updated"
        for field in ("status", "closed_at", "closed_by"):
            assert payload[field] == closed[field]
        assert {message["body"] for message in payload["messages"]} == {
            "Quiz failed",
            "Quiz fixed",
        }
    finally:
        with session.begin() as db:
            db.query(Message).filter_by(ticket_id=ticket_id).delete()
            db.query(Ticket).filter_by(id=ticket_id).delete()
        bus.reset_memory()
        engine.dispose()
