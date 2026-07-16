# TyxFlow Progress Log — 04

**Date:** 2026-07-16
**Covers:** Phase 3 — IA, Edge Cases, and Subagent Dispatch (**complete: exit criteria fully met**) · selectable LLM providers (Groq / OpenRouter / Claude) with a UI dropdown · two production bugs found and fixed via live-trace debugging (Neon-killed checkpointer connections; frontend blank-screen crash)
**Companion docs:** [`tyxflow-technical-document.md`](../tyxflow-technical-document.md) · [`tyxflow-roadmap.md`](../tyxflow-roadmap.md) · previous: [`progress_03.md`](progress_03.md)

---

## Summary

Phase 3 is done. Five tools are live — `generate_persona`, `generate_user_stories`, `generate_user_flow`, `generate_ia`, `generate_edge_cases` — and the first **on-demand subagent dispatch** is proven, with the main loop's context demonstrably kept clean while the subagent handled the heavy sub-task.

Verified two ways: **19/19 mechanical checks** (`python -m app.agents.verify_phase3`, scripted LLM, rolled back) and **7/7 on a real Groq run** (planner sequenced IA → edge cases, correctly skipped persona/stories/flow, and the live model covered **all ten** canonical state categories).

Separately, the LLM layer grew from one hardcoded provider to three user-selectable ones: a dropdown in the Agent Loop Controller now picks **Groq, OpenRouter, or Claude** per run, wired end to end and verified with a live Claude run.

Extended manual testing then shook out two production bugs, both fixed and verified (§6): the LangGraph checkpointer's single Postgres connection dying whenever Neon closed it (every run 500'd until restart — now a self-healing pool), and the frontend blank-screening on the first run that returned non-persona artifacts (a rendering crash — now defensive). One decision is deliberately left open: raising the 180s wall-clock budget, which full-chain Claude runs now brush against (§6c).

**Next session: Phase 4 — the diff engine and the demo milestone.** Start by committing the working tree (Phase 2 is committed as `9ba4cd7`; everything after it is not), then decide the timeout bump.

## 1. The two new tools

- **`generate_ia`** (`backend/app/tools/generate_ia.py`): consumes the user flow (approved, or in-run drafts via `flow_row_ids`), produces a validated navigation tree — unique snake_case ids enforced recursively — plus a **mandatory rationale** naming the organising principle chosen and the alternative rejected. IA is a decision record, not a sketch; the contract makes the "why" non-optional.
- **`generate_edge_cases`** (`backend/app/tools/generate_edge_cases.py`): reads flow + IA (+ business rules), enumerates system states as a versioned `edge_case` artifact `depends_on`-linked to the flow it covers. The ten taxonomy categories (empty, error, loading, permission-denied, first-time-vs-returning, partial completion, timeout, concurrent-edit, boundary, offline) are a **closed vocabulary**; at least 5 distinct categories are required; every case must reference real flow node ids. The taxonomy's "most commonly skipped deliverable" is now an enforced floor, not a hope.

## 2. Subagent dispatch — isolated context, shared budget

`dispatch_subagent()` in `backend/app/agents/subagent.py` (Technical Document §3): an isolated LLM context a tool spins up for heavy sub-work, not a pre-wired stage. `generate_edge_cases` dispatches a `flow_state_analysis` subagent that exhaustively walks the flow graph node by node; the tool's own LLM call then synthesizes that inventory into the final artifact.

**Isolation is proven, not assumed:** a marker string planted in the subagent's canned output reached the dispatching tool's synthesis call but never appeared in any planner message or in the checkpointed run state. Deliberately *not* isolated: the subagent's tokens count against the run's budget rail via the shared `UsageTracker`, and the dispatch appears as its own `subagent:<name>` span in the Langfuse trace. No separate graph or process was needed at this scale — isolation is a data-flow property.

## 3. Live self-correction (observed on the real run)

The real run's first `generate_ia` output was malformed (a leaf node missing `children`). Tool-boundary validation rejected it **before** anything reached the store, the planner read the error observation, retried with the same arguments, and the second attempt passed. The strict-contracts + observe-loop combination doesn't just protect the store — it gives the live model something concrete to recover from. Cost: one wasted generation; kept strict.

## 4. Verification detail

`python -m app.agents.verify_phase3` (scripted LLM, one rolled-back transaction) — 19 checks:

- **Registry (1):** exactly the five tools, in order.
- **IA + edge-case run (7):** completed; sequenced IA → edge cases; both drafts v1; IA pins the approved flow exactly; edge cases pin the flow **and** the in-run IA draft; ≥5 categories; every case ties to real flow nodes.
- **Subagent (6):** dispatched from within the tool call, ordered before the synthesis call; marker absent from all planner messages; marker absent from checkpointed state; marker present in the tool's own synthesis prompt (isolation, not loss); dispatch recorded in the artifact's why-trail.
- **Validation contracts (5):** IA without rationale, IA with duplicate ids, non-canonical category, <5 categories, and unknown-flow-node references — all rejected.

`--real` (commits) — 7 checks on Groq: clean termination, IA and edge cases called, persona/stories/flow generation skipped, edge_case artifact written, ten categories covered live, subagent recorded in the why-trail. 21.7k tokens.

## 5. LLM providers: from one hardcoded to three selectable

Sequence of events worth recording honestly:

1. **Groq's free-tier TPM ceiling (12k/min) bit during manual UI testing** — the sustained-testing risk progress_02 flagged.
2. An **automatic Groq→OpenRouter fallback** was built and verified (simulated-429 test), with `openrouter/free` as the auto-router model (picks whichever free model has capacity).
3. **The fallback was rejected by explicit decision** — silent provider switching wasn't wanted. Replaced with explicit, per-run provider selection. (OpenRouter's free tier also proved slow enough to hit the 180s wall-clock rail mid-run — graceful `out_of_budget`, rail working as designed.)

The shipped design:

- **UI dropdown** in the Agent Loop Controller: Groq (default) / OpenRouter / Claude, sent as `llm_provider` on `RunRequest` (validated `Literal`; unknown values 422).
- The choice flows through `AgentState` so the planner and every tool call in a run use the same provider; recorded in Langfuse trace metadata.
- **Claude via the official `anthropic` SDK** (not an OpenAI-compatible shim), default model **`claude-haiku-4-5`** — the economical pick at $1/M input, $5/M output. System prompts map to the Messages API `system` parameter; usage from `input_tokens`/`output_tokens`; 429 backoff mirrors the other providers.
- **`auto` (no selection) never picks Claude** — free tiers only; paid spend is always an explicit choice.
- Keys for all three providers live in `backend/.env`; `anthropic` added to `requirements.txt`.

Verified: one-shot Claude smoke test; 17/17 + 19/19 regression suites after the `llm.py` rewrite; a full UI run with Claude selected (persona "Sarah Chen", 7.2k tokens ≈ 1¢, `llm_provider: anthropic` confirmed in the checkpointed state). Claude's planner reasoning was visibly sharper than the free models' — it cited the scope rule verbatim and declined to add unrequested artifacts.

**Cost reality on Haiku 4.5 ($1/M in, $5/M out):** a persona-only run ≈ 1¢; a full chain ≈ 2¢; the heaviest path (edge cases with subagent) ≈ 3¢. A busy testing day stays under a dollar. **Provider selection gotchas to remember:** the dropdown defaults to Groq and resets to Groq on page reload (component state only); `auto` never picks Claude. Groq's free tier has a **100k tokens/day** cap on top of the per-minute one — a day of testing exhausts it, after which Groq runs fail gracefully until the daily reset.

## 6. Production bugs found via live-trace debugging (post-phase, same session)

Manual UI testing with Langfuse trace exports surfaced two real bugs — both fixed and verified.

### 6a. Neon kills idle connections → every run 500s until restart

**Symptom:** `POST /api/v1/runs` returning 500 after the backend sat idle; error `"the connection is closed"`. **Cause:** the LangGraph checkpointer held a single psycopg3 connection opened once at startup; Neon (serverless) closes idle connections, and the dead singleton never recovered. **Fix** (`backend/app/agents/checkpointer.py`): the checkpointer now uses a `psycopg_pool.ConnectionPool` (min 1 / max 4, autocommit) with `check=ConnectionPool.check_connection` — a dead connection is detected at checkout and transparently replaced. Verified by force-closing every pooled connection and checkpointing again (reconnected cleanly), then an end-to-end run through the API. Also added `logger.exception` to the runs endpoint (`main.py`) so future 500s leave their traceback in the log — this bug needed a live reproduction precisely because the old code swallowed it.

### 6b. Frontend blank screen on non-persona artifacts

**Symptom:** UI went blank (white page) when a run finished; refresh showed only the mock artifacts. **Cause:** the scaffold's artifact list rendered `art.content.name || art.content.story.substring(...)` — real `user_story` artifacts have neither field (`feature` + `stories`), the render threw, and React unmounted the whole tree. Every earlier UI run had only produced personas (which have `name`), so the first multi-artifact UI run detonated it. **Fix** (`frontend/src/App.tsx`): a defensive `artifactLabel()` helper (name → feature → story → artifact type) used at all three render sites; type-checked and verified live with a real user-stories run on Claude. The "refresh shows nothing" half is **not** a bug but the known persistence gap: the UI never reads the artifact store — run results live only in browser memory, while the artifacts themselves are safe in Neon.

### 6c. The wall-clock rail is now too tight for Claude full chains (unfixed, decision pending)

A successful full-chain Claude run measured **181.7s against the 180s `RUN_TIMEOUT_SECONDS`** — it survived only because the rail is checked between steps (at planner entry), not during a tool call. A sibling run (`59f623f8`) was killed at 180s mid-chain, and the sync endpoint means the UI shows nothing for the full ~3 minutes. **Recommended: raise `RUN_TIMEOUT_SECONDS` to ~420 in `backend/.env`** (not yet applied — awaiting decision). The deeper fix (streaming progress to the UI) belongs to the deferred UI reshape.

## What we learned (highlights)

1. **Subagent isolation is a data-flow property, not an infrastructure one.** An isolated LLM context whose raw output returns only to the dispatching tool is the whole mechanism; budget and tracing deliberately stay shared. Verify isolation with a marker, not by trusting the design.
2. **Closed vocabularies do real work.** Making the ten state categories a hard contract got the live model to cover all ten unprompted; "≥5 distinct categories" turns a best practice into a floor.
3. **Strict tool contracts + the observe loop = live self-correction.** The malformed-IA retry happened without any special handling — the error observation was enough.
4. **Explicit beats implicit for provider choice.** Automatic fallback was technically sound but wrong for the product: the user wants to know (and choose) what runs where and what it costs. `auto` never spending paid budget is the same principle.
5. **Per-run state is the right place for run-scoped configuration.** Threading `llm_provider` through `AgentState` (rather than a global) means the checkpointer records it and every node in the run agrees on it.
6. **Serverless Postgres means no long-lived connections, anywhere.** Neon closing idle connections is not an edge case — it is the steady state. Any connection held across requests must go through a self-healing pool with a liveness check. (The artifact store was already safe: it opens a fresh connection per operation.)
7. **Swallowed exceptions cost a debugging session.** The 500 handler returned `str(exc)` to the client but logged nothing — diagnosing it required reproducing live. Every catch-and-convert should log the traceback.
8. **Langfuse trace exports are an effective debugging surface.** Both bugs were diagnosed from user-exported trace JSONs cross-referenced against the checkpointer's run states — the "never debug blind" investment from Phase 1 paying off directly.

## Open items carried forward

- **Phase 2 is committed (`9ba4cd7`); everything after it is not** — Phase 3 (subagent, IA, edge cases, verify_phase3), the provider work, the checkpointer and frontend fixes, and all doc updates sit in the working tree. **Commit at the start of the Phase 4 session, before writing any new code.**
- **Decision pending: raise `RUN_TIMEOUT_SECONDS` 180 → ~420** in `backend/.env` (see §6c). One-line change; full-chain Claude runs measurably need it.
- **UI persistence gap keeps biting during manual testing:** the workspace never reads the artifact store, so a page refresh shows only mocks. A `GET /api/v1/artifacts` endpoint + loading it on startup would fix it (and retire the hardcoded mock artifacts) without doing the full UI reshape. Recommended as an early Phase 4 quality-of-life item, since the Phase 4 demo needs the artifact workspace to show real state anyway.
- **Rotate keys at leisure:** the OpenRouter and Anthropic keys (like the earlier Groq/Langfuse/Neon credentials) passed through a chat once. Rotate in the respective consoles, update `backend/.env`.
- Real runs have committed more draft artifacts to the store (personas, stories, flows, IA, edge-case sets; one approved flow lineage and two approved persona lineages). Harmless; approve or ignore. Note `latest_approved` can return multiple personas now.
- Langfuse note: Claude calls are traced at the span level but not auto-captured as generations (the `langfuse.openai` drop-in only wraps the OpenAI-compatible clients) — that's why exported traces show empty usage/cost fields on spans for Anthropic runs; token totals still land in the run state and trace output. Wire `langfuse.anthropic` or manual generation capture if per-generation Claude cost tracking becomes important.
- Remaining frontend debt (local-only approve button, simulation fallback mode, mock artifacts until the GET endpoint lands); UI reshape stays deferred.
- Droplet provisioning per `deploy/README.md` (unchanged).

## Next: Phase 4 — Diff / Impact as a Callable Tool → the demo milestone

Per the roadmap: build `run_diff_analysis` (staleness view + recursive `depends_on` walk, transitive effects included), make edge-case artifacts first-class in the walk (orphaned edge cases must surface), respect brand-fork semantics (§5.4 flag-for-review), test that the planner reaches for it unprompted on change requests, and build the blast-radius heuristic with LangGraph `interrupt()` on the Phase 1 checkpointer — one consolidated human review, batch not drip. Exit criteria: a staged change triggers diff analysis unprompted, surfaces everything it should and nothing it shouldn't, pauses for one consolidated review, and resumes cleanly. **This is the Sudhir demo milestone.**
