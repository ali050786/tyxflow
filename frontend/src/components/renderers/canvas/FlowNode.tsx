/**
 * A user_flow node as a React component (React Flow renders node types as
 * components). Styled by `kind` so a screen reads differently from a
 * decision, system step, or terminal — the visual distinction §5 calls for.
 *
 * Edit-aware: when `data.editable` is set, the label becomes an inline
 * contentEditable that commits via `data.onLabelChange(id, text)`.
 */

import { Handle, Position } from '@xyflow/react';
import type { NodeProps } from '@xyflow/react';
import { useRef } from 'react';

const KIND_STYLES: Record<string, { ring: string; bg: string; dot: string; tag: string }> = {
  start:    { ring: 'border-emerald-400/40', bg: 'bg-emerald-400/[0.07]', dot: 'bg-emerald-400', tag: 'text-emerald-300' },
  screen:   { ring: 'border-white/12',       bg: 'bg-ink-850',            dot: 'bg-neutral-400', tag: 'text-neutral-400' },
  decision: { ring: 'border-amber-400/40',   bg: 'bg-amber-400/[0.07]',   dot: 'bg-amber-400',   tag: 'text-amber-300' },
  system:   { ring: 'border-sky-400/40',     bg: 'bg-sky-400/[0.07]',     dot: 'bg-sky-400',     tag: 'text-sky-300' },
  end:      { ring: 'border-red-400/35',     bg: 'bg-red-400/[0.06]',     dot: 'bg-red-400',     tag: 'text-red-300' },
};

interface FlowNodeData {
  label: string;
  kind: string;
  editable?: boolean;
  onLabelChange?: (id: string, label: string) => void;
}

export function FlowNode({ id, data, selected }: NodeProps) {
  const d = data as unknown as FlowNodeData;
  const style = KIND_STYLES[d.kind] ?? KIND_STYLES.screen;
  const ref = useRef<HTMLDivElement>(null);

  const commit = () => {
    const text = ref.current?.textContent?.trim() ?? '';
    if (d.onLabelChange && text && text !== d.label) d.onLabelChange(id, text);
  };

  return (
    <div
      className={`rounded-lg border ${style.ring} ${style.bg} px-3 py-2 min-w-[140px] max-w-[220px] shadow-sm transition-shadow ${
        selected ? 'ring-2 ring-accent-500/50' : ''
      }`}
    >
      <Handle type="target" position={Position.Top} className="!bg-neutral-500 !w-1.5 !h-1.5 !border-0" />
      <div className="flex items-center gap-1.5 mb-1">
        <span className={`w-1.5 h-1.5 rounded-full ${style.dot}`} />
        <span className={`text-[9px] font-semibold uppercase tracking-wider ${style.tag}`}>{d.kind}</span>
      </div>
      <div
        ref={ref}
        contentEditable={d.editable || undefined}
        suppressContentEditableWarning
        onBlur={commit}
        onKeyDown={e => {
          if (e.key === 'Enter') { e.preventDefault(); (e.target as HTMLElement).blur(); }
        }}
        className={`text-[12px] leading-snug text-neutral-100 outline-none ${
          d.editable ? 'cursor-text focus:bg-white/[0.04] rounded px-0.5 -mx-0.5' : ''
        }`}
      >
        {d.label}
      </div>
      <Handle type="source" position={Position.Bottom} className="!bg-neutral-500 !w-1.5 !h-1.5 !border-0" />
    </div>
  );
}
