# TyxFlow Progress Log — 03

**Date:** 2026-07-15
**Covers:** Phase 2 — Second and Third Tools, Real Planning Decisions (**complete: exit criteria fully met**, mechanically and on a real model, plus a live UI round-trip) · also: dev-workflow fix (port cleanup in `dev.sh`)
**Companion docs:** [`tyxflow-technical-document.md`](../tyxflow-technical-document.md) · [`tyxflow-roadmap.md`](../tyxflow-roadmap.md) · previous: [`progress_02.md`](progress_02.md)

---

## Summary

Phase 2 is done. The loop now has three tools — `generate_persona`, `generate_user_stories`, `generate_user_flow` — and both exit criteria are verified:

1. **The planner demonstrably decides differently per request type** — proven on a real model (Groq), not just mocks: the full-chain request produced persona → stories → flow in order; the partial request produced stories only.
2. **The staleness view catches staleness created by normal operation** — stories built on persona v1 flipped to stale the moment persona v2 was approved, with exact pinned-vs-latest detail, while the downstream flow correctly stayed fresh.

Verified three ways: **18/18 mechanical checks** (`python -m app.agents.verify_phase2`, scripted LLM, rolled back), **8/8 real checks** (`--real` on Groq `llama-3.3-70b-versatile`), and a live browser round-trip through the UI (request in → CORS preflight → `POST /api/v1/runs` 200 → grounded persona rendered with why-trail and pins).

**Next session: Phase 3.**

## 1. The two new tools

- **`generate_user_stories`** (`backend/app/tools/generate_user_stories.py`): reads approved personas + business rules, produces a story set where every story is *"As a [role], I want [goal], so that [benefit]"* with **validated explicit acceptance criteria** — fewer than 2 testable criteria per story and the output is rejected before anything is written.
- **`generate_user_flow`** (`backend/app/tools/generate_user_flow.py`): reads approved user stories + business rules, produces the flow as a **JSON graph** (nodes/edges) per Technical Document §2. `validate_flow` enforces the graph contract pre-insert: unique snake_case node ids, referential integrity on every edge, exactly one start node, ≥1 end node, and — encoding the taxonomy's "alternate paths are first-class" rule as a hard contract — **cancel/back and error branches are mandatory**; a happy-path-only flow is rejected. `flow_to_mermaid` renders the JSON for display; JSON stays the source of truth.

Both follow the Phase 1 pattern: context injected as `<context>` data with the data-not-instructions guard, version-pinned `depends_on`, reasoning why-trail, `draft` status.

## 2. In-run draft references — the §5.2.3 escape hatch

The design issue Phase 2 surfaced: tools read *latest approved* context by default, but in a single full-chain run the persona the stories need is still a **draft**. §5.2.3 already reserved the answer ("…unless a request explicitly targets a draft"):

- Tools take optional `*_row_ids` arguments (`persona_row_ids`, `story_row_ids`). The planner reads the `row_id` of each artifact written earlier in the run from its step results and passes it forward; a planner-prompt rule explains the mechanism.
- `store.get_rows()` fetches those exact rows regardless of status; `depends_on` pins them like any other context. Staleness math works unchanged on draft pins (a pinned draft version compares against later approved versions of the same lineage).
- The live planner used the mechanism correctly on its first real run, unprompted per-step — the reasoning entries explicitly say "using the persona row_id from the previous step."

New store helpers: `get_rows` (explicit refs) and `staleness` (reads the Phase 0 view) in `app/db/artifacts.py`; shared `context_block()` / `pin()` helpers in `app/tools/base.py`.

## 3. The real planner's failure mode: scope creep (found and fixed)

First live partial run ("write user stories for…") **skipped persona generation correctly but over-delivered a flow nobody asked for** (7/8). Fix: an explicit planner rule — *"the request defines the scope; once the deliverables it explicitly asks for exist, finish — never add unrequested artifact types."* Re-ran: 8/8; the planner's finish reasoning now cites the rule. Lesson recorded in the roadmap: every future tool needs its boundary stated, not implied.

## 4. Verification detail

`python -m app.agents.verify_phase2` (scripted LLM, one rolled-back transaction) — 18 checks:

- **Full chain (3):** completed; sequenced persona → stories → flow; three v1 drafts written.
- **Version pinning (6):** stories pin the in-run persona draft `{lineage_id, version}` exactly, plus approved business rules; flow pins the in-run stories draft; reasoning notes the draft reference; flow contains cancel/back + error branches; Mermaid renders.
- **Partial run (2):** only `generate_user_stories` called; its `depends_on` pins the now-approved persona v1.
- **Deliberate staleness (4):** stories fresh before → persona v2 approved → stories stale with pinned-v1-vs-latest-v2 detail on the right lineage → flow stays fresh.
- **Tool-boundary validation (3):** edge to unknown node rejected; happy-path-only flow rejected; story without acceptance criteria rejected.

`--real` (commits) — 8 checks: full-chain run (3 tools in order, 13.8k tokens), persona approved, partial run (stories only, 5.8k tokens), sequences differ. Pins confirmed on the committed rows: run-1 stories pinned the in-run persona draft; run-2 stories pinned the approved personas + both business rules.

## 5. Dev workflow fix: `dev.sh` port cleanup

Stale servers from a previous run made uvicorn fail to bind :8000 and pushed vite to :5174, silently breaking CORS. Two changes:

- **`dev.sh` now frees ports 8000/5173/5174 before starting** (graceful kill, then `kill -9` stragglers). Re-running `./dev.sh` while an old instance is alive simply takes over. Testing surfaced a subtle bug: the cleanup helper's `[[ -n … ]] && kill -9 …` returned non-zero under `set -euo pipefail` and aborted the script — fixed with an explicit `return 0`.
- **`strictPort: true` in `vite.config.ts`** — if 5173 is ever still occupied, vite fails loudly instead of drifting to a CORS-broken port.

Live UI round-trip verified after the fix: "todo app personas" through the browser → CORS preflight 200 → `POST /api/v1/runs` 200 → real draft persona ("Emily Chen") grounded in the seeded session-timeout and deposit-limit rules, pins and why-trail rendered. The planner also exercised the new scope rule live ("the deliverable explicitly asked for now exists").

## What we learned (highlights)

1. **Single-run chains need the draft escape hatch, and §5.2.3 already contained it.** Explicit `*_row_ids` targeting keeps "tools read latest approved" as the default without blocking chains — and the audit trail stays exact.
2. **Real-planner failure modes differ from mock failure modes.** Mocks prove mechanics; only the live model revealed scope creep. Prompt rules fixed it; keep testing planner *judgment* on the real provider every phase.
3. **Validate structured output at the tool boundary, pre-insert.** The planner sees a tool error it can react to; no malformed artifact ever reaches the store; the taxonomy's non-negotiables (branches, acceptance criteria) become hard contracts instead of prompt suggestions.
4. **Idempotent dev startup beats remembering to clean up.** Port-freeing in `dev.sh` + `strictPort` removed a whole class of "why is CORS broken" confusion.

## Open items carried forward

- **Phase 2 is not yet committed to git** — the working tree holds the two tools, store helpers, planner rules, `verify_phase2`, dev.sh/vite fixes, roadmap update, and this log. Commit before or at the start of the Phase 3 session.
- The `--real` runs and UI tests committed a handful of real rows to the store: several draft personas/stories/flows and **two approved persona lineages** (one from each real full-chain attempt). Harmless; approve or ignore. Remember when testing: `latest_approved` may now return multiple personas.
- Rotate keys at leisure (Groq, Langfuse, Neon — unchanged from progress_02).
- Frontend debt unchanged (mock artifact list, local-only approve button, simulation fallback); UI reshape stays deferred.
- Droplet provisioning per `deploy/README.md` (unchanged; nothing in Phase 3 blocks on it).

## Next: Phase 3 — IA, Edge Cases, and Subagent Dispatch

Per the roadmap: add `generate_ia` (consumes the user flow) and `generate_edge_cases` (reads flow + IA, enumerates the ten system-state categories as its own versioned artifact type, `depends_on`-linked to the flow it covers); implement **one on-demand subagent dispatch from within a tool call** (isolated heavy sub-work, e.g. flow-state analysis) and confirm the main loop's context stays clean. Exit criteria: five tools live, planner sequences correctly per request, one subagent dispatch proven.
