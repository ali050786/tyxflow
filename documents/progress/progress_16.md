# TyxFlow Progress Log — 16

**Date:** 2026-07-19
**Covers:** v2 Roadmap **Phase B, slice B5b — retire the persona generator**: `generate_persona` is deleted; personas are built by the workbench path (read → `use_skill("persona")` → `stage_artifact`), proven at parity. This is the fourth generator retirement using the B5 template.
**Companion docs:** [`tyxflow-v2-roadmap-sessions.md`](../architecture/tyxflow-v2-roadmap-sessions.md) · [`tyxflow-v2-roadmap.md`](../architecture/tyxflow-v2-roadmap.md) · previous: [`progress_15.md`](progress_15.md)

---

## Summary

The fourth monolithic generator is gone. A persona is now produced by *a conversation the model has with the store*: read the rules/tokens it builds on, load the procedural house method as a skill, draft the demographic/behavioral structure, hit the validator, fix, stage with honest pins. The HTML rendering portion of the old tool was dropped, matching the `user_story` pattern (renders table is C3; workbench-built personas fall back to the deterministic frontend renderer). The contract outlived the tool: `validate_persona` moved to the shared `validators.py` and still guards every write path (including canvas edits). The expertise doc is now procedural (six ordered steps: gather grounding → define Jobs-to-be-Done → list behaviors → match goals/frustrations → derive implications → audit).

Exit gate: **`python -m app.agents.verify_v2_phaseB5b_persona` — 14/14 checks passed** (scripted LLM, rolled back). Full suite green: `verify_expert_pattern` 42/42, `verify_v2_phaseA` 28/28, B1 28/28, B2 21/21, B3 17/17, B4 16/16, B5 13/13, B5b_stories 14/14, B5b_ia 13/13, B5b_persona 14/14.

---

## 1. What was deleted

- **`generate_persona.py` — the whole module**: the tool class, `PERSONA_SYSTEM_PROMPT`, the `PERSONA_OUTPUT_CONTRACT`, `validate_persona` (moved to validators), the context-building logic, and the `craft_html` call.
- The loop registry drops to **12 tools** (2 surviving generators + diff engine + 6 read tools + stage/ask/skill).

## 2. What moved — [`validators.py`](../../backend/app/tools/validators.py)

`validate_persona`, `PERSONA_CONTENT_KEYS`, and `PERSONA_LIST_KEYS` relocated verbatim. Importer updated: `stage_artifact.py` imports `validate_persona` from `validators.py`.

## 3. Loop + prompt changes — [`loop.py`](../../backend/app/agents/loop.py)

- Registry entry and import removed; the system prompt's workbench-path rule now covers `user_flow`, `user_story`, `ia_decision`, and `persona`.

## 4. Expertise doc made procedural — [`persona.md`](../../backend/app/tools/expertise/persona.md)

Rewritten from knowledge-shaped to **the house method as six ordered steps**, retaining all the UX research discipline (observable behaviors, paired goals/frustrations, actionable design implications). Stage 2 HTML render instructions were removed, as rendering is deferred to Phase C.

## 5. Gate updates (exercised the deleted tool)

- **`verify_expert_pattern`**: updated to check `use_skill("persona")` output instead of the removed prompt. `validate_persona` imported from `validators.py`. 42/42.
- **`verify_v2_phaseB1`**: generator list updated to the two survivors (`edge_cases`, `wireframe`).
- **`verify_v2_phaseB3`**: registry count loosened from `>= 13` to `>= 12`.
- **`verify_v2_phaseB5b_persona.py`**: created based on the IA verify script.

## Follow-ons carried forward

- **B5b next**: retire the remaining two generators one type per session — wireframe, then edge cases.
