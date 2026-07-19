/**
 * Crafted-HTML renderer (requirement: ai-crafted-html-rendering §6).
 *
 * For persona / user_story / wireframe the render (layer 2) is model-authored
 * HTML/Tailwind stored on the artifact (`rendered_html`), not a deterministic
 * template. The app's own Tailwind JIT can't style arbitrary runtime classes,
 * so the render is displayed inside a **sandboxed iframe** carrying its own
 * Tailwind runtime; the stored HTML already bakes in its `:root` design tokens
 * (`css_root_block` on the backend), so it is fully self-contained.
 *
 * Isolation: `sandbox="allow-scripts"` WITHOUT `allow-same-origin` — the frame
 * runs the Tailwind runtime and our height reporter but is an opaque origin
 * with no access to the parent (cookies, DOM, storage). The model's HTML is
 * inserted as srcdoc text and can never reach the host page even if it smuggled
 * a script past the backend lint.
 *
 * Graceful fallback: when `rendered_html` is absent (older rows, or a render
 * the backend skipped), it renders the deterministic `Fallback` view over the
 * unchanged layer-1 JSON, so the workspace never shows an empty panel.
 */

import { useEffect, useRef, useState, type FC } from 'react';
import type { RendererProps } from './types';

// Loaded inside the sandboxed frame (opaque origin) to compile the arbitrary
// Tailwind classes the model authored. Kept as a constant so the srcdoc is
// identical across renders except for the artifact body.
const TAILWIND_RUNTIME = 'https://cdn.tailwindcss.com';

function buildSrcDoc(html: string): string {
  // The height reporter is OUR script (trusted), not the model's — it posts the
  // document height up so the parent can size the frame with no scrollbars.
  return `<!doctype html>
<html>
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width, initial-scale=1" />
<script src="${TAILWIND_RUNTIME}"></script>
<style>
  html, body { margin: 0; background: transparent; }
  body { color-scheme: dark; }
</style>
</head>
<body>
${html}
<script>
  (function reportHeight() {
    var send = function () {
      var h = document.documentElement.scrollHeight || document.body.scrollHeight;
      parent.postMessage({ __tyxflowRender: true, height: h }, '*');
    };
    // Report after Tailwind runtime has a chance to apply styles, and on resize.
    window.addEventListener('load', function () { send(); setTimeout(send, 60); setTimeout(send, 250); });
    if (window.ResizeObserver) new ResizeObserver(send).observe(document.body);
  })();
</script>
</body>
</html>`;
}

interface CraftedHtmlProps extends RendererProps {
  /** Deterministic view over layer-1 JSON, shown when no render exists. */
  Fallback?: FC<RendererProps>;
}

export function CraftedHtml({ renderedHtml, Fallback, ...rest }: CraftedHtmlProps) {
  const frameRef = useRef<HTMLIFrameElement | null>(null);
  const [height, setHeight] = useState(240);

  useEffect(() => {
    function onMessage(e: MessageEvent) {
      // No same-origin, so match the frame by its window proxy and our marker.
      if (e.source !== frameRef.current?.contentWindow) return;
      const data = e.data;
      if (data && data.__tyxflowRender && typeof data.height === 'number') {
        // Small buffer avoids a 1px inner scrollbar from sub-pixel rounding.
        setHeight(Math.ceil(data.height) + 4);
      }
    }
    window.addEventListener('message', onMessage);
    return () => window.removeEventListener('message', onMessage);
  }, []);

  if (!renderedHtml) {
    if (Fallback) return <Fallback {...rest} />;
    return (
      <p className="text-[12.5px] text-neutral-600">
        No HTML render available for this artifact. Switch to the JSON view to
        inspect its content.
      </p>
    );
  }

  return (
    <iframe
      ref={frameRef}
      title="Artifact render"
      // allow-scripts runs the Tailwind runtime + our height reporter; the
      // absence of allow-same-origin keeps the frame fully isolated.
      sandbox="allow-scripts"
      srcDoc={buildSrcDoc(renderedHtml)}
      className="w-full rounded-xl border border-white/8 bg-ink-900"
      style={{ height, display: 'block' }}
    />
  );
}

/** Wrap a deterministic renderer so it displays the crafted HTML when present
 *  and falls back to itself otherwise — used to build registry entries. */
export const withCraftedHtml =
  (Fallback?: FC<RendererProps>): FC<RendererProps> =>
  (props) =>
    <CraftedHtml {...props} Fallback={Fallback} />;
