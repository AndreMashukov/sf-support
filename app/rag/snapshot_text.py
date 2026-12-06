"""Account snapshot as text, shared by the brief, draft prompt, and eval judge."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from app.support_bus.postgres_copy import current_period_key


def _as_of(value: object) -> str:
    if not isinstance(value, str):
        return "unknown time"
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return "unknown time"
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    return parsed.astimezone(UTC).strftime("%Y-%m-%d %H:%M UTC")


def snapshot_lines(snapshot: dict[str, Any], now: datetime | None = None) -> list[str]:
    """Spend is shown as current only when its period is the current UTC month."""
    current = current_period_key(now)
    period = snapshot.get("period_key")
    spent = snapshot.get("spent_credits")
    as_of = _as_of(snapshot.get("updated_at"))
    lines = [
        f"Account data (not a help article), as of {as_of}:",
        f"subscription status: {snapshot.get('subscription_status')}",
        f"billing status: {snapshot.get('billing_status')}",
        f"usage limits setup: {snapshot.get('usage_limits_setup_id')}",
        f"current period end: {snapshot.get('current_period_end')}",
        f"cancel at period end: {snapshot.get('cancel_at_period_end')}",
        f"pay as you go: {snapshot.get('pay_as_you_go_enabled')}",
        f"included credits: {snapshot.get('included_credits')}",
    ]
    if period == current:
        lines.append(f"spent credits ({current}): {spent}")
        return lines
    where = f"in {period}" if period else "in an unknown period"
    lines.append(f"spent credits ({current}): not recorded for this period")
    lines.append(f"  (last recorded: {spent} {where})")
    return lines
