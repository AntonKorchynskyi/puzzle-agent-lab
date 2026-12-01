"""Ingest the local Markdown rulebook and retrieve passages by cosine distance."""

import json
import re

import psycopg
from openai import APIError, OpenAI
from psycopg.rows import dict_row

from app.settings import ROOT, MissingAPIKey, setting

SOURCE = "rulebook/game.md"
RULEBOOK = ROOT / SOURCE
DEFAULT_DATABASE_URL = "postgresql://postgres:puzzle-local@127.0.0.1:55432/puzzle"
DEFAULT_MODEL = "text-embedding-3-small"


def parse_passages(markdown: str) -> dict[str, str]:
    """Each level-two heading is a stable ID. Its following text is one passage."""
    passages = {}
    for section in re.split(r"^##[ \t]+", markdown, flags=re.MULTILINE)[1:]:
        heading, _, body = section.partition("\n")
        passage_id = heading.strip()
        text = " ".join(body.split())
        if not re.fullmatch(r"[a-z][a-z0-9]*(?:-[a-z0-9]+)+", passage_id):
            raise ValueError(f"Invalid rulebook passage ID: {passage_id!r}")
        if not text or passage_id in passages:
            raise ValueError(f"Empty or duplicate rulebook passage: {passage_id}")
        passages[passage_id] = text
    if not passages:
        raise ValueError("The rulebook needs at least one passage with a ## heading.")
    return passages


def _embed(texts: list[str], model: str) -> list[list[float]]:
    key = setting("OPENAI_KEY")
    if not key or not key.strip():
        raise MissingAPIKey("Set OPENAI_KEY to embed rulebook passages and queries.")
    try:
        with OpenAI(api_key=key, base_url="https://api.openai.com/v1", timeout=60, max_retries=1) as client:
            response = client.embeddings.create(model=model, input=texts, encoding_format="float")
    except APIError as exc:
        # Provider error bodies can contain supplied credentials. Only expose the error type.
        raise RuntimeError(f"OpenAI embedding request failed ({type(exc).__name__}).") from None
    ordered = sorted(response.data, key=lambda item: item.index)
    if [item.index for item in ordered] != list(range(len(texts))):
        raise ValueError("OpenAI did not return one embedding per rulebook input.")
    return [item.embedding for item in ordered]


def ingest_rules() -> int:
    """Atomically refresh the configured model's index and return its passage count."""
    model = setting("OPENAI_EMBEDDING_MODEL", DEFAULT_MODEL)
    with psycopg.connect(setting("LAB_DATABASE_URL", DEFAULT_DATABASE_URL)) as db:
        # Serialize imports, including first-run DDL, while readers see the last committed index.
        db.execute("SELECT pg_advisory_xact_lock(hashtext('puzzle.rulebook.ingest'))")
        passages = parse_passages(RULEBOOK.read_text(encoding="utf-8"))
        db.execute("CREATE EXTENSION IF NOT EXISTS vector")
        db.execute("""
            CREATE TABLE IF NOT EXISTS rule_passages (
                model text NOT NULL, id text NOT NULL, source text NOT NULL,
                text text NOT NULL, embedding vector NOT NULL, PRIMARY KEY (model, id)
            )
        """)
        current = dict(db.execute("SELECT id, text FROM rule_passages WHERE model = %s", (model,)))
        changed = [pid for pid, text in passages.items() if current.get(pid) != text]
        if changed:
            vectors = _embed([passages[pid] for pid in changed], model)
            with db.cursor() as cursor:
                cursor.executemany("""
                    INSERT INTO rule_passages (model, id, source, text, embedding)
                    VALUES (%s, %s, %s, %s, %s::vector)
                    ON CONFLICT (model, id) DO UPDATE SET source = EXCLUDED.source,
                        text = EXCLUDED.text, embedding = EXCLUDED.embedding
                """, [(model, pid, SOURCE, passages[pid], json.dumps(vector, allow_nan=False))
                      for pid, vector in zip(changed, vectors, strict=True)])
        db.execute("DELETE FROM rule_passages WHERE model = %s AND NOT (id = ANY(%s))",
                   (model, list(passages)))
    return len(passages)


def search_rules(query: str) -> list[dict]:
    """Find the three closest passages embedded with the active model."""
    if not query.strip():
        raise ValueError("The rule search query cannot be empty.")
    model = setting("OPENAI_EMBEDDING_MODEL", DEFAULT_MODEL)
    vector, = _embed([query], model)
    with psycopg.connect(setting("LAB_DATABASE_URL", DEFAULT_DATABASE_URL), row_factory=dict_row) as db:
        try:
            rows = db.execute("""
                SELECT id, text, source FROM rule_passages WHERE model = %s
                ORDER BY embedding <=> %s::vector, id LIMIT 3
            """, (model, json.dumps(vector, allow_nan=False))).fetchall()
        except psycopg.errors.UndefinedTable:
            rows = []
    if not rows:
        raise ValueError(f"Run python -m app.tools.retrieval to ingest rules for {model}.")
    return rows


if __name__ == "__main__":
    print(f"Indexed {ingest_rules()} passages from {SOURCE}.")
