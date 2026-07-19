# Changelog

All notable changes to TyxFlow. Format loosely follows
[Keep a Changelog](https://keepachangelog.com/); one entry block per
roadmap phase under `## Unreleased` until a release is cut.

## Unreleased

### v2 Phase A — the loop and the stream (2026-07-19)

The LangGraph planner/executor graph and the blocking `POST /runs` are gone;
in their place, a native tool-use while-loop runs inside durable, streamed
sessions. The seven tools and the artifact store are untouched — this phase
changed the engine, not the tools.

**Added**

- `sessions` + `events` tables (control plane): the session state machine
  (`running | parked_on_user | parked_on_review | done`), per-leg budget
  counters, and an append-only per-session event log (`app/db/control.py`).
- Append-only JSONL transcripts per session behind a storage interface
  (`app/services/transcripts.py`, local dir via `TRANSCRIPT_DIR`; object
  storage arrives in Phase D). The transcript is the checkpoint: resume =
  replay, and completed tool calls are re-observed, never re-executed.
- `app/agents/loop.py` — the v2 session engine: assemble context from the
  transcript → streamed model call with NATIVE tool schemas → execute tool
  calls → append events → check rails → repeat until the model stops.
  Rails ported from v1 (token ceiling, wall clock, step limit) but budget
  exhaustion now injects a "wrap up now" turn instead of hard-truncating;
  retry-with-backoff on provider errors; compaction/fallback stubs for B/D.
- `LLMClient.chat_tools`: streamed native tool calling on the one hardened
  path (OpenAI-compatible: OpenRouter / DeepSeek v4 flash / Groq).
  `chat_json` unchanged for the tools' internal structured calls.
- Streamed session API: `POST /sessions/{id}/messages` (SSE event protocol:
  `session.state`, `assistant.delta`, `tool.started/finished`,
  `artifact.staged`, `review.requested`, `review.resolved`,
  `budget.warning`, `turn.finished`, `error`), `POST /sessions/{id}/replay`,
  `GET /sessions/{id}/state`, `GET /sessions/{id}/events`. Each turn runs in
  a worker thread that owns it to completion — a client disconnect abandons
  the projection, never the turn.
- Frontend consumes the live stream: the activity timeline renders `tool.*`
  events as they happen (replacing the fake post-hoc `reasoning_log` drip),
  text deltas stream into the reply, staged artifacts appear as chips live,
  and a parked review card reloads from session state after a refresh.
- `verify_v2_phaseA.py` — the exit gate (28 checks, scripted LLM, rolled
  back): v1-equivalent artifacts, crash replay without duplicate rows (both
  crash points), well-formed ordered event stream, blast-radius park +
  decision-message resume, no LangGraph import anywhere.

**Changed**

- The blast-radius review pause is a session state (`parked_on_review`) and
  a `review.requested` event, not a graph node: resume is a decision message
  on the same session, applied deterministically by the harness.
- Chat persistence: the assistant message stored per turn is now the model's
  real closing reply, not a canned status line.

**Removed**

- `agents/graph.py`, `agents/checkpointer.py`, the JSON-in-text action
  protocol, synchronous `POST /runs` and `POST /runs/{id}/resume`, and the
  v1 engine verify suites (`verify_phase1..4`, `verify_projects`) that
  exercised them. Dependencies dropped: `langgraph`,
  `langgraph-checkpoint-postgres`, `langchain-*`, `psycopg[binary]`.
- Claude (Anthropic SDK) is temporarily not selectable for session turns —
  the v2 loop ships one conformance-tested tool-calling path (Architecture
  §14.5); the option is disabled in the UI until an Anthropic path is added.

**Known gaps (deliberate, later phases)**

- Cross-turn conversation memory, `ask_designer`, idempotency keys on
  `stage_artifact`, and real compaction land in Phase B; renders table and
  policy gate in C; worker pool, object storage, and reconnect fan-out in D.
