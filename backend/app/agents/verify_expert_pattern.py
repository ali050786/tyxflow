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
from app.tools.validators import validate_flow, validate_stories, validate_ia, validate_persona, validate_wireframe
from app.tools.skills import UseSkillTool
from app.tools.html_render import (
    craft_html, css_root_block, lint_html, resolve_tokens,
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
GOOD_WIREFRAME = {
    "screen": "Account dashboard", "purpose": "Overview of balances and activity",
    "archetype": "dashboard",
    "regions": [
        {"id": "header", "label": "Header", "components": [{"component": "heading"}]},
        {"id": "kpi_row", "label": "KPIs", "components": [
            {"component": "stat"}, {"component": "stat"}]},
        {"id": "activity", "label": "Recent activity", "components": [
            {"component": "list", "children": [{"component": "list_item"}]}]},
    ],
}

# type value → (composed system prompt, an expertise phrase that must appear in
# it, the validator invocation for a good and for a bad sample)
CASES = {
    UXArtifactType.PERSONA.value: {
        # Retired generator (B5b): Personas are workbench-built now, so the
        # expertise reaches the model whole as the use_skill payload — that
        # payload is this type's "composed prompt" for the §2.1 check.
        "prompt": UseSkillTool().execute({"name": "persona"}, None)["expertise"],
        "phrase": "Jobs-to-be-Done",
        "good": lambda: validate_persona(GOOD_PERSONA),
        "bad": lambda: validate_persona({**GOOD_PERSONA, "role": ""}),
    },
    UXArtifactType.USER_STORY.value: {
        # Retired generator (B5b): stories are workbench-built now, so the
        # expertise reaches the model whole as the use_skill payload — that
        # payload is this type’s “composed prompt” for the §2.1 check.
        "prompt": UseSkillTool().execute({"name": "user_story"}, None)["expertise"],
        "phrase": "Given / When / Then",
        "good": lambda: validate_stories(GOOD_STORIES),
        "bad": lambda: validate_stories({"feature": "x", "stories": [
            {**GOOD_STORIES["stories"][0], "acceptance_criteria": ["only one"]}]}),
    },
    UXArtifactType.USER_FLOW.value: {
        # Retired generator (B5): flows are workbench-built now, so the
        # expertise reaches the model whole as the use_skill payload — that
        # payload is this type's "composed prompt" for the §2.1 check.
        "prompt": UseSkillTool().execute({"name": "user_flow"}, None)["expertise"],
        "phrase": "Edge kinds tell the story",
        "good": lambda: validate_flow(GOOD_FLOW),
        "bad": lambda: validate_flow({**GOOD_FLOW, "edges": [
            e for e in GOOD_FLOW["edges"] if e["kind"] not in ("cancel", "error")]}),
    },
    UXArtifactType.IA_DECISION.value: {
        # Retired generator (B5b): IA decisions are workbench-built now, so the
        # expertise reaches the model whole as the use_skill payload — that
        # payload is this type's "composed prompt" for the §2.1 check.
        "prompt": UseSkillTool().execute({"name": "ia_decision"}, None)["expertise"],
        "phrase": "organising principle",
        "good": lambda: validate_ia(GOOD_IA),
        "bad": lambda: validate_ia({**GOOD_IA, "rationale": ""}),
    },
    UXArtifactType.EDGE_CASE.value: {
        "prompt": SYNTHESIS_SYSTEM_PROMPT, "phrase": "canonical state categories",
        "good": lambda: validate_edge_cases(GOOD_EDGE_CASES, KNOWN_NODES),
        "bad": lambda: validate_edge_cases({"feature": "x", "edge_cases": [
            {**GOOD_EDGE_CASES["edge_cases"][0], "category": "error_state"}]}, KNOWN_NODES),
    },
    UXArtifactType.WIREFRAME.value: {
        # Retired generator (B5b): wireframes are workbench-built now
        "prompt": UseSkillTool().execute({"name": "wireframe"}, None)["expertise"], "phrase": "Charts are earned",
        "good": lambda: validate_wireframe(GOOD_WIREFRAME, set()),
        # An unresolved component reference — structural, never touches the render.
        "bad": lambda: validate_wireframe({**GOOD_WIREFRAME, "regions": [
            {"id": "x", "label": "X", "components": [{"component": "made_up_widget"}]}]}, set()),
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
        check(f"{type_value}: expertise reaches the model whole (composed "
              f"prompt, or the use_skill payload for retired generators)",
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

    _check_ai_crafted_html()

    passed = sum(results)
    print(f"\nResult: {passed}/{len(results)} checks passed")
    sys.exit(0 if passed == len(results) else 1)


class _QueueLLM:
    """A pure stand-in for the render loop: returns a preset sequence of JSON
    actions, one per chat_json call, and remembers the system prompt it was
    shown (so the frozen-nav injection can be asserted). Not a real LLM — keeps
    this script LLM-free while still exercising craft_html's control flow."""

    def __init__(self, seq):
        self.seq = list(seq)
        self.seen_system = ""

    def chat_json(self, messages, usage, name="x", **kw):
        self.seen_system = messages[0]["content"]
        usage.record(10, 5, "stub")
        return self.seq.pop(0) if self.seq else {"action": "finalize", "html": ""}


def _check_ai_crafted_html():
    """The AI-crafted-HTML-rendering requirement's own mechanics (§3/§4/§7):
    the deterministic lint, the draft→lint→revise→finalize loop, per-render
    token consistency, and frozen-navigation pinning — all pure, no DB/LLM."""
    from app.core.llm import UsageTracker

    print("\n— AI-crafted HTML rendering: deterministic lint (§3.3) —")
    dirty = '<div class="bg-[#123456]"><script>x</script><img src="a"></div>'
    violations = lint_html(dirty)
    rules = " ".join(violations)
    check("lint flags a hardcoded hex color", "hardcoded-color" in rules)
    check("lint flags a <script> tag", "script-tag" in rules)
    check("lint flags a missing alt attribute", "missing-alt-text" in rules)
    check("lint passes clean token-driven HTML",
          lint_html('<div class="bg-[var(--card)] text-[var(--foreground)]">ok</div>') == [])

    print("\n— AI-crafted HTML rendering: draft→lint→revise→finalize loop (§3) —")
    dirty_html = '<div class="bg-[#abcdef] p-[var(--space-section)]">Draft</div>'
    clean_html = '<div class="bg-[var(--card)] p-[var(--space-section)]">Revised</div>'
    loop = _QueueLLM([
        {"action": "get_layout_template", "archetype": "other"},
        {"action": "submit_draft", "html": dirty_html},   # lint flags it
        {"action": "submit_draft", "html": clean_html},   # revised, clean
        {"action": "finalize", "html": clean_html},
    ])
    out = craft_html(loop, UsageTracker(), artifact_type="wireframe",
                     content={"screen": "S", "archetype": "other", "regions": []},
                     archetype="other", name="verify")
    check("loop revises past a lint violation and finalizes the clean HTML",
          out is not None and "Revised" in out and "#abcdef" not in out)
    check("finalized render is self-contained (baked :root token block)",
          bool(out) and out.startswith("<style>:root"))

    print("\n— AI-crafted HTML rendering: consistency vs. per-render craft (§7) —")
    token_block = css_root_block(resolve_tokens(None))
    body_a = '<div class="bg-[var(--card)]">Screen A</div>'
    body_b = '<div class="bg-[var(--card)]">Screen B, laid out differently</div>'
    render_a = craft_html(_QueueLLM([{"action": "finalize", "html": body_a}]),
                          UsageTracker(), artifact_type="wireframe",
                          content={"screen": "A", "archetype": "other", "regions": []},
                          name="verify")
    render_b = craft_html(_QueueLLM([{"action": "finalize", "html": body_b}]),
                          UsageTracker(), artifact_type="wireframe",
                          content={"screen": "B", "archetype": "other", "regions": []},
                          name="verify")
    check("two renders share an identical token block (deterministic consistency)",
          render_a.startswith(token_block) and render_b.startswith(token_block))
    check("two renders are NOT byte-identical (real per-render craft, not a template)",
          render_a != render_b)

    print("\n— AI-crafted HTML rendering: frozen navigation (§4.2) —")
    nav = [{"id": "accounts", "label": "Accounts_Nav_Marker", "children": []}]
    frozen = _QueueLLM([{"action": "finalize", "html": '<div>x</div>'}])
    craft_html(frozen, UsageTracker(), artifact_type="wireframe",
               content={"screen": "S", "archetype": "dashboard", "regions": []},
               archetype="dashboard", frozen_nav=nav, name="verify")
    check("approved IA navigation is injected into the render prompt (pinned, not invented)",
          "Accounts_Nav_Marker" in frozen.seen_system and "FROZEN NAVIGATION" in frozen.seen_system)


def _raises_filenotfound(fn) -> bool:
    try:
        fn()
        return False
    except FileNotFoundError:
        return True


if __name__ == "__main__":
    main()
