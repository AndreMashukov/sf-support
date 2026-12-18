"""Live eval for ticket triage. Calls the real model; not run in CI.

    python -m app.rag.ticket_triage_eval

Prints each case and exits non-zero when category accuracy is below the bar.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

from app.rag import chat as rag_chat
from app.rag.ticket_triage import TITLE_MAX_CHARS, triage_ticket

CASES_PATH = Path(__file__).resolve().parents[2] / "evals" / "triage" / "cases.json"
ACCURACY_BAR = 0.9


def load_cases(path: Path = CASES_PATH) -> list[dict[str, Any]]:
    cases = json.loads(path.read_text(encoding="utf-8"))
    for case in cases:
        if case.get("expected") not in ("bug", "billing") or not case.get("query"):
            raise ValueError(f"Bad triage case: {case.get('id')}")
    return cases


def score(cases: list[dict[str, Any]]) -> dict[str, Any]:
    rows = []
    for case in cases:
        triage = triage_ticket(query=case["query"])
        rows.append(
            {
                "id": case["id"],
                "expected": case["expected"],
                "category": triage.category if triage else None,
                "confidence": triage.confidence if triage else None,
                "title": triage.title if triage else None,
            }
        )
    answered = [row for row in rows if row["category"]]
    correct = [row for row in rows if row["category"] == row["expected"]]
    high = [row for row in rows if row["confidence"] == "high"]
    high_correct = [row for row in high if row["category"] == row["expected"]]
    titled = [row for row in rows if row["title"]]
    return {
        "rows": rows,
        "accuracy": len(correct) / len(rows) if rows else 0.0,
        "answered": len(answered),
        "high_confidence": len(high),
        "high_confidence_accuracy": (len(high_correct) / len(high) if high else 0.0),
        "titled": len(titled),
        "titles_within_limit": all(
            len(row["title"]) <= TITLE_MAX_CHARS for row in titled
        ),
    }


def main() -> int:
    if not rag_chat.chat_configured():
        print("TOGETHER_AI_API_KEY is not set", file=sys.stderr)
        return 2
    result = score(load_cases())
    for row in result["rows"]:
        mark = "ok " if row["category"] == row["expected"] else "BAD"
        print(
            f"{mark} {row['id']:<30} expected={row['expected']:<7} "
            f"got={row['category']!s:<7} {row['confidence']!s:<4} "
            f"title={row['title']!r}"
        )
    total = len(result["rows"])
    print(
        f"\naccuracy {result['accuracy']:.0%} ({total} cases), "
        f"high-confidence {result['high_confidence']}/{total} at "
        f"{result['high_confidence_accuracy']:.0%}, "
        f"titled {result['titled']}/{total}"
    )
    return 0 if result["accuracy"] >= ACCURACY_BAR else 1


if __name__ == "__main__":
    raise SystemExit(main())
