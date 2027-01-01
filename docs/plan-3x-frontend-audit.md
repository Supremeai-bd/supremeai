# Plan 3.x Frontend Audit — 2026-12-29

Evidence-backed status of the plan's 3.x frontend items (3.0 install,
3.1 rendering, 3.2 virtualization/lazy, 3.3 accessibility). Checked against
the live tree at `d977db3` + this PR's touch-target/live-region slice.
No installs were made: every item is either already present, already
implemented with an existing stack, or honestly deferred pending measured
evidence.

## 3.0 Install — blocked on lockfile (#2708 #9)

`public-mirror` has no committed lockfile (`npm ci` impossible), so no new
dependency can be pinned reproducibly. This is the same root cause as
#2708 item 9. Until a lockfile is committed, dependency-adding frontend
work stays out; the items below therefore use only what is already
installed.

## 3.1 Markdown / KaTeX / Mermaid / shiki / GFM — already present

- **Markdown**: `ChatMessageItem.tsx` runs a unified/remark/rehype pipeline
  via `getOrCreateMarkdownProcessor` (`.use(...)` chain), with
  `normalizeAssistantMarkdownLinks`, `renderMathFormulasInMarkdown`,
  `extractMermaidBlocksFromMarkdown`, `extractInlineChartsFromMarkdown`.
  Not `react-markdown`, but equivalent-in-spirit and already wired.
- **KaTeX**: `renderMathFormulasInMarkdown` is the existing math lane.
- **Mermaid**: extracted blocks render through the existing mermaid path.
- **Code highlighting**: `@codemirror/language-data` (see 3.2), not shiki.
  Editor-only syntax highlighting does not need a second highlighter
  injected into chat rendering; that migration is a separate, measured
  decision (bundle + first-paint cost).

Verdict: functionally present via the unified pipeline; a react-markdown
migration would be churn without a measured defect. **No change.**

## 3.2 Virtualization + lazy language loading

- **Lazy languages (already done)**: `WorkspaceSourceEditor.tsx` loads only
  the active language: `languages.find(...)` → `description.load()` (the
  `@codemirror/language-data` entry lazily imports its `@codemirror/lang-*`
  chunk). Language switches cancel stale loads (`cancelled` flag). Only the
  languages actually opened are downloaded. ✅
- **Virtualized chat list (deferred, honestly)**: `ChatThread` renders
  `filteredMessages` directly. No measured lag evidence exists, and
  `@tanstack/react-virtual` is not installed (3.0 lockfile block). Adding
  windowing to a streaming chat has real risks (measureElement churn,
  scroll-to-bottom anchoring, `role="log"` semantics). Criterion to revisit:
  profile a ≥500-message thread; if scroll/typing lag is measured, adopt
  windowing with those semantics preserved.

## 3.3 Accessibility

Already shipped before this PR:

- **Shared `Dialog`** (`components/ui/Dialog.tsx`): `role="dialog"`,
  `aria-modal`, `aria-labelledby`/`aria-label` fallback, focus trap +
  initial focus, Escape-to-close, overlay click-to-close — all asserted in
  `primitives.test.tsx`.
- **Focus-visible**: global `:focus-visible` outline (accent color,
  forced-colors `Highlight` fallback) in `index.css`.
- **44px-ish targets partially**: `IconButton`/`Button` sizes are dense by
  design for mouse (24px WCAG 2.5.8 AA floor was the locked contract).

This PR adds the remaining pieces:

- **Touch targets (WCAG 2.5.8 AAA / 44px)**: `Button`/`IconButton` sizes now
  carry `pointer-coarse:min-h-11` / `pointer-coarse:size-11` — 44px on
  touch pointers, dense on mouse. Tested via class assertion in
  `primitives.test.tsx`.
- **Chat live region (WCAG 4.1.3)**: the `ChatThread` messages viewport is
  now `role="log" aria-live="polite" aria-label="Chat messages"` so new
  assistant messages are announced by screen readers without focus theft.

Not done (needs measured/user evidence, not speculation): full
`useDialogFocusTrap` adoption audit across every modal (the shared
primitive + hook exist and consumers are migrating; remaining hand-rolled
dialogs are tracked per-component), and a screen-reader pass (NVDA/VoiceOver)
which cannot be run from this sandbox.

## Verification

- `primitives.test.tsx` 13 passed (incl. pointer-coarse assertion).
- `ChatThread.test.tsx` + `ChatMessageItem.test.tsx` 6 passed.
- `tsc --noEmit` clean.
