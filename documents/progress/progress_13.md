# TyxFlow Progress Log — 13

**Date:** 2026-07-19
**Covers:** v2 Roadmap **Phase B, slice B5 — retire the flow generator**: `generate_user_flow` is deleted; flows are built by the workbench path (read → `use_skill("user_flow")` → `stage_artifact`), proven at parity. This is the retirement template for the remaining generator types (B5b…).
**Companion docs:** [`tyxflow-v2-roadmap-sessions.md`](../architecture/tyxflow-v2-roadmap-sessions.md) · [`tyxflow-v2-roadmap.md`](../architecture/tyxflow-v2-roadmap.md) · previous: [`progress_12.md`](progress_12.md)

---

## Summary

The first monolithic generator is gone. A flow is now produced by *a conversation the model has with the store*: read the stories/rules it builds on, load the procedural house method as a skill, craft the graph, hit the validator, fix, stage with honest pins — ten cheap steps instead of one monolithic shot (Architecture §6's whole thesis, now real for the type that gains most from iteration). The contract outlived the tool: `validate_flow` moved to a shared `validators.py` and still guards every write path (workbench staging and human canvas edits alike).

Exit gate: **`python -m app.agents.verify_v2_phaseB5` — 13/13 checks passed** (scripted LLM, rolled back). Full suite green: `verify_phase0` 17/17, `verify_expert_pattern` 42/42, `verify_v2_phaseA` 28/28, B1 28/28, B2 21/21, B3 17/17, B4 16/16.

---

## 1. What was deleted

- **[`generate_user_flow.py`] — the whole module**: the tool class, `FLOW_SYSTEM_PROMPT`, the output contract, the revise addendum (its id-stability knowledge already lives in the procedural `user_flow.md`, step 7), and `flow_to_mermaid` (no remaining callers — the frontend canvas has rendered flows itself since progress_06).
- The loop registry drops to **15 tools** (5 surviving generators + diff engine + 6 read tools + stage/ask/skill).

## 2. What moved — [`validators.py`](../../backend/app/tools/validators.py) (new)

`validate_flow` plus its vocabulary (`NODE_KINDS`, `EDGE_KINDS`, `NODE_ID_RE`) relocated verbatim — the designated home for validators whose generators retire (per the tracked B2 deviation, now paying off). Importers updated: [`stage_artifact.py`](../../backend/app/tools/stage_artifact.py) and [`main.py`](../../backend/app/main.py)'s canvas edit endpoint hold flows to the **same function object** (asserted in the gate). Validators for the five surviving types stay in their generator modules until their own retirement slices.

## 3. Loop + prompt changes — [`loop.py`](../../backend/app/agents/loop.py)

- Registry entry removed; a new rule tells the model flows have NO generator: build with the workbench path, pin what you read.
- The CHANGING-existing-state rule rewritten for the generator-free revision path: read the current version with `read_artifact`, keep every surviving node/section id verbatim, `stage_artifact` with the existing `lineage_id`, then `run_diff_analysis`. (`run_diff_analysis`'s no-staged-change error message updated to match.)

## 4. Gate updates (exercised the deleted tool)

- **`verify_v2_phaseA`**: the blast-radius scenario stages its 8→5 cut via `stage_artifact` with the existing lineage_id — the engine mechanics under test (park, decision resume, transactional flip) are unchanged and still pass 28/28.
- **`verify_expert_pattern`**: for the retired type, the §2.1 "expertise reaches the model" check runs against the `use_skill` payload (the workbench's composed prompt) instead of a generator module prompt; `validate_flow` imported from `validators.py`. 42/42.
- **`verify_v2_phaseB1`**: generator list updated to the six survivors.

## 5. Exit gate — [`verify_v2_phaseB5.py`](../../backend/app/agents/verify_v2_phaseB5.py)

13 checks (scripted LLM, one rolled-back transaction):

1. **Workbench parity** — the scripted session runs read → use_skill → stage in order; a deliberately happy-path-only draft is rejected with the flow contract's error (the validator loop, post-retirement); the corrected flow stages as a draft `user_flow` with the read story honestly pinned; the content carries the generator's quality bar mechanically (cancel/back + error edges); exactly one row written.
2. **The old tool is gone** — absent from the registry, no module on disk, no import anywhere under `app/` (self-excluding scan).
3. **The contract survived** — `main.validate_flow is stage_artifact.validate_flow is validators.validate_flow`; the flow skill still loads.

## Follow-ons carried forward

- **B5b next**: retire the remaining generators one type per session — stories, IA, edge cases, persona, wireframe — each the same shape: prove workbench parity for the type, move its validator to `validators.py`, delete the module, update the gates that scripted it. Persona/story/wireframe retirements must also decide where stage-2 HTML crafting hooks into the workbench path (the renders-table answer is C3; until then `stage_artifact` writes no `rendered_html`, so workbench-built persona/story/wireframe rows fall back to the deterministic frontend renderer — acceptable interim, worth stating in those slices).
- Carried: question-card markdown polish; honesty check vs B6 compaction; Anthropic tool-use path; SSE reconnect UX; canvas code-split.
