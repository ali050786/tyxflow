from typing import List, Optional
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    PROJECT_NAME: str = "TyxFlow Backend"
    API_V1_STR: str = "/api/v1"

    # FastAPI configuration
    PORT: int = 8000
    HOST: str = "0.0.0.0"

    # Static bearer token protecting the public API (Technical Document §9).
    # Required even in solo v1; requests without it are rejected.
    API_BEARER_TOKEN: Optional[str] = None

    # Comma-separated list of allowed browser origins.
    CORS_ORIGINS: str = "http://localhost:5173"

    # LLM providers — harness/plumbing testing (Phase 0-3, locked): OpenRouter free models + Groq.
    OPENROUTER_API_KEY: Optional[str] = None
    GROQ_API_KEY: Optional[str] = None
    # Quality bar / production only — not for routine harness testing.
    ANTHROPIC_API_KEY: Optional[str] = None
    # Backup if free-tier rate limits bite.
    GEMINI_API_KEY: Optional[str] = None

    # Which provider the loop uses. "auto" picks groq if GROQ_API_KEY is set,
    # else openrouter. Model defaults live in app/core/llm.py per provider.
    LLM_PROVIDER: str = "auto"  # auto | groq | openrouter
    LLM_MODEL: Optional[str] = None

    # Loop safety rails (Technical Document §3) — built in Phase 1, not retrofitted.
    RUN_RECURSION_LIMIT: int = 25
    RUN_MAX_TOKENS: int = 200_000       # cumulative tokens per run
    RUN_TIMEOUT_SECONDS: float = 420.0  # wall clock per run (fits full Claude chains)

    # Blast-radius heuristic (Phase 4): an impact set larger than this pauses
    # for consolidated review even if every item is mechanically resolvable.
    DIFF_REVIEW_IMPACT_THRESHOLD: int = 4

    # Phase B context compaction
    COMPACTION_BUDGET_CHARS: int = 400_000
    TOOL_RESULT_CAP_CHARS: int = 40_000

    # v2 sessions (Roadmap Phase A): append-only JSONL transcripts live here,
    # behind app/services/transcripts.py — local dir now, object storage in D.
    TRANSCRIPT_DIR: str = "transcripts"

    # Neon Postgres — the single store for everything persistent:
    # artifacts, pgvector embeddings, LangGraph checkpoints.
    DATABASE_URL: Optional[str] = None

    # Langfuse observability (wired in Phase 1).
    LANGFUSE_PUBLIC_KEY: Optional[str] = None
    LANGFUSE_SECRET_KEY: Optional[str] = None
    LANGFUSE_HOST: str = "https://cloud.langfuse.com"

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore"
    )

    @property
    def cors_origins_list(self) -> List[str]:
        return [origin.strip() for origin in self.CORS_ORIGINS.split(",") if origin.strip()]


settings = Settings()
