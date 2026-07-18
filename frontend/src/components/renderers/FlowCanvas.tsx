/**
 * user_flow renderer (Artifact Display §4: canvas graph, React Flow). Adapts
 * the stored nodes/edges graph, lays it out top-down with dagre, and renders
 * it on the shared canvas. Editable: a committed edit serializes back to the
 * exact nodes/edges shape and writes a new human-attributed version (§5).
 */

import { useMemo } from 'react';
import type { Node, Edge } from '@xyflow/react';
import type { RendererProps } from './types';
import { CanvasArtifact } from './canvas/CanvasArtifact';
import { FlowNode } from './canvas/FlowNode';
import { flowToGraph, graphToFlow } from './canvas/adapters';
import { layoutGraph } from './canvas/layout';
import { postArtifactEdit } from '../../api';

const NODE_TYPES = { flowNode: FlowNode };

export function FlowCanvas({ content, rowId, onEdited }: RendererProps) {
  const laid = useMemo(() => {
    const { nodes, edges } = flowToGraph(content);
    return { nodes: layoutGraph(nodes, edges, { rankdir: 'TB' }), edges };
  }, [content]);

  const onSave = async (nodes: Node[], edges: Edge[]) => {
    if (!rowId) throw new Error('missing row id');
    await postArtifactEdit(rowId, graphToFlow(nodes, edges, content), 'Canvas edit');
    onEdited?.();
  };

  return (
    <CanvasArtifact
      key={rowId}
      initialNodes={laid.nodes}
      initialEdges={laid.edges}
      nodeTypes={NODE_TYPES}
      newNodeData={{ kind: 'screen' }}
      editable={!!rowId}
      onSave={onSave}
    />
  );
}
