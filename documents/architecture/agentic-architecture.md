# TyxFlow — Agentic Architecture (reference diagram)

**Status:** current decisions as of this discussion. Update this file whenever the shape changes — this is meant to be the one place (human or agent) to check "what is the architecture, and where would something new go."

**Companion docs:** `tyxflow-technical-document.md` (full schema/stack), `tyxflow-roadmap.md` (build sequence), `requirement/artifact-display-requirements.md` (per-type rendering decisions), `requirement/expert-tool-pattern.md` (the concrete six-piece checklist for building any new artifact-type tool — read that before adding one).

---

## The shape, in one paragraph

One planning loop (the orchestrator) decides, per request, which tool to call next — never a fixed pipeline, never one standing agent per artifact type. Tools are where the real depth lives: each has its own system prompt / expertise document, reads context via structured SQL first (fuzzy/vector search only for feedback memory or unstructured uploads, later), writes a versioned row to the artifact store, and may dispatch its own isolated subagent for heavy sub-work — without the planner ever seeing that sub-work directly. A separate, deterministic (non-AI) rendering layer turns stored JSON into the document/canvas a designer actually looks at. Everything a human approves or edits becomes future training data for optional per-tool fine-tuning, much later.

---

## Diagram (Mermaid — renders in most Markdown viewers; also the source an agent should parse if it needs the structure, not just prose)

```mermaid
flowchart TB
    subgraph Input["Input"]
        A1["Chat request"]
        A2["Upload / import\n(doc, real design system)"]
    end

    subgraph Loop["Orchestrator — single planning loop"]
        B1["plan → act (call one tool) → observe → repeat"]
        SAFE["safety rails: recursion limit, token/cost budget,\nwall-clock timeout, Postgres checkpointer (pause/resume)"]
    end

    subgraph Tools["Tools — one per artifact type, planner picks per step, never a standing agent"]
        T1["generate_persona"]
        T2["generate_user_stories"]
        T3["generate_user_flow"]
        T4["generate_ia"]
        T5["generate_edge_cases"]
        T6["run_diff_analysis (deterministic, no LLM)"]
    end

    subgraph Sub["Subagents — isolated, on-demand, heavy sub-work only"]
        S1["flow_state_analysis\n(dispatched by generate_edge_cases)"]
        S2["future: e.g. persona research\n(dispatched by generate_persona, if needed)"]
    end

    subgraph Context["Context retrieval — structured first"]
        C1["Structured SQL (query_design_system)\nexact match: approved deps, brand, type"]
        C2["Vector search (pgvector)\nfuzzy only: feedback memory, later"]
        C3["Ingestion pipeline\nuploads → structured draft artifact"]
    end

    subgraph Store["Artifact store — Neon Postgres"]
        D1["artifacts table\nversioned, immutable, depends_on graph"]
        D2["staleness view / impact walk"]
    end

    subgraph Render["Rendering layer — deterministic, non-AI"]
        R1["Persona → HTML card"]
        R2["User stories → HTML story cards"]
        R3["User flow → React Flow (graph layout)"]
        R4["IA → React Flow (tree layout)"]
        R5["Edge cases → Markdown"]
        R6["Impact analysis → Markdown"]
    end

    subgraph UI["Artifact workspace — chat left / workspace right"]
        U1["draft → review → approve / reject"]
    end

    subgraph Future["Future — distillation path"]
        F1["approved artifacts + context = training examples"]
        F2["LoRA fine-tune (Together AI), per tool"]
        F3["small fine-tuned model swapped in behind one tool"]
    end

    A1 --> Loop
    A2 --> C3 --> D1
    Loop --> Tools
    T1 & T2 & T3 & T4 --> C1
    T5 --> S1
    T5 --> C1
    T1 -.future.-> S2
    C1 --> D1
    C2 -.future.-> D1
    Tools --> D1
    D1 --> D2 --> T6
    D1 --> Render --> UI
    U1 -->|human edit / approve = new version| D1
    D1 --> F1 --> F2 --> F3 -.->|replaces the LLM call inside| Tools
```

---

## How to read this when something new comes up

- **New artifact type?** Follow `requirement/expert-tool-pattern.md` — expertise doc, context contract, output validator, versioned write, render slot, all six pieces. It does *not* become a new standing agent — the planner just gains one more tool to pick from.
- **A tool needs heavy, isolated sub-work** (deep research, exhaustive per-node analysis, anything that would bloat the main loop's context)? Give that tool its own subagent dispatch, same pattern as `generate_edge_cases` → `flow_state_analysis`. The planner never sees the subagent's raw output, only the finished artifact.
- **New way content enters the system** (another upload type, another external tool)? It goes through the ingestion pipeline into a structured draft artifact first — it never skips straight into being "real" memory without going through draft → review → approve like everything else.
- **A new display need** (a new artifact type needs a screen)? Decide render format per type (HTML doc / canvas graph / Markdown — see `requirement/artifact-display-requirements.md` for the reasoning), build a deterministic renderer. The AI never generates the display format directly, only the structured JSON underneath.
- **Something feels slow or expensive at scale?** That's the distillation path (bottom of the diagram) — once a tool has enough human-approved output, that tool's LLM call can be swapped for a small fine-tuned model behind the same tool boundary. Nothing else in the architecture changes when this happens.
- **Tempted to add "an agent" for something?** Ask first whether it's sequencing/coordination (stays with the one planner) or isolated heavy sub-work (subagent, dispatched from inside a tool). If it's neither, it's probably just a tool.

---

## Explicit non-goals (so this doesn't drift)

- No standing agent per artifact type. The planner is the only thing that decides sequencing across types.
- No blind RAG-first context retrieval. Structured SQL is the default; vector similarity is reserved for genuinely fuzzy questions (feedback memory, unstructured pre-artifact content).
- No LLM-generated display markup (HTML/canvas layout). Rendering is deterministic code reading structured JSON.
- No skipping draft → review → approve for any source of content, including uploads and imports.
