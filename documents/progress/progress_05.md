# TyxFlow Progress Log — 05

**Date:** 2026-07-16
**Covers:** Phase 4 — Diff / Impact as a Callable Tool (**complete: exit criteria fully met — the demo milestone works end to end**) · pending decisions applied (Phase 3 committed as `cd90f21`; `RUN_TIMEOUT_SECONDS` 180→420) · `GET /api/v1/artifacts` + the workspace now reads the real store · full pause→review→resume proven three ways (mock, real scripted run, live in the UI)
**Companion docs:** [`tyxflow-technical-document.md`](../tyxflow-technical-document.md) · [`tyxflow-roadmap.md`](../tyxflow-roadmap.md) · previous: [`progress_04.md`](progress_04.md)

---

## Summary

Phase 4 is done. `run_diff_analysis` is live: given a **staged change** (a draft new version of an approved lineage), it structurally diffs it against the approved version, recursively walks `depends_on` (+ `forked_from`) for every downstream artifact including transitive ones, surfaces **edge cases orphaned by removed flow nodes** case-by-case, flags **brand forks for review instead of auto-propagating (§5.4)**, and classifies the blast radius: auto-resolve, or **one consolidated human review** enforced by a LangGraph `interrupt()` pause on the Phase 1 checkpointer, resumable via `POST /api/v1/runs/{run_id}/resume`.

Verified three ways: **28/28 mechanical checks** (`python -m app.agents.verify_phase4`, scripted LLM, rolled back), **7/7 on a real run** (the planner staged the revision and reached for diff analysis **unprompted**, paused once, resumed to the transactional approve), and **live through the UI**: request in → run pauses → the consolidated review card shows the removed screen, the orphaned edge cases by name, and what auto-updates → Reject → the run resumes from the checkpoint and closes with the human decision in the why-trail. That is the Sudhir demo script, working.

**Next session: Phase 5** (approval-queue view, `check_conflicts`, feedback memory). **Start by committing the working tree** — Phase 3 is committed (`cd90f21`); everything after it (all of Phase 4) is not.

## 1. The diff engine (`run_diff_analysis` + `app/db/impact.py`)

- **Deterministic on purpose — no LLM call.** The impact set comes from one recursive CTE over the artifact store plus a structural diff (`diff_flow`: removed/added nodes and edges; `diff_generic`: key-level). The same staged change always yields the same blast radius; the LLM decides *when* to analyze, the store decides *what* is affected. This also made the walk cross-checkable: after the approve, the staleness view flips exactly the artifacts the walk surfaced (verified).
- **The walk** runs over the "current body of work" (per lineage: the approved row, else its latest draft/in-review row), follows `depends_on` *and* `forked_from`, records depth (direct vs transitive), and guards cycles by lineage path. The Phase 0 GIN index on `depends_on` carries the containment probe.
- **Classification rules:** brand fork of the changed lineage ⇒ needs review, always; edge case referencing removed nodes ⇒ needs review, with the orphaned cases enumerated (`EC-id`, title, vanished nodes); everything else ⇒ auto-resolve; and an impact set larger than `DIFF_REVIEW_IMPACT_THRESHOLD` (4) needs review even if every item is mechanically resolvable.
- **The analysis is itself a versioned artifact** (new type `impact_analysis`), pinning the staged draft, the approved baseline, and every impacted row — the consolidated review is a durable, staleness-tracked decision record, not transient UI state.

## 2. Staged changes: `generate_user_flow` learned to revise

Diff analysis needs a concrete "before vs after", so a change request is first **staged**: `revise=true` (plus `revise_lineage_id` when several approved flows exist — ambiguity comes back as a candidate list the planner retries with) loads the approved flow as context and writes the output as **the next version of the same lineage**. The revise contract — *reuse surviving node ids verbatim* — is what makes orphan detection meaningful: stable ids are how the engine tells a removed screen from a renamed one. A revision deliberately does **not** pin its own predecessor in `depends_on` (it would mark itself stale the moment it is approved); `parent_version_id` carries that provenance.

## 3. Pause/resume: `interrupt()` on the Phase 1 checkpointer, finally cashed in

- The pause lives in a **dedicated review node**, not the executor, because `interrupt()` re-runs its node from the top on resume: side effects before the call would repeat, side effects after it run exactly once. The executor writes the analysis and stages `pending_review`; the review node pauses; on resume it applies the decision — **approve** = the §5.2.2 transactional flip on the staged draft, **reject** = the draft marked rejected — records a `human_review` step in the plan/observations (the planner sees it and wraps up), and **resets the wall-clock deadline** so a human's thinking time never consumes the run's budget rail.
- **Batch, don't drip:** one `pending_review` payload per run — what auto-updates, what needs the call — never one-by-one prompts.
- API: a paused `POST /runs` returns `status: awaiting_review` plus the review payload; `POST /runs/{run_id}/resume` re-enters the checkpoint. Proven to survive total client loss: a run paused before a page reload was resumed later by a plain curl against the endpoint — the checkpointer had it parked the whole time.

## 4. Workspace reads the real store now

`GET /api/v1/artifacts` (all rows for the design system, newest first) + the frontend loads it on startup and after every run/approval. Retired in the process: the hardcoded mock artifacts, the fallback simulation mode, and the local-only approve button (now the real transactional endpoint). A page refresh shows Neon's truth — the persistence gap progress_04 flagged is closed. The consolidated review renders as a card in the right panel with Approve Change / Reject driving the resume.

## 5. Verification detail

`python -m app.agents.verify_phase4` (scripted LLM, one rolled-back transaction) — 28 checks across four scenarios on a hand-built dependency web (flow ← edge cases + IA ← wireframe + Apex brand fork + an unrelated persona):

- **8→5 cut, pause, approve (16):** pause with exactly one consolidated payload; direct + transitive (depth-2 wireframe) dependents surfaced; unrelated artifact excluded; fork flagged with the §5.4 reason; **exactly** the three edge cases tied to removed screens reported orphaned; diff's removed-node set exact; analysis pins everything examined; resume approves v2/supersedes v1 transactionally; staleness view agrees with the walk.
- **Small change (3):** one dependent, no orphans/forks ⇒ auto-resolve, run never pauses, planner observation carries the verdict.
- **Second cut, reject (4):** pauses again (fork), staged v3 vs newly-approved v2, reject leaves v2 approved.
- **Contracts (5 incl. registry):** approved row as staged input rejected; auto-detect resolves the newest *undecided* staged draft; ambiguous revise rejected with candidates; resume of a non-paused run rejected.

`--real` (commits) — 7 checks: the live planner staged the revision (`revise=true`, correct reasoning citing the staging rule), called `run_diff_analysis` unprompted, skipped persona/story generation, paused (edge_case flagged, IA auto), resumed cleanly to the transactional approve. Phases 1–3 suites re-run green (17/17, 18/18, 19/19 — phase 3's registry check updated to allow later phases' tools).

**Live UI run** (OpenRouter): "Remove the two-step verification screen…" → staged v5 → diff flagged 2 orphaned edge cases ("Deposit Amount Exceeds $10,000", "Multiple Users Accessing the Same Account") + 4 auto-updates → review card → Reject → resumed, v5 rejected, v2 baseline untouched.

## What we learned (highlights)

1. **Deterministic beats generative for impact analysis.** Making the blast radius a pure store computation (CTE + set math) gives reproducibility, testability to exact-set assertions, and zero token cost — and the staleness view becomes an independent oracle to check the walk against.
2. **`interrupt()` semantics dictate node layout.** Everything before the call re-runs on resume; everything after runs once. Separate the side-effecting executor from the pausing review node, and reset budget deadlines after the human returns.
3. **Stable ids are load-bearing.** Orphan detection is only as good as the revise contract that keeps surviving node ids verbatim; the prompt rule is doing real engineering work.
4. **Auto-resolve ≠ auto-approve.** A small change completes without pausing, but its staged draft still goes through the normal approval action; nothing reaches `approved` except the transactional path.
5. **The checkpointer earned its Phase 1 keep.** A run paused at review survived a full client loss and was resumed later over plain HTTP — pause/resume is state on the server, not a UI session.
6. **Free-tier reality check:** Groq's 100k/day cap died mid-UI-testing (verify runs consumed it); OpenRouter free completed the same runs in ~7 minutes each — the 420s rail now accommodates that. Runs terminated gracefully on the 429s, rails working as designed.

## Open items carried forward

- **Phase 3 is committed (`cd90f21`); all Phase 4 work is not** — the diff engine (`run_diff_analysis.py`, `impact.py`), graph/review/resume changes, API + schema additions, `verify_phase4`, frontend rework, and doc updates sit in the working tree. **Commit at the start of the Phase 5 session, before writing any new code.**
- **A page refresh loses a pending review card** even though the run stays parked on the checkpointer. Needs a "parked runs" read path (e.g. `GET /runs/{id}` or a pending-reviews list) so the UI can re-render open reviews after reload — natural Phase 5 approval-queue material.
- **Incidental store rows from this session's testing:** registration-flow lineage now has v2 **approved** (from the scripted real run's approve), v3 draft (undecided leftover of a Groq run killed by the daily cap), v4/v5 rejected; several `impact_analysis` drafts; one `impact_analysis` (`5badca3f`) is **approved** via a stray double-dispatched click in the browser pane during UI testing — harmless decision record, and the double-click's second POST was correctly rejected by the DB guard ("cannot approve artifact in status approved"). Approve or ignore at leisure.
- The backend on :8000 was restarted this session (the previously running process predated the new endpoints); it runs the current code via the same `venv/bin/uvicorn` command. Restart your own way next session if preferred.
- Rotate keys at leisure (unchanged from progress_04); droplet provisioning per `deploy/README.md` (unchanged).
- Langfuse: Claude generations still span-level only (unchanged from progress_04).

## Next: Phase 5 — Approval Gates UI, Conflict Detection, Feedback Memory

Per the roadmap: grow the review UI into an approval-queue view (draft/in-review artifacts with approve/reject/request-changes — the parked-review read path above belongs here), build `check_conflicts` (catches *un-triggered drift*: seed a business-rule contradiction and confirm the planner reaches for it), and the feedback/outcome memory (log approve/edit/reject decisions, embed with pgvector in the same Neon database, retrieve similar past decisions before generating — then evaluate whether retrieval measurably changes output on a repeat scenario).
