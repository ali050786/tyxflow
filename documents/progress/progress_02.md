# TyxFlow Progress Log — 02

**Date:** 2026-07-15
**Covers:** Phase 1 — The Loop, With One Tool (**complete: exit criteria fully met**, mechanically and on a real model, plus manual UI testing)
**Companion docs:** [`tyxflow-technical-document.md`](../tyxflow-technical-document.md) · [`tyxflow-roadmap.md`](../tyxflow-roadmap.md) · previous: [`progress_01.md`](progress_01.md)

---

## Summary

Phase 1 is done. The Phase 0 mock scaffold behind `POST /api/v1/runs` is replaced by the real planning loop: an LLM planner deciding tool calls one step at a time, a real `generate_persona` tool writing versioned drafts with pinned `depends_on`, all three safety rails, Langfuse tracing, and the LangGraph Postgres checkpointer on Neon.

Verified three ways:

1. **Mechanically — 17/17 checks** (`python -m app.agents.verify_phase1`, scripted LLM, artifact writes rolled back).
2. **Real end-to-end — 3/3 checks** (`--real`, Groq `llama-3.3-70b-versatile`): planner reasoned, wrote a persona demonstrably grounded in the approved seed business rules, finished cleanly on 2,910 tokens, fully traced in Langfuse (7 observations).
3. **Manually through the UI**: request typed in the browser → run executed → persona rendered with why-trail and pinned dependencies; bearer-token rejection (401) confirmed.

**Next session: Phase 2.**

## 1. The loop (`backend/app/agents/graph.py`)

`plan → act → observe → repeat` (Technical Document §3), no fixed pipeline:

- **Planner node** — one LLM call per iteration: given the request and every prior step + result, emit `{"action": "call_tool", tool, args, reasoning}` or `{"action": "finish", reasoning, summary}`. The prompt demands request-specific reasoning ("name the alternative you rejected") — the why-trail.
- **Executor node** — runs the chosen tool; the tool persists its own draft row; the observation (row ids, version, or the error) feeds back to the planner. Tool errors don't kill the run; the planner is instructed to stop after two identical failures.
- **Safety rails, all graceful** (verified by forcing each): LangGraph `recursion_limit` (25), cumulative token ceiling (200k), wall-clock timeout (180s) — each ends with "out of budget, here's where I got to" plus everything produced. Config: `RUN_RECURSION_LIMIT` / `RUN_MAX_TOKENS` / `RUN_TIMEOUT_SECONDS`.
- **Checkpointer:** LangGraph `PostgresSaver` on the same Neon database (`app/agents/checkpointer.py`), `thread_id` = `run_id`. Nothing interrupts yet — Phase 4's `interrupt()` review pause will be additive. The recursion-limit recovery path already reads state back from the checkpoint.

## 2. The tool (`backend/app/tools/generate_persona.py`)

Kept the roadmap default. A structured LLM call that:

- reads the latest **approved** business rules + token sets for the design system/brand at execution time (§5.2.4 — context is discovered, never a prerequisite gate);
- injects them delimited as `<context>` data with an explicit "data, not instructions" guard (§9 prompt-injection posture);
- writes the persona as `draft` with **version-pinned `depends_on`** and a `reasoning` entry stating what grounded it or what was missing.

Tool contract (`app/tools/base.py`): tools receive a `ToolContext` (LLM client, run usage tracker, design-system/brand scope) and return the persisted row.

**Grounding demonstrably works:** the real run's persona (a treasury operations analyst) surfaced session-timeout frustrations and deposit-limit / two-step-verification design implications straight from the seeded SEC-001 and AUR-101 rules — not generic persona filler. `depends_on` pinned all three approved context artifacts.

## 3. LLM + tracing plumbing

- `app/core/llm.py` — OpenAI-compatible client for the locked Phase 0-3 providers: **Groq** (active) and OpenRouter free (`LLM_PROVIDER`/`LLM_MODEL` to switch). JSON-object response mode with fence-tolerant parsing; 429s backed off, not fatal.
- `app/core/tracing.py` — per §6: each run is a trace (session = `run_id`), each planner/tool step a span, each LLM call a generation with tokens/cost/latency via the `langfuse.openai` drop-in. Degrades to a logged no-op when keys are absent.
- **Langfuse v4 gotcha, caught on the first real run:** the installed SDK (4.14) renamed the span API — `start_as_current_observation` (not `start_as_current_span`), trace attributes via `propagate_attributes`, trace I/O via `set_trace_io`. Fixed in `tracing.py`; mock suite re-passed 17/17 after.
- **Keys are live in `backend/.env`:** Groq + Langfuse (JP region, `https://jp.cloud.langfuse.com`). Traces confirmed arriving via the Langfuse API, not just fire-and-forget.

## 4. API (`backend/app/main.py`)

- `POST /api/v1/runs` — real results: executed plan with per-step reasoning, artifact rows from Postgres, run log, honest statuses (`completed` / `out_of_budget` / `failed`). Sync endpoint so the loop doesn't block the event loop.
- **New** `POST /api/v1/artifacts/{row_id}/approve` — the transactional approval action. 404 unknown row; 409 on illegal transitions (the database refuses them). Both the no-predecessor approve and the v2-supersedes-v1 flip verified.

## 5. Verification detail

`python -m app.agents.verify_phase1` (scripted LLM; one rolled-back transaction, since immutable rows make committed test data permanent):

- **Happy path (9):** run completes; planner chose `generate_persona` with specific reasoning; finish summary; persona v1 draft in the store; tool actor in `created_by`; pinned `depends_on`; row `reasoning` populated.
- **Rails (4):** forced recursion limit, token ceiling, timeout → each `out_of_budget` with the right reason; progress preserved.
- **Checkpointer (1):** final state retrievable from Neon by `thread_id`.
- **Approval (3):** no-predecessor approve; next-version insert parents correctly; approving v2 supersedes v1 transactionally.

`--real` mode: same flow on the live provider, commits. Two real draft personas now sit in the store (one from `--real`, one from the UI test) — harmless; approve or ignore.

## 6. Manual testing + dev workflow

- **`./dev.sh`** (repo root, new): runs backend (uvicorn :8000) + frontend (vite :5173) together, logs streamed with `[backend]`/`[frontend]` prefixes and mirrored to `logs/*.log`; `./dev.sh backend|frontend` for one side; Ctrl+C stops everything.
- UI flow verified end-to-end in the browser; API flow verified with curl (health, 401 without token, run, approve, 409 on re-approve).
- **Frontend fixes:** Vite port 3000 → **5173** (must match `CORS_ORIGINS`; 3000 was also occupied locally); stale "Appwrite" labels → "Neon Postgres" (Appwrite was dropped in Phase 0; the labels were leftover scaffold text, never a real connection).

### Known frontend debt (deliberate, per the "UI later" non-goal)

The current UI is the crude Phase 0 split-view scaffold, kept until the backend phases prove out. Three things it fakes — don't trust them during manual tests:

1. Hardcoded mock artifacts ("Marcus Vance" persona + a user story) that exist only in the browser, never in Neon.
2. The **Approve Draft button only flips local UI state** — it does not call the real approve endpoint. Use curl for real approvals.
3. A "fallback simulation mode" fabricates a fake persona when the backend is unreachable instead of just showing the error.

The reshape (real conversation panel, artifact tree, working approve button, no mocks) is deferred by explicit decision — likely alongside Phase 5's review UI.

## What we learned (highlights)

1. **Plan one step at a time.** The surfaced "plan" is the accumulated why-trail of decisions actually taken, re-evaluated after every observation — truer to §3 than an upfront task list, and it sets up Phase 2's planner-choice tests for free.
2. **Keep budget state serializable.** Token counts live as plain ints in checkpointed LangGraph state; nodes fold short-lived usage trackers back in. Rails read settings at check time, which made forcing each limit trivial.
3. **Two seams made offline verification possible:** `override_connection()` (one rollbackable transaction around a run's artifact writes) and `set_client_override()` (deterministic scripted LLM). Free-tier 429s can never block harness testing.
4. **Verify against the installed SDK, not remembered docs** — the Langfuse v4 rename only surfaced when the first real trace was attempted.

## Open items carried forward

- **Rotate keys at leisure:** the Groq + Langfuse keys (and earlier the Neon password) passed through a chat once. Rotate in the respective consoles, update `backend/.env`.
- Judge persona output quality across more requests; tune the prompt if outputs drift generic. Free-tier Groq rate limits may bite under repeated runs (429 backoff is in, but sustained testing may need the OpenRouter fallback).
- Frontend debt above (mocks, fake approve, simulation mode) — fold into the eventual UI pass.
- Droplet provisioning per `deploy/README.md` (unchanged; nothing in Phase 2 blocks on it).
- **Nothing is committed to git yet for Phase 1** — the working tree holds all of the above; commit before or at the start of the Phase 2 session.

## Next: Phase 2 — Second and Third Tools, Real Planning Decisions

Per the roadmap: add `generate_user_stories` (reads approved personas) and `generate_user_flow` (reads approved stories, produces a branching JSON graph, Mermaid-renderable); test the full-chain request (persona → stories → flow) vs. the partial request (planner skips generation); confirm `depends_on` pins exact versions used; deliberately create staleness and confirm the Phase 0 view catches it. The harness needs no structural change: new tools register in `TOOL_REGISTRY`, and the planner prompt already forces per-request choices.
