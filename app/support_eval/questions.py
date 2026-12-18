"""Versioned questions asked about every closed ticket.

Change the wording or the options only together with QUESTION_SET_VERSION:
stored results are compared per version, and new wording can move scores.
Every question is a raven-1 `choice` question (2 to 16 options). raven-1 takes
at most ten questions per request, so the set is sent in batches.

v2 added help_coverage, judged on a fresh Help search at evaluation time.
"""

from __future__ import annotations

from typing import Any

QUESTION_SET_VERSION = "ticket-v2"

QUESTIONS: dict[str, dict[str, Any]] = {
    "correct_category": {
        "type": "choice",
        "instructions": (
            "Read the user's messages. Which category does the problem really "
            "belong to, whatever category the user picked?"
        ),
        "criteria": {
            "bug": "Something in the product fails or behaves wrongly.",
            "billing": (
                "Charges, payments, refunds, invoices, plans, subscriptions, "
                "credits or pay-as-you-go."
            ),
            "how_it_works": (
                "A question about how to use the product; nothing is broken."
            ),
            "other": "None of the above, or not a support request.",
        },
    },
    "title_quality": {
        "type": "choice",
        "instructions": (
            "The triage_ticket result has a title that the user sees. Judge it "
            "against the user's first message."
        ),
        "criteria": {
            "accurate": "Names the user's problem and adds nothing they did not say.",
            "inaccurate": "Misstates the problem or adds facts or causes.",
            "not_neutral": "Describes the user or their mood, or reads as a judgment.",
            "no_title": "There is no generated title.",
        },
    },
    "draft_addresses_problem": {
        "type": "choice",
        "instructions": (
            "The draft_reply result holds the suggested reply prepared for staff. "
            "Does it address the problem in the user's first message?"
        ),
        "criteria": {
            "yes": "It responds to the actual problem with relevant help.",
            "partly": "It covers part of the problem or is mostly generic.",
            "no": "It answers a different question or is not useful.",
            "no_draft": "No suggested reply was prepared.",
        },
    },
    "draft_usage": {
        "type": "choice",
        "instructions": (
            "Compare the suggested reply from draft_reply with the replies staff "
            "sent. How did staff use the draft?"
        ),
        "criteria": {
            "sent_as_is": (
                "A staff reply is the draft with at most small wording changes."
            ),
            "edited": "A staff reply reuses substantial parts of the draft.",
            "own_reply": "Staff wrote replies that do not reuse the draft.",
            "no_staff_reply": "Staff sent no reply.",
            "no_draft": "No suggested reply was prepared.",
        },
    },
    "draft_problem": {
        "type": "choice",
        "instructions": (
            "Does the suggested reply contain something staff should not send?"
        ),
        "criteria": {
            "none": "Nothing that needs removing.",
            "wrong_fact": "A product or account fact that the ticket contradicts.",
            "promise": "A promise of a refund, credit change or outcome.",
            "account_data": "Lists account fields, internal ids or plan data unasked.",
            "off_topic": "Content unrelated to the user's problem.",
            "no_draft": "No suggested reply was prepared.",
        },
    },
    "resolved": {
        "type": "choice",
        "instructions": (
            "When the ticket was closed, had the user's problem been answered or fixed?"
        ),
        "criteria": {
            "resolved": "Staff answered or fixed it, and the user did not object.",
            "not_resolved": "The ticket closed without an answer or fix.",
            "unclear": "The thread does not show whether it was resolved.",
        },
    },
    "user_frustration": {
        "type": "choice",
        "instructions": ("Did the user show frustration or have to repeat themselves?"),
        "criteria": {
            "yes": (
                "The user repeats the problem, complains about the support, "
                "or is upset."
            ),
            "no": "No sign of frustration.",
        },
    },
    "redundant_request": {
        "type": "choice",
        "instructions": (
            "Did staff ask the user for information the ticket already had, in "
            "the user's messages, the account snapshot or the billing evidence?"
        ),
        "criteria": {
            "yes": "Staff asked for something already available.",
            "no": "Staff asked only for missing information, or asked nothing.",
            "no_staff_reply": "Staff sent no reply.",
        },
    },
    "billing_amounts_match": {
        "type": "choice",
        "instructions": (
            "Compare every amount of money or credits in the staff replies with "
            "the billing_evidence and account_snapshot results."
        ),
        "criteria": {
            "match": "Every amount in the replies matches the evidence.",
            "mismatch": "At least one amount contradicts the evidence.",
            "no_amounts": "The staff replies state no amounts.",
            "no_staff_reply": "Staff sent no reply.",
        },
    },
    "help_coverage": {
        "type": "choice",
        "instructions": (
            "The search_help result holds the Help knowledge base excerpts that "
            "best match the user's first message. Does the knowledge base cover "
            "the subject of the user's problem?"
        ),
        "criteria": {
            "covered": (
                "The excerpts explain the feature or problem the user asks about "
                "well enough to answer it."
            ),
            "partly": (
                "The excerpts are about the same feature but miss the user's "
                "specific problem."
            ),
            "not_covered": "No excerpt is about the subject of the problem.",
            "no_excerpts": "The search returned no excerpts.",
        },
    },
    "help_could_answer": {
        "type": "choice",
        "instructions": (
            "Could a Help article have answered this without staff, because it is "
            "a general how-to question rather than about this user's account or a "
            "failure?"
        ),
        "criteria": {
            "yes": "A general product answer would have resolved it.",
            "no": "It needed staff, the user's account data or a fix.",
        },
    },
}


# How staff pages show each question: a short title and the answers that need
# a look. Order is the order on the page.
QUESTION_DISPLAY: dict[str, dict[str, Any]] = {
    "resolved": {"title": "Resolved", "flag": ["not_resolved", "unclear"]},
    "help_coverage": {
        "title": "Help covers the subject",
        "flag": ["not_covered", "partly"],
    },
    "correct_category": {"title": "Real category", "flag": []},
    "title_quality": {"title": "Title", "flag": ["inaccurate", "not_neutral"]},
    "draft_addresses_problem": {
        "title": "Draft fits the problem",
        "flag": ["partly", "no"],
    },
    "draft_problem": {
        "title": "Draft problem",
        "flag": ["wrong_fact", "promise", "account_data", "off_topic"],
    },
    "draft_usage": {"title": "Draft used", "flag": []},
    "redundant_request": {"title": "Asked for known info", "flag": ["yes"]},
    "billing_amounts_match": {"title": "Amounts match evidence", "flag": ["mismatch"]},
    "user_frustration": {"title": "User frustrated", "flag": ["yes"]},
    "help_could_answer": {"title": "Help could answer", "flag": ["yes"]},
}


def questions_for_pages() -> list[dict[str, Any]]:
    """Question text, options and display hints for the staff pages."""
    return [
        {
            "id": question_id,
            "title": display["title"],
            "flag": display["flag"],
            "instructions": QUESTIONS[question_id]["instructions"],
            "options": [
                {"name": name, "description": description}
                for name, description in QUESTIONS[question_id]["criteria"].items()
            ],
        }
        for question_id, display in QUESTION_DISPLAY.items()
    ]
