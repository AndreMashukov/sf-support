"""Run raven-1 on closed tickets and keep one result per question set version.

A done result is kept; a failed one is replaced on the next run. Running again
on purpose (force) replaces either.
"""

from __future__ import annotations

import logging
import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import selectinload

from app.db import SessionLocal
from app.models import Ticket, TicketEvaluation, TicketStatus
from app.rag.hybrid import hybrid_search
from app.settings import settings
from app.support_eval.questions import QUESTION_SET_VERSION, QUESTIONS
from app.support_eval.raven import (
    EvaluationError,
    evaluation_configured,
    request_decisions,
)
from app.support_eval.trajectory import build_trajectory, url_path

logger = logging.getLogger(__name__)

DONE = "done"
FAILED = "failed"


def _iso(value: object) -> str | None:
    return value.isoformat() if hasattr(value, "isoformat") else None


def load_ticket_record(ticket_id: str) -> dict[str, Any] | None:
    with SessionLocal() as db:
        ticket = db.get(
            Ticket, uuid.UUID(ticket_id), options=[selectinload(Ticket.messages)]
        )
        if ticket is None:
            return None
        messages = sorted(
            ticket.messages,
            key=lambda message: (_iso(message.created_at) or "", str(message.id)),
        )
        return {
            "id": str(ticket.id),
            "user_id": ticket.user_id,
            "category": ticket.category.value,
            "status": ticket.status.value,
            "url_path": url_path(ticket.url),
            "closed_at": _iso(ticket.closed_at),
            "closed_by": ticket.closed_by,
            "staff_context": ticket.staff_context,
            "suggested_reply": ticket.suggested_reply,
            "messages": [
                {"author": message.author_type.value, "body": message.body}
                for message in messages
            ],
        }


HELP_EXCERPTS = 5
HELP_EXCERPT_CHARS = 1500


def help_search_for(record: dict[str, Any]) -> dict[str, Any]:
    """Help excerpts for the user's first message, searched now.

    Searching at evaluation time judges the knowledge base as it is today, for
    billing tickets too (their draft path does not search Help). If the search
    fails, the excerpts the copilot saw at ticket creation are used.
    """
    query = next(
        (
            item["body"]
            for item in record.get("messages") or []
            if item["author"] == "user"
        ),
        "",
    )
    try:
        chunks = hybrid_search(query, limit=HELP_EXCERPTS)
        excerpts = [
            {"article_title": chunk.article_title, "text": chunk.text}
            for chunk in chunks
        ]
        source = "knowledge base search at evaluation time"
    except Exception:
        logger.exception("Help search for evaluation failed")
        context = record.get("staff_context")
        snippets = context.get("snippets") if isinstance(context, dict) else None
        excerpts = [
            {"article_title": item.get("article_title"), "text": item.get("text")}
            for item in (snippets or [])[:HELP_EXCERPTS]
            if isinstance(item, dict)
        ]
        source = "copilot search at ticket creation"
    return {
        "source": source,
        "excerpts": [
            {
                "article_title": str(item.get("article_title") or ""),
                "text": str(item.get("text") or "")[:HELP_EXCERPT_CHARS],
            }
            for item in excerpts
        ],
    }


def evaluation_to_dict(row: TicketEvaluation) -> dict[str, Any]:
    return {
        "ticket_id": str(row.ticket_id),
        "question_set_version": row.question_set_version,
        "model": row.model,
        "status": row.status,
        "answers": row.answers or {},
        "error": row.error,
        "input_tokens": row.input_tokens,
        "created_at": _iso(row.created_at),
    }


def get_evaluation(ticket_id: str) -> dict[str, Any] | None:
    try:
        with SessionLocal() as db:
            row = db.scalar(
                select(TicketEvaluation).where(
                    TicketEvaluation.ticket_id == uuid.UUID(ticket_id),
                    TicketEvaluation.question_set_version == QUESTION_SET_VERSION,
                )
            )
            return evaluation_to_dict(row) if row else None
    except Exception:
        logger.exception("Skip ticket evaluation read")
        return None


def _save(ticket_id: str, values: dict[str, Any], *, replace_done: bool) -> bool:
    """Store a result. False when a done result was kept instead."""
    key = uuid.UUID(ticket_id)
    with SessionLocal() as db:
        row = db.scalar(
            select(TicketEvaluation)
            .where(
                TicketEvaluation.ticket_id == key,
                TicketEvaluation.question_set_version == QUESTION_SET_VERSION,
            )
            .with_for_update()
        )
        if row is None:
            db.add(
                TicketEvaluation(
                    ticket_id=key, question_set_version=QUESTION_SET_VERSION, **values
                )
            )
        elif row.status == DONE and not replace_done:
            return False
        else:
            for name, value in values.items():
                setattr(row, name, value)
            # created_at is when this result was produced, not the first run.
            row.created_at = datetime.now(UTC)
        try:
            db.commit()
        except IntegrityError:
            # Another request stored a result for this ticket first.
            db.rollback()
            return False
        return True


def evaluate_ticket(ticket_id: str, *, force: bool = False) -> dict[str, Any] | None:
    """Judge a ticket and store the result. None if the ticket does not exist.

    Without force, a ticket that already has a done result is not sent again.
    """
    if not force:
        existing = get_evaluation(ticket_id)
        if existing and existing["status"] == DONE:
            return existing
    record = load_ticket_record(ticket_id)
    if record is None:
        return None
    record["help_search"] = help_search_for(record)
    trajectory = build_trajectory(record)
    model = settings.ticket_evaluation_model
    try:
        decisions = request_decisions(trajectory, QUESTIONS)
        values = {
            "model": model,
            "status": DONE,
            "answers": decisions.answers,
            "error": None,
            "input_tokens": decisions.input_tokens,
        }
    except EvaluationError as exc:
        logger.warning("Ticket evaluation failed for %s: %s", ticket_id, exc)
        values = {
            "model": model,
            "status": FAILED,
            "answers": None,
            "error": str(exc),
            "input_tokens": None,
        }
    _save(ticket_id, values, replace_done=force)
    return get_evaluation(ticket_id)


def closed_tickets_without_evaluation(
    ticket_ids: list[str] | None = None, *, limit: int = 20
) -> list[str]:
    """Closed tickets with no done result for this question set, newest first."""
    done = select(TicketEvaluation.ticket_id).where(
        TicketEvaluation.question_set_version == QUESTION_SET_VERSION,
        TicketEvaluation.status == DONE,
    )
    query = select(Ticket.id).where(
        Ticket.status == TicketStatus.closed, Ticket.id.not_in(done)
    )
    if ticket_ids is not None:
        keys = [uuid.UUID(value) for value in ticket_ids]
        if not keys:
            return []
        query = query.where(Ticket.id.in_(keys))
    query = query.order_by(Ticket.closed_at.desc().nulls_last()).limit(limit)
    with SessionLocal() as db:
        return [str(value) for value in db.scalars(query)]


def evaluate_newly_closed(ticket_ids: list[str]) -> list[str]:
    """Called from the CDC request: judge tickets that just closed.

    Never raises: an evaluation problem must not fail ticket publishing.
    """
    if not settings.ticket_evaluation_on_close or not evaluation_configured():
        return []
    try:
        pending = closed_tickets_without_evaluation(ticket_ids)
    except Exception:
        logger.exception("Skip ticket evaluation lookup")
        return []
    evaluated = []
    for ticket_id in pending:
        try:
            result = evaluate_ticket(ticket_id)
        except Exception:
            logger.exception("Ticket evaluation crashed for %s", ticket_id)
            continue
        if result:
            evaluated.append(ticket_id)
            logger.info(
                "ticket.evaluated ticket=%s status=%s", ticket_id, result["status"]
            )
    return evaluated


def list_evaluations(*, limit: int = 200) -> list[dict[str, Any]]:
    """Export for agreement checks: choices and confidence, no evidence text."""
    with SessionLocal() as db:
        rows = db.execute(
            select(TicketEvaluation, Ticket.category, Ticket.title, Ticket.closed_at)
            .join(Ticket, Ticket.id == TicketEvaluation.ticket_id)
            .where(TicketEvaluation.question_set_version == QUESTION_SET_VERSION)
            .order_by(TicketEvaluation.created_at.desc())
            .limit(limit)
        ).all()
    items = []
    for row, category, title, closed_at in rows:
        item = evaluation_to_dict(row)
        item["answers"] = {
            question_id: {
                "choice": answer.get("choice"),
                "confidence": answer.get("confidence"),
            }
            for question_id, answer in item["answers"].items()
            if isinstance(answer, dict)
        }
        item["category"] = category.value
        item["title"] = title
        item["closed_at"] = _iso(closed_at)
        items.append(item)
    return items
