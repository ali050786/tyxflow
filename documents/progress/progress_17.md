# TyxFlow Progress Log — 17

**Date:** 2026-07-19
**Covers:** v2 Roadmap **Phase B, slice B5b — retire the wireframe generator**: `generate_wireframe` is deleted; wireframes are built by the workbench path (read → `use_skill("wireframe")` → `stage_artifact`), proven at parity for the structural layout spec. This is the fifth generator retirement using the B5 template.
**Companion docs:** [`tyxflow-v2-roadmap-sessions.md`](../architecture/tyxflow-v2-roadmap-sessions.md) · [`tyxflow-v2-roadmap.md`](../architecture/tyxflow-v2-roadmap.md) · previous: [`progress_16.md`](progress_16.md)

---

## Summary

The fifth monolithic generator is gone. A wireframe is now produced by *a conversation the model has with the store*: read the IA/flows it builds on, load the procedural house method as a skill, draft the layout structure, hit the validator, fix, stage with honest pins. The `craft_html` call inside the tool was dropped, matching the `persona` and `user_story` pattern (renders table is C3; workbench-built wireframes will rely on the deterministic frontend renderer for now, though `craft_html` still exists independently and passes all AI-crafted HTML rendering checks). The contract outlived the tool: `validate_wireframe`, `BUILTIN_COMPONENTS`, and `extract_component_names` moved to the shared `validators.py` and still guard every write path. The expertise doc is now procedural (five ordered steps).

Exit gate: **`python -m app.agents.verify_v2_phaseB5b_wireframe` — 14/14 checks passed** (scripted LLM, rolled back). Full suite green.

---

## 1. What was deleted

- **`generate_wireframe.py` — the whole module**: the tool class, `WIREFRAME_SYSTEM_PROMPT`, the `WIREFRAME_OUTPUT_CONTRACT`, and the context-building logic.
- The loop registry drops to **11 tools** (1 surviving generator + diff engine + 6 read tools + stage/ask/skill).

## 2. What moved — [`validators.py`](../../backend/app/tools/validators.py)

`validate_wireframe`, `BUILTIN_COMPONENTS`, `REGION_ID_RE`, `_normalize`, and `extract_component_names` relocated verbatim. Importer updated: `stage_artifact.py` imports `validate_wireframe` and `extract_component_names` from `validators.py`.

## 3. Loop + prompt changes — [`loop.py`](../../backend/app/agents/loop.py)

- Registry entry and import removed; the system prompt's workbench-path rule now covers `user_flow`, `user_story`, `ia_decision`, `persona`, and `wireframe`.

## 4. Expertise doc made procedural — [`wireframe.md`](../../backend/app/tools/expertise/wireframe.md)

Rewritten from knowledge-shaped to **the house method as five ordered steps**, retaining all the UX design discipline (archetypes, structural regions, matching design-system components, earned charts). Stage 2 HTML render instructions were removed (deferred to Phase C renders table).

## 5. Gate updates (exercised the deleted tool)

- **`verify_expert_pattern`**: updated to check `use_skill("wireframe")` output instead of the removed prompt. `validate_wireframe` imported from `validators.py`. 42/42. (Note: `craft_html` is still fully exercised by this script).
- **`verify_v2_phaseB1`**: generator list updated to the single survivor (`edge_cases`).
- **`verify_v2_phaseB3`**: registry count loosened from `>= 12` to `>= 11`.
- **`verify_v2_phaseB5b_wireframe.py`**: created based on the persona verify script.

## Follow-ons carried forward

- **B5b next**: evaluate the final generator, `edge_cases`.
