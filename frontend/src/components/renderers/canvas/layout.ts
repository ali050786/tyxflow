/**
 * Deterministic graph layout via dagre (Artifact Display §5): React Flow
 * needs node positions; we compute them at render time from the graph rather
 * than storing x/y — positions are presentation, never part of the layer-1
 * JSON. One shared layout pass serves both the free-form user_flow and the
 * strict-tree ia_decision, differing only by direction/spacing.
 */

import Dagre from '@dagrejs/dagre';
import type { Node, Edge } from '@xyflow/react';

export interface LayoutOptions {
  rankdir?: 'TB' | 'LR';
  nodeWidth?: number;
  nodeHeight?: number;
  ranksep?: number;
  nodesep?: number;
}

export function layoutGraph(
  nodes: Node[],
  edges: Edge[],
  opts: LayoutOptions = {},
): Node[] {
  const {
    rankdir = 'TB',
    nodeWidth = 190,
    nodeHeight = 56,
    ranksep = 70,
    nodesep = 42,
  } = opts;

  const g = new Dagre.graphlib.Graph().setDefaultEdgeLabel(() => ({}));
  g.setGraph({ rankdir, ranksep, nodesep, marginx: 12, marginy: 12 });

  for (const node of nodes) {
    // A node may carry its own measured size later; fall back to the default.
    g.setNode(node.id, {
      width: (node.width as number) || nodeWidth,
      height: (node.height as number) || nodeHeight,
    });
  }
  for (const edge of edges) {
    g.setEdge(edge.source, edge.target);
  }

  Dagre.layout(g);

  return nodes.map(node => {
    const pos = g.node(node.id);
    const w = (node.width as number) || nodeWidth;
    const h = (node.height as number) || nodeHeight;
    // dagre centers nodes; React Flow positions from the top-left corner.
    return {
      ...node,
      position: pos
        ? { x: pos.x - w / 2, y: pos.y - h / 2 }
        : { x: 0, y: 0 },
    };
  });
}
