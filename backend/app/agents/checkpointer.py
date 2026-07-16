"""LangGraph Postgres checkpointer on Neon (Technical Document §3, §6).

Wired in Phase 1 even though nothing interrupts yet — deliberately: Phase 4's
consolidated human review is an `interrupt()` on top of this checkpointer, and
retrofitting checkpointing after the loop exists is painful. Checkpoints live
in the same Neon database as the artifact store.

Connections go through a small psycopg pool with a liveness check, not a
single long-lived connection: Neon is serverless and closes idle connections
(§7 gotchas), which used to leave the singleton connection permanently dead —
every run after an idle period 500'd with "the connection is closed" until
the backend restarted. The pool detects a dead connection at checkout and
transparently opens a fresh one instead.
"""
import logging

from langgraph.checkpoint.postgres import PostgresSaver
from psycopg_pool import ConnectionPool

from app.db.database import get_dsn

logger = logging.getLogger(__name__)

_saver: PostgresSaver | None = None


def get_checkpointer() -> PostgresSaver:
    """Lazy singleton PostgresSaver over a self-healing connection pool
    (checkpoint writes are independent of artifact transactions, hence
    autocommit). setup() is idempotent — it creates the checkpoint tables
    if missing."""
    global _saver
    if _saver is None:
        pool = ConnectionPool(
            get_dsn(),
            min_size=1,
            max_size=4,
            kwargs={"autocommit": True},
            # Revive connections Neon closed while the backend sat idle.
            check=ConnectionPool.check_connection,
            open=True,
        )
        saver = PostgresSaver(pool)
        saver.setup()
        _saver = saver
        logger.info("LangGraph Postgres checkpointer ready (Neon, pooled).")
    return _saver
