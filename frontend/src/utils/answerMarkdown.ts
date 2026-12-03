import createDOMPurify from 'dompurify'
import { Marked } from 'marked'
import { citationSpans, modelAnswerOffset } from '../components/chat/citations.ts'
import { formatRefNo, inlineCitationId } from '../components/chat/evidenceSelection.ts'

/** Block Markdown for succeeded answers, with controlled citation buttons.
 *
 * The stored answer and the citation grammar are authoritative. This module
 * only changes presentation: citation tokens are replaced before Markdown
 * parsing, then mapped back to app-owned buttons after sanitizing. Any doubt
 * about the mapping fails the whole answer over to the existing inline path.
 */

export type AnswerFallbackReason =
  | 'notice-overlap'
  | 'citation-in-link'
  | 'citation-in-link-definition'
  | 'citation-in-html'
  | 'placeholder-collision'
  | 'markdown-parse-failed'
  | 'sanitize-failed'
  | 'placeholder-count-mismatch'
  | 'placeholder-order-mismatch'
  | 'placeholder-in-attribute'
  | 'placeholder-in-unsafe-node'
  | 'empty-render'
  | 'no-dom'
  | 'render-failed'

export interface AnswerCitationReference {
  ref_no: number
}

export interface AnswerMarkdownToken {
  token: string
  refNo: number
  /** Exact `[digits]` source text. Unknown tokens are restored from this. */
  raw: string
  /** Existing `citationParts` index. Unknown tokens carry null. */
  occurrence: number | null
  legal: boolean
}

export interface AnswerMarkdownPlan {
  mode: 'block' | 'fallback'
  reason?: AnswerFallbackReason
  /** Backend-generated limitation prefix. Rendered as inert text, never parsed. */
  notice: string
  /** Answer content after the protected limitation prefix. */
  body: string
  /** Body with citation tokens replaced by private-use placeholders. */
  source: string
  tokens: AnswerMarkdownToken[]
  /** Offset reported by modelAnswerOffset(), used for part-index stability. */
  offset: number
  noticeEnd: number
}

export interface AnswerMarkdownButtonEntry {
  id: string
  refNo: number
  occurrence: number
  element: HTMLButtonElement
}

export interface AnswerMarkdownRenderOptions {
  messageId: string
  selectedRefNo?: number | null
  ariaLabel: (refNo: number) => string
}

export interface AnswerMarkdownRenderResult {
  mode: 'block' | 'fallback'
  reason?: AnswerFallbackReason
  fragment?: DocumentFragment
  entries: AnswerMarkdownButtonEntry[]
}

/** Fixed PUA pairs. The first pair whose generated tokens do not occur in the
 * original answer is used, so model text can never become a placeholder. */
const pua = (value: number) => String.fromCharCode(value)
export const ANSWER_PLACEHOLDER_BASES: readonly (readonly [string, string])[] = [
  [pua(0xE000), pua(0xE001)],
  [pua(0xE010), pua(0xE011)],
  [pua(0xE020), pua(0xE021)],
  [pua(0xE030), pua(0xE031)],
  [pua(0xF000), pua(0xF001)],
  [pua(0xF010), pua(0xF011)],
  [pua(0xF020), pua(0xF021)],
  [pua(0xF030), pua(0xF031)],
]

const BLOCK_TAGS = [
  'p', 'br', 'h1', 'h2', 'h3', 'h4', 'h5', 'h6', 'ul', 'ol', 'li',
  'blockquote', 'pre', 'code', 'strong', 'em', 'b', 'i', 'del', 's', 'hr',
  'a', 'table', 'caption', 'thead', 'tbody', 'tfoot', 'tr', 'td', 'th',
  'span', 'sub', 'sup', 'kbd',
]
const BLOCK_ATTRS = ['href', 'title', 'align', 'colspan', 'rowspan', 'start', 'scope']
const BLOCK_FORBID = [
  'script', 'style', 'iframe', 'object', 'embed', 'form', 'input', 'button',
  'img', 'svg', 'math', 'video', 'audio', 'source', 'link', 'meta', 'base',
  'template', 'foreignObject',
]

const marked = new Marked({ gfm: true, breaks: true, async: false })

function safeLink(href: string): boolean {
  if (!href || /[\u0000- \u007f]/.test(href)) return false
  if (href.startsWith('#')) return true
  try {
    const url = new URL(href)
    return ['https:', 'http:', 'mailto:'].includes(url.protocol) && !url.username && !url.password
  } catch { return false }
}

function fallback(reason: AnswerFallbackReason): AnswerMarkdownPlan {
  return { mode: 'fallback', reason, notice: '', body: '', source: '', tokens: [], offset: 0, noticeEnd: 0 }
}

/** The frozen notice is protected even if coverage data is unavailable. */
export function splitAnswerNotice(content: string, coverage?: Record<string, unknown>): { notice: string; body: string; noticeEnd: number; offset: number } {
  const offset = modelAnswerOffset(content, coverage)
  if (offset > 0) return { notice: content.slice(0, offset), body: content.slice(offset), noticeEnd: offset, offset }
  const lead = /^本轮资料限制：\r?\n/.exec(content)
  if (!lead) return { notice: '', body: content, noticeEnd: 0, offset: 0 }
  const boundary = content.indexOf('\n\n', lead[0].length)
  if (boundary < 0) return { notice: content, body: '', noticeEnd: content.length, offset: 0 }
  const end = boundary + 2
  return { notice: content.slice(0, end), body: content.slice(end), noticeEnd: end, offset: 0 }
}

type UnsafeRange = { start: number; end: number; reason: AnswerFallbackReason }
type LinkRange = { start: number; end: number; definition: boolean }

function lineStart(text: string, index: number): number {
  return text.lastIndexOf('\n', Math.max(0, index - 1)) + 1
}

function lineEnd(text: string, index: number): number {
  const end = text.indexOf('\n', index)
  return end < 0 ? text.length : end
}

function skipEscaped(text: string, index: number): number {
  return index > 0 && text[index - 1] === '\\' ? index + 1 : index
}

function closingParen(text: string, start: number): number {
  let depth = 0, quote = ''
  for (let index = start; index < text.length; index++) {
    const char = text[index]!
    if (char === '\\') { index++; continue }
    if (quote) { if (char === quote) quote = ''; continue }
    if (char === '"' || char === "'") { quote = char; continue }
    if (char === '(') depth++
    else if (char === ')') { if (depth === 0) return index; depth-- }
    else if (char === '\n' || char === '\r') return -1
  }
  return -1
}

function closingBracket(text: string, start: number): number {
  for (let index = start; index < text.length; index++) {
    const char = text[index]!
    if (char === '\\') { index++; continue }
    if (char === ']') return index
    if (char === '\n' || char === '\r') return -1
  }
  return -1
}

/** Locate Markdown links, images, reference links and link definitions. */
function markdownLinkRanges(text: string): LinkRange[] {
  const ranges: LinkRange[] = [], stack: number[] = []
  for (let index = 0; index < text.length; index++) {
    const char = text[index]!
    if (char === '\\') { index++; continue }
    if (char === '[') { stack.push(index); continue }
    if (char !== ']' || !stack.length) continue
    const start = stack.pop()!
    const next = text[index + 1]
    if (next === '(') {
      const close = closingParen(text, index + 2)
      if (close >= 0) { ranges.push({ start, end: close + 1, definition: false }); index = close }
    } else if (next === '[') {
      const close = closingBracket(text, index + 2)
      if (close >= 0) { ranges.push({ start, end: close + 1, definition: false }); index = close }
    } else if (next === ':') {
      if (/^ {0,3}$/.test(text.slice(lineStart(text, start), start))) {
        const end = lineEnd(text, index + 1)
        ranges.push({ start, end, definition: true })
        index = end
      }
    }
  }
  return ranges
}

/** Raw HTML tags, comments and raw blocks are never allowed to hide a token. */
function htmlRanges(text: string): UnsafeRange[] {
  const ranges: UnsafeRange[] = []
  for (const match of text.matchAll(/<(script|style|textarea|title|template|iframe|object|embed|svg|math)\b[^>]*>[\s\S]*?<\/\1\s*>/gi)) {
    ranges.push({ start: match.index!, end: match.index! + match[0].length, reason: 'citation-in-html' })
  }
  // An unclosed dangerous block has no reliable landing position; fail closed.
  for (const match of text.matchAll(/<(script|style|textarea|title|template|iframe|object|embed|svg|math)\b[^>]*>/gi)) {
    const close = new RegExp('</' + match[1] + '\\s*>', 'i').exec(text.slice(match.index! + match[0].length))
    if (!close) ranges.push({ start: match.index!, end: text.length, reason: 'citation-in-html' })
  }
  for (let index = 0; index < text.length; index++) {
    if (text[index] !== '<') continue
    if (text.startsWith('<!--', index)) {
      const close = text.indexOf('-->', index + 4)
      if (close >= 0) { ranges.push({ start: index, end: close + 3, reason: 'citation-in-html' }); index = close + 2 }
      continue
    }
    if (text.startsWith('<![CDATA[', index)) {
      const close = text.indexOf(']]>', index + 9)
      if (close >= 0) { ranges.push({ start: index, end: close + 3, reason: 'citation-in-html' }); index = close + 2 }
      continue
    }
    let quote = ''
    for (let cursor = index + 1; cursor < text.length; cursor++) {
      const char = text[cursor]!
      if (quote) { if (char === quote) quote = ''; continue }
      if (char === '"' || char === "'") { quote = char; continue }
      if (char === '>') {
        ranges.push({ start: index, end: cursor + 1, reason: 'citation-in-html' })
        index = cursor
        break
      }
      if (char === '\n' || char === '\r') break
    }
  }
  return ranges
}

function unsafeRanges(text: string): UnsafeRange[] {
  return [
    ...markdownLinkRanges(text).map(range => ({
      start: range.start,
      end: range.end,
      reason: range.definition ? 'citation-in-link-definition' as const : 'citation-in-link' as const,
    })),
    ...htmlRanges(text),
  ]
}

function placeholderBase(content: string, count: number): readonly [string, string] | undefined {
  return ANSWER_PLACEHOLDER_BASES.find(([open, close]) => {
    for (let index = 0; index < count; index++) {
      if (content.includes(open + index.toString(36) + close)) return false
    }
    return true
  })
}

/** Pure preflight: no DOM. Unknown tokens are still placeholdered so Markdown
 * cannot turn them into links; they are restored as literal text after parsing. */
export function planAnswerMarkdown(content: string, references: readonly AnswerCitationReference[], coverage?: Record<string, unknown>): AnswerMarkdownPlan {
  const split = splitAnswerNotice(content, coverage)
  const known = new Map<number, AnswerCitationReference>()
  for (const reference of references) {
    if (!Number.isSafeInteger(reference.ref_no) || reference.ref_no <= 0 || known.has(reference.ref_no)) continue
    known.set(reference.ref_no, reference)
  }
  const spans = citationSpans(content.slice(split.offset)).map(span => ({
    start: span.start + split.offset,
    end: span.end + split.offset,
    number: span.number,
  }))
  const bodySpans = []
  for (const span of spans) {
    if (span.end <= split.noticeEnd) continue
    if (span.start < split.noticeEnd) return fallback('notice-overlap')
    bodySpans.push(span)
  }
  const ranges = unsafeRanges(content)
  for (const span of bodySpans) {
    const unsafe = ranges.find(range => span.start < range.end && span.end > range.start)
    if (unsafe) return fallback(unsafe.reason)
  }

  // Mirror citationParts() literally: parts are indexed over the full content
  // with cursor starting at 0, while scanning starts after the notice offset.
  // The notice therefore occupies the leading text part for a body citation
  // that begins immediately after the prefix. Only known refs create parts.
  const occurrences = new Map<number, number>()
  let cursor = 0, partIndex = 0
  for (const span of spans) {
    if (!known.has(span.number)) continue
    if (span.start > cursor) partIndex++
    occurrences.set(span.start, partIndex)
    partIndex++
    cursor = span.end
  }

  const base = placeholderBase(content, bodySpans.length)
  if (!base) return fallback('placeholder-collision')
  const tokens: AnswerMarkdownToken[] = []
  let source = '', last = split.noticeEnd
  for (const span of bodySpans) {
    source += content.slice(last, span.start)
    const token = base[0] + tokens.length.toString(36) + base[1]
    const occurrence = occurrences.get(span.start)
    const legal = known.has(span.number) && occurrence !== undefined
    tokens.push({
      token, refNo: span.number, raw: content.slice(span.start, span.end),
      occurrence: legal ? occurrence! : null, legal,
    })
    source += token
    last = span.end
  }
  source += content.slice(last)
  return { mode: 'block', notice: split.notice, body: split.body, source, tokens, offset: split.offset, noticeEnd: split.noticeEnd }
}

function escapeRegExp(value: string): string {
  return value.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')
}

function tokenPattern(tokens: readonly AnswerMarkdownToken[]): RegExp {
  return new RegExp(tokens.map(token => escapeRegExp(token.token)).join('|'), 'g')
}

function noticeElement(notice: string): HTMLElement | null {
  const text = notice.replace(/\r\n?/g, '\n').replace(/\n+$/, '')
  if (!text) return null
  const element = document.createElement('p')
  element.className = 'answer-limitation'
  text.split('\n').forEach((line, index) => {
    if (index) element.append(document.createElement('br'))
    element.append(document.createTextNode(line))
  })
  return element
}

/** DOM stage: parse, sanitize, verify every placeholder, then create buttons. */
export function renderAnswerMarkdown(plan: AnswerMarkdownPlan, options: AnswerMarkdownRenderOptions): AnswerMarkdownRenderResult {
  if (plan.mode === 'fallback') return { mode: 'fallback', reason: plan.reason, entries: [] }
  if (typeof window === 'undefined' || !window.document) return { mode: 'fallback', reason: 'no-dom', entries: [] }
  let rendered: string
  try {
    rendered = marked.parse(plan.source) as string
  } catch {
    return { mode: 'fallback', reason: 'markdown-parse-failed', entries: [] }
  }
  let fragment: DocumentFragment
  try {
    const purifier = createDOMPurify(window)
    purifier.addHook('uponSanitizeAttribute', (_node, data) => {
      if (data.attrName === 'href' && !safeLink(data.attrValue)) data.keepAttr = false
      if (data.attrName === 'align' && !/^(left|center|right|justify)$/i.test(data.attrValue)) data.keepAttr = false
    })
    fragment = purifier.sanitize(rendered, {
      ALLOWED_TAGS: BLOCK_TAGS,
      ALLOWED_ATTR: BLOCK_ATTRS,
      ALLOW_DATA_ATTR: false,
      ALLOW_ARIA_ATTR: false,
      FORBID_TAGS: BLOCK_FORBID,
      RETURN_DOM_FRAGMENT: true,
    }) as DocumentFragment
  } catch {
    return { mode: 'fallback', reason: 'sanitize-failed', entries: [] }
  }

  // A token in an attribute means Markdown/sanitizing moved it out of text.
  for (const element of fragment.querySelectorAll('*')) {
    for (const attribute of element.attributes) {
      if (plan.tokens.some(token => attribute.value.includes(token.token))) {
        return { mode: 'fallback', reason: 'placeholder-in-attribute', entries: [] }
      }
    }
  }

  const expected = plan.tokens.map(token => token.token)
  const found: { node: Text; token: string }[] = []
  if (expected.length) {
    const walker = document.createTreeWalker(fragment, NodeFilter.SHOW_TEXT)
    const pattern = tokenPattern(plan.tokens)
    for (let node = walker.nextNode(); node; node = walker.nextNode()) {
      const text = node.nodeValue || ''
      for (const match of text.matchAll(pattern)) found.push({ node: node as Text, token: match[0] })
    }
  }
  const actual = found.map(value => value.token)
  if (actual.length !== expected.length) return { mode: 'fallback', reason: 'placeholder-count-mismatch', entries: [] }
  if (actual.some((value, index) => value !== expected[index])) return { mode: 'fallback', reason: 'placeholder-order-mismatch', entries: [] }
  for (const value of found) {
    if (value.node.parentElement?.closest('a,code,pre,button')) {
      return { mode: 'fallback', reason: 'placeholder-in-unsafe-node', entries: [] }
    }
  }

  const entries: AnswerMarkdownButtonEntry[] = []
  const byToken = new Map(plan.tokens.map(token => [token.token, token]))
  const nodes = [...new Set(found.map(value => value.node))]
  for (const node of nodes) {
    const text = node.nodeValue || ''
    const pattern = tokenPattern(plan.tokens)
    let last = 0, match: RegExpExecArray | null
    const replacement = document.createDocumentFragment()
    while ((match = pattern.exec(text))) {
      if (match.index > last) replacement.append(text.slice(last, match.index))
      const token = byToken.get(match[0])!
      if (token.legal && token.occurrence !== null) {
        const button = document.createElement('button')
        button.type = 'button'
        button.className = 'inline-citation'
        button.id = inlineCitationId(options.messageId, token.refNo, token.occurrence)
        button.textContent = formatRefNo(token.refNo)
        button.dataset.refNo = String(token.refNo)
        button.dataset.occurrence = String(token.occurrence)
        button.setAttribute('aria-label', options.ariaLabel(token.refNo))
        if (options.selectedRefNo === token.refNo) button.setAttribute('aria-current', 'true')
        replacement.append(button)
        entries.push({ id: button.id, refNo: token.refNo, occurrence: token.occurrence, element: button })
      } else {
        replacement.append(token.raw)
      }
      last = match.index + match[0].length
    }
    if (last < text.length) replacement.append(text.slice(last))
    node.replaceWith(replacement)
  }
  if (entries.length !== plan.tokens.filter(token => token.legal).length) {
    return { mode: 'fallback', reason: 'placeholder-count-mismatch', entries: [] }
  }

  if (plan.body.trim() && !fragment.textContent?.trim() && !fragment.querySelector('table,pre,code,hr')) {
    return { mode: 'fallback', reason: 'empty-render', entries: [] }
  }
  const notice = noticeElement(plan.notice)
  if (notice) fragment.prepend(notice)

  for (const table of [...fragment.querySelectorAll('table')]) {
    if (table.parentElement?.classList.contains('answer-table-scroll')) continue
    const scroll = document.createElement('div')
    scroll.className = 'answer-table-scroll'
    scroll.tabIndex = 0
    scroll.setAttribute('role', 'region')
    scroll.setAttribute('aria-label', '表格，可横向滚动')
    table.replaceWith(scroll)
    scroll.append(table)
  }
  for (const pre of fragment.querySelectorAll('pre')) {
    pre.tabIndex = 0
    pre.setAttribute('role', 'region')
    pre.setAttribute('aria-label', '代码，可横向滚动')
  }
  return { mode: 'block', fragment, entries }
}
