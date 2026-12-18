"""Turn one ticket into the Chat Completions message list raven-1 reads.

The record is built from Postgres only. Pipeline steps (triage, the account
snapshot, billing evidence, the draft) become tool calls with results, so the
evaluator can cite them as evidence. Message text is masked: emails, card-like
numbers and URL query strings never leave SFS. The user's email is not sent.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import Any

MAX_MESSAGE_CHARS = 4000

_EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
_CARD = re.compile(r"\b(?:\d[ -]?){12,19}\b")
_URL_QUERY = re.compile(r"(https?://[^\s?#]+)[?#][^\s]*")
# Record ids written into text (Firestore ids, tokens): letters and digits, 16+.
_RECORD_ID = re.compile(
    r"\b(?=[A-Za-z0-9_-]*\d)(?=[A-Za-z0-9_-]*[A-Za-z])[A-Za-z0-9_-]{16,}\b"
)
# Keys in pipeline results that identify people or records, not the problem.
_DROPPED_KEYS = {
    "ticket_id",
    "user_id",
    "usage_limits_setup_id",
    "langsmith_run_id",
    "chunk_ids",
}


def mask_text(text: str) -> str:
    masked = _EMAIL.sub("[email]", text)
    masked = _CARD.sub("[number]", masked)
    masked = _URL_QUERY.sub(r"\1", masked)
    masked = _RECORD_ID.sub("[id]", masked)
    if len(masked) > MAX_MESSAGE_CHARS:
        masked = masked[:MAX_MESSAGE_CHARS] + " [cut]"
    return masked


def _clean(value: Any) -> Any:
    if isinstance(value, dict):
        return {
            key: _clean(item)
            for key, item in value.items()
            if key not in _DROPPED_KEYS and not key.endswith("_email")
        }
    if isinstance(value, list):
        return [_clean(item) for item in value]
    if isinstance(value, str):
        return mask_text(value)
    return value


@dataclass
class Trajectory:
    """Messages for raven-1 and a label for each, by position."""

    messages: list[dict[str, Any]] = field(default_factory=list)
    labels: list[str] = field(default_factory=list)

    def add(self, message: dict[str, Any], label: str) -> None:
        self.messages.append(message)
        self.labels.append(label)

    def label_for(self, path: object) -> str | None:
        """Label of the message an evidence path points into."""
        if not isinstance(path, list) or not path:
            return None
        index = path[0]
        if isinstance(index, bool) or not isinstance(index, int):
            return None
        if 0 <= index < len(self.labels):
            return self.labels[index]
        return None


def _tool_step(
    trajectory: Trajectory,
    *,
    call_id: str,
    name: str,
    result: Any,
    label: str,
) -> None:
    trajectory.add(
        {
            "role": "assistant",
            "content": f"Support pipeline step: {name}.",
            "tool_calls": [
                {
                    "id": call_id,
                    "type": "function",
                    "function": {"name": name, "arguments": "{}"},
                }
            ],
        },
        f"{label} call",
    )
    trajectory.add(
        {
            "role": "tool",
            "tool_call_id": call_id,
            "content": json.dumps(_clean(result), ensure_ascii=False, default=str),
        },
        label,
    )


def _draft_result(record: dict[str, Any], context: dict[str, Any]) -> dict[str, Any]:
    return {
        "suggested_reply": record.get("suggested_reply"),
        "articles": list(context.get("article_titles") or []),
        "enough_context": context.get("enough_context"),
        "no_draft_reason": context.get("no_draft_reason"),
        "billing_review": context.get("billing_review"),
        "error": context.get("copilot_error"),
    }


def _triage_result(triage: object) -> dict[str, Any] | None:
    if not isinstance(triage, dict):
        return None
    return {
        "category": triage.get("category"),
        "confidence": triage.get("confidence"),
        "title": triage.get("title"),
        "reason": triage.get("reason"),
    }


def build_trajectory(record: dict[str, Any]) -> Trajectory:
    """record: a ticket as load_ticket_record returns it."""
    trajectory = Trajectory()
    context = record.get("staff_context")
    if not isinstance(context, dict):
        context = {}
    trajectory.add(
        {
            "role": "system",
            "content": (
                "StudyForge support ticket. Category the user picked: "
                f"{record.get('category')}. "
                f"Page: {record.get('url_path') or 'unknown'}. "
                "Assistant messages that start with 'Staff reply:' were sent to "
                "the user by support staff. Tool results are internal pipeline "
                "output that only staff see."
            ),
        },
        "ticket",
    )
    messages = list(record.get("messages") or [])
    first_user = next(
        (index for index, item in enumerate(messages) if item["author"] == "user"),
        None,
    )
    if first_user is not None:
        # Help-bot messages before the first user message are from Ask; they
        # stay in order before it.
        for item in messages[:first_user]:
            _add_message(trajectory, item)
        _add_message(trajectory, messages[first_user])
        later = messages[first_user + 1 :]
    else:
        later = messages

    triage = _triage_result(context.get("triage"))
    _tool_step(
        trajectory,
        call_id="call_triage",
        name="triage_ticket",
        result=triage or {"result": "Triage did not run or failed."},
        label="triage",
    )
    snapshot = context.get("snapshot")
    _tool_step(
        trajectory,
        call_id="call_snapshot",
        name="account_snapshot",
        result=snapshot if isinstance(snapshot, dict) else {"result": "No snapshot."},
        label="account snapshot",
    )
    evidence = context.get("billing_evidence")
    if isinstance(evidence, dict):
        _tool_step(
            trajectory,
            call_id="call_billing",
            name="billing_evidence",
            result=evidence,
            label="billing evidence",
        )
    help_search = record.get("help_search")
    if isinstance(help_search, dict):
        _tool_step(
            trajectory,
            call_id="call_help",
            name="search_help",
            result=help_search,
            label="help search",
        )
    _tool_step(
        trajectory,
        call_id="call_draft",
        name="draft_reply",
        result=_draft_result(record, context),
        label="suggested reply",
    )
    for item in later:
        _add_message(trajectory, item)
    if record.get("status") == "closed":
        closed_by_user = bool(record.get("closed_by")) and record.get(
            "closed_by"
        ) == record.get("user_id")
        _tool_step(
            trajectory,
            call_id="call_close",
            name="close_ticket",
            result={
                "closed_by": "user" if closed_by_user else "staff",
                "closed_at": record.get("closed_at"),
            },
            label="close",
        )
    return trajectory


_PREFIXES = {"user": "user message", "staff": "staff reply"}


def _add_message(trajectory: Trajectory, item: dict[str, Any]) -> None:
    body = mask_text(str(item.get("body") or ""))
    author = item.get("author")
    prefix = _PREFIXES.get(str(author), "help assistant")
    count = sum(label.startswith(f"{prefix} ") for label in trajectory.labels) + 1
    label = f"{prefix} {count}"
    if author == "user":
        trajectory.add({"role": "user", "content": body}, label)
    elif author == "staff":
        trajectory.add({"role": "assistant", "content": f"Staff reply: {body}"}, label)
    else:
        trajectory.add(
            {"role": "assistant", "content": f"Help assistant: {body}"}, label
        )


def url_path(url: str | None) -> str | None:
    if not url:
        return None
    match = re.match(r"^[a-z]+://[^/]+(/[^?#]*)?", url.strip(), re.I)
    if match:
        return match.group(1) or "/"
    return url.split("?", 1)[0].split("#", 1)[0] or None
