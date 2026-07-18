/**
 * An ia_decision navigation node. Differentiated by role: a section (has
 * children) reads heavier than a leaf page. Same edit-aware inline label as
 * FlowNode.
 */

import { Handle, Position } from '@xyflow/react';
import type { NodeProps } from '@xyflow/react';
import { useRef } from 'react';
import { Folder, FileText } from 'lucide-react';

interface IANodeData {
  label: string;
  isSection: boolean;
  editable?: boolean;
  onLabelChange?: (id: string, label: string) => void;
}

export function IANode({ id, data, selected }: NodeProps) {
  const d = data as unknown as IANodeData;
  const ref = useRef<HTMLDivElement>(null);
  const Icon = d.isSection ? Folder : FileText;

  const commit = () => {
    const text = ref.current?.textContent?.trim() ?? '';
    if (d.onLabelChange && text && text !== d.label) d.onLabelChange(id, text);
  };

  return (
    <div
      className={`rounded-lg border px-3 py-2 min-w-[130px] max-w-[210px] shadow-sm flex items-center gap-2 ${
        d.isSection
          ? 'border-accent-500/30 bg-accent-500/[0.07]'
          : 'border-white/12 bg-ink-850'
      } ${selected ? 'ring-2 ring-accent-500/50' : ''}`}
    >
      <Handle type="target" position={Position.Top} className="!bg-neutral-500 !w-1.5 !h-1.5 !border-0" />
      <Icon size={13} className={d.isSection ? 'text-accent-300 flex-shrink-0' : 'text-neutral-500 flex-shrink-0'} />
      <div
        ref={ref}
        contentEditable={d.editable || undefined}
        suppressContentEditableWarning
        onBlur={commit}
        onKeyDown={e => {
          if (e.key === 'Enter') { e.preventDefault(); (e.target as HTMLElement).blur(); }
        }}
        className={`text-[12px] leading-snug ${d.isSection ? 'text-neutral-100 font-medium' : 'text-neutral-200'} outline-none ${
          d.editable ? 'cursor-text focus:bg-white/[0.04] rounded px-0.5 -mx-0.5' : ''
        }`}
      >
        {d.label}
      </div>
      <Handle type="source" position={Position.Bottom} className="!bg-neutral-500 !w-1.5 !h-1.5 !border-0" />
    </div>
  );
}
