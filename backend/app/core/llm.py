"""LLM client for the planning loop and tools.

Provider strategy (Technical Document §8, locked for Phase 0-3): OpenRouter
free models + Groq for harness/plumbing testing, both via their
OpenAI-compatible chat-completions APIs. Claude is reserved for output-quality
testing and is deliberately not wired into the loop here.

Free tiers rate-limit: 429s are expected and handled with backoff rather than
treated as failures (§7 gotchas).
"""
import json
import logging
import re
import time
from dataclasses import dataclass, field

from app.core.config import settings
from app.core.tracing import openai_client_class

logger = logging.getLogger(__name__)

PROVIDERS = {
    "groq": {
        "base_url": "https://api.groq.com/openai/v1",
        "api_key": lambda: settings.GROQ_API_KEY,
        "default_model": "llama-3.3-70b-versatile",
    },
    "openrouter": {
        "base_url": "https://openrouter.ai/api/v1",
        "api_key": lambda: settings.OPENROUTER_API_KEY,
        "default_model": "meta-llama/llama-3.3-70b-instruct:free",
    },
}


class LLMNotConfigured(RuntimeError):
    pass


def resolve_provider() -> str:
    if settings.LLM_PROVIDER != "auto":
        return settings.LLM_PROVIDER
    if settings.GROQ_API_KEY:
        return "groq"
    if settings.OPENROUTER_API_KEY:
        return "openrouter"
    raise LLMNotConfigured(
        "No LLM provider configured: set GROQ_API_KEY or OPENROUTER_API_KEY "
        "in backend/.env (Phase 0-3 harness providers, Technical Document §8)."
    )


@dataclass
class UsageTracker:
    """Cumulative token usage for one run — the token half of the per-run
    budget rail (§3). The loop checks it between steps; Langfuse records the
    same numbers per generation for cost/latency visibility."""
    prompt_tokens: int = 0
    completion_tokens: int = 0
    calls: int = 0
    models: set = field(default_factory=set)

    @property
    def total_tokens(self) -> int:
        return self.prompt_tokens + self.completion_tokens

    def record(self, usage, model: str) -> None:
        self.calls += 1
        self.models.add(model)
        if usage is not None:
            self.prompt_tokens += usage.prompt_tokens or 0
            self.completion_tokens += usage.completion_tokens or 0


class LLMClient:
    def __init__(self, provider: str | None = None, model: str | None = None):
        name = provider or resolve_provider()
        if name not in PROVIDERS:
            raise LLMNotConfigured(f"Unknown LLM_PROVIDER '{name}' (groq|openrouter|auto).")
        spec = PROVIDERS[name]
        api_key = spec["api_key"]()
        if not api_key:
            raise LLMNotConfigured(f"{name} selected but its API key is not set in backend/.env.")
        self.provider = name
        self.model = model or settings.LLM_MODEL or spec["default_model"]
        self._client = openai_client_class()(api_key=api_key, base_url=spec["base_url"])

    def chat_json(
        self,
        messages: list[dict],
        usage: UsageTracker,
        name: str = "llm-call",
        temperature: float = 0.2,
        max_retries: int = 3,
    ) -> dict:
        """One chat call expected to return a JSON object. Retries on 429
        with backoff; tolerates models that wrap JSON in code fences."""
        from openai import RateLimitError

        delay = 2.0
        for attempt in range(max_retries + 1):
            try:
                response = self._client.chat.completions.create(
                    model=self.model,
                    messages=messages,
                    temperature=temperature,
                    response_format={"type": "json_object"},
                )
                break
            except RateLimitError:
                if attempt == max_retries:
                    raise
                logger.warning("429 from %s, retrying in %.0fs", self.provider, delay)
                time.sleep(delay)
                delay *= 2
        usage.record(response.usage, self.model)
        return extract_json(response.choices[0].message.content)


# Verification hook: verify scripts swap in a scripted client so the loop's
# mechanics (plan → tool → write → terminate) are testable without live keys.
_client_override = None


def set_client_override(client) -> None:
    global _client_override
    _client_override = client


def get_client() -> "LLMClient":
    return _client_override if _client_override is not None else LLMClient()


def extract_json(text: str) -> dict:
    """Parse a JSON object out of a model response, tolerating code fences
    and leading/trailing prose."""
    text = text.strip()
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        pass
    fenced = re.search(r"```(?:json)?\s*(\{.*\})\s*```", text, re.DOTALL)
    if fenced:
        return json.loads(fenced.group(1))
    start, end = text.find("{"), text.rfind("}")
    if start != -1 and end > start:
        return json.loads(text[start:end + 1])
    raise ValueError(f"Model did not return a JSON object: {text[:200]!r}")
