"""Publish the reviewed Git Help collection and verify its index in one transaction."""

import argparse
import json
import os
import re
from pathlib import Path

from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app.db import SessionLocal
from app.ingest import SEED_DIR, SEED_HELP_FILES, find_seed_article, set_seed_article
from app.models import Article, ArticleSource, ArticleStatus, Chunk
from app.rag.chunking import chunk_text, hash_content, title_from_markdown
from app.rag.embeddings import embeddings_configured
from app.rag.index import reindex_article


def _read_help(seed_dir: Path, filenames: tuple[str, ...]) -> dict[Path, str]:
    if not filenames or len(set(filenames)) != len(filenames):
        raise ValueError("The Help allowlist must contain distinct Markdown filenames")
    documents = {}
    for name in filenames:
        path = seed_dir / name
        if Path(name).name != name or path.suffix != ".md" or path.is_symlink():
            raise ValueError(f"Invalid Help filename: {name}")
        body = path.read_text(encoding="utf-8")
        title, _, content = body.strip().partition("\n")
        if not title.startswith("# ") or not title[2:].strip() or not content.strip():
            raise ValueError(f"{name} must start with a title and have article content")
        documents[path] = body
    return documents


def _index_matches(db: Session, article: Article, hashes: list[str]) -> bool:
    indexed = db.execute(
        select(
            Chunk.chunk_index,
            Chunk.content_hash,
            Chunk.embedding.is_not(None),
            Chunk.tsv.is_not(None),
        )
        .where(Chunk.article_id == article.id)
        .order_by(Chunk.chunk_index)
    ).all()
    return indexed == [
        (index, digest, True, True) for index, digest in enumerate(hashes)
    ]


def publish_help(
    db: Session, seed_dir: Path = SEED_DIR, filenames: tuple[str, ...] = SEED_HELP_FILES
) -> dict[str, dict[str, int] | list[str]]:
    """Sync the allowlist inside the caller's transaction."""
    documents = _read_help(seed_dir, filenames)
    db.execute(text("SELECT pg_advisory_xact_lock(hashtext('sf-support-help'))"))
    chunk_counts = {}
    for path, body in documents.items():
        hashes = [hash_content(chunk) for chunk in chunk_text(body)]
        article = find_seed_article(db, path)
        if article is not None and article.source != ArticleSource.seed:
            raise ValueError(f"{path.name} conflicts with a staff article")
        if not (
            article is not None
            and article.status == ArticleStatus.published
            and article.title == title_from_markdown(path, body)
            and article.body_markdown == body
            and _index_matches(db, article, hashes)
        ):
            article = set_seed_article(db, path, body, article)
            reindex_article(db, article)
            db.flush()
            if not _index_matches(db, article, hashes):
                raise RuntimeError(f"Help index verification failed for {path.name}")
        chunk_counts[f"seed/{path.name}"] = len(hashes)

    retired = []
    for article in db.scalars(
        select(Article)
        .where(
            Article.source == ArticleSource.seed,
            Article.status == ArticleStatus.published,
            Article.seed_path.startswith("seed/"),
            Article.seed_path.not_in(chunk_counts),
        )
        .order_by(Article.seed_path)
    ):
        article.status = ArticleStatus.draft
        reindex_article(db, article)
        retired.append(article.seed_path)
    return {"chunk_counts": chunk_counts, "retired": retired}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--validate", action="store_true")
    args = parser.parse_args()
    if args.validate:
        print(f"Validated {len(_read_help(SEED_DIR, SEED_HELP_FILES))} Help articles")
        return

    commit = os.environ.get("HELP_SOURCE_SHA", "")
    if not re.fullmatch(r"[0-9a-f]{40}", commit):
        parser.error("HELP_SOURCE_SHA must be the published Git commit SHA")
    if not os.environ.get("DATABASE_URL") or not embeddings_configured():
        parser.error("Publishing requires DATABASE_URL and OPENROUTER_API_KEY")

    with SessionLocal.begin() as db:
        report = publish_help(db)
    print(json.dumps({"commit": commit, **report}, sort_keys=True))


if __name__ == "__main__":
    main()
