from app.rag.chat import _parse_json_content, generate_cited_answer


def test_staff_draft_prompt_has_no_account_data(monkeypatch) -> None:
    from app.rag.chat import draft_staff_reply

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
    assert draft_staff_reply(
        "The quiz never loads",
        [{"article_title": "Credits", "text": "Included credits reset monthly."}],
    ) == ("Draft", ["Credits"])
    system, human = (message.content for message in captured)
    assert "You have no account data" in system
    assert "Account data" not in human
    assert "subscription status" not in human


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
