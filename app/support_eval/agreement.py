"""How often raven-1 agrees with staff, per question.

Usage:
    python -m app.support_eval.agreement labels.json evaluations.json

labels.json: {"<ticket id>": {"<question id>": "<choice>", ...}, ...}, written by
staff who read the ticket without looking at raven's answers.
evaluations.json: the body of GET /api/evaluations.

Trust a question's answers only once it has enough labelled tickets and its
agreement (Cohen's kappa) is high; reword or drop the others.
"""

from __future__ import annotations

import json
import sys
from collections import Counter
from typing import Any

from app.support_eval.questions import QUESTIONS


def cohen_kappa(pairs: list[tuple[str, str]]) -> float | None:
    """Agreement beyond chance. None when it is undefined (no pairs, or both
    sides always gave the same single answer)."""
    if not pairs:
        return None
    total = len(pairs)
    observed = sum(left == right for left, right in pairs) / total
    left_counts = Counter(left for left, _ in pairs)
    right_counts = Counter(right for _, right in pairs)
    expected = sum(
        left_counts[choice] * right_counts[choice] for choice in left_counts
    ) / (total * total)
    if expected == 1:
        return None
    return (observed - expected) / (1 - expected)


def agreement(
    labels: dict[str, dict[str, str]], evaluations: list[dict[str, Any]]
) -> dict[str, dict[str, Any]]:
    by_ticket = {
        item["ticket_id"]: item.get("answers") or {}
        for item in evaluations
        if item.get("status") == "done"
    }
    report: dict[str, dict[str, Any]] = {}
    for question_id in QUESTIONS:
        pairs = []
        for ticket_id, ticket_labels in labels.items():
            human = ticket_labels.get(question_id)
            answer = by_ticket.get(ticket_id, {}).get(question_id)
            if human is None or not isinstance(answer, dict):
                continue
            pairs.append((human, str(answer.get("choice"))))
        kappa = cohen_kappa(pairs)
        report[question_id] = {
            "tickets": len(pairs),
            "agreement": (
                sum(left == right for left, right in pairs) / len(pairs)
                if pairs
                else None
            ),
            "kappa": round(kappa, 3) if kappa is not None else None,
            "disagreements": [
                {"human": left, "raven": right}
                for left, right in pairs
                if left != right
            ],
        }
    return report


def main(argv: list[str]) -> int:
    if len(argv) != 2:
        print(__doc__)
        return 2
    with open(argv[0], encoding="utf-8") as handle:
        labels = json.load(handle)
    with open(argv[1], encoding="utf-8") as handle:
        evaluations = json.load(handle).get("items", [])
    print(json.dumps(agreement(labels, evaluations), indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
