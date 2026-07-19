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
"""
import re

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
