# TyxFlow Progress Log — 14

**Date:** 2026-07-19
**Covers:** v2 Roadmap **Phase B, slice B5b — retire the user-story generator**: `generate_user_stories` is deleted; user stories are built by the workbench path (read → `use_skill("user_story")` → `stage_artifact`), proven at parity. This is the second generator retirement using the B5 template.
**Companion docs:** [`tyxflow-v2-roadmap-sessions.md`](../architecture/tyxflow-v2-roadmap-sessions.md) · [`tyxflow-v2-roadmap.md`](../architecture/tyxflow-v2-roadmap.md) · previous: [`progress_13.md`](progress_13.md)

---

## Summary

The second monolithic generator is gone. A user-story set is now produced by *a conversation the model has with the store*: read the personas and business rules it builds on, load the procedural house method as a skill, craft the stories with Given/When/Then acceptance criteria, hit the validator, fix, stage with honest pins — the same workbench path that replaced `generate_user_flow` in B5. The contract outlived the tool: `validate_stories` moved to the shared `validators.py` and still guards every write path. The expertise doc is now procedural (five ordered steps: gather grounding → list stories per INVEST → pin acceptance criteria → set MoSCoW priorities → audit), encoding what the generator's `STORIES_OUTPUT_CONTRACT` held.

Exit gate: **`python -m app.agents.verify_v2_phaseB5b_stories` — 14/14 checks passed** (scripted LLM, rolled back). Full suite green: `verify_phase0` 17/17, `verify_expert_pattern` 42/42, `verify_v2_phaseA` 28/28, B1 28/28, B2 21/21, B3 17/17, B4 16/16, B5 13/13.

---

## 1. What was deleted

- **`generate_user_stories.py` — the whole module**: the tool class, `STORIES_SYSTEM_PROMPT`, the `STORIES_OUTPUT_CONTRACT`, `STORY_KEYS` (moved to validators), `validate_stories` (moved to validators), the HTML story-board render call via `craft_html`, and all context-building logic (persona/rule fetching, design-system lookup).
- The loop registry drops to **14 tools** (4 surviving generators + diff engine + 6 read tools + stage/ask/skill).

## 2. What moved — [`validators.py`](../../backend/app/tools/validators.py)

`validate_stories` plus its vocabulary (`STORY_KEYS`) relocated verbatim — the designated home for validators whose generators retire (per the tracked B2 deviation, now paying off for the second time). Importer updated: [`stage_artifact.py`](../../backend/app/tools/stage_artifact.py) imports `validate_stories` alongside `validate_flow` from `validators.py`. Validators for the four surviving types stay in their generator modules until their own retirement slices.

## 3. Loop + prompt changes — [`loop.py`](../../backend/app/agents/loop.py)

- Registry entry and import removed; the system prompt's workbench-path rule now covers both `user_flow` and `user_story`: "build them with the workbench path — read what they build on, load the craft, stage_artifact with the matching type."

## 4. Expertise doc made procedural — [`user_story.md`](../../backend/app/tools/expertise/user_story.md)

Rewritten from knowledge-shaped ("frameworks to apply / pitfalls to avoid") to **the house method as five ordered steps**: gather grounding → list stories per INVEST → pin Given/When/Then acceptance criteria → set MoSCoW priorities → audit for completeness. The output shape, grounding discipline, and pitfalls survive. The render section dropped — workbench-built stories get no `rendered_html` (the renders-table answer is C3; until then the deterministic frontend renderer covers).

## 5. Gate updates (exercised the deleted tool)

- **`verify_expert_pattern`**: for the retired type, the §2.1 "expertise reaches the model" check runs against the `use_skill` payload (the workbench's composed prompt) instead of a generator module prompt; `validate_stories` imported from `validators.py`. 42/42.
- **`verify_v2_phaseB1`**: generator list updated to the five survivors.
- **`verify_v2_phaseB3`**: registry count loosened from `>= 15` to `>= 14` (same pattern earlier slices used when later changes adjusted the count).

## 6. Exit gate — [`verify_v2_phaseB5b_stories.py`](../../backend/app/agents/verify_v2_phaseB5b_stories.py)

14 checks (scripted LLM, one rolled-back transaction):

1. **Workbench parity** — the scripted session runs read → use_skill → stage in order; a deliberately bad draft (only one acceptance criterion) is rejected with the story contract's error (the validator loop, post-retirement); the corrected story set stages as a draft `user_story` with the read persona honestly pinned; the content carries the generator's quality bar mechanically (feature + stories with ≥2 acceptance criteria each); exactly one row written.
2. **The old tool is gone** — absent from the registry, no module on disk, no import anywhere under `app/` (self-excluding scan).
3. **The contract survived** — `validators.validate_stories is stage_artifact.validate_stories`; the story skill still loads; the expertise doc is procedural (house method).

## Follow-ons carried forward

- **B5b next**: retire the remaining generators one type per session — IA, edge cases, persona, wireframe — each the same shape: prove workbench parity for the type, move its validator to `validators.py`, delete the module, update the gates that scripted it. Persona/wireframe retirements must also decide where stage-2 HTML crafting hooks into the workbench path (the renders-table answer is C3; until then `stage_artifact` writes no `rendered_html`, so workbench-built rows fall back to the deterministic frontend renderer — acceptable interim, worth stating in those slices).
- Carried: question-card markdown polish; honesty check vs B6 compaction; Anthropic tool-use path; SSE reconnect UX; canvas code-split.
