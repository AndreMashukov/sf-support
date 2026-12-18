"""Staff drafts for billing tickets, grounded in the ticket's account evidence."""

from __future__ import annotations

import logging
import re
from calendar import month_name, monthrange
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Annotated, Literal

from pydantic import AwareDatetime, BaseModel, Field, ValidationError
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError

from app.db import SessionLocal
from app.models import Article, ArticleSource, ArticleStatus
from app.rag.ticket_graph import snapshot_only_brief
from app.support_bus.postgres_copy import get_account_snapshot

POLICY_PATH = "seed/plan-changes-and-pay-as-you-go.md"
logger = logging.getLogger(__name__)
UPGRADE = re.compile(r"\b(?:upgrad\w*|switch\w*|chang\w* (?:my |the )?plans?)\b", re.I)
OVERAGE = re.compile(r"\b(?:overages?|pay[ -]as[ -]you[ -]go)\b", re.I)
CHARGE = re.compile(r"\b(?:charg\w*|bill\w*|paid|paying|payment\w*|invoic\w*)\b", re.I)
CREDIT_BALANCE = re.compile(
    r"\b(?:how many (?:included )?credits|"
    r"(?:remaining|available) (?:included )?credits|"
    r"credits (?:are |do i have )?(?:left|remaining|available)|"
    r"included credit balance)\b",
    re.I,
)
MONTHS = {month_name[month].lower(): month for month in range(1, 13)}
MONTHS.update({name[:3]: month for name, month in MONTHS.items()})
MONTHS["sept"] = 9
MONTH = re.compile(
    rf"\b(?:(?P<key>\d{{4}}-(?:0[1-9]|1[0-2]))|"
    rf"(?P<name>{'|'.join(MONTHS)})(?:\.?\s+(?P<year>\d{{4}}))?)\b",
    re.I,
)
PeriodKey = Annotated[str, Field(pattern=r"^\d{4}-(?:0[1-9]|1[0-2])$")]
Count = Annotated[int, Field(strict=True, ge=0)]


class ConfirmedUpgrade(BaseModel):
    from_plan: str = Field(min_length=1)
    to_plan: str = Field(min_length=1)
    effective_at: AwareDatetime
    pre_upgrade_overage_credits: Count
    pre_upgrade_overage_cents: Count


class BillingPeriod(BaseModel):
    period_key: PeriodKey
    included_allowance: Count | None
    included_credits_used: Count
    included_credits_remaining: Count | None
    overage_credits: Count
    accrued_cents: Count
    collected_cents: Count
    collection_status: Literal["none", "outstanding", "in_progress", "collected"]
    upgrade: ConfirmedUpgrade | None


class BillingEvidence(BaseModel):
    v: Literal[1]
    status: Literal["available", "unavailable"]
    as_of: AwareDatetime
    current_period_key: PeriodKey
    periods: list[BillingPeriod] = Field(max_length=2)


def _previous_period_key(as_of: datetime) -> str:
    return (as_of.replace(day=1) - timedelta(days=1)).strftime("%Y-%m")


def _read_evidence(value: object) -> BillingEvidence | None:
    try:
        evidence = BillingEvidence.model_validate(value)
    except ValidationError:
        return None
    as_of = evidence.as_of.astimezone(UTC)
    current = as_of.strftime("%Y-%m")
    previous = _previous_period_key(as_of)
    keys = [period.period_key for period in evidence.periods]
    if (
        evidence.current_period_key != current
        or len(set(keys)) != len(keys)
        or any(key not in {current, previous} for key in keys)
    ):
        return None
    return evidence


def billing_evidence_for_staff(value: object) -> dict | None:
    """Validated evidence as stored in staff context, or None if unusable."""
    evidence = _read_evidence(value)
    return evidence.model_dump(mode="json") if evidence else None


def _published_policy() -> tuple[str, str] | None:
    try:
        with SessionLocal() as db:
            article = db.scalar(
                select(Article).where(
                    Article.seed_path == POLICY_PATH,
                    Article.status == ArticleStatus.published,
                    Article.source == ArticleSource.seed,
                )
            )
            if article is None:
                return None
            _, _, body = article.body_markdown.strip().partition("\n\n")
            policy, _, _ = body.partition("\n\n")
            return (article.title, policy.strip()) if policy.strip() else None
    except SQLAlchemyError:
        logger.warning("Published billing policy lookup failed")
        return None


def _requested_periods(query: str, as_of: datetime) -> set[str]:
    keys = set()
    for match in MONTH.finditer(query):
        key = match.group("key")
        if key:
            keys.add(key)
            continue
        name = match.group("name").lower()
        if name == "may" and not (
            match.group("year")
            or re.search(r"\b(?:for|in|from|during)\s+$", query[: match.start()], re.I)
            or re.match(r"\s+(?:overage|usage|bill|charge)", query[match.end() :], re.I)
        ):
            continue
        month = MONTHS[name]
        year = match.group("year") or as_of.year - (month > as_of.month)
        keys.add(f"{year}-{month:02d}")
    if re.search(r"\b(?:last|previous) month\b", query, re.I):
        keys.add(_previous_period_key(as_of))
    if re.search(r"\b(?:this|current) month\b", query, re.I):
        keys.add(as_of.strftime("%Y-%m"))
    return keys


def _matching_upgrade(
    period: BillingPeriod, evidence: BillingEvidence, query: str
) -> ConfirmedUpgrade | None:
    upgrade = period.upgrade
    if (
        upgrade is None
        or upgrade.effective_at > evidence.as_of
        or upgrade.effective_at.astimezone(UTC).strftime("%Y-%m") != period.period_key
    ):
        return None
    if re.search(r"\bfrom\s+[^.!?]+?\s+to\s+", query, re.I):
        source, destination = re.escape(upgrade.from_plan), re.escape(upgrade.to_plan)
        if not re.search(
            rf"\bfrom\s+(?:the\s+)?{source}(?:\s+plan)?\s+to\s+(?:the\s+)?{destination}\b",
            query,
            re.I,
        ):
            return None
    return upgrade


def _money(cents: int) -> str:
    return f"${Decimal(cents) / 100:,.2f}"


def _day_label(day: date) -> str:
    return f"{month_name[day.month]} {day.day}"


def _charge_paragraph(period: BillingPeriod, as_of: datetime) -> str:
    month_start = date.fromisoformat(f"{period.period_key}-01")
    month = month_name[month_start.month]
    checked = _day_label(as_of.date())
    if period.collection_status == "none":
        return f"As of {checked}, we show no pay-as-you-go charge for {month}."
    if period.collection_status == "collected":
        return (
            f"As of {checked}, we’ve collected {_money(period.collected_cents)} "
            f"for your pay-as-you-go usage in {month}."
        )

    outstanding = _money(max(0, period.accrued_cents - period.collected_cents))
    if period.collection_status == "in_progress":
        return (
            f"As of {checked}, we’re processing a payment of {outstanding} "
            f"for your pay-as-you-go usage in {month}."
        )
    if period.collected_cents:
        return (
            f"As of {checked}, we’ve collected {_money(period.collected_cents)} "
            f"for your {month} pay-as-you-go usage. {outstanding} is still pending."
        )

    usage = f"your {period.overage_credits:,} pay-as-you-go credits in {month}"
    if period.period_key != as_of.strftime("%Y-%m"):
        return f"As of {checked}, the {outstanding} for {usage} is still pending."
    days_in_month = monthrange(month_start.year, month_start.month)[1]
    billing_date = _day_label(month_start + timedelta(days=days_in_month))
    return (
        f"As of {checked}, we haven’t charged the {outstanding} for {usage}. "
        f"We expect to bill it on {billing_date} (UTC)."
    )


def _upgrade_paragraph(upgrade: ConfirmedUpgrade | None, period: BillingPeriod) -> str:
    if upgrade is None:
        return (
            "Your higher credit allowance applies to new usage after the upgrade. "
            "Any pay-as-you-go usage from before the upgrade stays on your balance "
            "and is billed separately from your subscription."
        )
    if (
        upgrade.pre_upgrade_overage_credits > 0
        and upgrade.pre_upgrade_overage_credits == period.overage_credits
        and upgrade.pre_upgrade_overage_cents == period.accrued_cents
    ):
        balance = (
            "Those pay-as-you-go credits were used before the upgrade, "
            "so they’re billed separately from your subscription."
        )
    elif upgrade.pre_upgrade_overage_credits > 0:
        balance = (
            f"That month’s pay-as-you-go usage includes "
            f"{upgrade.pre_upgrade_overage_credits:,} credits "
            f"({_money(upgrade.pre_upgrade_overage_cents)}) "
            "recorded before the upgrade."
        )
    else:
        balance = "Any pay-as-you-go usage is billed separately from your subscription."
    return (
        f"Your upgrade from {upgrade.from_plan} to {upgrade.to_plan} gives you "
        f"more included credits for new usage. {balance}"
    )


def _billing_facts(
    query: str, evidence: BillingEvidence, about_upgrade: bool
) -> tuple[list[str], list[str]]:
    as_of = evidence.as_of.astimezone(UTC)
    requested = _requested_periods(query, as_of)
    if len(requested) > 1:
        return [], ["Confirm which usage month the customer is asking about."]

    periods = {period.period_key: period for period in evidence.periods}
    key = evidence.current_period_key
    if not requested and CHARGE.search(query):
        previous = periods.get(_previous_period_key(as_of))
        if previous and (
            previous.accrued_cents
            or previous.collected_cents
            or previous.collection_status != "none"
        ):
            key = previous.period_key
    if requested:
        key = next(iter(requested))
    elif about_upgrade:
        key = next(
            (
                period_key
                for period_key in sorted(periods, reverse=True)
                if _matching_upgrade(periods[period_key], evidence, query)
            ),
            key,
        )
    period = periods.get(key)
    if period is None:
        return [], [f"Verify account usage and collection status for {key}."]

    statements = [_charge_paragraph(period, as_of)]
    review = []
    if about_upgrade:
        upgrade = _matching_upgrade(period, evidence, query)
        statements.append(_upgrade_paragraph(upgrade, period))
        if upgrade is None:
            review.append("Verify the effective upgrade and any pre-upgrade overage.")
    if (
        key == evidence.current_period_key
        and period.included_credits_remaining is not None
        and CREDIT_BALANCE.search(query)
    ):
        statements.append(
            f"As of {_day_label(as_of.date())}, you had "
            f"{period.included_credits_remaining:,} included credits remaining."
        )
    if period.collection_status == "in_progress" or (
        period.collection_status == "outstanding" and key != evidence.current_period_key
    ):
        review.append("Verify any collection activity since the ticket was filed.")
    return statements, review


def prepare_billing_reply(
    *, query: str, user_id: str, ticket_id: str, billing_evidence: object
) -> dict:
    evidence = _read_evidence(billing_evidence)
    snapshot = get_account_snapshot(user_id)
    context = {
        "ticket_id": ticket_id,
        "snapshot": snapshot,
        "snapshot_missing": snapshot is None,
        "billing_evidence": billing_evidence_for_staff(billing_evidence),
        "billing_review": [],
        "article_titles": [],
        "enough_context": False,
        "copilot_error": None,
    }
    result = {
        "staff_context": context,
        "suggested_reply": None,
        "suggested_citations": [],
    }
    about_upgrade = bool(UPGRADE.search(query))
    if not about_upgrade and not OVERAGE.search(query):
        context["billing_review"] = [
            "Review this billing question and the account evidence."
        ]
        context["no_draft_reason"] = "This billing question needs staff review."
        if snapshot:
            result["suggested_reply"] = snapshot_only_brief(snapshot)
        return result

    policy = _published_policy()
    if policy is None:
        context["billing_review"] = [
            "Verify the applicable billing policy before replying."
        ]
        context["no_draft_reason"] = (
            "Plan-change and pay-as-you-go Help is unavailable."
        )
        return result

    title, policy_text = policy
    if evidence is None or evidence.status != "available":
        facts, review = [], ["Verify the account's usage, upgrade, and payment status."]
    else:
        facts, review = _billing_facts(query, evidence, about_upgrade)
    context.update(billing_review=review, article_titles=[title], enough_context=True)
    introduction = (
        "Thank you for reaching out about your pay-as-you-go balance after the upgrade."
        if about_upgrade
        else "Thank you for reaching out about your pay-as-you-go billing."
    )
    result["suggested_reply"] = "\n\n".join(
        [
            "Dear StudyForge member,",
            introduction,
            *(facts or [policy_text]),
            "Kind regards,\nStudyForge Support",
        ]
    )
    result["suggested_citations"] = [title]
    return result
