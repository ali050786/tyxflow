"""LangGraph Postgres checkpointer on Neon (Technical Document §3, §6).

Wired in Phase 1 even though nothing interrupts yet — deliberately: Phase 4's
consolidated human review is an `interrupt()` on top of this checkpointer, and
retrofitting checkpointing after the loop exists is painful. Checkpoints live
in the same Neon database as the artifact store.
"""
import logging

from langgraph.checkpoint.postgres import PostgresSaver
from psycopg import Connection

from app.db.database import get_dsn

logger = logging.getLogger(__name__)

_saver: PostgresSaver | None = None


def get_checkpointer() -> PostgresSaver:
    """Lazy singleton PostgresSaver over its own autocommit psycopg3
    connection (checkpoint writes are independent of artifact transactions).
    setup() is idempotent — it creates the checkpoint tables if missing."""
    global _saver
    if _saver is None:
        conn = Connection.connect(get_dsn(), autocommit=True)
        saver = PostgresSaver(conn)
        saver.setup()
        _saver = saver
        logger.info("LangGraph Postgres checkpointer ready (Neon).")
    return _saver
