"""Per-type output validators that outlive their generators (Roadmap Phase
B, slices B5+).

When a monolithic generator retires, its validator moves HERE — the
contract survives the tool. Every consumer holds output to the same bar:
`stage_artifact` (the workbench write path), the canvas edit endpoint
(human edits), and the verify gates. Validators for types whose generators
still exist stay in their generator modules until that type's retirement
slice.

Moved so far:
- `validate_flow` (B5 — `generate_user_flow` retired; the flow-crafting
  knowledge lives in the `user_flow` skill, the contract lives here).
- `validate_stories` (B5b — `generate_user_stories` retired; the
  story-crafting knowledge lives in the `user_story` skill).
"""
import re
from app.tools.html_render import WIREFRAME_ARCHETYPES

NODE_KINDS = {"start", "screen", "decision", "system", "end"}
EDGE_KINDS = {"primary", "branch", "cancel", "back", "error"}
NODE_ID_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_]*$")


def validate_flow(content: dict) -> None:
    """The flow-graph contract: referential integrity plus the taxonomy's
    non-negotiable — branches beyond the happy path (§4 category 3)."""
    for key in ("name", "description", "nodes", "edges"):
        if not content.get(key):
            raise ValueError(f"flow output missing required key: {key}")

    node_ids = [n.get("id") for n in content["nodes"]]
    if len(node_ids) != len(set(node_ids)):
        raise ValueError("flow node ids must be unique")
    for node in content["nodes"]:
        if not node.get("id") or not NODE_ID_RE.match(node["id"]):
            raise ValueError(f"invalid node id (want snake_case identifier): {node.get('id')!r}")
        if node.get("kind") not in NODE_KINDS:
            raise ValueError(f"node {node['id']}: invalid kind {node.get('kind')!r}")
        if not node.get("label"):
            raise ValueError(f"node {node['id']}: label is required")

    kinds = [n["kind"] for n in content["nodes"]]
    if kinds.count("start") != 1:
        raise ValueError("flow must have exactly one start node")
    if kinds.count("end") < 1:
        raise ValueError("flow must have at least one end node")

    known = set(node_ids)
    edge_kinds = set()
    for edge in content["edges"]:
        if edge.get("kind") not in EDGE_KINDS:
            raise ValueError(f"edge {edge.get('from')}→{edge.get('to')}: invalid kind {edge.get('kind')!r}")
        for endpoint in ("from", "to"):
            if edge.get(endpoint) not in known:
                raise ValueError(
                    f"edge references unknown node {edge.get(endpoint)!r} "
                    f"(known: {sorted(known)})"
                )
        edge_kinds.add(edge["kind"])

    if not edge_kinds & {"cancel", "back"}:
        raise ValueError("flow must include a cancel or back edge, not just the happy path")
    if "error" not in edge_kinds:
        raise ValueError("flow must include an error edge (validation/system failure path)")


STORY_KEYS = ("id", "title", "as_a", "i_want", "so_that", "acceptance_criteria", "priority")


def validate_stories(content: dict) -> None:
    """The user-story contract (Expert-Tool Pattern §2.4): a feature, a
    non-empty story list, and every story carrying explicit, testable
    acceptance criteria. Public so any future human-edit path reuses it."""
    stories = content.get("stories")
    if not content.get("feature") or not isinstance(stories, list) or not stories:
        raise ValueError("user stories output must have 'feature' and a non-empty 'stories' list")
    for story in stories:
        missing = [k for k in STORY_KEYS if not story.get(k)]
        if missing:
            raise ValueError(f"story {story.get('id', '?')} missing required fields: {missing}")
        criteria = story["acceptance_criteria"]
        if not isinstance(criteria, list) or len(criteria) < 2:
            raise ValueError(
                f"story {story['id']} needs explicit acceptance criteria "
                f"(a list of at least 2), got: {criteria!r}"
            )


def validate_ia(content: dict) -> None:
    """The IA contract: a well-formed navigation tree with unique ids, plus
    the recorded rationale that makes it a decision rather than a sketch."""
    for key in ("name", "description", "navigation", "rationale"):
        if not content.get(key):
            raise ValueError(f"IA output missing required key: {key}")
    if not isinstance(content["navigation"], list):
        raise ValueError("IA navigation must be a list of nodes")

    seen: set = set()

    def walk(nodes, path):
        for node in nodes:
            node_id = node.get("id")
            if not node_id or not NODE_ID_RE.match(node_id):
                raise ValueError(f"invalid IA node id at {path}: {node_id!r}")
            if node_id in seen:
                raise ValueError(f"duplicate IA node id: {node_id}")
            seen.add(node_id)
            if not node.get("label"):
                raise ValueError(f"IA node {node_id}: label is required")
            children = node.get("children")
            if not isinstance(children, list):
                raise ValueError(f"IA node {node_id}: children must be a list ([] if leaf)")
            walk(children, f"{path}/{node_id}")

    walk(content["navigation"], "")
    if not seen:
        raise ValueError("IA navigation must contain at least one node")


PERSONA_CONTENT_KEYS = (
    "name", "role", "demographics", "behaviors", "goals",
    "frustrations", "design_implications",
)
PERSONA_LIST_KEYS = ("behaviors", "goals", "frustrations", "design_implications")


def validate_persona(content: dict) -> None:
    """The persona contract (Expert-Tool Pattern §2.4): the required keys, a
    well-formed demographics object, and non-empty concrete lists — the same
    check the tool and any future human-edit path both hold output to."""
    missing = [k for k in PERSONA_CONTENT_KEYS if k not in content or content[k] in (None, "")]
    if missing:
        raise ValueError(f"persona output missing required keys: {missing}")
    if not isinstance(content.get("demographics"), dict):
        raise ValueError("persona demographics must be an object")
    for key in PERSONA_LIST_KEYS:
        value = content.get(key)
        if not isinstance(value, list) or not value:
            raise ValueError(f"persona {key} must be a non-empty list")


BUILTIN_COMPONENTS = frozenset({
    "heading", "text", "paragraph", "label", "link", "button", "cta",
    "input", "textarea", "select", "checkbox", "radio", "toggle", "switch",
    "search", "field", "form", "image", "icon", "avatar", "badge", "chip",
    "tag", "card", "list", "list_item", "table", "row", "column", "grid",
    "stack", "container", "section", "divider", "spacer", "chart", "stat",
    "kpi", "metric", "progress", "spinner", "alert", "banner", "tooltip",
    "modal", "dialog", "tabs", "tab", "nav", "navbar", "sidebar", "header",
    "footer", "breadcrumb", "menu", "dropdown", "accordion", "pagination",
})
REGION_ID_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_]*$")


def _normalize(name: str) -> str:
    return re.sub(r"[\s\-]+", "_", str(name).strip().lower())


def extract_component_names(component_rows: list[dict]) -> set:
    names: set = set()
    for row in component_rows:
        content = row.get("content") or {}
        name = content.get("name") or content.get("component") or content.get("title")
        if isinstance(name, str) and name:
            names.add(name)
    return names


def validate_wireframe(content: dict, known_components: set) -> None:
    """The wireframe contract (Expert-Tool Pattern §2.4): a well-formed layout
    spec — a valid archetype, non-empty regions with unique ids, and every
    component reference resolving to an approved design-system component or a
    builtin, with no malformed (orphaned) hierarchy.

    Structural only. It never inspects rendered_html — the render's quality is
    guarded by the lint + self-critique loop, a separate concern (§4.3). Public
    so any future human-edit path reuses this one contract.
    """
    if not content.get("screen"):
        raise ValueError("wireframe output must have a non-empty 'screen'")
    archetype = content.get("archetype")
    if archetype not in WIREFRAME_ARCHETYPES:
        raise ValueError(
            f"wireframe archetype {archetype!r} invalid; one of "
            f"{', '.join(WIREFRAME_ARCHETYPES)}"
        )
    regions = content.get("regions")
    if not isinstance(regions, list) or not regions:
        raise ValueError("wireframe 'regions' must be a non-empty list")

    allowed = BUILTIN_COMPONENTS | {_normalize(n) for n in known_components}

    def check_components(comps, path):
        if not isinstance(comps, list) or not comps:
            raise ValueError(f"{path}: 'components' must be a non-empty list")
        for comp in comps:
            if not isinstance(comp, dict):
                raise ValueError(f"{path}: each component must be an object")
            name = comp.get("component")
            if not name:
                raise ValueError(f"{path}: component missing a 'component' name")
            if _normalize(name) not in allowed:
                raise ValueError(
                    f"{path}: component {name!r} is not a known design-system "
                    f"component or a builtin"
                )
            children = comp.get("children")
            if children in (None, []):
                continue
            if not isinstance(children, list):
                raise ValueError(f"{path}/{name}: children must be a list ([] or omitted if leaf)")
            check_components(children, f"{path}/{name}")

    seen: set = set()
    for region in regions:
        if not isinstance(region, dict):
            raise ValueError("each region must be an object")
        rid = region.get("id")
        if not rid or not REGION_ID_RE.match(rid):
            raise ValueError(f"invalid region id: {rid!r} (short snake_case, start with a letter)")
        if rid in seen:
            raise ValueError(f"duplicate region id: {rid}")
        seen.add(rid)
        if not region.get("label"):
            raise ValueError(f"region {rid}: label is required")
        check_components(region.get("components"), rid)

