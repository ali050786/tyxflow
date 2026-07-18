/**
 * Impact analysis renderer (Artifact Display §4: Markdown document).
 * Transforms the stored impact_analysis diff/audit record to a changelog-
 * style Markdown report and renders it read-only.
 */

import { useMemo } from 'react';
import type { RendererProps } from './types';
import { MarkdownDoc } from './MarkdownDoc';
import { impactAnalysisToMarkdown } from './toMarkdown';

export function ImpactAnalysisDoc({ content }: RendererProps) {
  const markdown = useMemo(() => impactAnalysisToMarkdown(content), [content]);
  return <MarkdownDoc markdown={markdown} />;
}
