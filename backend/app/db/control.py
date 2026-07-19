"""Repository over the v2 control plane: agent sessions + events (Phase A).

Thin, like `artifacts.py` and `workspace.py`: query composition only. An
agent session is the 1:1 durable counterpart of a chat session (same UUID,
created lazily on the first v2 turn); `events` is its append-only log — the
fast-replay tail of the JSONL transcript the loop also writes.

Single-writer discipline: exactly one worker holds a session's turn at a
time (enforced in-process by the API layer), so the dense per-session `seq`
can be computed with a plain MAX+1 under that writer.
"""
import json

import psycopg2.extras

from app.db.database import get_connection

SESSION_COLS = ("id, project_id, status, prompt_tokens, completion_tokens, "
                "steps, pending_review, llm_provider, created_at, updated_at")
EVENT_COLS = "session_id, seq, type, payload, created_at"


def get_agent_session(session_id) -> dict | None:
    with get_connection() as conn:
        with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            cur.execute(
                f"SELECT {SESSION_COLS} FROM sessions WHERE id = %s", (session_id,)
            )
            row = cur.fetchone()
            return dict(row) if row else None


def get_or_create_agent_session(session_id, project_id) -> dict:
    """The lazy 1:1 promotion of a chat session to an agent session, on its
    first v2 turn. Idempotent — a concurrent create loses cleanly."""
    with get_connection() as conn:
        with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            cur.execute(
                "INSERT INTO sessions (id, project_id) VALUES (%s, %s) "
                "ON CONFLICT (id) DO NOTHING",
                (session_id, project_id),
            )
            cur.execute(
                f"SELECT {SESSION_COLS} FROM sessions WHERE id = %s", (session_id,)
            )
            return dict(cur.fetchone())


def update_agent_session(session_id, *, status=None, pending_review=...,
                         prompt_tokens=None, completion_tokens=None,
                         steps=None, llm_provider=None) -> dict:
    """Partial update of the session state machine / leg counters.
    `pending_review=...` (the Ellipsis default) means "leave untouched";
    pass None explicitly to clear it."""
    sets, params = ["updated_at = now()"], []
    if status is not None:
        sets.append("status = %s")
        params.append(status)
    if pending_review is not ...:
        sets.append("pending_review = %s")
        params.append(json.dumps(pending_review) if pending_review is not None else None)
    for col, val in (("prompt_tokens", prompt_tokens),
                     ("completion_tokens", completion_tokens),
                     ("steps", steps)):
        if val is not None:
            sets.append(f"{col} = %s")
            params.append(val)
    if llm_provider is not None:
        sets.append("llm_provider = %s")
        params.append(llm_provider)
    params.append(session_id)
    with get_connection() as conn:
        with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            cur.execute(
                f"UPDATE sessions SET {', '.join(sets)} WHERE id = %s "
                f"RETURNING {SESSION_COLS}",
                params,
            )
            row = cur.fetchone()
            if row is None:
                raise ValueError(f"agent session {session_id} not found")
            return dict(row)


def append_event(session_id, type: str, payload: dict) -> dict:
    """Append one event with the next dense seq. Single writer per session."""
    with get_connection() as conn:
        with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            cur.execute(
                f"INSERT INTO events (session_id, seq, type, payload) "
                f"SELECT %s, COALESCE(MAX(seq), 0) + 1, %s, %s "
                f"FROM events WHERE session_id = %s "
                f"RETURNING {EVENT_COLS}",
                (session_id, type, json.dumps(payload, default=str), session_id),
            )
            return dict(cur.fetchone())


def list_events(session_id, after_seq: int = 0) -> list[dict]:
    """A session's events in order; `after_seq` is the reconnect-replay cursor."""
    with get_connection() as conn:
        with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            cur.execute(
                f"SELECT {EVENT_COLS} FROM events "
                f"WHERE session_id = %s AND seq > %s ORDER BY seq",
                (session_id, after_seq),
            )
            return [dict(r) for r in cur.fetchall()]


def get_guidance(project_id, level='project') -> str | None:
    with get_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT text FROM guidance "
                "WHERE project_id = %s AND level = %s "
                "ORDER BY created_at DESC LIMIT 1",
                (project_id, level)
            )
            row = cur.fetchone()
            return row[0] if row else None


def append_guidance(project_id, level, text) -> dict:
    with get_connection() as conn:
        with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            cur.execute(
                "INSERT INTO guidance (project_id, level, text) "
                "VALUES (%s, %s, %s) RETURNING id, project_id, level, text, created_at",
                (project_id, level, text)
            )
            return dict(cur.fetchone())
