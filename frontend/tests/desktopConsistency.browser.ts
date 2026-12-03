// UI1 desktop reading consistency assertions.
// Loaded through Vite in a real browser: import('/tests/desktopConsistency.browser.ts').
// The caller supplies the full-app route and the isolated /api/ fixture; this file
// only reads the rendered DOM. It is never part of the production build.
//
// Coverage: UI1-01..UI1-09 and UI1-12 (computed styles, contrast, target size,
// code newline preservation, focus ring, rail/drawer, embedded/non-embedded).
// UI1-10/11 are covered by the seven Node tests, existing browser suites, build,
// request snapshots and the scope audit in the evidence directory.

type Rgb = [number, number, number]

interface CheckLog {
  label: string
  ok: true
  detail?: Record<string, unknown>
}

const checks: CheckLog[] = []

function round(value: number) {
  return Math.round(value * 100) / 100
}

function fail(message: string): never {
  throw new Error('UI1 assertion failed: ' + message)
}

function check(value: unknown, message: string): asserts value {
  if (!value) fail(message)
}

function equal(actual: unknown, expected: unknown, message: string) {
  if (JSON.stringify(actual) !== JSON.stringify(expected)) {
    fail(message + ': ' + JSON.stringify({ actual, expected }))
  }
}

function pass(label: string, detail?: Record<string, unknown>) {
  checks.push({ label, ok: true, ...(detail ? { detail } : {}) })
}

function element<T extends Element = HTMLElement>(selector: string): T {
  const found = document.querySelector<T>(selector)
  if (!found) fail('missing element: ' + selector)
  return found
}

function elements<T extends Element = HTMLElement>(selector: string): T[] {
  return [...document.querySelectorAll<T>(selector)]
}

function styleOf(selector: string) {
  return getComputedStyle(element(selector))
}

function parseColor(value: string): { rgb: Rgb; alpha: number } | null {
  const match = value.match(/rgba?\(\s*([\d.]+)[,\s]+([\d.]+)[,\s]+([\d.]+)(?:[,\s/]+([\d.]+))?\s*\)/)
  if (!match) return null
  return {
    rgb: [Number(match[1]), Number(match[2]), Number(match[3])],
    alpha: match[4] === undefined ? 1 : Number(match[4]),
  }
}

function effectiveBackground(target: Element): Rgb {
  let node: Element | null = target
  while (node) {
    const color = parseColor(getComputedStyle(node).backgroundColor)
    if (color && color.alpha >= 0.999) return color.rgb
    node = node.parentElement
  }
  return [255, 255, 255]
}

function luminance(rgb: Rgb) {
  const channel = (value: number) => {
    const v = value / 255
    return v <= 0.04045 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4
  }
  return 0.2126 * channel(rgb[0]) + 0.7152 * channel(rgb[1]) + 0.0722 * channel(rgb[2])
}

function contrast(target: Element): number {
  const foreground = parseColor(getComputedStyle(target).color)
  if (!foreground) fail('unparseable color: ' + getComputedStyle(target).color)
  const a = luminance(foreground.rgb), b = luminance(effectiveBackground(target))
  return (Math.max(a, b) + 0.05) / (Math.min(a, b) + 0.05)
}

function assertFont(selector: string, size: number, lineHeight: number | null, color: string, label: string) {
  const style = styleOf(selector)
  equal(style.fontSize, size + 'px', label + ' font-size')
  if (lineHeight !== null) equal(style.lineHeight, lineHeight + 'px', label + ' line-height')
  equal(style.color, color, label + ' color')
  pass(label, { fontSize: style.fontSize, lineHeight: style.lineHeight, color: style.color })
}

function assertMuted(selector: string, label: string, expectedColor = 'rgb(82, 110, 91)') {
  const node = element(selector)
  const style = getComputedStyle(node)
  check(parseFloat(style.fontSize) >= 11.99, label + ' must be >=12px, got ' + style.fontSize)
  equal(style.color, expectedColor, label + ' color')
  const ratio = contrast(node)
  check(ratio >= 4.5, label + ' contrast must be >=4.5, got ' + round(ratio))
  pass(label, { fontSize: style.fontSize, color: style.color, contrast: round(ratio) })
}

function assertNoDocumentOverflow(label: string) {
  const scrollWidth = document.documentElement.scrollWidth
  check(scrollWidth <= window.innerWidth + 1, label + ': document scrollWidth ' + scrollWidth + ' > innerWidth ' + window.innerWidth)
  pass(label, { scrollWidth, innerWidth: window.innerWidth })
}

function assertCitationButton(button: HTMLElement, label: string) {
  const style = getComputedStyle(button), rect = button.getBoundingClientRect()
  check(Math.round(rect.width) >= 28, label + ': width ' + round(rect.width) + ' < 28')
  check(Math.round(rect.height) >= 24, label + ': height ' + round(rect.height) + ' < 24')
  equal(style.fontSize, '12px', label + ' font-size')
  pass(label, {
    width: round(rect.width), height: round(rect.height),
    fontSize: style.fontSize, color: style.color, backgroundColor: style.backgroundColor,
  })
}

async function waitFor(predicate: () => unknown, label: string, timeout = 6000) {
  const started = performance.now()
  while (performance.now() - started < timeout) {
    if (predicate()) return
    await new Promise(resolve => setTimeout(resolve, 50))
  }
  fail('timeout waiting for ' + label)
}

const WIDE_AUDIT_REFERENCE = 'EU-2026-1542-' + '0'.repeat(160)
const EXPECTED_CODE = [
  '{',
  '  "battery_id": "EU-2026-1542",',
  '  "manufacturer": "Example Energy GmbH",',
  '  "compliance": { "ce_marking": true, "due_diligence": "pending", "recycling_mark": "requires_review" },',
  '  "audit_reference": "' + WIDE_AUDIT_REFERENCE + '",',
  '  "evidence": ["doc-review#p12", "doc-policy#p5"]',
  '}',
  '',
]

/** UI1-01..UI1-04: completed block answer, succeeded inline fallback, running/queued. */
export function runChatAssertions() {
  const blockText = '#answer-msg-answer-done .answer-text'
  const fallbackText = '#answer-msg-answer-fallback .answer-text'
  const runningText = '#answer-msg-answer-running .answer-text'
  const queuedText = '#answer-msg-answer-queued .answer-text'

  check(element('.chat-layout').classList.contains('reading-ui1'), 'chat layout is missing the explicit reading-ui1 class')
  equal(element(blockText).getAttribute('data-answer-render'), 'block', 'completed answer render path')
  equal(element(fallbackText).getAttribute('data-answer-render'), 'inline', 'fallback answer render path')
  equal(element(runningText).getAttribute('data-answer-render'), 'inline', 'running answer render path')
  equal(element(queuedText).getAttribute('data-answer-render'), 'inline', 'queued answer render path')

  // UI1-01: all three successful/running body paths use the same reading scale.
  for (const [label, selector] of [
    ['completed block body', blockText],
    ['succeeded inline fallback body', fallbackText],
    ['running inline body', runningText],
    ['queued inline body', queuedText],
  ] as const) {
    assertFont(selector, 15, 27, 'rgb(52, 77, 62)', label)
  }

  // UI1-02: headings, table, blockquote and code.
  assertFont('#answer-msg-answer-done .answer-markdown h1', 22, null, 'rgb(63, 96, 76)', 'answer h1')
  assertFont('#answer-msg-answer-done .answer-markdown h2', 19, null, 'rgb(63, 96, 76)', 'answer h2')
  assertFont('#answer-msg-answer-done .answer-markdown h3', 17, null, 'rgb(63, 96, 76)', 'answer h3')
  assertFont('#answer-msg-answer-done .answer-markdown table', 14, null, 'rgb(63, 90, 73)', 'answer table')
  assertFont('#answer-msg-answer-done .answer-markdown blockquote', 14, null, 'rgb(67, 95, 79)', 'answer blockquote')
  assertFont('#answer-msg-answer-done .answer-markdown pre', 13, 20.8, 'rgb(63, 96, 76)', 'answer code block')
  assertFont('#answer-msg-answer-done .answer-markdown pre code', 13, 20.8, 'rgb(63, 96, 76)', 'answer code text')

  const pre = element<HTMLPreElement>('#answer-msg-answer-done .answer-markdown pre')
  const code = element<HTMLElement>('#answer-msg-answer-done .answer-markdown pre code')
  const preStyle = getComputedStyle(pre)
  const lines = code.textContent.split('\n')
  equal(preStyle.whiteSpace, 'pre', 'code white-space must preserve newlines')
  equal(lines, EXPECTED_CODE, 'code text lines must match the real Markdown fixture verbatim')
  check(lines.length >= 7, 'code must have at least 7 lines, got ' + lines.length)
  check(pre.scrollWidth > pre.clientWidth + 1, 'wide code line must overflow inside the block: ' + pre.scrollWidth + ' <= ' + pre.clientWidth)
  check(['auto', 'scroll'].includes(preStyle.overflowX), 'code block must scroll horizontally, got overflow-x ' + preStyle.overflowX)
  pass('code newline and internal scroll', {
    lineCount: lines.length, clientWidth: pre.clientWidth, scrollWidth: pre.scrollWidth,
    whiteSpace: preStyle.whiteSpace, overflowX: preStyle.overflowX,
    wideLinePreserved: lines.includes('  "audit_reference": "' + WIDE_AUDIT_REFERENCE + '",'),
  })

  // UI1-03: both successful rendering paths, zero buttons in generating states.
  const blockButtons = elements('#answer-msg-answer-done .answer-text button.inline-citation')
  const fallbackButtons = elements('#answer-msg-answer-fallback .answer-text button.inline-citation')
  check(blockButtons.length >= 4, 'block success path must render [1]/[2] citation buttons, got ' + blockButtons.length)
  check(fallbackButtons.length >= 1, 'legacy inline success path must render its citation button, got ' + fallbackButtons.length)
  blockButtons.forEach((button, index) => assertCitationButton(button, 'block citation button ' + (index + 1)))
  fallbackButtons.forEach((button, index) => assertCitationButton(button, 'fallback citation button ' + (index + 1)))
  equal(elements('#answer-msg-answer-running .inline-citation').length, 0, 'running answer must not render citation buttons')
  equal(elements('#answer-msg-answer-queued .inline-citation').length, 0, 'queued answer must not render citation buttons')
  pass('generating states have no citation buttons')

  // The actual keyboard sequence is checked by assertChatTabOrder; this keeps
  // the DOM relationship checked even if a future refactor adds intermediate
  // answer actions before the composer.
  const firstBlockCitation = blockButtons[0]
  const firstFallbackCitation = fallbackButtons[0]
  const composerInput = element<HTMLTextAreaElement>('textarea[aria-label="输入问题"]')
  const sendOrStop = element<HTMLButtonElement>('.send-button')
  const follows = (first: Node, second: Node) => !!(first.compareDocumentPosition(second) & Node.DOCUMENT_POSITION_FOLLOWING)
  check(follows(firstBlockCitation, composerInput), 'block citation must precede the composer input in the reading order')
  check(follows(firstFallbackCitation, composerInput), 'fallback citation must precede the composer input in the reading order')
  check(follows(composerInput, sendOrStop), 'composer input must precede send/stop')
  pass('citation and composer DOM order')

  // UI1-04: answer meta/status/run-stage/header/user/composer auxiliary text.
  for (const [selector, label] of [
    ['#answer-msg-answer-done .answer-meta', 'answer meta'],
    ['#answer-msg-answer-done .run-stage', 'run stage'],
    ['.chat-header > div > span', 'chat header subtitle'],
    ['.user-message > div', 'user message meta'],
    ['.composer-caption', 'composer caption'],
    ['.answer-references > .section-kicker', 'answer reference kicker'],
  ] as const) assertMuted(selector, label)
  assertMuted('.answer-references > button', 'answer reference button', 'rgb(67, 95, 79)')

  const status = element('#answer-msg-answer-done .status-pill')
  equal(getComputedStyle(status).fontSize, '12px', 'status pill font-size')
  const statusContrast = contrast(status)
  check(statusContrast >= 4.5, 'status pill contrast must be >=4.5, got ' + round(statusContrast))
  pass('status pill', { fontSize: getComputedStyle(status).fontSize, color: getComputedStyle(status).color, contrast: round(statusContrast) })

  assertNoDocumentOverflow('chat no horizontal overflow')
  return { checks: checks.length, details: checks.slice() }
}

/** UI1-05: evidence rail/drawer body and auxiliary text; clicking and return focus. */
export async function runEvidenceAssertions(mode: 'rail' | 'drawer') {
  check(element('.chat-layout').classList.contains('reading-ui1'), 'evidence scene is missing reading-ui1')
  if (mode === 'rail') {
    assertMuted('.evidence-rail-empty', 'evidence rail empty state')
    equal(styleOf('.evidence-rail-empty').fontSize, '13px', 'evidence rail empty state font-size')
    equal(styleOf('.evidence-rail-title h2').fontSize, '16px', 'evidence rail title font-size')
  }

  const citation = element<HTMLButtonElement>('#answer-msg-answer-done .answer-text button.inline-citation')
  const citationId = citation.id
  citation.click()
  await waitFor(() => document.querySelector('.citation-panel-body'), 'evidence panel')
  const selector = mode === 'rail' ? '.evidence-rail .citation-panel' : '.citation-drawer .citation-panel'
  await waitFor(() => document.querySelector(selector), mode + ' panel owner')
  equal(element(selector).classList.contains(mode === 'rail' ? 'citation-panel-rail' : 'citation-panel-modal'), true, mode + ' panel mode')
  equal(citation.getAttribute('aria-current'), 'true', 'clicked citation aria-current')
  if (mode === 'rail') assertMuted('.evidence-rail-owner', 'evidence rail owner')

  assertFont('.citation-panel-copy h2', 18, 27, 'rgb(51, 84, 65)', 'evidence filename')
  assertFont('.citation-panel-body .draft-markdown', 15, 27, 'rgb(52, 77, 62)', 'evidence body')
  for (const [label, selectorName] of [
    ['evidence header note', '.citation-panel-copy small'],
    ['evidence header context', '.citation-panel-copy p'],
    ['evidence tabbar label', '.citation-tabbar-label'],
    ['evidence position state', '.citation-position-state'],
    ['evidence source badge', '.source-badge'],
    ['evidence segment heading', '.citation-segment h3'],
    ['evidence identifiers', '.citation-identifiers'],
    ['evidence file state', '.citation-file-state'],
    ['evidence action note', '.citation-action-note'],
  ] as const) assertMuted(selectorName, label)
  assertMuted('.citation-tab', 'evidence selected tab', 'rgb(20, 95, 57)')

  assertNoDocumentOverflow('evidence ' + mode + ' no horizontal overflow')
  pass('evidence panel owner', {
    mode, panelClass: element(selector).className,
    drawerTeleported: mode === 'drawer' ? !!document.querySelector('.citation-drawer .citation-panel') : null,
  })
  return { checks: checks.length, details: checks.slice(), citationId }
}

/** UI1-06..UI1-08: embedded review reading body, status cards, 860px cap, aux text. */
export function runReviewAssertions(width: number) {
  check(element('.embedded-draft-workspace'), 'embedded review workspace is missing')
  assertFont('.draft-content-card', 15, 27, 'rgb(38, 63, 48)', 'review reading card')
  assertFont('.draft-content-card .rich-markdown', 15, 27, 'rgb(38, 63, 48)', 'review reading body')
  for (const [label, selector] of [
    ['review meta', '.draft-meta'],
    ['review context', '.draft-context'],
    ['review head note', '.draft-head-row p'],
    ['review batch note', '.draft-confirmall small'],
    ['review nav progress', '.draft-nav-progress p'],
    ['review nav group', '.draft-nav-group'],
  ] as const) assertMuted(selector, label)

  const stateSpans = elements('.chunk-review.embedded .review-state span')
  const stateValues = elements('.chunk-review.embedded .review-state b')
  const stateNotes = elements('.chunk-review.embedded .review-state small')
  check(stateSpans.length === 3 && stateValues.length === 3 && stateNotes.length === 3, 'embedded review must render three state cards')
  for (const node of stateSpans) {
    equal(getComputedStyle(node).fontSize, '12px', 'review state label font-size')
    check(contrast(node) >= 4.5, 'review state label contrast < 4.5')
  }
  for (const node of stateValues) equal(getComputedStyle(node).fontSize, '14px', 'review state value font-size')
  for (const node of stateNotes) {
    equal(getComputedStyle(node).fontSize, '12px', 'review state note font-size')
    check(contrast(node) >= 4.5, 'review state note contrast < 4.5')
  }
  pass('review state cards', {
    labels: stateSpans.map(node => getComputedStyle(node).fontSize),
    values: stateValues.map(node => getComputedStyle(node).fontSize),
    notes: stateNotes.map(node => getComputedStyle(node).fontSize),
    minNoteContrast: round(Math.min(...stateNotes.map(node => contrast(node)))),
  })

  const card = element('.draft-content-card').getBoundingClientRect()
  const markdown = element('.draft-content-card .rich-markdown').getBoundingClientRect()
  if (width >= 1920) {
    check(card.width <= 861, '1920 review card width must be <=860px, got ' + round(card.width))
    check(markdown.width <= 811.5, '1920 review markdown width must be <=811px, got ' + round(markdown.width))
  }
  pass('review reading width', { requestedWidth: width, cardWidth: round(card.width), markdownWidth: round(markdown.width), x: round(card.x) })
  assertNoDocumentOverflow('review no horizontal overflow')
  return { checks: checks.length, details: checks.slice() }
}

/** UI1-09: non-embedded dialog boundary. */
export function runNonEmbeddedAssertions() {
  equal(document.querySelector('.embedded-draft-workspace'), null, 'non-embedded dialog must not carry the embedded workspace')
  check(element('.t-dialog.draft-preview-dialog'), 'non-embedded dialog root is missing')
  const dialog = element('.t-dialog').getBoundingClientRect()
  const split = element('.draft-split').getBoundingClientRect()
  check(Math.abs(dialog.width - 1382.2) <= 1, 'non-embedded dialog width changed: ' + round(dialog.width))
  check(Math.abs(dialog.height - 852) <= 1, 'non-embedded dialog height changed: ' + round(dialog.height))
  check(Math.abs(split.width - 1317) <= 1, 'non-embedded draft split width changed: ' + round(split.width))
  check(Math.abs(split.height - 556) <= 1, 'non-embedded draft split height changed: ' + round(split.height))
  equal(styleOf('.draft-content-card .rich-markdown').fontSize, '15px', 'non-embedded body font-size')

  const buttons = elements<HTMLButtonElement>('.draft-preview-dialog .draft-toolbar button')
  const viewOriginal = buttons.find(button => (button.textContent || '').trim() === '查看原文')
  const reparse = buttons.find(button => (button.textContent || '').trim() === '重新解析')
  check(viewOriginal, 'non-embedded “查看原文” is missing')
  check(!viewOriginal.disabled, 'non-embedded “查看原文” must stay enabled')
  const viewRect = viewOriginal.getBoundingClientRect()
  check(Math.abs(viewRect.width - 48) <= 1 && Math.abs(viewRect.height - 30) <= 1, '“查看原文” target changed: ' + round(viewRect.width) + 'x' + round(viewRect.height))
  check(reparse, 'non-embedded “重新解析” is missing')
  pass('non-embedded boundary', {
    dialog: { width: round(dialog.width), height: round(dialog.height) },
    split: { width: round(split.width), height: round(split.height) },
    bodyFont: styleOf('.draft-content-card .rich-markdown').fontSize,
    viewOriginal: { present: true, disabled: viewOriginal.disabled, width: round(viewRect.width), height: round(viewRect.height) },
    reparse: { present: true },
    embeddedClassPresent: false,
  })
  return { checks: checks.length, details: checks.slice() }
}

/** UI1-08: active element must show the #0f563a focus ring from a real keyboard Tab. */
export function assertFocused(selector: string) {
  const active = document.activeElement as HTMLElement | null
  if (!active) fail('no active element for ' + selector)
  check(active.matches(selector), 'focused element does not match ' + selector + ': ' + active.tagName + '.' + active.className)
  check(active.matches(':focus-visible'), 'focused element is not :focus-visible: ' + selector)
  const style = getComputedStyle(active)
  equal(style.outlineColor, 'rgb(15, 86, 58)', 'focus ring color for ' + selector)
  equal(style.outlineStyle, 'solid', 'focus ring style for ' + selector)
  check(parseFloat(style.outlineWidth) >= 1.8, 'focus ring width for ' + selector + ': ' + style.outlineWidth)
  check(parseFloat(style.outlineOffset) >= 1.8, 'focus ring offset for ' + selector + ': ' + style.outlineOffset)
  pass('focus ring ' + selector, {
    tag: active.tagName, text: (active.textContent || '').trim().slice(0, 40), id: active.id,
    outlineColor: style.outlineColor, outlineWidth: style.outlineWidth,
    outlineOffset: style.outlineOffset, outlineStyle: style.outlineStyle,
  })
  return { checks: checks.length, focus: { tag: active.tagName, id: active.id, text: (active.textContent || '').trim().slice(0, 40), outlineColor: style.outlineColor, outlineWidth: style.outlineWidth, outlineOffset: style.outlineOffset, outlineStyle: style.outlineStyle } }
}

/** UI1-03: clicking “返回回答” moves focus back to the exact citation. */
export async function returnToAnswerAndAssertFocus(citationId: string) {
  element<HTMLButtonElement>('.citation-return').click()
  await waitFor(() => document.activeElement?.id === citationId, 'return-to-answer focus', 6000)
  const active = document.activeElement as HTMLElement | null
  check(active?.id === citationId, 'return-to-answer focus moved to ' + (active?.id || active?.tagName || 'none') + ', expected ' + citationId)
  pass('return-to-answer exact focus', { citationId, activeId: active.id })
  return { checks: checks.length, activeId: active.id }
}

/** UI1-03: the legacy inline success path must click, mark aria-current and return focus. */
export async function runFallbackInteraction() {
  const citation = element<HTMLButtonElement>('#answer-msg-answer-fallback .answer-text button.inline-citation')
  const citationId = citation.id
  citation.click()
  await waitFor(() => document.querySelector('.citation-panel-body'), 'fallback evidence panel')
  equal(citation.getAttribute('aria-current'), 'true', 'fallback citation aria-current')
  pass('fallback citation click', { citationId })
  element<HTMLButtonElement>('.citation-return').click()
  await waitFor(() => document.activeElement?.id === citationId, 'fallback return-to-answer focus', 6000)
  equal((document.activeElement as HTMLElement).id, citationId, 'fallback return-to-answer focus')
  pass('fallback return-to-answer exact focus', { citationId })
  return { checks: checks.length, citationId }
}

/** UI1-08: real Tab sequence from the document body to the composer. */
export function assertChatTabOrder(sequence: { tag: string; aria: string; cls: string; text: string }[]) {
  const citation = sequence.findIndex(item => item.cls.split(/\s+/).includes('inline-citation'))
  const input = sequence.findIndex(item => item.tag === 'TEXTAREA' && item.aria === '输入问题')
  const send = sequence.findIndex(item => item.cls.split(/\s+/).includes('send-button'))
  check(citation >= 0, 'Tab sequence never reached a citation button')
  check(input >= 0, 'Tab sequence never reached the composer input')
  check(send >= 0, 'Tab sequence never reached send/stop')
  check(citation < input, 'citation must be reachable before the composer input')
  check(input < send, 'composer input must be reachable before send/stop')
  pass('Tab order citation -> input -> send/stop', { citationIndex: citation, inputIndex: input, sendIndex: send, length: sequence.length })
  return { checks: checks.length, citationIndex: citation, inputIndex: input, sendIndex: send, length: sequence.length }
}

export function resetUi1Checks() {
  checks.length = 0
}
