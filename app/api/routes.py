from typing import Annotated, Literal
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.auth import PrincipalDep, StaffDep
from app.db import get_db
from app.models import Article, TicketCategory
from app.rag.graph import run_how_it_works
from app.rag.index import reindex_article
from app.support_bus.events import new_write_id
from app.support_bus.postgres_copy import (
    TicketClosedError,
    get_ticket_for_staff,
    list_staff_tickets,
    persist_ticket_close,
    persist_ticket_message,
)
from app.support_eval.raven import evaluation_configured
from app.support_eval.store import (
    closed_tickets_without_evaluation,
    evaluate_ticket,
    get_evaluation,
    list_evaluations,
)

router = APIRouter(prefix="/api")


class AskBody(BaseModel):
    category: TicketCategory
    query: str = Field(min_length=1)


class TicketCreateBody(BaseModel):
    category: TicketCategory
    query: str = Field(min_length=1)
    url: str | None = None
    rag_run_id: UUID | None = None


class MessageBody(BaseModel):
    body: str = Field(min_length=1)


@router.get("/me")
def me(principal: PrincipalDep) -> dict:
    return principal.model_dump()


@router.post("/ask")
def ask(body: AskBody, principal: PrincipalDep) -> dict:
    if body.category != TicketCategory.how_it_works:
        return {"skip_rag": True, "category": body.category.value}
    return run_how_it_works(query=body.query, user_id=principal.user_id)


@router.post("/tickets")
def create_ticket(_body: TicketCreateBody, _principal: PrincipalDep) -> dict:
    return {"detail": "Ticket create not implemented yet."}


@router.get("/tickets")
def list_tickets(
    principal: PrincipalDep,
    status: Literal["open", "closed"] | None = None,
) -> dict:
    if not principal.is_staff:
        return {"items": [], "scope": "own", "status": status}
    items = list_staff_tickets()
    if status is not None:
        items = [item for item in items if item.get("status") == status]
    return {"items": items, "scope": "all", "status": status}


@router.get("/tickets/{ticket_id}")
def get_ticket(ticket_id: UUID, _principal: StaffDep) -> dict:
    ticket = get_ticket_for_staff(str(ticket_id))
    if ticket is None:
        raise HTTPException(status_code=404, detail="Ticket not found")
    return {**ticket, "evaluation": get_evaluation(str(ticket_id))}


@router.post("/tickets/{ticket_id}/messages")
def post_message(ticket_id: UUID, body: MessageBody, principal: StaffDep) -> dict:
    message_id = str(uuid4())
    try:
        saved = persist_ticket_message(
            ticket_id=ticket_id,
            message={
                "id": message_id,
                "author_type": "staff",
                "author_id": principal.user_id,
                "body": body.body,
                "write_id": new_write_id(),
            },
        )
    except TicketClosedError as exc:
        raise HTTPException(status_code=409, detail="Ticket is closed") from exc
    if not saved:
        raise HTTPException(status_code=404, detail="Ticket not found")
    return {"id": message_id, "ticket_id": str(ticket_id)}


@router.post("/tickets/{ticket_id}/close")
def close_ticket(ticket_id: UUID, principal: StaffDep) -> dict:
    ticket = persist_ticket_close(ticket_id=ticket_id, staff_id=principal.user_id)
    if ticket is None:
        raise HTTPException(status_code=404, detail="Ticket not found")
    return ticket


@router.post("/tickets/{ticket_id}/evaluate")
def evaluate_closed_ticket(ticket_id: UUID, _principal: StaffDep) -> dict:
    """Judge a closed ticket now, replacing any stored result."""
    ticket = get_ticket_for_staff(str(ticket_id))
    if ticket is None:
        raise HTTPException(status_code=404, detail="Ticket not found")
    if ticket["status"] != "closed":
        raise HTTPException(status_code=409, detail="Ticket is still open")
    if not evaluation_configured():
        raise HTTPException(status_code=503, detail="Evaluation is not configured")
    result = evaluate_ticket(str(ticket_id), force=True)
    if result is None:
        raise HTTPException(status_code=404, detail="Ticket not found")
    return result


@router.post("/evaluations/backfill")
def backfill_evaluations(
    _principal: StaffDep, limit: int = Query(default=10, ge=1, le=25)
) -> dict:
    """Judge closed tickets that have no done result yet, newest first."""
    if not evaluation_configured():
        raise HTTPException(status_code=503, detail="Evaluation is not configured")
    results = []
    for ticket_id in closed_tickets_without_evaluation(limit=limit):
        result = evaluate_ticket(ticket_id)
        if result:
            results.append(
                {
                    "ticket_id": ticket_id,
                    "status": result["status"],
                    "error": result["error"],
                }
            )
    return {"items": results}


@router.get("/evaluations")
def export_evaluations(
    _principal: StaffDep, limit: int = Query(default=200, ge=1, le=1000)
) -> dict:
    return {"items": list_evaluations(limit=limit)}


@router.get("/articles")
def list_articles(_principal: StaffDep) -> dict:
    return {"items": []}


@router.post("/articles/{article_id}/reindex")
def reindex_published_article(
    article_id: UUID,
    _principal: StaffDep,
    db: Annotated[Session, Depends(get_db)],
) -> dict:
    article = db.get(Article, article_id)
    if article is None:
        raise HTTPException(status_code=404, detail="Article not found")
    try:
        chunk_count = reindex_article(db, article)
        db.commit()
    except RuntimeError as exc:
        db.rollback()
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    return {"id": str(article.id), "chunks": chunk_count}
