# TyxFlow v2 — Session-Sized Build Plan (B–E)

**Why this file exists.** Phase A was one PR but too big for one coding-agent session — it bundled the loop, streaming, the frontend, the verify script, and the LangGraph removal, and ran the session out of credit before it could land cleanly. This file re-slices the remaining phases (B–E) into **small, self-contained sessions**, each of which one coding-agent run can finish *and check in*, so you never run out mid-work.

**Read with:** `tyxflow-v2-roadmap.md` (the phase definitions and exit gates — unchanged). This file only changes the *granularity* of the work, not the design.

---

## The rule that keeps you inside one session's credit

Every slice below is designed to end at a **green checkpoint**: something that compiles, passes a small check, and is safe to commit. Give the agent these standing instructions each session:

1. **Do only the named slice. Do not start the next one**, even if it looks quick.
2. **End at the checkpoint: run the check, then commit** (`progress` note + `CHANGELOG` line). A committed slice is a clean resume point for the next session.
3. **If you're running low on room, stop at the last green state and say exactly where you are** — do not begin an edit you can't finish. A half-applied slice is worse than a smaller one.
4. **No gold-plating.** The slice's check passing *is* done. Don't refactor neighbours, don't add tests beyond the check, don't touch other phases.
5. **Additive first.** New file/table alongside the old; delete v1 code only in the slice that says so, only after its replacement's check is green.

A slice is sized for comfort, not for the edge of the budget — if one still feels heavy, split it at the obvious seam (backend check green → commit → frontend in the next session).

---

## Phase B — the workbench (7 sessions)

| Slice | Scope (one session) | Green checkpoint |
|---|---|---|
| **B1 — read tools** | Add `search_artifacts`, `read_artifact`, `get_design_system_brief`, `walk_impact`, `get_staleness`, `run_diff` as native tools — thin adapters over existing `db/artifacts.py` + `db/impact.py`. No new store logic. | A scripted-LLM check calls each read tool and gets correct rows back; existing gates still green. |
| **B2 — stage_artifact** | The single write tool: move the per-type validators into it; on failure return errors as the tool result; attach the idempotency key (event id); enforce the `depends_on`-must-be-read check. | Check: invalid staged flow returns validator errors; replaying a staging turn writes no duplicate; unread `depends_on` is rejected. |
| **B3 — ask_designer** | The clarification tool + `parked_on_user` session state + the frontend question card + resume-on-answer. | Check: a vague request parks on user; the answer resumes the same session and generation proceeds. |
| **B4 — skills** | Skill loader: one-line descriptions in the system prompt, full `expertise/*.md` loaded only on `use_skill(name)`. Make `user_flow.md` procedural (encode the house method as steps). | Check: skill content is absent from context until `use_skill` is called, then present. |
| **B5 — retire the flow generator** | Replace `generate_user_flow` with the workbench path (read → skill → stage), prove parity, delete `generate_user_flow.py`. | Check: a flow built via the workbench validates and pins `depends_on`; the old tool is gone; gates green. |
| **B5b… — retire the rest** | **One artifact type per session**, same pattern as B5 (stories, IA, edge cases, persona, wireframe). Each is its own small session. | Per type: workbench output validates; old generator deleted. |
| **B6 — conversation as memory** | Feed transcript history across turns into context assembly; add compaction stages 1–2 (per-tool-result caps, oldest-result trim). Fix A's O(n²) re-read here (assemble incrementally). | Check: a follow-up ("make her more skeptical") refines the prior artifact instead of cold-starting. |
| **B7 — guidance docs** | `guidance` table (current text per project, prior versions append-only); inject at context position 3; `propose_guidance_update` writes only after a designer confirms via a card. | Check: a confirmed update appears in later context assembly. |

> Note: **B5b is not one session** — it's "retire remaining generators, one type per session." Expect ~5 short sessions there. That's deliberate: each deletion is independently safe and trivially checkable.

**Phase B exit gate** (from the roadmap) is the sum of these checks; run `verify_v2_phaseB.py` once B7 lands.

---

## Phase C — subagents, renders, governance (5 sessions)

| Slice | Scope (one session) | Green checkpoint |
|---|---|---|
| **C1 — subagent dispatch** | `dispatch_specialist(name, task)` reading md+frontmatter definitions; isolated mini-loop; sidechain transcript; summary + row-ids return; tokens count against the session budget. | Check: a trivial subagent runs, writes a sidechain, and returns only a summary — raw output never enters the parent transcript. |
| **C2 — port html_crafter** | Move the v1 two-stage draft→lint→critique HTML loop into a subagent using C1. | Check: crafted HTML is produced via the subagent for a persona/wireframe. |
| **C3 — renders table** | `renders(artifact_row_id, design_system_version, html, created_at)`; stage-2 HTML lands there; drop `rendered_html` from new writes; inspector reads renders (live re-render if absent). No backfill. | Check: a render lands in `renders` keyed to DS version; the new row has no `rendered_html`. |
| **C4 — policy gate** | `policy.py`: deny-first on every tool call — reads allow, draft writes allow (surfaced), approve/reject impossible, high blast radius parks, budget crossings warn. Replaces A's hard-coded review handling. | Check: an attempt to set `approved` via a tool is blocked; a high-blast-radius change still parks. |
| **C5 — first hooks** | Hook interface firing on `stage_artifact`; pilot an accessibility lint on staged wireframes (failure → tool error → iteration). | Check: a wireframe failing the lint returns an actionable error to the model. |

Run `verify_v2_phaseC.py` after C5.

---

## Phase D — cloud and scale (7 sessions)

| Slice | Scope (one session) | Green checkpoint |
|---|---|---|
| **D1 — auth & tenancy** | orgs → users → projects → sessions; JWT sessions; per-org budgets/rate limits at the gateway. | Check: two orgs cannot see each other's projects/artifacts/sessions. |
| **D2 — durable event ordering** | Replace A's in-process `MAX(seq)+1` + `_active_turns` guard with a DB-safe sequence/advisory lock (the multi-replica fix flagged in the A review). | Check: concurrent appenders never collide; ordering holds under two workers. |
| **D3 — object storage + fan-out** | Transcripts/sidechains to object storage (behind A's interface); Redis pub/sub for the stream; client reconnect replays from `events` then subscribes. | Check: a transcript persists to object storage; a second client sees live events via fan-out. |
| **D4 — worker pool + queue** | `SELECT … FOR UPDATE SKIP LOCKED` dispatch; one active session = one slot; parked sessions cost nothing. | Check: a killed worker's session is re-picked from the queue and replayed to completion. |
| **D5 — background jobs** | Headless sessions (no human, stricter budget); first job = nightly staleness sweep (stage refreshed drafts, leave review cards). | Check: the sweep runs headless and leaves review cards. |
| **D6 — full compaction** | Summarization stage 3 with a purpose-built prompt that preserves decisions/constraints/preferences. | Check: a long session is summarized without losing a recorded rejected-pattern decision. |
| **D7 — org guidance + webhooks + fork** | Org-level guidance docs; post-event webhooks (Slack/Jira/export) on stage/approve/session.done; session fork (branch a transcript at any point). | Check: a webhook fires on approve; a forked session diverges without mutating its parent. |

Run `verify_v2_phaseD.py` after D7. (D7 bundles three small independent features; split into three sessions if any feels heavy — they share no code.)

---

## Phase E — UX-native capabilities (5 sessions, one per capability)

Each is already session-sized and independent; ship in priority order. Needs C (subagents + hooks); D optional.

| Slice | Capability | Green checkpoint |
|---|---|---|
| **E1 — divergence** | Fork a lineage into N parallel candidates from one brief; converge by approving one, losers kept superseded. | Check: N candidates share a brief; approving one supersedes the rest; all remain queryable. |
| **E2 — standing critique** | `design_critic` subagent/hook scoring staged artifacts against heuristics + WCAG + guidance; severity + fixes before the designer sees it. | Check: a staged artifact returns a structured critique with severities. |
| **E3 — consistency** | On stage, walk approved surface artifacts and flag contradictions (naming, pattern, interaction). | Check: a deliberately inconsistent screen is flagged against an approved one. |
| **E4 — traceability walk** | First-class "why does this exist" (forward) and "what's now suspect" (reverse) queries over `depends_on`. | Check: both walks return the correct chain for a seeded graph. |
| **E5 — decaying decisions** | Evidence basis + freshness signal on artifacts; contradicting research flags a persona *challenged* and walks downstream. | Check: new contradicting research marks the persona challenged and lists dependents. |

Each: write its `verify_v2_phaseE_<name>.py` checks first, then build to them.

---

## Session count at a glance

- **Phase B:** ~11 sessions (7 named + ~5 generator retirements − overlap).
- **Phase C:** 5 sessions.
- **Phase D:** 7 sessions (up to 9 if D7 is split).
- **Phase E:** 5 sessions.

Roughly **26–28 short sessions** instead of 4 credit-blowing ones. The trade is more start/stop overhead for the guarantee that no single session has to finish a whole phase — which is exactly the constraint that hurt on Phase A.

## One instruction to paste at the start of each session

> Work only slice **&lt;ID&gt;** from `tyxflow-v2-roadmap-sessions.md`. Do not begin any other slice. Finish at its green checkpoint: run the named check, update `CHANGELOG.md` (Unreleased) and the progress log, and commit. If you're running low on room, stop at the last green, committed state and tell me exactly where you are — never leave a half-applied edit.
