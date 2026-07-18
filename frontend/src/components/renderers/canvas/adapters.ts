/**
 * Content → React Flow graph adapters, and the inverse for editing.
 *
 * These convert the unchanged layer-1 JSON (a user_flow's nodes/edges, an
 * ia_decision's navigation tree) into the {nodes, edges} React Flow renders,
 * and — for the editable canvas (§5) — serialize an edited graph back into
 * the exact stored shape so a human edit commits as a normal new version.
 * Positions are deliberately dropped on the way back: they are presentation,
 * not data.
 */

import { MarkerType } from '@xyflow/react';
import type { Node, Edge } from '@xyflow/react';

// ── user_flow ──────────────────────────────────────────────────────────────
// Stored: { name, description, nodes:[{id,kind,label}], edges:[{from,to,label,kind}] }

// Edge visual language by transition kind (flow §4 category 3: branches beyond
// the happy path must read as distinct from the primary path).
const EDGE_STYLES: Record<string, { stroke: string; dashed: boolean }> = {
  primary: { stroke: '#d97757', dashed: false },
  branch: { stroke: '#7fa8d9', dashed: true },
  cancel: { stroke: '#c98b8b', dashed: true },
  back: { stroke: '#9a97a8', dashed: true },
  error: { stroke: '#d97070', dashed: true },
};

export function flowToGraph(content: any): { nodes: Node[]; edges: Edge[] } {
  const c = content || {};
  const rawNodes: any[] = Array.isArray(c.nodes) ? c.nodes : [];
  const rawEdges: any[] = Array.isArray(c.edges) ? c.edges : [];

  const nodes: Node[] = rawNodes.map(n => ({
    id: String(n.id),
    type: 'flowNode',
    position: { x: 0, y: 0 },
    data: { label: String(n.label ?? n.id ?? ''), kind: String(n.kind ?? 'screen') },
  }));

  const edges: Edge[] = rawEdges.map((e, i) => {
    const kind = String(e.kind ?? 'primary');
    const style = EDGE_STYLES[kind] ?? EDGE_STYLES.primary;
    return {
      id: `e${i}-${e.from}-${e.to}`,
      source: String(e.from),
      target: String(e.to),
      label: e.label ? String(e.label) : undefined,
      data: { kind },
      style: { stroke: style.stroke, strokeWidth: 1.5, strokeDasharray: style.dashed ? '5 4' : undefined },
      labelStyle: { fill: '#c9c7c2', fontSize: 10.5 },
      labelBgStyle: { fill: '#201f1b', fillOpacity: 0.9 },
      markerEnd: { type: MarkerType.ArrowClosed, color: style.stroke, width: 16, height: 16 },
    };
  });

  return { nodes, edges };
}

// Serialize an edited flow graph back into stored shape. Node/edge *kinds* are
// preserved from data; positions are discarded (presentation, not data).
export function graphToFlow(nodes: Node[], edges: Edge[], base: any): any {
  return {
    ...base,
    nodes: nodes.map(n => ({
      id: n.id,
      kind: (n.data?.kind as string) ?? 'screen',
      label: (n.data?.label as string) ?? '',
    })),
    edges: edges.map(e => ({
      from: e.source,
      to: e.target,
      label: typeof e.label === 'string' ? e.label : '',
      kind: (e.data?.kind as string) ?? 'primary',
    })),
  };
}

// ── ia_decision ──────────────────────────────────────────────────────────────
// Stored: { name, description, navigation:[{id,label,children:[...]}], rationale }

export function iaToGraph(content: any): { nodes: Node[]; edges: Edge[] } {
  const c = content || {};
  const nav: any[] = Array.isArray(c.navigation) ? c.navigation : [];

  const nodes: Node[] = [];
  const edges: Edge[] = [];

  const walk = (entries: any[], parentId: string | null) => {
    for (const entry of entries) {
      if (!entry || entry.id == null) continue;
      const id = String(entry.id);
      const children: any[] = Array.isArray(entry.children) ? entry.children : [];
      nodes.push({
        id,
        type: 'iaNode',
        position: { x: 0, y: 0 },
        data: { label: String(entry.label ?? id), isSection: children.length > 0 },
      });
      if (parentId) {
        edges.push({
          id: `e-${parentId}-${id}`,
          source: parentId,
          target: id,
          style: { stroke: '#6f6d66', strokeWidth: 1.5 },
          markerEnd: { type: MarkerType.ArrowClosed, color: '#6f6d66', width: 14, height: 14 },
        });
      }
      if (children.length > 0) walk(children, id);
    }
  };
  walk(nav, null);

  return { nodes, edges };
}

// Serialize an edited IA graph (a parent→child forest) back into the stored
// recursive navigation tree. Edges define parenthood; roots are nodes with no
// incoming edge. Guards against cycles so a bad edit can't infinite-loop.
export function graphToIa(nodes: Node[], edges: Edge[], base: any): any {
  const childrenOf = new Map<string, string[]>();
  const hasParent = new Set<string>();
  for (const e of edges) {
    if (!childrenOf.has(e.source)) childrenOf.set(e.source, []);
    childrenOf.get(e.source)!.push(e.target);
    hasParent.add(e.target);
  }
  const labelOf = new Map(nodes.map(n => [n.id, (n.data?.label as string) ?? n.id]));

  const build = (id: string, seen: Set<string>): any => {
    const kids = seen.has(id) ? [] : (childrenOf.get(id) ?? []);
    const nextSeen = new Set(seen).add(id);
    return {
      id,
      label: labelOf.get(id) ?? id,
      children: kids.map(k => build(k, nextSeen)),
    };
  };

  const roots = nodes.filter(n => !hasParent.has(n.id)).map(n => build(n.id, new Set()));
  return { ...base, navigation: roots };
}
