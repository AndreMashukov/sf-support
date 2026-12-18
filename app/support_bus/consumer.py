"""Pub/Sub push consumer: persist the event body, publish domain events."""

from __future__ import annotations

import base64
import json
import logging
from asyncio import to_thread
from functools import partial

from fastapi import APIRouter, Request, Response
from google.auth.exceptions import GoogleAuthError, TransportError
from google.auth.transport.requests import Request as GoogleAuthRequest
from google.oauth2.id_token import verify_oauth2_token

from app.settings import settings
from app.support_bus.bus import publish_event
from app.support_bus.contract import contract_errors
from app.support_bus.worker import handle_support_event

logger = logging.getLogger(__name__)

router = APIRouter()

# Events this endpoint acts on. Anything else is acknowledged and ignored.
HANDLED_EVENT_TYPES = frozenset({"command.submitted", "account.snapshot.updated"})


def validate_push_configuration() -> None:
    if not settings.uses_pubsub:
        return
    if not settings.pubsub_project_id:
        raise RuntimeError("Pub/Sub requires GCP_PROJECT_ID or FIREBASE_PROJECT_ID")
    if not settings.support_push_audience.strip():
        raise RuntimeError("Pub/Sub requires SUPPORT_PUSH_AUDIENCE")


def _verified_push(authorization: str) -> bool:
    scheme, _, token = authorization.partition(" ")
    project = settings.pubsub_project_id
    audience = settings.support_push_audience.strip()
    if scheme.lower() != "bearer" or not token or not audience or not project:
        return False
    claims = verify_oauth2_token(
        token, partial(GoogleAuthRequest(), timeout=5), audience=audience
    )
    return (
        claims.get("email_verified") is True
        and claims.get("email") == f"sfs-bus-push@{project}.iam.gserviceaccount.com"
    )


@router.post("/pubsub/push")
async def pubsub_push(request: Request) -> Response:
    if settings.uses_pubsub:
        try:
            verified = await to_thread(
                _verified_push, request.headers.get("Authorization", "")
            )
        except TransportError:
            logger.warning("Unable to verify Pub/Sub push identity")
            return Response(status_code=503)
        except (ValueError, GoogleAuthError):
            return Response(status_code=403)
        if not verified:
            return Response(status_code=403)
    body = await request.body()
    try:
        envelope = json.loads(body)
        message = envelope.get("message") or {}
        data_b64 = message.get("data") or ""
        payload = json.loads(base64.b64decode(data_b64).decode("utf-8"))
    except Exception:
        return Response(status_code=400)
    if not isinstance(payload, dict):
        return Response(status_code=400)
    event_type = str(payload.get("event_type") or "")
    if event_type in HANDLED_EVENT_TYPES:
        violations = contract_errors(payload)
        if violations:
            # A non-2xx reply makes Pub/Sub redeliver and then dead-letter the
            # event, which alerts and keeps it for replay after the fix.
            logger.error(
                "Rejected %s that violates the support event contract: %s",
                event_type,
                "; ".join(violations),
            )
            return Response(status_code=400)
    if event_type == "account.snapshot.updated":
        try:
            handle_support_event(payload)
        except Exception:
            logger.exception("account snapshot upsert failed")
            return Response(status_code=500)
        return Response(status_code=204)
    if event_type != "command.submitted":
        return Response(status_code=204)
    command_id = str(payload.get("command_id") or "").strip()
    command_type = str(payload.get("type") or "").strip()
    if not command_id or not command_type:
        logger.warning("command.submitted missing command_id or type")
        return Response(status_code=204)
    try:
        domain = handle_support_event(payload)
        if domain is not None and not publish_event(domain):
            return Response(status_code=500)
        logger.info(
            "command.submitted handled %s type=%s domain=%s",
            command_id,
            command_type,
            None if domain is None else domain.get("event_type"),
        )
    except Exception:
        logger.exception("pubsub push failed for %s", command_id)
        return Response(status_code=500)
    return Response(status_code=204)
