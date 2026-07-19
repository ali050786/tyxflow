"""LLM client for the planning loop and tools.

Provider strategy (Technical Document §8): three selectable providers —
Groq and OpenRouter (free harness tiers, OpenAI-compatible APIs) and
Claude via the official Anthropic SDK (the quality/production provider,
default model Haiku 4.5 for cost efficiency). The user picks the provider
per run from the UI dropdown; `LLM_PROVIDER=auto` (the default when none
is picked) prefers the free tiers and never silently spends Claude budget.

Free tiers rate-limit: 429s are retried with backoff (§7 gotchas). There is
deliberately no cross-provider fallback — provider choice is explicit.
"""
import json
import logging
import re
import time

from app.core.config import settings
from app.core.tracing import openai_client_class

logger = logging.getLogger(__name__)

# Claude's cost-efficiency model: $1/M input, $5/M output — well suited to
# the loop's structured-JSON planner and tool calls.
ANTHROPIC_DEFAULT_MODEL = "claude-haiku-4-5"
ANTHROPIC_MAX_TOKENS = 8192

PROVIDERS = {
    "groq": {
        "base_url": "https://api.groq.com/openai/v1",
        "api_key": lambda: settings.GROQ_API_KEY,
        "default_model": "llama-3.3-70b-versatile",
    },
    "openrouter": {
        "base_url": "https://openrouter.ai/api/v1",
        "api_key": lambda: settings.OPENROUTER_API_KEY,
        # OpenRouter's auto-router: picks whichever free model is available.
        "default_model": "openrouter/free",
    },
    "deepseek": {
        # DeepSeek 4 Flash, served through OpenRouter (same key/endpoint,
        # pinned model instead of the auto-router).
        "base_url": "https://openrouter.ai/api/v1",
        "api_key": lambda: settings.OPENROUTER_API_KEY,
        "default_model": "deepseek/deepseek-v4-flash",
    },
    "anthropic": {
        # Official Anthropic SDK, not an OpenAI-compatible shim.
        "base_url": None,
        "api_key": lambda: settings.ANTHROPIC_API_KEY,
        "default_model": ANTHROPIC_DEFAULT_MODEL,
    },
}


class LLMNotConfigured(RuntimeError):
    pass


def resolve_provider() -> str:
    """The provider used when a run doesn't pick one: free tiers only.
    Claude is never chosen implicitly — it costs real money."""
    if settings.LLM_PROVIDER != "auto":
        return settings.LLM_PROVIDER
    if settings.GROQ_API_KEY:
        return "groq"
    if settings.OPENROUTER_API_KEY:
        return "openrouter"
    raise LLMNotConfigured(
        "No LLM provider configured: set GROQ_API_KEY or OPENROUTER_API_KEY "
        "in backend/.env (Technical Document §8)."
    )


class UsageTracker:
    """Cumulative token usage for one run — the token half of the per-run
    budget rail (§3). The loop checks it between steps; Langfuse records the
    same numbers per generation for cost/latency visibility."""

    def __init__(self):
        self.prompt_tokens = 0
        self.completion_tokens = 0
        self.calls = 0
        self.models: set = set()

    @property
    def total_tokens(self) -> int:
        return self.prompt_tokens + self.completion_tokens

    def record(self, prompt_tokens: int, completion_tokens: int, model: str) -> None:
        self.calls += 1
        self.models.add(model)
        self.prompt_tokens += prompt_tokens or 0
        self.completion_tokens += completion_tokens or 0


class LLMClient:
    def __init__(self, provider: str | None = None, model: str | None = None):
        name = provider or resolve_provider()
        if name not in PROVIDERS:
            raise LLMNotConfigured(
                f"Unknown LLM provider '{name}' (groq|openrouter|deepseek|anthropic|auto)."
            )
        spec = PROVIDERS[name]
        api_key = spec["api_key"]()
        if not api_key:
            raise LLMNotConfigured(
                f"Provider '{name}' selected but its API key is not set in backend/.env."
            )
        self.provider = name
        if name == "anthropic":
            import anthropic
            self.model = model or ANTHROPIC_DEFAULT_MODEL
            self._client = anthropic.Anthropic(api_key=api_key)
        else:
            self.model = model or settings.LLM_MODEL or spec["default_model"]
            self._client = openai_client_class()(
                api_key=api_key, base_url=spec["base_url"]
            )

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
        if self.provider == "anthropic":
            return self._chat_json_anthropic(messages, usage, max_retries)
        return self._chat_json_openai_compatible(
            messages, usage, temperature, max_retries
        )

    def _chat_json_openai_compatible(self, messages, usage, temperature, max_retries) -> dict:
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
        if response.usage is not None:
            usage.record(
                response.usage.prompt_tokens, response.usage.completion_tokens, self.model
            )
        return extract_json(response.choices[0].message.content)

    def chat_tools(
        self,
        messages: list[dict],
        tools: list[dict] | None,
        usage: UsageTracker,
        name: str = "loop",
        temperature: float = 0.2,
        max_retries: int = 3,
    ):
        """One streamed chat call with NATIVE tool calling (Roadmap Phase A §3).

        A generator: yields {"delta": str} chunks as text streams in, then one
        final {"message": {"content": str, "tool_calls": [{id, name,
        arguments}]}} record. `tools` are TyxFlow tool definitions
        (to_llm_tool_definition shape); None/[] disables tool use — the
        wrap-up call.

        One hardened path (Architecture §14.5): the OpenAI-compatible
        providers (OpenRouter / DeepSeek v4 flash, Groq). The Anthropic SDK
        path keeps chat_json for tool internals but is not wired into the
        native loop yet.
        """
        if self.provider == "anthropic":
            raise LLMNotConfigured(
                "The v2 session loop runs on the OpenAI-compatible hardened "
                "path (OpenRouter / DeepSeek / Groq) only for now — pick one "
                "of those providers (Architecture §14.5, single conformance-"
                "tested path)."
            )
        from openai import APIConnectionError, APIError, RateLimitError

        params: dict = {
            "model": self.model,
            "messages": messages,
            "temperature": temperature,
            "stream": True,
            "stream_options": {"include_usage": True},
        }
        if tools:
            params["tools"] = [
                {"type": "function", "function": t} for t in tools
            ]
            params["tool_choice"] = "auto"

        delay = 2.0
        for attempt in range(max_retries + 1):
            try:
                stream = self._client.chat.completions.create(**params)
                yield from self._consume_tool_stream(stream, usage)
                return
            except (RateLimitError, APIConnectionError, APIError) as exc:
                # Recovery rail (Phase A §5): retry with backoff on provider
                # errors. A stream that already emitted deltas may re-emit
                # them on retry; the client renders latest-wins.
                if attempt == max_retries:
                    raise
                logger.warning("%s from %s on %s, retrying in %.0fs",
                               type(exc).__name__, self.provider, name, delay)
                time.sleep(delay)
                delay *= 2

    def _consume_tool_stream(self, stream, usage: UsageTracker):
        content_parts: list[str] = []
        calls: dict[int, dict] = {}
        for chunk in stream:
            if getattr(chunk, "usage", None) is not None:
                usage.record(chunk.usage.prompt_tokens,
                             chunk.usage.completion_tokens, self.model)
            if not chunk.choices:
                continue
            delta = chunk.choices[0].delta
            if delta is None:
                continue
            if delta.content:
                content_parts.append(delta.content)
                yield {"delta": delta.content}
            for tc in delta.tool_calls or ():
                slot = calls.setdefault(
                    tc.index, {"id": None, "name": None, "arguments": ""}
                )
                if tc.id:
                    slot["id"] = tc.id
                if tc.function is not None:
                    if tc.function.name:
                        slot["name"] = tc.function.name
                    if tc.function.arguments:
                        slot["arguments"] += tc.function.arguments

        tool_calls = []
        for index in sorted(calls):
            slot = calls[index]
            try:
                arguments = json.loads(slot["arguments"]) if slot["arguments"] else {}
            except json.JSONDecodeError:
                # Malformed arguments become an executable error downstream:
                # the executor returns it as the tool result so the model
                # can correct itself on the next turn.
                arguments = {"__malformed_arguments__": slot["arguments"]}
            tool_calls.append({
                "id": slot["id"] or f"call_{index}",
                "name": slot["name"] or "",
                "arguments": arguments,
            })
        yield {"message": {"content": "".join(content_parts),
                           "tool_calls": tool_calls}}

    def _chat_json_anthropic(self, messages, usage, max_retries) -> dict:
        import anthropic

        # The Messages API takes the system prompt as its own parameter.
        system = "\n\n".join(m["content"] for m in messages if m["role"] == "system")
        chat = [m for m in messages if m["role"] != "system"]

        delay = 2.0
        for attempt in range(max_retries + 1):
            try:
                response = self._client.messages.create(
                    model=self.model,
                    max_tokens=ANTHROPIC_MAX_TOKENS,
                    system=system or anthropic.NOT_GIVEN,
                    messages=chat,
                )
                break
            except anthropic.RateLimitError:
                if attempt == max_retries:
                    raise
                logger.warning("429 from anthropic, retrying in %.0fs", delay)
                time.sleep(delay)
                delay *= 2
        usage.record(
            response.usage.input_tokens, response.usage.output_tokens, self.model
        )
        text = "".join(b.text for b in response.content if b.type == "text")
        return extract_json(text)


# Verification hook: verify scripts swap in a scripted client so the loop's
# mechanics (plan → tool → write → terminate) are testable without live keys.
_client_override = None


def set_client_override(client) -> None:
    global _client_override
    _client_override = client


def get_client(provider: str | None = None) -> "LLMClient":
    """The client for a run. `provider` is the per-run choice from the UI
    dropdown; None falls back to resolve_provider() (free tiers)."""
    if _client_override is not None:
        return _client_override
    return LLMClient(provider=provider)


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
