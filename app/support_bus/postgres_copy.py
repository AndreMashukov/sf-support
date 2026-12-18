from __future__ import annotations

import logging
import re
import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy.exc import IntegrityError, OperationalError
from sqlalchemy.orm import selectinload

from app.db import SessionLocal
from app.models import (
    AccountSnapshot,
    AskMessage,
    AskResolution,
    AuthorType,
    Message,
    RagRun,
    Ticket,
    TicketCategory,
    TicketStatus,
)
from app.support_bus.copilot_progress import copilot_progress
from app.support_bus.events import new_write_id

logger = logging.getLogger(__name__)


def _utc_now() -> datetime:
    return datetime.now(UTC)


def rag_run_to_result(run: RagRun) -> dict[str, Any]:
    return {
        "query": run.query,
        "enough_context": bool(run.enough_context),
        "answer": run.answer,
        "citations": list(run.citations or []),
        "no_answer_reason": run.no_answer_reason,
        "chunk_ids": [str(item) for item in (run.chunk_ids or [])],
        "user_id": run.user_id,
        "resolution": run.resolution,
        "ticket_id": str(run.ticket_id) if run.ticket_id else None,
        "resolved_at": run.resolved_at.isoformat() if run.resolved_at else None,
        "created_at": run.created_at.isoformat() if run.created_at else None,
    }


def _message_row_to_dict(row: AskMessage) -> dict[str, Any]:
    return {
        "id": str(row.id),
        "author_type": row.author_type.value,
        "author_id": row.author_id,
        "body": row.body,
        "created_at": row.created_at.isoformat() if row.created_at else None,
    }


def list_ask_messages(command_id: str) -> list[dict[str, Any]]:
    if not command_id:
        return []
    try:
        db = SessionLocal()
        try:
            rows = (
                db.query(AskMessage)
                .filter(AskMessage.command_id == command_id)
                .order_by(AskMessage.created_at.asc())
                .all()
            )
            return [_message_row_to_dict(row) for row in rows]
        finally:
            db.close()
    except OperationalError:
        logger.warning("Skip ask_messages list: Postgres is not available")
        return []
    except Exception:
        logger.exception("Skip ask_messages list")
        return []


def conversation_from_ask_messages(
    messages: list[dict[str, Any]],
) -> list[dict[str, str]]:
    conversation: list[dict[str, str]] = []
    for message in messages:
        author = str(message.get("author_type") or "")
        body = str(message.get("body") or "").strip()
        if not body:
            continue
        if author == "user":
            conversation.append({"role": "user", "content": body})
        elif author == "system":
            conversation.append({"role": "assistant", "content": body})
    return conversation


def append_ask_message(
    *,
    command_id: str,
    author_type: str,
    body: str,
    author_id: str | None = None,
    message_id: uuid.UUID | None = None,
) -> dict[str, Any] | None:
    try:
        db = SessionLocal()
        try:
            row = AskMessage(
                id=message_id or uuid.uuid4(),
                command_id=command_id,
                author_type=AuthorType(author_type),
                author_id=author_id,
                body=body,
            )
            db.add(row)
            db.commit()
            db.refresh(row)
            return _message_row_to_dict(row)
        finally:
            db.close()
    except OperationalError:
        logger.warning("Skip ask_message persist: Postgres is not available")
        return None
    except Exception:
        logger.exception("Skip ask_message persist")
        return None


def get_rag_run_row(command_id: str, user_id: str) -> RagRun | None:
    try:
        db = SessionLocal()
        try:
            return (
                db.query(RagRun)
                .filter(
                    RagRun.command_id == command_id,
                    RagRun.user_id == user_id,
                )
                .one_or_none()
            )
        finally:
            db.close()
    except OperationalError:
        return None
    except Exception:
        logger.exception("Skip rag_run row lookup")
        return None


def is_ask_thread_closed(command_id: str, user_id: str) -> bool:
    run = get_rag_run_row(command_id, user_id)
    if run is None:
        return True
    return run.resolution in {
        AskResolution.confirmed_helped.value,
        AskResolution.escalated.value,
    }


def update_rag_run_latest_result(
    command_id: str,
    user_id: str,
    result: dict[str, Any],
) -> None:
    try:
        db = SessionLocal()
        try:
            run = (
                db.query(RagRun)
                .filter(
                    RagRun.command_id == command_id,
                    RagRun.user_id == user_id,
                )
                .one_or_none()
            )
            if run is None:
                return
            chunk_ids = result.get("chunk_ids") or []
            run.enough_context = bool(result.get("enough_context"))
            run.answer = result.get("answer")
            run.citations = list(result.get("citations") or [])
            run.no_answer_reason = result.get("no_answer_reason")
            run.chunk_ids = [str(item) for item in chunk_ids]
            db.commit()
        finally:
            db.close()
    except OperationalError:
        logger.warning("Skip rag_run update: Postgres is not available")
    except Exception:
        logger.exception("Skip rag_run update")


def list_ask_messages_for_ticket(command_id: str, user_id: str) -> list[dict[str, Any]]:
    run = get_rag_run_row(command_id, user_id)
    if run is None:
        return []
    return list_ask_messages(command_id)


def persist_ask_run_from_result(
    user_id: str,
    query: str,
    command_id: str,
    result: dict[str, Any],
) -> None:
    if not command_id:
        return
    try:
        db = SessionLocal()
        try:
            existing = db.query(RagRun).filter(RagRun.command_id == command_id).first()
            if existing is not None:
                return
            chunk_ids = result.get("chunk_ids") or []
            db.add(
                RagRun(
                    user_id=user_id,
                    category=TicketCategory.how_it_works,
                    query=query,
                    command_id=command_id,
                    enough_context=bool(result.get("enough_context")),
                    answer=result.get("answer"),
                    citations=list(result.get("citations") or []),
                    no_answer_reason=result.get("no_answer_reason"),
                    chunk_ids=[str(item) for item in chunk_ids],
                )
            )
            db.commit()
        except IntegrityError:
            db.rollback()
        finally:
            db.close()
    except OperationalError:
        logger.warning("Skip rag_runs persist: Postgres is not available")
    except Exception:
        logger.exception("Skip rag_runs persist")


def get_rag_run_for_user(command_id: str, user_id: str) -> dict[str, Any] | None:
    if not command_id or not user_id:
        return None
    try:
        db = SessionLocal()
        try:
            run = (
                db.query(RagRun)
                .filter(
                    RagRun.command_id == command_id,
                    RagRun.user_id == user_id,
                )
                .one_or_none()
            )
            if run is None:
                return None
            return rag_run_to_result(run)
        finally:
            db.close()
    except OperationalError:
        logger.warning("Skip rag_run lookup: Postgres is not available")
        return None
    except Exception:
        logger.exception("Skip rag_run lookup")
        return None


def mark_rag_run_confirmed(command_id: str, user_id: str) -> dict[str, Any] | None:
    try:
        db = SessionLocal()
        try:
            run = (
                db.query(RagRun)
                .filter(
                    RagRun.command_id == command_id,
                    RagRun.user_id == user_id,
                )
                .one_or_none()
            )
            if run is None:
                return None
            if run.resolution in {
                AskResolution.confirmed_helped.value,
                AskResolution.escalated.value,
            }:
                return rag_run_to_result(run)
            run.resolution = AskResolution.confirmed_helped.value
            run.resolved_at = _utc_now()
            db.commit()
            db.refresh(run)
            return rag_run_to_result(run)
        finally:
            db.close()
    except OperationalError:
        logger.warning("Skip rag_run confirm: Postgres is not available")
        return None
    except Exception:
        logger.exception("Skip rag_run confirm")
        return None


def link_rag_run_escalated(
    command_id: str,
    user_id: str,
    ticket_id: uuid.UUID,
) -> bool:
    try:
        db = SessionLocal()
        try:
            run = (
                db.query(RagRun)
                .filter(
                    RagRun.command_id == command_id,
                    RagRun.user_id == user_id,
                )
                .one_or_none()
            )
            if run is None:
                return False
            if run.resolution == AskResolution.confirmed_helped.value:
                return False
            run.ticket_id = ticket_id
            run.resolution = AskResolution.escalated.value
            run.resolved_at = _utc_now()
            db.commit()
            return True
        finally:
            db.close()
    except OperationalError:
        logger.warning("Skip rag_run escalate link: Postgres is not available")
        return False
    except Exception:
        logger.exception("Skip rag_run escalate link")
        return False


def persist_ticket(
    *,
    ticket_id: uuid.UUID,
    user_id: str,
    user_email: str,
    category: str,
    title: str,
    url: str | None,
    messages: list[dict[str, Any]],
    write_id: str,
) -> bool:
    try:
        db = SessionLocal()
        try:
            existing = db.get(Ticket, ticket_id)
            if existing is not None:
                return False
            ticket = Ticket(
                id=ticket_id,
                user_id=user_id,
                user_email=user_email,
                category=TicketCategory(category),
                status=TicketStatus.open,
                title=title,
                url=url,
                write_id=write_id,
            )
            db.add(ticket)
            for message in messages:
                db.add(
                    Message(
                        id=uuid.UUID(str(message["id"])),
                        ticket_id=ticket_id,
                        author_type=AuthorType(message["author_type"]),
                        author_id=message.get("author_id"),
                        body=message["body"],
                    )
                )
            db.commit()
            return True
        except IntegrityError:
            db.rollback()
            return False
        finally:
            db.close()
    except OperationalError:
        logger.warning("Skip ticket persist: Postgres is not available")
        return False
    except Exception:
        logger.exception("Skip ticket persist")
        return False


def get_ticket_category(ticket_id: str) -> str | None:
    try:
        db = SessionLocal()
        try:
            ticket = db.get(Ticket, uuid.UUID(ticket_id))
            if ticket is None:
                return None
            return str(ticket.category.value)
        finally:
            db.close()
    except OperationalError:
        logger.warning("Skip ticket lookup: Postgres is not available")
        return None
    except Exception:
        logger.exception("Skip ticket lookup")
        return None


def save_ticket_title(*, ticket_id: str, title: str, expected_title: str) -> bool:
    """Replace the creation title once. A new write_id sends it to Firestore.

    Skips a ticket whose title already changed, so a late triage never
    overwrites a later edit.
    """
    try:
        with SessionLocal() as db:
            ticket = db.get(Ticket, uuid.UUID(ticket_id), with_for_update=True)
            if (
                ticket is None
                or ticket.title != expected_title
                or title == ticket.title
            ):
                return False
            ticket.title = title
            ticket.write_id = new_write_id()
            db.commit()
            return True
    except OperationalError:
        logger.warning("Skip ticket title: Postgres is not available")
        return False
    except Exception:
        logger.exception("Skip ticket title")
        return False


class TicketClosedError(Exception):
    pass


def persist_ticket_close(
    *, ticket_id: uuid.UUID, staff_id: str
) -> dict[str, Any] | None:
    with SessionLocal() as db:
        ticket = db.get(Ticket, ticket_id, with_for_update=True)
        if ticket is None:
            return None
        should_close = ticket.status == TicketStatus.open
        if should_close:
            ticket.status = TicketStatus.closed
            ticket.closed_at = _utc_now()
            ticket.closed_by = staff_id
            ticket.write_id = new_write_id()
        result = {
            "id": str(ticket.id),
            "status": ticket.status.value,
            "closed_at": ticket.closed_at.isoformat() if ticket.closed_at else None,
            "closed_by": ticket.closed_by,
        }
        if should_close:
            db.commit()
        return result


def persist_ticket_message(*, ticket_id: uuid.UUID, message: dict[str, Any]) -> bool:
    with SessionLocal() as db:
        ticket = db.get(Ticket, ticket_id, with_for_update=True)
        author_type = AuthorType(message["author_type"])
        if ticket is None or (
            author_type == AuthorType.user
            and message.get("author_id") != ticket.user_id
        ):
            return False
        if ticket.status == TicketStatus.closed:
            raise TicketClosedError
        db.add(
            Message(
                id=uuid.UUID(str(message["id"])),
                ticket_id=ticket.id,
                author_type=author_type,
                author_id=message.get("author_id"),
                body=message["body"],
            )
        )
        ticket.write_id = str(message.get("write_id") or "")
        db.commit()
        return True


def _parse_event_time(value: str) -> datetime | None:
    text = value.strip()
    if not text:
        return None
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=UTC)
    return parsed


def _as_int(value: object) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        return 0
    return value


def current_period_key(now: datetime | None = None) -> str:
    """UTC "YYYY-MM". Same rule as StudyForge buildUsagePeriodKey."""
    moment = (now or _utc_now()).astimezone(UTC)
    return f"{moment.year:04d}-{moment.month:02d}"


def _as_period_key(value: object) -> str | None:
    if isinstance(value, str) and re.fullmatch(r"[0-9]{4}-(0[1-9]|1[0-2])", value):
        return value
    return None


def upsert_account_snapshot(payload: dict[str, Any]) -> bool:
    user_id = str(payload.get("user_id") or "").strip()
    updated_at = _parse_event_time(str(payload.get("updated_at") or ""))
    if not user_id or updated_at is None:
        return False
    period_end = payload.get("current_period_end")
    period_dt = (
        _parse_event_time(str(period_end))
        if isinstance(period_end, str) and period_end.strip()
        else None
    )
    db = SessionLocal()
    try:
        row = db.get(AccountSnapshot, user_id)
        if row is not None and row.updated_at is not None:
            stored = row.updated_at
            if stored.tzinfo is None:
                stored = stored.replace(tzinfo=UTC)
            if stored >= updated_at:
                return False
        if row is None:
            row = AccountSnapshot(user_id=user_id, updated_at=updated_at)
            db.add(row)
        row.subscription_status = str(payload.get("subscription_status") or "")
        row.billing_status = str(payload.get("billing_status") or "")
        row.usage_limits_setup_id = str(payload.get("usage_limits_setup_id") or "")
        row.current_period_end = period_dt
        row.cancel_at_period_end = bool(payload.get("cancel_at_period_end"))
        row.pay_as_you_go_enabled = bool(payload.get("pay_as_you_go_enabled"))
        row.included_credits = _as_int(payload.get("included_credits"))
        row.spent_credits = _as_int(payload.get("spent_credits"))
        row.period_key = _as_period_key(payload.get("period_key"))
        row.updated_at = updated_at
        db.commit()
        return True
    finally:
        db.close()


def get_account_snapshot(user_id: str) -> dict[str, Any] | None:
    if not user_id:
        return None
    try:
        db = SessionLocal()
        try:
            row = db.get(AccountSnapshot, user_id)
            if row is None:
                return None
            return {
                "subscription_status": row.subscription_status,
                "billing_status": row.billing_status,
                "usage_limits_setup_id": row.usage_limits_setup_id,
                "current_period_end": (
                    row.current_period_end.isoformat()
                    if row.current_period_end
                    else None
                ),
                "cancel_at_period_end": bool(row.cancel_at_period_end),
                "pay_as_you_go_enabled": bool(row.pay_as_you_go_enabled),
                "included_credits": int(row.included_credits),
                "spent_credits": int(row.spent_credits),
                "period_key": row.period_key,
                "spend_is_current": row.period_key == current_period_key(),
                "updated_at": row.updated_at.isoformat() if row.updated_at else None,
            }
        finally:
            db.close()
    except OperationalError:
        logger.warning("Skip account snapshot read: Postgres is not available")
        return None
    except Exception:
        logger.exception("Skip account snapshot read")
        return None


def ticket_copilot_already_ran(ticket_id: str) -> bool:
    try:
        db = SessionLocal()
        try:
            ticket = db.get(Ticket, uuid.UUID(ticket_id))
            if ticket is None:
                return True
            return ticket.staff_context is not None
        finally:
            db.close()
    except Exception:
        logger.exception("Skip copilot guard for %s", ticket_id)
        return True


def save_ticket_copilot(
    *,
    ticket_id: str,
    staff_context: dict[str, Any],
    suggested_reply: str | None,
    suggested_citations: list[str] | None,
) -> bool:
    try:
        db = SessionLocal()
        try:
            ticket = db.get(Ticket, uuid.UUID(ticket_id))
            if ticket is None or ticket.staff_context is not None:
                return False
            ticket.staff_context = staff_context
            ticket.suggested_reply = suggested_reply
            ticket.suggested_citations = suggested_citations
            db.commit()
            return True
        finally:
            db.close()
    except OperationalError:
        logger.warning("Skip copilot save: Postgres is not available")
        return False
    except Exception:
        logger.exception("Skip copilot save")
        return False


def list_staff_tickets(*, limit: int = 40) -> list[dict[str, Any]]:
    try:
        db = SessionLocal()
        try:
            rows = (
                db.query(Ticket).order_by(Ticket.created_at.desc()).limit(limit).all()
            )
            items = []
            for ticket in rows:
                context = ticket.staff_context
                if not isinstance(context, dict):
                    context = None
                progress = copilot_progress(context, ticket.suggested_reply)
                triage = (context or {}).get("triage")
                items.append(
                    {
                        "id": str(ticket.id),
                        "title": ticket.title,
                        "category": ticket.category.value,
                        "status": ticket.status.value,
                        "user_email": ticket.user_email,
                        "created_at": (
                            ticket.created_at.isoformat() if ticket.created_at else None
                        ),
                        "progress": progress,
                        "triage": (
                            {
                                "category": triage.get("category"),
                                "confidence": triage.get("confidence"),
                            }
                            if isinstance(triage, dict)
                            else None
                        ),
                    }
                )
            return items
        finally:
            db.close()
    except OperationalError:
        logger.warning("Skip staff ticket list: Postgres is not available")
        return []
    except Exception:
        logger.exception("Skip staff ticket list")
        return []


def get_ticket_for_staff(ticket_id: str) -> dict[str, Any] | None:
    try:
        db = SessionLocal()
        try:
            ticket = db.get(
                Ticket, uuid.UUID(ticket_id), options=[selectinload(Ticket.messages)]
            )
            if ticket is None:
                return None
            context = ticket.staff_context
            if not isinstance(context, dict):
                context = {}
            # A later backfill must not rewrite what the copilot saw originally.
            latest_snapshot = (
                get_account_snapshot(ticket.user_id)
                if context.get("snapshot_missing") or not context.get("snapshot")
                else None
            )
            return {
                "id": str(ticket.id),
                "user_id": ticket.user_id,
                "user_email": ticket.user_email,
                "category": ticket.category.value,
                "status": ticket.status.value,
                "title": ticket.title,
                "url": ticket.url,
                "created_at": (
                    ticket.created_at.isoformat() if ticket.created_at else None
                ),
                "messages": [
                    {
                        "id": str(message.id),
                        "author_type": message.author_type.value,
                        "author_id": message.author_id,
                        "body": message.body,
                        "created_at": (
                            message.created_at.isoformat()
                            if message.created_at
                            else None
                        ),
                    }
                    for message in sorted(
                        ticket.messages,
                        key=lambda message: (
                            (
                                message.created_at.isoformat()
                                if message.created_at
                                else ""
                            ),
                            str(message.id),
                        ),
                    )
                ],
                "staff_context": context,
                "latest_account_snapshot": latest_snapshot,
                "suggested_reply": ticket.suggested_reply,
                "suggested_citations": list(ticket.suggested_citations or []),
                "progress": copilot_progress(context or None, ticket.suggested_reply),
            }
        finally:
            db.close()
    except Exception:
        logger.exception("Skip staff ticket read")
        return None
