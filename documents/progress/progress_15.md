# TyxFlow Progress Log — 15

**Date:** 2026-07-19
**Covers:** v2 Roadmap **Phase B, slice B5b — retire the IA decision generator**: `generate_ia` is deleted; IA decisions are built by the workbench path (read → `use_skill("ia_decision")` → `stage_artifact`), proven at parity. This is the third generator retirement using the B5 template.
**Companion docs:** [`tyxflow-v2-roadmap-sessions.md`](../architecture/tyxflow-v2-roadmap-sessions.md) · [`tyxflow-v2-roadmap.md`](../architecture/tyxflow-v2-roadmap.md) · previous: [`progress_14.md`](progress_14.md)

---

## Summary

The third monolithic generator is gone. An IA decision is now produced by *a conversation the model has with the store*: read the user flows it builds on, load the procedural house method as a skill, draft the navigation tree with a defensible rationale, hit the validator, fix, stage with honest pins — the same workbench path that replaced `generate_user_flow` and `generate_user_stories`. The contract outlived the tool: `validate_ia` moved to the shared `validators.py` and still guards every write path (including canvas edits). The expertise doc is now procedural (five ordered steps: gather grounding → choose organising principle → draft tree → record rationale → audit), encoding what the generator's `IA_OUTPUT_CONTRACT` held.

Exit gate: **`python -m app.agents.verify_v2_phaseB5b_ia` — 13/13 checks passed** (scripted LLM, rolled back). Full suite green: `verify_expert_pattern` 42/42, `verify_v2_phaseA` 28/28, B1 28/28, B2 21/21, B3 17/17, B4 16/16, B5 13/13, B5b_stories 14/14.

---

## 1. What was deleted

- **`generate_ia.py` — the whole module**: the tool class, `IA_SYSTEM_PROMPT`, the `IA_OUTPUT_CONTRACT`, `NODE_ID_RE` (already existed in validators), `validate_ia` (moved to validators), and all context-building logic (flow fetching).
- The loop registry drops to **13 tools** (3 surviving generators + diff engine + 6 read tools + stage/ask/skill).

## 2. What moved — [`validators.py`](../../backend/app/tools/validators.py)

`validate_ia` relocated verbatim — the designated home for validators whose generators retire (per the tracked B2 deviation, now paying off for the third time). Importer updated: `stage_artifact.py` and `main.py` import `validate_ia` from `validators.py`. Validators for the three surviving types stay in their generator modules until their own retirement slices.

## 3. Loop + prompt changes — [`loop.py`](../../backend/app/agents/loop.py)

- Registry entry and import removed; the system prompt's workbench-path rule now covers `user_flow`, `user_story`, and `ia_decision`: "build them with the workbench path — read what they build on, load the craft, stage_artifact with the matching type."

## 4. Expertise doc made procedural — [`ia_decision.md`](../../backend/app/tools/expertise/ia_decision.md)

Rewritten from knowledge-shaped to **the house method as five ordered steps**: gather grounding → choose an organising principle → draft the tree → record the rationale → audit against house style. The output shape, grounding discipline, and pitfalls survive.

## 5. Gate updates (exercised the deleted tool)

- **`verify_expert_pattern`**: for the retired type, the §2.1 "expertise reaches the model" check runs against the `use_skill` payload (the workbench's composed prompt) instead of a generator module prompt; `validate_ia` imported from `validators.py`. 42/42.
- **`verify_v2_phaseB1`**: generator list updated to the four survivors.
- **`verify_v2_phaseB3`**: registry count loosened from `>= 14` to `>= 13`.
- **`verify_v2_phaseB5b_ia.py`**: created based on the stories verify script.

## Follow-ons carried forward

- **B5b next**: retire the remaining generators one type per session — edge cases, persona, wireframe — each the same shape: prove workbench parity for the type, move its validator to `validators.py`, delete the module, update the gates that scripted it.
