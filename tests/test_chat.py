from app.rag.chat import _parse_json_content, generate_cited_answer


def test_staff_draft_prompt_labels_stale_spend(monkeypatch) -> None:
    from app.rag.chat import draft_staff_reply
    from app.support_bus.postgres_copy import current_period_key

    captured = []
    monkeypatch.setattr("app.rag.chat.chat_configured", lambda: True)

    class FakeModel:
        def invoke(self, messages):
            captured.extend(messages)
            return type(
                "Reply",
                (),
                {"content": '{"answer": "Draft", "citation_titles": ["Credits"]}'},
            )()

    monkeypatch.setattr("app.rag.chat._chat_model", lambda **_kwargs: FakeModel())
    draft_staff_reply(
        "What is my balance?",
        [{"article_title": "Credits", "text": "Included credits reset monthly."}],
        {"period_key": "2000-01", "spent_credits": 140, "included_credits": 150},
    )
    system, human = (message.content for message in captured)
    assert "Quote spent credits exactly only when" in system
    assert "Do not quote the last recorded number as current spend" in system
    assert (
        f"spent credits ({current_period_key()}): not recorded for this period" in human
    )
    assert "last recorded: 140 in 2000-01" in human
    assert "included credits: 150" in human


def test_parse_json_content_extracts_object() -> None:
    parsed = _parse_json_content(
        'Here is JSON:\n{"enough_context": true, "reason": ""}'
    )
    assert parsed == {"enough_context": True, "reason": ""}


def test_generate_filters_unknown_citation_titles(monkeypatch) -> None:
    monkeypatch.setattr("app.rag.chat.chat_configured", lambda: True)

    class FakeModel:
        def invoke(self, _messages):
            return type(
                "R",
                (),
                {
                    "content": (
                        '{"answer": "Use directories.", '
                        '"citation_titles": ["Real FAQ", "Invented"]}'
                    )
                },
            )()

    monkeypatch.setattr("app.rag.chat._chat_model", lambda **_kwargs: FakeModel())

    chunks = [{"article_title": "Real FAQ", "text": "Directories hold documents."}]
    answer, citations = generate_cited_answer("How do directories work?", chunks)
    assert answer == "Use directories."
    assert citations == ["Real FAQ"]
