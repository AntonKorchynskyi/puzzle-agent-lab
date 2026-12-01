"""PostgreSQL access for the lab.

Three concerns keep separate schemas in one local database:
- ``public.rule_passages``: searchable rulebook passages (app/tools/retrieval.py)
- ``lab``: application records that answer "what happened to this puzzle?"
- ``graph``: LangGraph checkpoints, which hold the workflow's execution position
"""

from threading import Lock

from langgraph.checkpoint.postgres import PostgresSaver
from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool, PoolTimeout

from app.settings import database_url

MIGRATION = """
CREATE SCHEMA IF NOT EXISTS lab;
CREATE SCHEMA IF NOT EXISTS graph;
CREATE TABLE IF NOT EXISTS lab.runs (
    run_id text PRIMARY KEY,
    request text NOT NULL,
    mode text NOT NULL,
    script text NOT NULL,
    reviewed boolean NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE IF NOT EXISTS lab.drafts (
    run_id text NOT NULL REFERENCES lab.runs ON DELETE CASCADE,
    version text NOT NULL,
    sha256 text NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (run_id, version),
    UNIQUE (run_id, version, sha256)
);
CREATE TABLE IF NOT EXISTS lab.reviews (
    run_id text NOT NULL,
    version text NOT NULL,
    sha256 text NOT NULL,
    task_id text,
    verdict text NOT NULL CHECK (verdict IN ('pass', 'fail')),
    reviewed_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (run_id, version),
    FOREIGN KEY (run_id, version, sha256) REFERENCES lab.drafts (run_id, version, sha256) ON DELETE CASCADE
);
CREATE TABLE IF NOT EXISTS lab.decisions (
    run_id text NOT NULL,
    version text NOT NULL,
    sha256 text NOT NULL,
    action text NOT NULL CHECK (action IN ('approve', 'request_changes', 'reject')),
    note text NOT NULL DEFAULT '',
    decided_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (run_id, version),
    UNIQUE (run_id, version, sha256),
    FOREIGN KEY (run_id, version, sha256) REFERENCES lab.drafts (run_id, version, sha256) ON DELETE CASCADE
);
CREATE TABLE IF NOT EXISTS lab.publications (
    run_id text PRIMARY KEY,
    version text NOT NULL,
    sha256 text NOT NULL,
    published_at timestamptz NOT NULL DEFAULT now(),
    FOREIGN KEY (run_id, version, sha256) REFERENCES lab.decisions (run_id, version, sha256) ON DELETE CASCADE
);
"""


class DatabaseUnavailable(RuntimeError):
    """PostgreSQL could not be reached. The message names the setting, never the URL."""


class Storage:
    def __init__(self, url: str):
        self.records = ConnectionPool(url, kwargs={"row_factory": dict_row}, min_size=1, max_size=8, open=False)
        # PostgresSaver requires autocommit and no prepared statements. Its tables live in "graph".
        self.graph = ConnectionPool(url, kwargs={
            "autocommit": True, "prepare_threshold": 0, "row_factory": dict_row,
            "options": "-c search_path=graph",
        }, min_size=1, max_size=8, open=False)
        try:
            self.records.open(wait=True, timeout=5)
            self.graph.open(wait=True, timeout=5)
        except PoolTimeout:
            self.close()
            raise DatabaseUnavailable(
                "PostgreSQL is unavailable. Start the lab database or set LAB_DATABASE_URL.") from None
        with self.records.connection() as db, db.transaction():
            db.execute("SELECT pg_advisory_xact_lock(hashtext('puzzle.lab.migrate'))")
            db.execute(MIGRATION)
        self.checkpointer = PostgresSaver(self.graph)
        self.checkpointer.setup()

    def close(self):
        self.records.close()
        self.graph.close()


_storage = None
_lock = Lock()


def get_storage() -> Storage:
    global _storage
    with _lock:
        if _storage is None:
            _storage = Storage(database_url())
        return _storage


def close_storage():
    global _storage
    with _lock:
        if _storage is not None:
            _storage.close()
            _storage = None
