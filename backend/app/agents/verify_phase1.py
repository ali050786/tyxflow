"""Mechanically verify the Phase 1 exit criteria (roadmap):

    request in → plan → correct tool called → versioned artifact written →
    loop terminates correctly, including when forced past its
    iteration/budget limits.

Two modes:
  python -m app.agents.verify_phase1           # mock LLM: verifies the loop's
      mechanics without API keys. Artifact writes run in one transaction and
      are rolled back (rows are immutable — a committed test row is forever).
      Checkpoint rows do persist; they are operational data, not artifacts.
  python -m app.agents.verify_phase1 --real    # one real end-to-end run using
      the configured provider (Groq/OpenRouter) + Langfuse if configured.
      Commits: the produced draft persona stays in the store for review.
"""
import sys
import uuid

import psycopg2

from app.agents import graph as agent_graph
from app.core.config import settings
from app.core.llm import set_client_override
from app.db import artifacts as store
from app.db import database
from app.db.seed import BRAND_AURABANK, SYNTH_DESIGN_SYSTEM_ID

PASS, FAIL = "✓", "✗"
results: list[bool] = []


def check(label: str, ok: bool, detail: str = ""):
    results.append(ok)
    print(f"  {PASS if ok else FAIL} {label}" + (f" — {detail}" if detail and not ok else ""))


PERSONA_JSON = {
    "name": "Priya Raman",
    "role": "Treasury Operations Analyst",
    "demographics": {"age": 31, "education": "M.Sc. Finance", "tech_savviness": "High"},
    "behaviors": ["Works keyboard-first", "Cross-checks limits before submitting", "Batches approvals"],
    "goals": ["Clear the morning queue in under an hour", "Never breach a deposit limit", "Audit-ready trails"],
    "frustrations": ["Session timeouts mid-task", "Unexplained validation errors", "Context lost across tabs"],
    "design_implications": ["Surface limits inline before submit", "Autosave against timeouts", "Dense tabular views"],
}


class ScriptedLLM:
    """Deterministic stand-in for the provider: same interface as LLMClient,
    plays back a fixed planner script and the persona JSON."""

    def __init__(self, planner_script, tokens_per_call=700):
        self.planner_script = list(planner_script)
        self.tokens_per_call = tokens_per_call
        self.calls = []

    def chat_json(self, messages, usage, name="llm-call", **kwargs):
        self.calls.append(name)
        usage.prompt_tokens += self.tokens_per_call
        usage.completion_tokens += 100
        usage.calls += 1
        if name == "planner":
            return self.planner_script.pop(0) if self.planner_script else _FINISH
        return dict(PERSONA_JSON)


_CALL_PERSONA = {
    "action": "call_tool",
    "tool": "generate_persona",
    "args": {
        "project_description": "AuraBank retail deposit operations console",
        "target_audience": "Back-office treasury operations analysts",
    },
    "reasoning": "The request asks for a persona for a new user segment and no "
                 "persona exists yet; generate_persona is the only applicable tool.",
}
_FINISH = {
    "action": "finish",
    "reasoning": "The requested persona was generated and written as a draft; "
                 "nothing further is needed.",
    "summary": "Created draft persona 'Priya Raman' grounded in approved business rules.",
}


def run_mock(graph):
    def _run(script, **settings_overrides):
        saved = {k: getattr(settings, k) for k in settings_overrides}
        for k, v in settings_overrides.items():
            setattr(settings, k, v)
        set_client_override(ScriptedLLM(script))
        try:
            return agent_graph.run(
                uuid.uuid4(), "Create a persona for back-office treasury analysts",
                SYNTH_DESIGN_SYSTEM_ID, BRAND_AURABANK, graph=graph,
            )
        finally:
            set_client_override(None)
            for k, v in saved.items():
                setattr(settings, k, v)

    print("\n— Happy path: request → plan → tool → versioned artifact → finish —")
    final = _run([_CALL_PERSONA, _FINISH])
    check("run completed", final["status"] == "completed", final.get("termination_reason") or final["status"])
    check("planner chose generate_persona", bool(final["plan"]) and final["plan"][0]["tool"] == "generate_persona")
    check("why-trail: planner reasoning explains the choice",
          bool(final["plan"]) and "persona" in final["plan"][0]["reasoning"].lower())
    check("finish summary present", bool(final.get("summary")))

    row = None
    if final["artifact_rows"]:
        row = store.get_row(uuid.UUID(final["artifact_rows"][0]["row_id"]))
    check("versioned artifact row written to the store", row is not None)
    if row:
        check("row is persona v1, status draft",
              row["type"] == "persona" and row["version"] == 1 and row["status"] == "draft")
        check("created_by is the tool actor",
              row["created_by"] == {"actor_type": "tool", "actor_id": "generate_persona"})
        check("depends_on pins approved context (version-pinned pairs)",
              len(row["depends_on"]) > 0
              and all(set(d) == {"lineage_id", "version"} for d in row["depends_on"]))
        check("reasoning why-trail populated on the row",
              bool(row["reasoning"]) and "depends_on" in row["reasoning"])

    print("\n— Safety rails: forced past each limit, graceful termination —")
    forced = _run([_CALL_PERSONA] * 50, RUN_RECURSION_LIMIT=6)
    check("iteration rail: out_of_budget at recursion_limit",
          forced["status"] == "out_of_budget"
          and "iteration limit" in (forced.get("termination_reason") or ""),
          str(forced.get("termination_reason")))
    check("iteration rail: progress preserved ('here's where I got to')",
          "Progress so far" in (forced.get("summary") or "")
          and len(forced["artifact_rows"]) >= 1)

    forced = _run([_CALL_PERSONA] * 50, RUN_MAX_TOKENS=1500)
    check("token rail: out_of_budget at token ceiling",
          forced["status"] == "out_of_budget"
          and "token budget" in (forced.get("termination_reason") or ""),
          str(forced.get("termination_reason")))

    forced = _run([_CALL_PERSONA] * 50, RUN_TIMEOUT_SECONDS=0.0)
    check("wall-clock rail: out_of_budget at timeout",
          forced["status"] == "out_of_budget"
          and "timeout" in (forced.get("termination_reason") or ""),
          str(forced.get("termination_reason")))

    print("\n— Checkpointer: run state recoverable from Neon —")
    run_id = uuid.uuid4()
    set_client_override(ScriptedLLM([_CALL_PERSONA, _FINISH]))
    try:
        agent_graph.run(run_id, "Create a persona for treasury analysts",
                        SYNTH_DESIGN_SYSTEM_ID, BRAND_AURABANK, graph=graph)
    finally:
        set_client_override(None)
    snapshot = graph.get_state({"configurable": {"thread_id": str(run_id)}})
    check("checkpointed state retrievable by thread_id (= run_id)",
          bool(snapshot and snapshot.values) and snapshot.values["status"] == "completed")

    print("\n— Transactional approval action (no-predecessor and supersede flip) —")
    if row:
        approved = store.approve(row["row_id"])
        check("approve with no predecessor → approved", approved["status"] == "approved")
        v2 = store.insert_artifact(
            design_system_id=SYNTH_DESIGN_SYSTEM_ID, brand_id=BRAND_AURABANK,
            type="persona", content=dict(PERSONA_JSON, name="Priya Raman (rev)"),
            created_by={"actor_type": "human", "actor_id": "verify_phase1"},
            reasoning="v2 for supersede-flip verification", lineage_id=row["lineage_id"],
        )
        check("next-version insert parents on v1",
              v2["version"] == 2 and v2["parent_version_id"] == row["row_id"])
        store.approve(v2["row_id"])
        v1_after = store.get_row(row["row_id"])
        check("approving v2 transactionally supersedes v1",
              v1_after["status"] == "superseded")
    else:
        check("approval checks", False, "skipped: no artifact row from happy path")


def run_real():
    print("\n— Real end-to-end run (provider + Langfuse as configured) —")
    from app.core.llm import resolve_provider
    provider = resolve_provider()  # raises with guidance if no keys
    run_id = uuid.uuid4()
    print(f"  provider={provider}, run_id={run_id}")
    final = agent_graph.run(
        run_id, "Create a persona for back-office treasury operations analysts "
                "who process high-value deposits.",
        SYNTH_DESIGN_SYSTEM_ID, BRAND_AURABANK,
    )
    check("run terminated cleanly", final["status"] in ("completed", "out_of_budget"),
          final.get("termination_reason") or "")
    check("planner called a tool", bool(final["plan"]))
    check("artifact written", bool(final["artifact_rows"]))
    tokens = final["prompt_tokens"] + final["completion_tokens"]
    print(f"  tokens={tokens}, steps={len(final['plan'])}, status={final['status']}")
    for r in final["artifact_rows"]:
        print(f"  artifact: {r['type']} v{r['version']} row_id={r['row_id']} ({r['status']})")
    for line in final["logs"]:
        print(f"    log: {line}")
    if not (settings.LANGFUSE_PUBLIC_KEY and settings.LANGFUSE_SECRET_KEY):
        print("  NOTE: Langfuse keys not set — this run was NOT traced.")


def main():
    real = "--real" in sys.argv
    print(f"Phase 1 verification ({'REAL run, commits' if real else 'mock LLM, rolled back'})")

    if real:
        run_real()
    else:
        # One transaction for every artifact write; rolled back at the end.
        conn = psycopg2.connect(database.get_dsn())
        try:
            with database.override_connection(conn):
                graph = agent_graph.get_graph()  # real Neon checkpointer
                run_mock(graph)
        finally:
            conn.rollback()
            conn.close()
            print("\n(artifact transaction rolled back — store left untouched)")

    passed = sum(results)
    print(f"\nResult: {passed}/{len(results)} checks passed")
    sys.exit(0 if passed == len(results) else 1)


if __name__ == "__main__":
    main()
