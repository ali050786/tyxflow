# TyxFlow Progress Log — 18

**Date:** 2026-07-19
**Covers:** v2 Roadmap **Phase B, slice B5b — evaluate edge_case generator retirement**: `generate_edge_cases` evaluated and PRESERVED.
**Companion docs:** [`tyxflow-v2-roadmap-sessions.md`](../architecture/tyxflow-v2-roadmap-sessions.md) · [`tyxflow-v2-roadmap.md`](../architecture/tyxflow-v2-roadmap.md) · previous: [`progress_17.md`](progress_17.md)

---

## Summary

The final B5b monolithic generator, `generate_edge_cases.py`, was evaluated for retirement to the workbench path (`use_skill` → `stage_artifact`).

**Finding:** The workbench path cannot replicate the tool's current analytical depth without subagents (which arrive in Phase C, slice C1).
**Reasoning:** In v1, `generate_edge_cases` dispatches the `flow_state_analysis` subagent to perform an exhaustive, node-by-node inventory of candidate system states. This isolated, heavy processing prevents the main loop from bloating. Moving this entirely to the main loop would result in a lossy retirement, compromising the thoroughness of the analysis.

**Decision:** Following the B5b edge-case guardrail ("do NOT ship a lossy retirement"), `generate_edge_cases.py` is **preserved in service** and will remain the sole monolithic generator in the loop registry until Phase C1 introduces first-class subagents to the workbench.

---

## 1. State of the Generators

- **Retired to workbench (B5/B5b):** `user_flow`, `user_story`, `ia_decision`, `persona`, `wireframe`.
- **Surviving monolithic (deferred to C1):** `edge_cases`.
- **Registry count:** 11 tools.

## Follow-ons carried forward

- **B6**: Conversation-as-memory (transcript store integrations).
- **C1**: First-class subagents (to finally retire `edge_cases`).
