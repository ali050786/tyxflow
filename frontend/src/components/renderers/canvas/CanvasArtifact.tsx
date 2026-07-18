/**
 * Shared canvas artifact (Artifact Display §5: "one shared canvas component,
 * not two"). Both user_flow and ia_decision render through this; they differ
 * only in the node types and the layout direction passed in, plus the
 * serializer their parent hands to `onSave`.
 *
 * Interaction model (§5): pan/zoom always; when `editable`, nodes can be
 * dragged, renamed inline, added, deleted, and rewired. Dragging is *layout
 * only* and never marks the graph dirty — positions are presentation, not
 * data, so they are not part of a saved version. A structural edit (label,
 * add/remove node or edge) enables an explicit "Save version" action that
 * commits a new human-attributed version via `onSave`.
 */

import { useCallback, useMemo, useState } from 'react';
import {
  ReactFlow,
  Background,
  Controls,
  addEdge,
  useNodesState,
  useEdgesState,
  MarkerType,
  type Node,
  type Edge,
  type Connection,
  type NodeTypes,
  type NodeChange,
  type EdgeChange,
} from '@xyflow/react';
import '@xyflow/react/dist/style.css';
import { Check, Plus, Save } from 'lucide-react';

interface CanvasArtifactProps {
  initialNodes: Node[];
  initialEdges: Edge[];
  nodeTypes: NodeTypes;
  /** Kind assigned to a node created via "+ Node" (flow: 'screen'; IA: leaf). */
  newNodeData: Record<string, unknown>;
  editable?: boolean;
  /** Commit the current graph as a new version. Parent serializes + calls API. */
  onSave?: (nodes: Node[], edges: Edge[]) => Promise<void>;
  height?: number;
}

let nodeSeq = 0;

export function CanvasArtifact({
  initialNodes, initialEdges, nodeTypes, newNodeData, editable = false, onSave, height = 520,
}: CanvasArtifactProps) {
  const [nodes, setNodes, onNodesChange] = useNodesState(initialNodes);
  const [edges, setEdges, onEdgesChange] = useEdgesState(initialEdges);
  const [dirty, setDirty] = useState(false);
  const [saving, setSaving] = useState(false);
  const [saved, setSaved] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const markDirty = useCallback(() => { setDirty(true); setSaved(false); setError(null); }, []);

  // Inline rename commits here → update node data, flag a savable change.
  const onLabelChange = useCallback((id: string, label: string) => {
    setNodes(ns => ns.map(n => (n.id === id ? { ...n, data: { ...n.data, label } } : n)));
    markDirty();
  }, [setNodes, markDirty]);

  // Inject the edit affordances into every node's data at render time, so the
  // stored node data stays clean (no callbacks leak into serialization).
  const renderNodes = useMemo(
    () => nodes.map(n => ({ ...n, data: { ...n.data, editable, onLabelChange } })),
    [nodes, editable, onLabelChange],
  );

  // Position/select/dimension changes are layout-only and must NOT dirty the
  // graph (positions aren't saved). Only removals count as structural.
  const handleNodesChange = useCallback((changes: NodeChange[]) => {
    onNodesChange(changes);
    if (editable && changes.some(c => c.type === 'remove')) markDirty();
  }, [onNodesChange, editable, markDirty]);

  const handleEdgesChange = useCallback((changes: EdgeChange[]) => {
    onEdgesChange(changes);
    if (editable && changes.some(c => c.type === 'remove')) markDirty();
  }, [onEdgesChange, editable, markDirty]);

  const onConnect = useCallback((c: Connection) => {
    setEdges(es => addEdge({
      ...c,
      style: { stroke: '#d97757', strokeWidth: 1.5 },
      markerEnd: { type: MarkerType.ArrowClosed, color: '#d97757', width: 16, height: 16 },
    }, es));
    markDirty();
  }, [setEdges, markDirty]);

  const addNode = useCallback(() => {
    const id = `node_${Date.now().toString(36)}_${nodeSeq++}`;
    setNodes(ns => [...ns, {
      id,
      type: (initialNodes[0]?.type) ?? 'flowNode',
      position: { x: 60, y: 60 },
      data: { ...newNodeData, label: 'New node' },
    }]);
    markDirty();
  }, [setNodes, newNodeData, initialNodes, markDirty]);

  const handleSave = useCallback(async () => {
    if (!onSave) return;
    setSaving(true);
    setError(null);
    try {
      await onSave(nodes, edges);
      setDirty(false);
      setSaved(true);
    } catch (e: any) {
      setError(e?.message || 'Save failed');
    } finally {
      setSaving(false);
    }
  }, [onSave, nodes, edges]);

  return (
    <div className="rounded-xl border border-white/8 overflow-hidden bg-ink-950">
      {editable && (
        <div className="flex items-center gap-2 px-3 py-2 border-b border-white/8 bg-ink-900">
          <button
            onClick={addNode}
            className="flex items-center gap-1 px-2 py-1 rounded-md border border-white/10 hover:border-white/25 hover:bg-white/5 text-neutral-300 text-[11.5px] font-medium transition-colors"
          >
            <Plus size={12} /> Node
          </button>
          <span className="text-[11px] text-neutral-600">
            Double-click a label to rename · drag to connect · Backspace to delete
          </span>
          <div className="flex-1" />
          {error && <span className="text-[11px] text-red-300">{error}</span>}
          {saved && !dirty && (
            <span className="flex items-center gap-1 text-[11px] text-emerald-300">
              <Check size={12} /> Saved as new version
            </span>
          )}
          <button
            onClick={handleSave}
            disabled={!dirty || saving}
            className="flex items-center gap-1.5 px-3 py-1 rounded-md bg-accent-500 hover:bg-accent-400 text-white text-[11.5px] font-medium transition-colors disabled:opacity-40 disabled:cursor-not-allowed"
          >
            <Save size={12} /> {saving ? 'Saving…' : 'Save version'}
          </button>
        </div>
      )}
      <div style={{ height }}>
        <ReactFlow
          nodes={renderNodes}
          edges={edges}
          nodeTypes={nodeTypes}
          onNodesChange={handleNodesChange}
          onEdgesChange={handleEdgesChange}
          onConnect={editable ? onConnect : undefined}
          nodesConnectable={editable}
          nodesDraggable={editable}
          elementsSelectable
          fitView
          fitViewOptions={{ padding: 0.2 }}
          minZoom={0.2}
          maxZoom={1.75}
          proOptions={{ hideAttribution: true }}
          colorMode="dark"
        >
          <Background color="#3a3934" gap={18} size={1} />
          <Controls showInteractive={false} className="!bg-ink-900 !border-white/10" />
        </ReactFlow>
      </div>
    </div>
  );
}
