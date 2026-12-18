"""OpenRouter Decisions API call for raven-1.

POST /api/v1/decisions with a message list as `state` and up to ten questions.
Each answer has a choice, its confidence and evidence spans that point back into
the messages by position.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

import httpx

from app.settings import settings
from app.support_eval.trajectory import Trajectory

REQUEST_TIMEOUT_SECONDS = 90.0
MAX_QUESTIONS_PER_REQUEST = 10
EVIDENCE_PER_ANSWER = 3
EVIDENCE_TEXT_CHARS = 300


class EvaluationError(RuntimeError):
    """The evaluator could not answer; the message is safe to show staff."""


@dataclass
class Decisions:
    answers: dict[str, dict[str, Any]]
    input_tokens: int | None


def evaluation_configured() -> bool:
    key = settings.openrouter_api_key.strip()
    return bool(key) and not key.startswith("your-")


def request_decisions(
    trajectory: Trajectory, questions: dict[str, dict[str, Any]]
) -> Decisions:
    """Ask every question, in batches of at most ten (raven-1's limit)."""
    if not evaluation_configured():
        raise EvaluationError("OPENROUTER_API_KEY is not set")
    ids = list(questions)
    answers: dict[str, dict[str, Any]] = {}
    tokens: list[int] = []
    for start in range(0, len(ids), MAX_QUESTIONS_PER_REQUEST):
        batch = {
            key: questions[key]
            for key in ids[start : start + MAX_QUESTIONS_PER_REQUEST]
        }
        decisions = _request_batch(trajectory, batch)
        answers.update(decisions.answers)
        if decisions.input_tokens is not None:
            tokens.append(decisions.input_tokens)
    return Decisions(answers=answers, input_tokens=sum(tokens) if tokens else None)


def _request_batch(
    trajectory: Trajectory, questions: dict[str, dict[str, Any]]
) -> Decisions:
    try:
        response = httpx.post(
            settings.openrouter_decisions_url,
            headers={
                "Authorization": f"Bearer {settings.openrouter_api_key}",
                "Content-Type": "application/json",
            },
            json={
                "model": settings.ticket_evaluation_model,
                "state": trajectory.messages,
                "questions": questions,
            },
            timeout=REQUEST_TIMEOUT_SECONDS,
        )
    except httpx.HTTPError as exc:
        raise EvaluationError(f"Request failed: {type(exc).__name__}") from exc
    if response.status_code >= 400:
        raise EvaluationError(
            f"OpenRouter decisions failed ({response.status_code}): "
            f"{response.text[:500]}"
        )
    try:
        body = response.json()
    except ValueError as exc:
        raise EvaluationError("OpenRouter decisions returned no JSON") from exc
    return parse_decisions(body, trajectory, questions)


def parse_decisions(
    body: object, trajectory: Trajectory, questions: dict[str, dict[str, Any]]
) -> Decisions:
    if not isinstance(body, dict) or not isinstance(body.get("answers"), dict):
        raise EvaluationError("OpenRouter decisions response had no answers")
    raw_answers = body["answers"]
    answers: dict[str, dict[str, Any]] = {}
    for question_id, question in questions.items():
        raw = raw_answers.get(question_id)
        if not isinstance(raw, dict):
            continue
        choice = raw.get("choice")
        if choice not in question["criteria"]:
            continue
        answers[question_id] = {
            "choice": choice,
            "confidence": _number(raw.get("confidence")),
            "probabilities": {
                str(name): value
                for name, value in (raw.get("probabilities") or {}).items()
                if isinstance(value, int | float) and not isinstance(value, bool)
            }
            if isinstance(raw.get("probabilities"), dict)
            else {},
            "evidence": _evidence(raw.get("evidence"), trajectory),
        }
    if not answers:
        raise EvaluationError("OpenRouter decisions response had no usable answers")
    usage = body.get("usage")
    input_tokens = (
        usage.get("input_tokens")
        if isinstance(usage, dict) and isinstance(usage.get("input_tokens"), int)
        else None
    )
    return Decisions(answers=answers, input_tokens=input_tokens)


def _number(value: object) -> float | None:
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    return float(value)


# raven-1 quotes messages with the speaker or tool call in front: "USER: ...",
# "AGENT: Staff reply: ...", "RESULT draft_reply: {...}". The source label
# already says where a quote comes from.
_QUOTE_PREFIX = re.compile(
    r"^\s*(?:(?:USER|AGENT|ASSISTANT|SYSTEM|TOOL):\s*)?"
    r"(?:CALL \w+\([^)]*\)\s*)?(?:RESULT \w+:\s*)?"
    r"(?:Staff reply:\s*|Help assistant:\s*)?"
)


def clean_quote(text: str) -> str:
    return _QUOTE_PREFIX.sub("", text.strip(), count=1).strip() or text.strip()


def _evidence(raw: object, trajectory: Trajectory) -> list[dict[str, Any]]:
    """Evidence spans with the label of the message each one quotes.

    A span whose source points outside the messages is dropped: staff could
    not find it in the ticket.
    """
    if not isinstance(raw, list):
        return []
    spans: list[dict[str, Any]] = []
    for item in raw:
        if not isinstance(item, dict):
            continue
        text = item.get("text")
        if not isinstance(text, str) or not text.strip():
            continue
        sources = item.get("sources")
        labels = []
        if isinstance(sources, list):
            for source in sources:
                path = source.get("path") if isinstance(source, dict) else None
                label = trajectory.label_for(path)
                if label and label not in labels:
                    labels.append(label)
        if not labels:
            continue
        spans.append(
            {
                "text": clean_quote(text)[:EVIDENCE_TEXT_CHARS],
                "score": _number(item.get("score")),
                "sources": labels,
            }
        )
    spans.sort(key=lambda span: span["score"] or 0.0, reverse=True)
    return spans[:EVIDENCE_PER_ANSWER]
