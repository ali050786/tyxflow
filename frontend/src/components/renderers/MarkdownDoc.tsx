/**
 * Shared Markdown document renderer. Consumes a Markdown string (produced
 * deterministically from layer-1 JSON in toMarkdown.ts) and renders it with
 * react-markdown + remark-gfm, styled for the workspace's warm-dark theme.
 *
 * There is no Tailwind typography plugin in this project, so element styling
 * is mapped explicitly via the `components` prop rather than a `prose` class.
 * Read-only in v1 (§6 Q4).
 */

import ReactMarkdown from 'react-markdown';
import remarkGfm from 'remark-gfm';
import type { Components } from 'react-markdown';

const components: Components = {
  h1: ({ children }) => (
    <h1 className="text-[17px] font-semibold text-neutral-100 mt-0 mb-3">{children}</h1>
  ),
  h2: ({ children }) => (
    <h2 className="text-[13px] font-semibold uppercase tracking-wider text-accent-300 mt-5 mb-2 pb-1 border-b border-white/8">
      {children}
    </h2>
  ),
  h3: ({ children }) => (
    <h3 className="text-[13.5px] font-semibold text-neutral-100 mt-3.5 mb-1.5">{children}</h3>
  ),
  p: ({ children }) => (
    <p className="text-[13px] leading-relaxed text-neutral-300 my-1.5">{children}</p>
  ),
  ul: ({ children }) => <ul className="my-1.5 space-y-1 pl-1">{children}</ul>,
  ol: ({ children }) => <ol className="my-1.5 space-y-1 pl-5 list-decimal">{children}</ol>,
  li: ({ children }) => (
    <li className="text-[13px] leading-relaxed text-neutral-300 flex gap-2 [&>ul]:w-full [&>ul]:mt-1">
      <span className="text-neutral-600 flex-shrink-0 select-none">•</span>
      <span className="min-w-0">{children}</span>
    </li>
  ),
  blockquote: ({ children }) => (
    <blockquote className="my-2.5 rounded-lg bg-ink-900 border-l-2 border-accent-500/60 px-3.5 py-2 text-[13px] leading-relaxed text-neutral-200 [&>p]:my-0">
      {children}
    </blockquote>
  ),
  strong: ({ children }) => <strong className="font-semibold text-neutral-100">{children}</strong>,
  em: ({ children }) => <em className="text-neutral-400 not-italic">{children}</em>,
  code: ({ children }) => (
    <code className="px-1 py-0.5 rounded bg-white/[0.06] border border-white/8 text-accent-300/90 text-[11.5px] font-mono">
      {children}
    </code>
  ),
  a: ({ children, href }) => (
    <a href={href} className="text-accent-300 underline underline-offset-2 hover:text-accent-200">
      {children}
    </a>
  ),
  table: ({ children }) => (
    <div className="my-2.5 overflow-x-auto rounded-lg border border-white/8">
      <table className="w-full text-[12.5px] border-collapse">{children}</table>
    </div>
  ),
  th: ({ children }) => (
    <th className="text-left font-semibold text-neutral-200 px-3 py-1.5 border-b border-white/8 bg-white/[0.03]">
      {children}
    </th>
  ),
  td: ({ children }) => (
    <td className="text-neutral-300 px-3 py-1.5 border-b border-white/5 align-top">{children}</td>
  ),
  hr: () => <hr className="my-4 border-white/8" />,
};

export function MarkdownDoc({ markdown }: { markdown: string }) {
  return (
    <div className="max-w-3xl">
      <ReactMarkdown remarkPlugins={[remarkGfm]} components={components}>
        {markdown}
      </ReactMarkdown>
    </div>
  );
}
