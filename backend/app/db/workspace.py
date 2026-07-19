"""Repository over the project / chat-session / run tables (Requirement:
projects-and-chat-sessions).

Thin, like `artifacts.py`: this module only composes queries; it holds no
business logic beyond deterministic session titling. The load-bearing rule
(§3) lives one layer up — nothing here ever feeds chat text back into a run.
Chat history is a durable log the human browses; a run grounds itself against
the artifact store, never against these rows.
"""
import json
import uuid

import psycopg2.extras

from app.db.database import get_connection

PROJECT_COLS = "id, name, design_system_id, created_at"
SESSION_COLS = "id, project_id, title, created_at, updated_at"
MESSAGE_COLS = "id, session_id, role, text, run_id, created_at"
RUN_COLS = ("id, project_id, session_id, request_text, status, "
            "result_summary, created_at, finished_at")

TITLE_MAX_CHARS = 50


def derive_title(text: str) -> str:
    """Deterministic session title from the first user message: first non-empty
    line, whitespace collapsed, capped with an ellipsis. No LLM call — titling
    a session must never cost tokens or add a failure path (Requirement §6)."""
    line = next((ln.strip() for ln in (text or "").splitlines() if ln.strip()), "")
    collapsed = " ".join(line.split())
    if not collapsed:
        return "New chat"
    if len(collapsed) <= TITLE_MAX_CHARS:
        return collapsed
    return collapsed[: TITLE_MAX_CHARS - 1].rstrip() + "…"


# --- Projects ----------------------------------------------------------------

def list_projects() -> list[dict]:
    with get_connection() as conn:
        with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            cur.execute(f"SELECT {PROJECT_COLS} FROM projects ORDER BY created_at")
            return [dict(r) for r in cur.fetchall()]


def get_project(project_id) -> dict | None:
    with get_connection() as conn:
        with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            cur.execute(
                f"SELECT {PROJECT_COLS} FROM projects WHERE id = %s", (project_id,)
            )
            row = cur.fetchone()
            return dict(row) if row else None


def create_project(name: str, design_system_id) -> dict:
    """A new project owning its own (fresh, empty) design system — artifacts in
    one project are isolated from another's, since retrieval keys on
    design_system_id. The caller supplies the fresh design_system_id."""
    with get_connection() as conn:
        with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            cur.execute(
                f"INSERT INTO projects (name, design_system_id) VALUES (%s, %s) "
                f"RETURNING {PROJECT_COLS}",
                (name, design_system_id),
            )
            return dict(cur.fetchone())


def rename_project(project_id, name: str) -> dict | None:
    with get_connection() as conn:
        with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            cur.execute(
                f"UPDATE projects SET name = %s WHERE id = %s RETURNING {PROJECT_COLS}",
                (name, project_id),
            )
            row = cur.fetchone()
            return dict(row) if row else None


# --- Design Systems ----------------------------------------------------------

DESIGN_SYSTEM_COLS = "id, name, created_at"

def get_design_system(design_system_id) -> dict | None:
    with get_connection() as conn:
        with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            cur.execute(
                f"SELECT {DESIGN_SYSTEM_COLS} FROM design_systems WHERE id = %s",
                (design_system_id,),
            )
            row = cur.fetchone()
            return dict(row) if row else None


def create_design_system(name: str, design_system_id=None) -> dict:
    with get_connection() as conn:
        with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            if design_system_id is None:
                design_system_id = uuid.uuid4()
            cur.execute(
                f"INSERT INTO design_systems (id, name) VALUES (%s, %s) "
                f"RETURNING {DESIGN_SYSTEM_COLS}",
                (design_system_id, name),
            )
            return dict(cur.fetchone())


# --- Chat sessions -----------------------------------------------------------

def create_session(project_id) -> dict:
    """A new, untitled session (title stays NULL until the first message)."""
    with get_connection() as conn:
        with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            cur.execute(
                f"INSERT INTO chat_sessions (project_id) VALUES (%s) "
                f"RETURNING {SESSION_COLS}",
                (project_id,),
            )
            return dict(cur.fetchone())


def list_sessions(project_id) -> list[dict]:
    """Sessions in a project, most-recently-active first (sidebar order)."""
    with get_connection() as conn:
        with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            cur.execute(
                f"SELECT {SESSION_COLS} FROM chat_sessions "
                f"WHERE project_id = %s ORDER BY updated_at DESC",
                (project_id,),
            )
            return [dict(r) for r in cur.fetchall()]


def get_session(session_id) -> dict | None:
    with get_connection() as conn:
        with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            cur.execute(
                f"SELECT {SESSION_COLS} FROM chat_sessions WHERE id = %s",
                (session_id,),
            )
            row = cur.fetchone()
            return dict(row) if row else None


def set_session_title(session_id, title: str) -> None:
    """Set the title only if it is still NULL — enforces "first message only"
    (§6) at the write, so a later message can never re-title a session."""
    with get_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "UPDATE chat_sessions SET title = %s "
                "WHERE id = %s AND title IS NULL",
                (title, session_id),
            )


def touch_session(session_id) -> None:
    """Bump updated_at so the session floats to the top of the sidebar."""
    with get_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "UPDATE chat_sessions SET updated_at = now() WHERE id = %s",
                (session_id,),
            )


# --- Chat messages -----------------------------------------------------------

def add_message(session_id, role: str, text: str, run_id=None) -> dict:
    with get_connection() as conn:
        with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            cur.execute(
                f"INSERT INTO chat_messages (session_id, role, text, run_id) "
                f"VALUES (%s, %s, %s, %s) RETURNING {MESSAGE_COLS}",
                (session_id, role, text, run_id),
            )
            return dict(cur.fetchone())


def list_messages(session_id) -> list[dict]:
    """A session's messages in order — the chat-reload read path on open."""
    with get_connection() as conn:
        with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            cur.execute(
                f"SELECT {MESSAGE_COLS} FROM chat_messages "
                f"WHERE session_id = %s ORDER BY created_at",
                (session_id,),
            )
            return [dict(r) for r in cur.fetchall()]


# --- Runs --------------------------------------------------------------------

def create_run(run_id, project_id, session_id, request_text: str) -> dict:
    """Write the run record at run start (status `running`), before the graph
    is invoked — so the record is durable from the very beginning. `run_id`
    equals the LangGraph run-checkpoint id; execution is unchanged."""
    with get_connection() as conn:
        with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            cur.execute(
                f"INSERT INTO runs (id, project_id, session_id, request_text, status) "
                f"VALUES (%s, %s, %s, %s, 'running') RETURNING {RUN_COLS}",
                (run_id, project_id, session_id, request_text),
            )
            return dict(cur.fetchone())


def finish_run(run_id, status: str, result_summary: dict | None) -> dict:
    """Update the run record at run end (or when it parks for review): the
    terminal status plus enough result_summary to redisplay it on reload."""
    with get_connection() as conn:
        with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            cur.execute(
                f"UPDATE runs SET status = %s, result_summary = %s, "
                f"finished_at = now() WHERE id = %s RETURNING {RUN_COLS}",
                (status, json.dumps(result_summary) if result_summary is not None
                 else None, run_id),
            )
            row = cur.fetchone()
            if row is None:
                raise ValueError(f"run {run_id} not found")
            return dict(row)


def list_runs(project_id, status: str | None = None) -> list[dict]:
    """Runs in a project, newest first. With status='awaiting_review' this is
    the parked-review read path (closes progress_05's reload gap): a run left
    paused is returned with its review payload in result_summary."""
    query = f"SELECT {RUN_COLS} FROM runs WHERE project_id = %s"
    params: list = [project_id]
    if status:
        query += " AND status = %s"
        params.append(status)
    query += " ORDER BY created_at DESC"
    with get_connection() as conn:
        with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            cur.execute(query, params)
            return [dict(r) for r in cur.fetchall()]


def get_run(run_id) -> dict | None:
    with get_connection() as conn:
        with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            cur.execute(f"SELECT {RUN_COLS} FROM runs WHERE id = %s", (run_id,))
            row = cur.fetchone()
            return dict(row) if row else None
