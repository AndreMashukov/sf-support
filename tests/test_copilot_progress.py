from app.support_bus.copilot_progress import copilot_progress


def test_pending_when_copilot_has_not_saved() -> None:
    progress = copilot_progress(None, None)
    assert progress["state"] == "pending"
    assert progress["steps"][0]["status"] == "done"


def test_cited_draft_when_grade_passed() -> None:
    progress = copilot_progress(
        {
            "snapshot_missing": False,
            "article_titles": ["Credits"],
            "enough_context": True,
            "langsmith_run_id": "run-1",
        },
        "See Credits.",
    )
    assert progress["state"] == "draft"
    assert progress["langsmith_run_id"] == "run-1"


def test_snapshot_brief_when_grade_refused() -> None:
    progress = copilot_progress(
        {
            "snapshot_missing": False,
            "article_titles": [],
            "enough_context": False,
            "no_draft_reason": "Not enough",
        },
        "Account data",
    )
    assert progress["state"] == "brief"
    assert progress["label"] == "Snapshot brief"


def _snapshot_detail(context: dict) -> str:
    steps = copilot_progress(context, None)["steps"]
    return next(step["detail"] for step in steps if step["id"] == "snapshot")


def test_snapshot_step_detail_states() -> None:
    assert _snapshot_detail({"snapshot_missing": True}) == "Missing"
    snapshot = {"updated_at": "2026-12-03T09:12:00+00:00", "period_key": "2026-12"}
    current = {"snapshot": {**snapshot, "spend_is_current": True}}
    assert _snapshot_detail(current) == "Loaded, as of 2026-12-03"
    stale = {"snapshot": {**snapshot, "spend_is_current": False}}
    assert _snapshot_detail(stale) == (
        "Loaded, as of 2026-12-03. Spend is from 2026-12, not this month"
    )
