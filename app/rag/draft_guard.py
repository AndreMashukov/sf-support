"""Code checks that keep account data out of a reply drafted for the user."""

from __future__ import annotations

import re

# Field labels from the account snapshot and claims about what is recorded.
# Help text about pay-as-you-go or credits in general stays allowed.
ACCOUNT_DATA = re.compile(
    r"\b(subscription status|billing status|usage limits setup|"
    r"current period end|cancel at period end|account data|"
    r"spent credits|included credits\s*:|pay as you go\s*:)"
    r"|\bnot recorded\b",
    re.I,
)

DISCARDED_REASON = (
    "The draft quoted account data, so it was discarded. "
    "The account snapshot is in the details panel."
)


def account_data_in_draft(reply: str) -> str | None:
    """Return the first account-data phrase in a draft, or None if clean."""
    match = ACCOUNT_DATA.search(reply or "")
    return match.group(0) if match else None
