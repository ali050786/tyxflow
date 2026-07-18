/**
 * ia_decision renderer (Artifact Display §4: canvas graph, React Flow, tree
 * layout). Same shared canvas as user_flow (§5) — differs only in adapter
 * (navigation tree → parent/child graph), node styling (section vs leaf),
 * and that its serializer rebuilds the recursive navigation tree. Editable:
 * a committed edit writes a new human-attributed version.
 */

import { useMemo } from 'react';
import type { Node, Edge } from '@xyflow/react';
import type { RendererProps } from './types';
import { CanvasArtifact } from './canvas/CanvasArtifact';
import { IANode } from './canvas/IANode';
import { iaToGraph, graphToIa } from './canvas/adapters';
import { layoutGraph } from './canvas/layout';
import { postArtifactEdit } from '../../api';

const NODE_TYPES = { iaNode: IANode };

export function IACanvas({ content, rowId, onEdited }: RendererProps) {
  const laid = useMemo(() => {
    const { nodes, edges } = iaToGraph(content);
    // Tighter vertical ranks read better for a strict hierarchy.
    return { nodes: layoutGraph(nodes, edges, { rankdir: 'TB', ranksep: 56, nodesep: 30 }), edges };
  }, [content]);

  const onSave = async (nodes: Node[], edges: Edge[]) => {
    if (!rowId) throw new Error('missing row id');
    await postArtifactEdit(rowId, graphToIa(nodes, edges, content), 'Canvas edit');
    onEdited?.();
  };

  return (
    <CanvasArtifact
      key={rowId}
      initialNodes={laid.nodes}
      initialEdges={laid.edges}
      nodeTypes={NODE_TYPES}
      newNodeData={{ isSection: false }}
      editable={!!rowId}
      onSave={onSave}
    />
  );
}
