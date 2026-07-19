# TyxFlow Progress Log — 12

**Date:** 2026-07-19
**Covers:** v2 Roadmap **Phase B, slice B4 — skills**: expertise on demand (Architecture §6.2). One-line descriptions in the system prompt; full `expertise/*.md` loaded only on `use_skill(name)`; `user_flow.md` made procedural (the house method as steps).
**Companion docs:** [`tyxflow-v2-roadmap-sessions.md`](../architecture/tyxflow-v2-roadmap-sessions.md) · [`tyxflow-v2-roadmap.md`](../architecture/tyxflow-v2-roadmap.md) · [`tyxflow-v2-architecture.md`](../architecture/tyxflow-v2-architecture.md) §6.2 · previous: [`progress_11.md`](progress_11.md)

---

## Summary

The workbench craft path is complete: **read the store (B1) → load the craft (B4) → stage the artifact (B2)**, with `ask_designer` (B3) for what the store can't answer. Each expertise doc is now a skill: the system prompt carries only a one-line catalogue (near-zero cost, always visible), and the full document enters the model's context exclusively as a `use_skill` tool result — v1's "never RAG a tool's expertise, load the whole doc" rule, paid only when relevant. New expertise is added by dropping a file: the catalogue is assembled fresh on every prompt, so no code change and no restart. This is the enabler for B5 — retiring a generator means the model can now acquire that generator's craft on its own.

Exit gate: **`python -m app.agents.verify_v2_phaseB4` — 16/16 checks passed** (scripted LLM, rolled back). All prior gates green: `verify_phase0` 17/17, `verify_expert_pattern` 42/42, `verify_v2_phaseA` 28/28, `verify_v2_phaseB1` 28/28, `verify_v2_phaseB2` 21/21, `verify_v2_phaseB3` 17/17.

---

## 1. The skill layer — [`skills.py`](../../backend/app/tools/skills.py) (new)

- **`list_skills()`** — scans `expertise/*.md` fresh on every call: name = filename stem (the `UXArtifactType` value, same contract as `load_expertise`), description from a code-level `DESCRIPTIONS` map with a generic fallback so drop-a-file works before a doc earns its line.
- **`skills_block()`** — the catalogue block injected into every assembled system prompt (in `assemble_messages`, so it's per-call fresh): the load-before-self-crafting instruction plus one line per skill. Descriptions only — a doc's body can only enter context through a tool result.
- **`use_skill(name)`** — the loop's 16th tool (`writes_artifact=False`). Returns `{skill, expertise}` with the document verbatim via the existing `load_expertise` (one loader, one cache, loud on missing). Unknown names raise a `ValueError` listing the available skills — actionable, and the turn continues.
- Deliberate scope line: **the generators still inject their expertise internally, untouched** — `use_skill` is the workbench's path to the same docs. Each generator's internal injection dies with it at its B5 retirement.

## 2. `user_flow.md` made procedural

Rewritten from knowledge-shaped ("frameworks to apply / pitfalls to avoid") to **the house method as seven ordered steps**, each step's output feeding the next: gather grounding → list only the steps the grounding implies (classify screen/system/decision now) → draw the primary path → give every decision ALL its exits → let the business rules generate the failure branches → add the human exits (cancel/back) → audit (start/end counts, dead ends, mandatory cancel-or-back + error edges, id stability on revision). The vocabulary section and house style survive intact — including "Edge kinds tell the story", which `verify_expert_pattern` pins (42/42 still green, so the generator consuming the same doc is provably unbroken). The remaining five docs go procedural "as you go" per the roadmap — flow first because it gains most from iteration.

## 3. Exit gate — [`verify_v2_phaseB4.py`](../../backend/app/agents/verify_v2_phaseB4.py)

16 checks (scripted LLM, one rolled-back transaction):

1. **Absent until called** — the assembled system prompt lists every skill's one-liner and contains NO doc body (asserted against distinctive body phrases per doc); the catalogue carries the load-before-stage_artifact instruction.
2. **Present after** — `use_skill("user_flow")` returns the document verbatim (equality against `load_expertise`), the model's next call sees it as a tool message, and the doc is verifiably procedural ("house method", numbered steps). An unknown skill errors listing what exists; the turn completes.
3. **Drop-a-file** — a doc written into `expertise/` mid-process appears in the catalogue and the assembled prompt (generic description) and loads as a skill; cleaned up, the catalogue is clean (with a `load_expertise.cache_clear()` — the per-name cache is the one restart-shaped edge, noted).
4. B3's registry count check loosened to `>= 15` (same pattern as B1/B2's when the next slice added a tool).

## Follow-ons carried forward

- **B5 next**: retire `generate_user_flow` — prove the workbench path (search → read → use_skill → stage → diff) produces an equal-or-better flow, then delete the generator (and physically move `validate_flow` out of its module). One artifact type per session after that (B5b…).
- Skill descriptions live in a code map; if docs grow frontmatter later, fold descriptions into the files (needs frontmatter stripping in `load_expertise` so generator prompts stay clean). Not needed yet.
- `load_expertise` caches per name for the process lifetime — fine for append-only skill drops, but an *edited* doc needs a restart (pre-existing behavior, unchanged).
- Carried: question-card markdown polish; validators relocate at B5 retirements; honesty check vs B6 compaction; Anthropic tool-use path; SSE reconnect UX; canvas code-split.
