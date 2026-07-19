# TyxFlow Progress Log — 08

**Date:** 2026-07-19
**Covers:** v2 Roadmap **Phase A — the loop and the stream**: replacing the LangGraph planner/executor graph with a native tool-use while-loop, and replacing the blocking `POST /runs` with durable, streamed sessions. The seven tools' internals and the artifact store schema are untouched (per the phase's "do not touch" list).
**Companion docs:** [`tyxflow-v2-roadmap.md`](../architecture/tyxflow-v2-roadmap.md) · [`tyxflow-v2-architecture.md`](../architecture/tyxflow-v2-architecture.md) · previous: [`progress_07.md`](progress_07.md)

---

## Summary

A designer turn is now a **durable, streamed session leg**: `POST /sessions/{id}/messages` opens the turn, a worker thread runs the loop to completion, and the client consumes a live SSE event stream (`session.state`, `assistant.delta`, `tool.started/finished`, `artifact.staged`, `review.requested`, `budget.warning`, `turn.finished`). Inside the leg, a plain while-loop calls the model with **native tool schemas** (streamed), executes whatever tool calls it chose, appends everything to an append-only event log + JSONL transcript, checks rails, and repeats until the model stops by replying in plain text. The model is the planner; the JSON-in-text action protocol, the planner/executor node split, and the hard-coded review interrupt are gone.

Durability is replay: every step persists **before** the next one runs, so a killed worker resumes via `POST /sessions/{id}/replay` — completed tool calls are re-observed from the transcript (never re-executed), and a call that started but never finished runs exactly once on replay. The blast-radius pause became a session state: `parked_on_review` + a `review.requested` event, resumed by a decision message on the same session, with the approve/reject applied deterministically by the harness (the model still cannot express approval; the DB would refuse it anyway).

Exit gate: **`python -m app.agents.verify_v2_phaseA` — 28/28 checks passed** (scripted LLM, one rolled-back transaction). Store gate `verify_phase0` (17/17) and `verify_expert_pattern` (42/42) still green. Live-verified end-to-end on Groq (streamed timeline, chips, model chaining a staged `row_id` into the next call's `*_row_ids`) and on **OpenRouter / DeepSeek v4 flash** (interrupted turn → replay → clean completion, one draft row, real streamed closing reply).

---

## 1. Persistence — sessions, events, transcripts

- **[`schema.sql`](../../backend/app/db/schema.sql)** (appended, idempotent; artifact store untouched):
  - `sessions` — 1:1 with `chat_sessions` (same UUID, created lazily on the first v2 turn): `status IN (running | parked_on_user | parked_on_review | done)`, per-leg budget counters (`prompt_tokens`, `completion_tokens`, `steps`), `pending_review` JSONB while parked, `llm_provider`.
  - `events` — append-only per-session log with dense `seq` (PK `(session_id, seq)`); the fast-replay tail of the transcript and the UI's reconnect read path.
- **[`control.py`](../../backend/app/db/control.py)** — thin repo (like `artifacts.py`/`workspace.py`): `get_or_create_agent_session`, `update_agent_session` (Ellipsis-sentinel partial update so `pending_review` can be cleared explicitly), `append_event` (MAX+1 under the single writer), `list_events(after_seq)`.
- **[`transcripts.py`](../../backend/app/services/transcripts.py)** — append-only JSONL per session behind `get_transcript_store()`; local dir (`TRANSCRIPT_DIR`, default `backend/transcripts/`, gitignored) now, object storage in Phase D. `set_transcript_store()` is the verify seam.

## 2. The loop — [`loop.py`](../../backend/app/agents/loop.py) (replaces `graph.py`)

- `run_turn(session_id, text= | decision= | neither)` — three ways in, one engine: a designer message, a review decision, or a crash replay. Yields the protocol events; the SSE stream is this generator.
- **Context assembly (Phase A scope):** system prompt + environment brief + the current turn's events reconstructed into native messages (`turn.started` → user, `assistant.message` → assistant w/ tool_calls, `tool.finished` → tool result, `review.resolved`/`budget.warning` → injected user turns). Events before the last `turn.finished` are excluded — a finished turn still cold-starts the next one (v1 semantics; conversation-as-memory is Phase B). A parked turn's context survives the park.
- **Replay without double-writes:** assembly returns *dangling* tool calls (issued, no recorded result); replay executes those first, exactly once, then continues. Recorded results are re-observed as tool messages. (Idempotency keys on the write itself arrive with `stage_artifact` in B; the replay contract is what Phase A's gate requires.)
- **Rails, ported:** token ceiling / wall clock / step limit per leg (a designer reply resets the leg) — but exhaustion now emits `budget.warning` and injects a "wrap up now" user turn; the next model call runs without tools and the turn ends `out_of_budget` with a real summary.
- **Recovery:** retry-with-backoff on provider errors inside `chat_tools`; compaction and model-fallback remain stubs by design (B/D).
- **Review as an event:** an `impact_analysis` with `requires_human_review` emits `review.requested`, parks the session (`pending_review` on the row), and ends the leg. The decision message applies `store.approve/reject` transactionally, emits `review.resolved`, and the loop continues so the model can close out. Verified live: v2 approved + v1 superseded in one flip.
- Tracing note: no Langfuse span is held across generator yields (the generator is consumed from a threadpool; contextvar spans crossing threads corrupt the OTel context — this produced "Failed to detach context" noise until removed). LLM generations are still traced by the `langfuse.openai` drop-in; tool spans wrap synchronous execution only.

## 3. LLM client — [`llm.py`](../../backend/app/core/llm.py)

- `chat_tools(messages, tools, usage)` — a generator: `{"delta": …}` chunks as text streams, then one `{"message": {content, tool_calls}}`. Native tool schemas (reusing `to_llm_tool_definition`), `stream_options.include_usage` for the token rail, malformed tool-call JSON surfaced as an executable error the model can fix next turn.
- **One hardened path** (Architecture §14.5): OpenAI-compatible providers — OpenRouter / DeepSeek v4 flash / Groq. `anthropic` raises a clear error in the loop (UI option disabled, labeled); `chat_json` still works on every provider for the tools' internal calls.

## 4. API — [`main.py`](../../backend/app/main.py)

- **Added:** `POST /sessions/{id}/messages` (SSE; body is `text` XOR `decision`), `POST /sessions/{id}/replay`, `GET /sessions/{id}/state` (parked-review reload path — supersedes progress_05's runs-based workaround), `GET /sessions/{id}/events?after=`.
- **Turn ownership:** each turn runs in a dedicated worker thread that owns it to completion; the SSE generator only drains its queue. A client disconnect abandons the projection, never the turn — found the hard way when a mid-turn `curl --max-time` disconnect left the turn's guard entry leaked under the earlier generator-owned design.
- **Deleted:** `POST /runs`, `POST /runs/{id}/resume`, `graph.py`, `checkpointer.py`, the v1 engine verify suites, and every langgraph/langchain dependency ([`requirements.txt`](../../backend/requirements.txt)). `GET /projects/{id}/runs` remains as a read-only legacy path.
- Chat persistence stays durable: user turn + first-message titling on open; the **model's real closing reply** (not a canned line) stored as the assistant message on finish/park.

## 5. Frontend — live event consumption

- **[`api.ts`](../../frontend/src/api.ts):** `streamSessionMessage()` (fetch + ReadableStream SSE parser), `getSessionState()`; `postRun`/`postResume`/`getParkedRuns` deleted.
- **[`App.tsx`](../../frontend/src/App.tsx):** `streamTurn()` renders the protocol live — deltas into the reply text, `tool.started/finished` as timeline rows as they happen (v1's fake post-hoc `reasoning_log` drip is gone), `artifact.staged` as chips, `review.requested` as the inline card; assistant narration that precedes tool calls folds into the timeline. Review decisions stream on the same session; `openSession` re-attaches a parked review card from `GET /state`.
- **[`ChatPanel.tsx`](../../frontend/src/components/ChatPanel.tsx):** Claude option disabled with an explanatory label (single hardened path).

## 6. Exit gate — [`verify_v2_phaseA.py`](../../backend/app/agents/verify_v2_phaseA.py)

28 checks, one rolled-back transaction, scripted native-tool-calling LLM (`ScriptedToolLLM`: scripted `chat_tools` turns + `chat_json` for tool internals), transcripts in a temp dir, real FastAPI app via TestClient:

1. **Same artifacts as v1** — a persona request through the streamed endpoint writes exactly one tool-attributed draft persona; chat log + titling persist.
2. **Crash replay, both crash points** — killed after a tool result landed: replay re-observes, 1 row, tool ran once; killed between `tool.started` and execution: the dangling call runs exactly once on replay.
3. **Well-formed, ordered stream** — protocol order asserted; persisted `seq` dense and strictly increasing; every non-delta stream event persisted in order.
4. **Blast radius** — the Phase-4 8→5-screen registration cut (orphaned edge cases) parks the session; `GET /state` reloads the review; the decision message approves transactionally (v2 approved / v1 superseded); a second decision 409s.
5. **No LangGraph** — no `langgraph`/`langchain` import under `app/`, none in requirements.

`verify_phase0` 17/17 and `verify_expert_pattern` 42/42 remain green. The deleted v1 suites verified the deleted engine; their blast-radius fixtures live on inside the new script.

## Live verification notes

- Groq (llama-3.3): the live timeline streamed `tool.started` → `✓ wrote persona v1 (draft)` → chip mid-run; the model natively chained the staged persona `row_id` into `generate_user_stories(persona_row_ids=[…])`. It also over-delivered (persona → stories → flow → IA…), so the system prompt's scope rule was hardened into a mechanical pre-call check ("re-read the request before EVERY tool call; an unrequested artifact type is an error"); DeepSeek v4 flash subsequently held scope exactly (one persona, then stop).
- OpenRouter / DeepSeek v4 flash: a turn interrupted mid-tool (client disconnect) left the session `running` with the result persisted; `POST /replay` completed it — the model reported the recorded row's ids from the transcript rather than regenerating, and the lineage holds exactly one draft row.
- Leftovers: a handful of harmless draft artifacts in the AuraBank store from the live runs, and two sessions left `running` from interrupted turns (both replayable via `/replay`; a new message on them also just continues).

## Follow-ons carried forward

- Phase B next: workbench read tools + `stage_artifact` (with real idempotency keys) + `ask_designer`, skills, conversation-as-memory, guidance docs.
- Anthropic native tool-use path for the loop (currently disabled; conformance suite first, per §14.5).
- SSE reconnect UX: `GET /events?after=` exists; the frontend does not yet auto-resubscribe to an in-flight turn after a refresh (it reloads final state only).
- Bundle-size code-split of the canvas (carried from progress_06).
