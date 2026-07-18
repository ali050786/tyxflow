"""Mechanically verify the Expert-Tool Pattern conformance of every
artifact-type tool (requirement/expert-tool-pattern.md).

The pattern's six pieces, per tool: an expertise document (§2.1), a context
contract (§2.2), an internal process (§2.3), an output validator (§2.4), a
versioned write (§2.5), and a render slot (§2.6). This script checks the
mechanically-checkable ones for the five LLM `generate_*` tools:

  - §2.1  each type's expertise doc loads, is non-empty, and its knowledge is
          actually injected into the tool's composed system prompt;
          load_expertise raises loudly for a missing type (incomplete ≠ silent).
  - §2.4  each type's named validator accepts a good sample and rejects a
          malformed one — the one contract a human-edit path must reuse.
  - §2.6  each stored type has a render-slot entry in the frontend registry.

No LLM and no DB: validators are pure and the checks are static, so this runs
anywhere with `python -m app.agents.verify_expert_pattern`.
"""
import sys
from pathlib import Path

from app.tools.base import UXArtifactType, load_expertise
from app.tools.generate_edge_cases import (
    SYNTHESIS_SYSTEM_PROMPT, validate_edge_cases,
)
from app.tools.generate_ia import IA_SYSTEM_PROMPT, validate_ia
from app.tools.generate_persona import PERSONA_SYSTEM_PROMPT, validate_persona
from app.tools.generate_user_flow import FLOW_SYSTEM_PROMPT, validate_flow
from app.tools.generate_user_stories import (
    STORIES_SYSTEM_PROMPT, validate_stories,
)

PASS, FAIL = "✓", "✗"
results: list[bool] = []


def check(label: str, ok: bool, detail: str = ""):
    results.append(bool(ok))
    print(f"  {PASS if ok else FAIL} {label}" + (f" — {detail}" if detail and not ok else ""))


def _raises(fn) -> bool:
    try:
        fn()
        return False
    except ValueError:
        return True


# --------------------------------------------------------------------------
# Fixtures: a good sample and a malformed sample per artifact type
# --------------------------------------------------------------------------

GOOD_PERSONA = {
    "name": "Maria Chen", "role": "Reconciliation Analyst",
    "demographics": {"age": 38, "education": "BSc Accounting", "tech_savviness": "high"},
    "behaviors": ["Exports to Excel every morning", "Double-checks totals"],
    "goals": ["Reconcile before the month-end cutoff"],
    "frustrations": ["The tool times out mid-reconciliation"],
    "design_implications": ["Autosave partial reconciliations"],
}
GOOD_STORIES = {
    "feature": "Registration",
    "stories": [{
        "id": "US-1", "title": "Register", "as_a": "new customer",
        "i_want": "to create an account", "so_that": "I can transact",
        "acceptance_criteria": [
            "Given a used email, when I submit, then an inline error names the conflict",
            "Given a weak password, when I submit, then the rule is shown inline",
        ],
        "priority": "must",
    }],
}
GOOD_FLOW = {
    "name": "Registration", "description": "Sign up",
    "nodes": [
        {"id": "start", "kind": "start", "label": "Start"},
        {"id": "form", "kind": "screen", "label": "Details"},
        {"id": "done", "kind": "end", "label": "Done"},
        {"id": "cancelled", "kind": "end", "label": "Cancelled"},
    ],
    "edges": [
        {"from": "start", "to": "form", "label": "open", "kind": "primary"},
        {"from": "form", "to": "done", "label": "submit", "kind": "primary"},
        {"from": "form", "to": "cancelled", "label": "cancel", "kind": "cancel"},
        {"from": "form", "to": "form", "label": "invalid", "kind": "error"},
    ],
}
GOOD_IA = {
    "name": "Onboarding IA", "description": "Nav",
    "navigation": [{"id": "onboarding", "label": "Onboarding", "children": [
        {"id": "registration", "label": "Registration", "children": []},
    ]}],
    "rationale": "Task-based grouping; flat structure rejected as unscannable.",
}
GOOD_EDGE_CASES = {
    "feature": "Registration",
    "edge_cases": [
        {"id": f"EC-{i}", "category": cat, "title": f"Case {i}",
         "scenario": "A concrete scenario.", "expected_behavior": "A designable behavior.",
         "affected_flow_nodes": ["form"]}
        for i, cat in enumerate(
            ["empty_state", "error_state", "loading", "session_timeout", "offline"], 1)
    ],
}
KNOWN_NODES = {"form"}

# type value → (composed system prompt, an expertise phrase that must appear in
# it, the validator invocation for a good and for a bad sample)
CASES = {
    UXArtifactType.PERSONA.value: {
        "prompt": PERSONA_SYSTEM_PROMPT, "phrase": "Jobs-to-be-Done",
        "good": lambda: validate_persona(GOOD_PERSONA),
        "bad": lambda: validate_persona({**GOOD_PERSONA, "goals": []}),
    },
    UXArtifactType.USER_STORY.value: {
        "prompt": STORIES_SYSTEM_PROMPT, "phrase": "Given / When / Then",
        "good": lambda: validate_stories(GOOD_STORIES),
        "bad": lambda: validate_stories({"feature": "x", "stories": [
            {**GOOD_STORIES["stories"][0], "acceptance_criteria": ["only one"]}]}),
    },
    UXArtifactType.USER_FLOW.value: {
        "prompt": FLOW_SYSTEM_PROMPT, "phrase": "Edge kinds tell the story",
        "good": lambda: validate_flow(GOOD_FLOW),
        "bad": lambda: validate_flow({**GOOD_FLOW, "edges": [
            e for e in GOOD_FLOW["edges"] if e["kind"] not in ("cancel", "error")]}),
    },
    UXArtifactType.IA_DECISION.value: {
        "prompt": IA_SYSTEM_PROMPT, "phrase": "organising principle",
        "good": lambda: validate_ia(GOOD_IA),
        "bad": lambda: validate_ia({**GOOD_IA, "rationale": ""}),
    },
    UXArtifactType.EDGE_CASE.value: {
        "prompt": SYNTHESIS_SYSTEM_PROMPT, "phrase": "canonical state categories",
        "good": lambda: validate_edge_cases(GOOD_EDGE_CASES, KNOWN_NODES),
        "bad": lambda: validate_edge_cases({"feature": "x", "edge_cases": [
            {**GOOD_EDGE_CASES["edge_cases"][0], "category": "error_state"}]}, KNOWN_NODES),
    },
}

# Every stored type that must have a frontend render slot (§2.6). impact_analysis
# is produced by the deterministic run_diff_analysis (no expertise doc — not an
# LLM artifact-type tool) but still renders, so it is checked here too.
RENDERED_TYPES = list(CASES) + [UXArtifactType.IMPACT_ANALYSIS.value]

RENDERER_REGISTRY = (
    Path(__file__).resolve().parents[3]
    / "frontend" / "src" / "components" / "renderers" / "index.ts"
)


def main():
    print("Expert-Tool Pattern verification (static — no LLM, no DB)")

    print("\n— §2.1 Expertise documents load and are injected —")
    for type_value, case in CASES.items():
        doc = load_expertise(type_value)
        check(f"{type_value}: expertise doc loads, non-empty", bool(doc))
        check(f"{type_value}: expertise injected into the system prompt",
              case["phrase"] in case["prompt"] and doc.split("\n", 1)[0] in case["prompt"])

    check("load_expertise raises loudly for a missing type (incomplete ≠ silent)",
          _raises_filenotfound(lambda: load_expertise("no_such_type")))

    print("\n— §2.4 Validators accept good output and reject malformed —")
    for type_value, case in CASES.items():
        good_ok = True
        try:
            case["good"]()
        except Exception as exc:  # noqa: BLE001
            good_ok = False
            print(f"    (good sample raised: {exc})")
        check(f"{type_value}: valid sample accepted", good_ok)
        check(f"{type_value}: malformed sample rejected", _raises(case["bad"]))

    print("\n— §2.6 Render slot registered for every stored type —")
    registry = RENDERER_REGISTRY.read_text(encoding="utf-8") if RENDERER_REGISTRY.exists() else ""
    check("renderer registry file found", bool(registry),
          f"expected {RENDERER_REGISTRY}")
    for type_value in RENDERED_TYPES:
        check(f"{type_value}: has a renderer registry entry", f"{type_value}:" in registry)

    passed = sum(results)
    print(f"\nResult: {passed}/{len(results)} checks passed")
    sys.exit(0 if passed == len(results) else 1)


def _raises_filenotfound(fn) -> bool:
    try:
        fn()
        return False
    except FileNotFoundError:
        return True


if __name__ == "__main__":
    main()
