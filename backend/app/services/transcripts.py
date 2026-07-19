"""Session transcripts: append-only JSONL, one file per session (Phase A).

The transcript is the durable working memory and the checkpoint — resume =
replay (Architecture §9.2). Phase A keeps it on the local filesystem behind
this small interface; Phase D swaps the implementation for object storage
without touching callers. Every record is one JSON object per line, written
with an fsync-free append (the `events` table is the authoritative tail for
crash recovery; the file is the full audit trail).
"""
import json
import threading
from pathlib import Path

from app.core.config import settings


class LocalTranscriptStore:
    """JSONL files under settings.TRANSCRIPT_DIR (created on first write)."""

    def __init__(self, root: str | Path | None = None):
        self._root = Path(root or settings.TRANSCRIPT_DIR)
        self._lock = threading.Lock()

    def _path(self, session_id) -> Path:
        return self._root / f"{session_id}.jsonl"

    def append(self, session_id, record: dict) -> None:
        with self._lock:
            self._root.mkdir(parents=True, exist_ok=True)
            with self._path(session_id).open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(record, default=str) + "\n")

    def read(self, session_id) -> list[dict]:
        path = self._path(session_id)
        if not path.exists():
            return []
        with path.open(encoding="utf-8") as fh:
            return [json.loads(line) for line in fh if line.strip()]


_store: LocalTranscriptStore | None = None


def get_transcript_store() -> LocalTranscriptStore:
    global _store
    if _store is None:
        _store = LocalTranscriptStore()
    return _store


def set_transcript_store(store) -> None:
    """Test seam: verify scripts point transcripts at a temp dir."""
    global _store
    _store = store
