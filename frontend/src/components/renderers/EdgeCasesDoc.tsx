/**
 * Edge case renderer (Artifact Display §4: Markdown document). Transforms
 * the stored edge_case JSON to Markdown (grouped by category) and renders
 * it read-only.
 */

import { useMemo } from 'react';
import type { RendererProps } from './types';
import { MarkdownDoc } from './MarkdownDoc';
import { edgeCasesToMarkdown } from './toMarkdown';

export function EdgeCasesDoc({ content }: RendererProps) {
  const markdown = useMemo(() => edgeCasesToMarkdown(content), [content]);
  return <MarkdownDoc markdown={markdown} />;
}
