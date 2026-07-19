"""Seed the synthetic multi-brand design system — the Phase 0 test fixture.

One design system (single design_system_id) with two brands inside it:
  - shared components (brand_id = NULL) that apply to every brand,
  - a brand-specific fork (brand_id set, forked_from set),
  - brand-only token sets and business rules.

Everything downstream (personas, stories, flows, diff analysis) is built and
tested against this fixture. All content is synthetic and independently
designed (Technical Document §11). Multi-design-system support is schema-ready
but deliberately out of scope for v1.

Usage:
    python -m app.db.seed

Idempotent: lineages are keyed by deterministic UUIDs; re-running skips
anything already present.
"""
import json
import sys
import uuid

from app.db.database import get_connection

# Deterministic identity for the fixture, stable across databases and re-runs.
NAMESPACE = uuid.uuid5(uuid.NAMESPACE_DNS, "tyxflow.blinkwiser.dev")


def fixture_id(name: str) -> uuid.UUID:
    return uuid.uuid5(NAMESPACE, name)


SYNTH_DESIGN_SYSTEM_ID = fixture_id("design-system/synthetic-v1")
BRAND_AURABANK = fixture_id("brand/aurabank")
BRAND_APEXCAPITAL = fixture_id("brand/apexcapital")

# The default project wrapping the seed design system, so nothing currently
# working breaks when the project container lands (Requirement §4.1). Solo v1
# has exactly one project; the id is deterministic like every other fixture.
DEFAULT_PROJECT_ID = fixture_id("project/default")
DEFAULT_PROJECT_NAME = "AuraBank / ApexCapital Design System"

SEED_ACTOR = {"actor_type": "human", "actor_id": "seed:synthetic-design-system"}

# Lineage ids for every seeded artifact.
LINEAGE = {
    "component/button": fixture_id("lineage/component/button"),
    "component/input": fixture_id("lineage/component/input"),
    "component/card": fixture_id("lineage/component/card"),
    "component/button@apexcapital": fixture_id("lineage/component/button@apexcapital"),
    "token_set/aurabank": fixture_id("lineage/token_set/aurabank"),
    "token_set/apexcapital": fixture_id("lineage/token_set/apexcapital"),
    "business_rule/session-timeout": fixture_id("lineage/business_rule/session-timeout"),
    "business_rule/deposit-limit@aurabank": fixture_id("lineage/business_rule/deposit-limit@aurabank"),
    "business_rule/deposit-limit@apexcapital": fixture_id("lineage/business_rule/deposit-limit@apexcapital"),
}


def artifact_rows():
    """The fixture, in insert order (dependencies before dependents)."""
    return [
        # --- Shared components (brand_id = NULL: apply to every brand) -------
        {
            "key": "component/button",
            "brand_id": None,
            "forked_from": None,
            "type": "component",
            "depends_on": [],
            "content": {
                "name": "Button",
                "description": "Primary action trigger used across all flows.",
                "variants": ["primary", "secondary", "ghost"],
                "states": ["default", "hover", "focus", "active", "disabled", "loading"],
                "props": {"label": "string", "variant": "enum", "disabled": "boolean"},
                "base_styles": {"padding": "10px 20px", "font_weight": "600", "radius_token": "radius_button"},
            },
            "reasoning": "Shared button primitive; every brand renders it through its own token set.",
        },
        {
            "key": "component/input",
            "brand_id": None,
            "forked_from": None,
            "type": "component",
            "depends_on": [],
            "content": {
                "name": "Input",
                "description": "Single-line text entry with label, help text, and inline validation slot.",
                "states": ["default", "focus", "disabled", "error", "success"],
                "props": {"label": "string", "placeholder": "string", "error_message": "string"},
                "base_styles": {"padding": "12px 14px", "radius_token": "radius_input"},
            },
            "reasoning": "Shared input primitive consumed by all form-bearing flows.",
        },
        {
            "key": "component/card",
            "brand_id": None,
            "forked_from": None,
            "type": "component",
            "depends_on": [],
            "content": {
                "name": "Card",
                "description": "Surface container for grouped content and dashboard panels.",
                "states": ["default", "hover", "selected"],
                "props": {"elevation": "enum", "padding": "token"},
                "base_styles": {"padding": "24px", "radius_token": "radius_card"},
            },
            "reasoning": "Shared surface primitive for dashboards and detail views.",
        },
        # --- Brand-only token sets (brand_id set, forked_from NULL) ----------
        {
            "key": "token_set/aurabank",
            "brand_id": BRAND_AURABANK,
            "forked_from": None,
            "type": "token_set",
            "depends_on": [],
            "content": {
                "brand_name": "AuraBank",
                "positioning": "Consumer-friendly retail banking",
                "colors": {
                    "primary": "hsl(265, 85%, 65%)",
                    "secondary": "hsl(172, 80%, 45%)",
                    "background": "hsl(224, 25%, 8%)",
                    "surface": "hsl(224, 20%, 12%)",
                    "text": "hsl(210, 40%, 98%)",
                },
                "typography": {"font_family": "Plus Jakarta Sans, sans-serif", "base_size": "16px", "scale": "friendly-rounded"},
                "borders": {"radius_button": "12px", "radius_input": "10px", "radius_card": "20px", "width": "1px"},
                "layout": {"density": "comfortable", "spacing_base": "8px"},
            },
            "reasoning": "AuraBank brand theme: comfortable density, rounded, consumer-facing.",
        },
        {
            "key": "token_set/apexcapital",
            "brand_id": BRAND_APEXCAPITAL,
            "forked_from": None,
            "type": "token_set",
            "depends_on": [],
            "content": {
                "brand_name": "ApexCapital",
                "positioning": "Institutional trading and treasury operations",
                "colors": {
                    "primary": "hsl(215, 60%, 40%)",
                    "secondary": "hsl(145, 65%, 40%)",
                    "background": "hsl(220, 20%, 6%)",
                    "surface": "hsl(220, 15%, 10%)",
                    "text": "hsl(210, 20%, 95%)",
                },
                "typography": {"font_family": "JetBrains Mono, monospace", "base_size": "13px", "scale": "dense-monospaced"},
                "borders": {"radius_button": "2px", "radius_input": "2px", "radius_card": "4px", "width": "1px"},
                "layout": {"density": "compact", "spacing_base": "4px"},
            },
            "reasoning": "ApexCapital brand theme: dense, monospaced, built for operator screens.",
        },
        # --- Brand fork (brand_id set, forked_from set, pin to shared v1) ----
        {
            "key": "component/button@apexcapital",
            "brand_id": BRAND_APEXCAPITAL,
            "forked_from": LINEAGE["component/button"],
            "type": "component",
            "depends_on": [{"lineage_id": str(LINEAGE["component/button"]), "version": 1}],
            "content": {
                "name": "Button",
                "description": "ApexCapital fork of the shared Button: dense trading-desk ergonomics.",
                "variants": ["primary", "secondary", "danger"],
                "states": ["default", "hover", "focus", "active", "disabled", "loading"],
                "props": {"label": "string", "variant": "enum", "disabled": "boolean", "hotkey": "string"},
                "base_styles": {"padding": "6px 12px", "font_weight": "500", "text_transform": "uppercase", "radius_token": "radius_button"},
                "divergence": [
                    "Adds a `danger` variant for irreversible trade actions (replaces `ghost`).",
                    "Adds hotkey affordance for keyboard-first operators.",
                    "Compact padding and uppercase labels per trading-desk density rules.",
                ],
            },
            "reasoning": "ApexCapital deliberately diverged from the shared button: trading operators "
                         "need keyboard hotkeys and an explicit danger variant. Shared-lineage changes "
                         "must flag this fork for review, never auto-propagate (§5.4).",
        },
        # --- Business rules ---------------------------------------------------
        {
            "key": "business_rule/session-timeout",
            "brand_id": None,
            "forked_from": None,
            "type": "business_rule",
            "depends_on": [],
            "content": {
                "rule_id": "SEC-001",
                "title": "Session timeout",
                "statement": "Any authenticated session expires after 15 minutes of inactivity; "
                             "in-progress form state must be recoverable on re-authentication.",
                "applies_to": "all brands",
                "rationale": "Financial-services baseline; drives the save-and-resume edge cases.",
            },
            "reasoning": "Shared regulatory baseline rule; flows and edge-case artifacts must respect it.",
        },
        {
            "key": "business_rule/deposit-limit@aurabank",
            "brand_id": BRAND_AURABANK,
            "forked_from": None,
            "type": "business_rule",
            "depends_on": [],
            "content": {
                "rule_id": "AUR-101",
                "title": "Retail deposit limit",
                "statement": "Single deposits above $10,000 require two-step verification before confirmation.",
                "max_deposit_usd": 10000,
                "security_mode": "two-step-verification",
                "inline_validation": True,
            },
            "reasoning": "AuraBank retail constraint; shapes the deposit flow's branch structure.",
        },
        {
            "key": "business_rule/deposit-limit@apexcapital",
            "brand_id": BRAND_APEXCAPITAL,
            "forked_from": None,
            "type": "business_rule",
            "depends_on": [],
            "content": {
                "rule_id": "APX-101",
                "title": "Institutional transfer limit",
                "statement": "Transfers above $5,000,000 require hardware MFA and a second-operator confirmation screen.",
                "max_deposit_usd": 5000000,
                "security_mode": "hardware-mfa",
                "inline_validation": False,
            },
            "reasoning": "ApexCapital institutional constraint; brand-only artifact with no shared counterpart.",
        },
    ]


INSERT_SQL = """
    INSERT INTO artifacts (
        lineage_id, version, parent_version_id, design_system_id, brand_id,
        forked_from, type, status, content, depends_on, created_by, reasoning
    )
    VALUES (%s, 1, NULL, %s, %s, %s, %s, 'draft', %s, %s, %s, %s)
    RETURNING row_id
"""


def seed(dsn: str | None = None) -> dict:
    created, skipped = [], []
    with get_connection(dsn) as conn:
        with conn.cursor() as cur:
            # Seed the design system first to satisfy FK constraint on projects
            cur.execute(
                "INSERT INTO design_systems (id, name) "
                "VALUES (%s, %s) ON CONFLICT (id) DO NOTHING",
                (SYNTH_DESIGN_SYSTEM_ID, DEFAULT_PROJECT_NAME),
            )
            (created if cur.rowcount else skipped).append("design_system/synthetic")

            # The default project wrapping the seed design system (§4.1).
            # Idempotent: re-running leaves the existing row untouched.
            cur.execute(
                "INSERT INTO projects (id, name, design_system_id) "
                "VALUES (%s, %s, %s) ON CONFLICT (id) DO NOTHING",
                (DEFAULT_PROJECT_ID, DEFAULT_PROJECT_NAME, SYNTH_DESIGN_SYSTEM_ID),
            )
            (created if cur.rowcount else skipped).append("project/default")

            for row in artifact_rows():
                lineage_id = LINEAGE[row["key"]]
                cur.execute(
                    "SELECT row_id, status FROM artifacts WHERE lineage_id = %s AND version = 1",
                    (lineage_id,),
                )
                existing = cur.fetchone()
                if existing:
                    skipped.append(row["key"])
                    continue

                cur.execute(INSERT_SQL, (
                    lineage_id,
                    SYNTH_DESIGN_SYSTEM_ID,
                    row["brand_id"],
                    row["forked_from"],
                    row["type"],
                    json.dumps(row["content"]),
                    json.dumps(row["depends_on"]),
                    json.dumps(SEED_ACTOR),
                    row["reasoning"],
                ))
                row_id = cur.fetchone()[0]
                # The fixture is the approved baseline everything downstream reads.
                cur.execute("SELECT approve_artifact(%s)", (row_id,))
                created.append(row["key"])
    return {"created": created, "skipped": skipped}


if __name__ == "__main__":
    result = seed()
    print(f"design_system_id: {SYNTH_DESIGN_SYSTEM_ID}")
    print(f"default project:  {DEFAULT_PROJECT_ID}")
    print(f"brands: aurabank={BRAND_AURABANK}, apexcapital={BRAND_APEXCAPITAL}")
    for key in result["created"]:
        print(f"  seeded + approved: {key}")
    for key in result["skipped"]:
        print(f"  already present:   {key}")
    sys.exit(0)
