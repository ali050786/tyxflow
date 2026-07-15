"""Apply the artifact-store schema contract (Technical Document §5) to Postgres.

Usage:
    python -m app.db.migrate

Idempotent: safe to run repeatedly (CREATE IF NOT EXISTS / OR REPLACE throughout).
"""
import pathlib
import sys

from app.db.database import get_connection

SCHEMA_PATH = pathlib.Path(__file__).parent / "schema.sql"


def split_statements(sql: str) -> list[str]:
    """Split on top-level semicolons, keeping $$-quoted function bodies intact."""
    statements, buf, in_dollar = [], [], False
    for line in sql.splitlines():
        if line.count("$$") % 2 == 1:
            in_dollar = not in_dollar
        buf.append(line)
        if not in_dollar and line.rstrip().endswith(";"):
            stmt = "\n".join(buf).strip()
            buf = []
            if any(l.strip() and not l.strip().startswith("--") for l in stmt.splitlines()):
                statements.append(stmt)
    return statements


def apply_schema(dsn: str | None = None) -> int:
    statements = split_statements(SCHEMA_PATH.read_text(encoding="utf-8"))
    with get_connection(dsn) as conn:
        with conn.cursor() as cur:
            for stmt in statements:
                cur.execute(stmt)
    return len(statements)


if __name__ == "__main__":
    count = apply_schema()
    print(f"Schema applied ({count} statements): artifacts table, versioning "
          f"triggers, approve_artifact(), artifact_staleness view.")
    sys.exit(0)
