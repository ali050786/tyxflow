"""Connection helper for the Neon Postgres artifact store (Technical Document §6).

Neon is the single store for everything persistent: artifacts, pgvector
embeddings (Phase 5), and LangGraph checkpoints (Phase 1).
"""
import os
from contextlib import contextmanager

import psycopg2
import psycopg2.extras

from app.core.config import settings

psycopg2.extras.register_uuid()


def get_dsn() -> str:
    dsn = os.environ.get("DATABASE_URL") or settings.DATABASE_URL
    if not dsn:
        raise RuntimeError(
            "DATABASE_URL is not set. Point it at your Neon Postgres database "
            "(postgresql://user:password@host/dbname?sslmode=require) in backend/.env."
        )
    return dsn


# Verification hook: verify scripts set this to a single open connection so
# every write in a run lands in one transaction they can roll back (artifact
# rows are immutable — a committed test row is permanent). None in normal use.
_connection_override = None


@contextmanager
def override_connection(conn):
    """Route all get_connection() calls through `conn`, without commit/close.
    The caller owns the transaction (verify scripts roll it back)."""
    global _connection_override
    _connection_override = conn
    try:
        yield conn
    finally:
        _connection_override = None


@contextmanager
def get_connection(dsn: str | None = None):
    """Yield a psycopg2 connection; commits on success, rolls back on error."""
    if _connection_override is not None:
        yield _connection_override
        return
    conn = psycopg2.connect(dsn or get_dsn())
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
