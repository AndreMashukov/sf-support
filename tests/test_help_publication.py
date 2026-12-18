import os
import uuid

import pytest
from sqlalchemy import create_engine, delete, select, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import sessionmaker

from app import db
from app.models import Article, ArticleSource, ArticleStatus, Chunk
from app.publish_help import publish_help
from app.rag import chat, graph, hybrid, index, ticket_graph


@pytest.fixture
def help_sessions(monkeypatch):
    raw_url = os.environ.get("HELP_TEST_DATABASE_URL")
    if not raw_url:
        pytest.skip("Set HELP_TEST_DATABASE_URL to a local Postgres server")
    url = make_url(raw_url)
    if url.host not in {"127.0.0.1", "localhost", "::1"}:
        pytest.fail("Help publication tests require loopback Postgres")

    name = f"help_test_{uuid.uuid4().hex}"
    control = create_engine(url, isolation_level="AUTOCOMMIT")
    with control.connect() as connection:
        connection.execute(text(f'CREATE DATABASE "{name}"'))
    engine = create_engine(url.set(database=name))
    monkeypatch.setattr(db, "engine", engine)
    monkeypatch.setattr(hybrid, "embeddings_configured", lambda: False)
    try:
        db.ensure_schema()
        sessions = sessionmaker(bind=engine, autoflush=False)
        monkeypatch.setattr(hybrid, "SessionLocal", sessions)
        yield sessions
    finally:
        engine.dispose()
        with control.connect() as connection:
            connection.execute(text(f'DROP DATABASE "{name}" WITH (FORCE)'))
        control.dispose()


def test_publish_reconcile_and_search(help_sessions, tmp_path, monkeypatch):
    def embeddings(chunks, *, role):
        assert role == "passage"
        return [[1.0] + [0.0] * (db.EMBEDDING_DIMENSIONS - 1) for _ in chunks]

    monkeypatch.setattr(index, "embed_texts", embeddings)
    guide = tmp_path / "support-tickets.md"
    guide.write_text("# Support tickets\n\nClosed tickets retain replies.\n")
    legacy = tmp_path / "faq.md"
    legacy.write_text("# FAQ\n\nFind generation help.\n")
    (tmp_path / "internal.md").write_text("# Internal\n\nPrivate playbook.\n")
    filenames = (guide.name, legacy.name)

    with help_sessions.begin() as session:
        session.add(
            Article(
                title="Staff article",
                body_markdown="Staff-authored Help.",
                source=ArticleSource.staff,
                status=ArticleStatus.published,
            )
        )
        report = publish_help(session, tmp_path, filenames)
    assert report["chunk_counts"] == {"seed/support-tickets.md": 1, "seed/faq.md": 1}

    with help_sessions() as session:
        article = session.scalar(
            select(Article).where(Article.title == "Support tickets")
        )
        article_id = article.id
        chunk_id = session.scalar(
            select(Chunk.id).where(Chunk.article_id == article_id)
        )
        assert (
            hybrid.hybrid_search("closed tickets", db=session)[0].text
            == guide.read_text().strip()
        )
        assert hybrid.hybrid_search("private playbook", db=session) == []

    with help_sessions.begin() as session:
        assert publish_help(session, tmp_path, filenames) == report
        assert (
            session.scalar(select(Chunk.id).where(Chunk.article_id == article_id))
            == chunk_id
        )
        session.execute(delete(Chunk).where(Chunk.id == chunk_id))
    with help_sessions.begin() as session:
        assert publish_help(session, tmp_path, filenames) == report
        assert (
            session.scalar(select(Chunk.id).where(Chunk.article_id == article_id))
            != chunk_id
        )

    guide.write_text(
        "# Support tickets\n\nThe thread becomes read-only after closure.\n"
    )
    with help_sessions.begin() as session:
        assert publish_help(session, tmp_path, (guide.name,))["retired"] == [
            "seed/faq.md"
        ]
    with help_sessions() as session:
        assert session.get(Article, article_id).body_markdown == guide.read_text()
        assert (
            session.scalar(select(Article.status).where(Article.title == "FAQ"))
            == ArticleStatus.draft
        )
        assert (
            session.scalar(
                select(Article.status).where(Article.title == "Staff article")
            )
            == ArticleStatus.published
        )
        assert hybrid.hybrid_search("generation help", db=session) == []

    with help_sessions.begin() as session:
        assert publish_help(session, tmp_path, filenames) == report


def test_missing_file_and_embedding_failure_keep_previous_index(
    help_sessions, tmp_path, monkeypatch
):
    faq = tmp_path / "faq.md"
    guide = tmp_path / "support-tickets.md"
    original = "# FAQ\n\nPreviously published Help.\n"
    faq.write_text(original)
    monkeypatch.setattr(
        index,
        "embed_texts",
        lambda chunks, **_: [[1.0] * db.EMBEDDING_DIMENSIONS for _ in chunks],
    )
    with help_sessions.begin() as session:
        publish_help(session, tmp_path, (faq.name,))

    faq.write_text("# FAQ\n\nProposed update to publish.\n")
    filenames = (faq.name, guide.name)
    with pytest.raises(FileNotFoundError), help_sessions.begin() as session:
        publish_help(session, tmp_path, filenames)

    guide.write_text("# Tickets\n\nFail this embedding.\n")
    embed = index.embed_texts

    def embeddings(chunks, *, role):
        if "Fail this embedding" in chunks[0]:
            raise RuntimeError("embedding unavailable")
        return embed(chunks, role=role)

    monkeypatch.setattr(index, "embed_texts", embeddings)
    with (
        pytest.raises(RuntimeError, match="embedding unavailable"),
        help_sessions.begin() as session,
    ):
        publish_help(session, tmp_path, filenames)
    with help_sessions() as session:
        assert session.scalars(select(Article.body_markdown)).all() == [original]
        assert session.scalars(select(Chunk.text)).all() == [original.strip()]


def test_published_ticket_help_feeds_both_graphs(help_sessions, monkeypatch):
    vector = [1.0] * db.EMBEDDING_DIMENSIONS
    monkeypatch.setattr(
        index,
        "embed_texts",
        lambda chunks, **_: [vector for _ in chunks],
    )
    monkeypatch.setattr(hybrid, "embeddings_configured", lambda: True)
    monkeypatch.setattr(hybrid, "embed_text", lambda *args, **kwargs: vector)
    monkeypatch.setenv("LANGSMITH_TRACING", "false")
    monkeypatch.setenv("LANGCHAIN_TRACING_V2", "false")
    monkeypatch.setattr(chat, "chat_configured", lambda: True)
    monkeypatch.setattr(chat, "grade_context", lambda *args: (True, ""))
    monkeypatch.setattr(ticket_graph, "get_account_snapshot", lambda _: None)

    def reply_from_help(_query, chunks, *_conversation):
        article = chunks[0]
        assert "conversation is read-only after closure" in article["text"]
        return "Yes. Open the closed ticket to read the replies.", [
            article["article_title"]
        ]

    monkeypatch.setattr(chat, "generate_cited_answer", reply_from_help)
    monkeypatch.setattr(chat, "draft_staff_reply", reply_from_help)
    with help_sessions.begin() as session:
        publish_help(session, filenames=("support-tickets.md",))

    question = "Can I still read a closed support ticket?"
    answer = graph.run_how_it_works(question, "learner")
    draft = ticket_graph.run_ticket_copilot(
        query=question, user_id="learner", ticket_id="ticket"
    )
    assert answer["answer"] == draft["suggested_reply"]
    assert (
        answer["citations"]
        == draft["suggested_citations"]
        == ["Support tickets and replies"]
    )
