import createDOMPurify from 'dompurify'
import { Marked, Renderer } from 'marked'
import hljs from 'highlight.js/lib/common'
import { draftMathExtensions } from './draftMath'

const INLINE_TAGS = ['strong', 'em', 'b', 'i', 'del', 's', 'code', 'br', 'a', 'span']
const INLINE_ATTRS = ['href', 'title', 'class']
const INLINE_BLOCKED = ['script', 'style', 'iframe', 'object', 'embed', 'form', 'input', 'button']

let inlineRenderer: { marked: Marked; purifier: ReturnType<typeof createDOMPurify> } | null = null

function inlineStack() {
  if (inlineRenderer) return inlineRenderer
  const purifier = createDOMPurify(window)
  const renderer = new Renderer()
  const config = { ALLOWED_TAGS: INLINE_TAGS, ALLOWED_ATTR: INLINE_ATTRS, ALLOW_DATA_ATTR: false, FORBID_TAGS: INLINE_BLOCKED }
  // Raw HTML stays inline-only; it is cleaned again with the generated output.
  renderer.html = ({ text }) => purifier.sanitize(text, config)
  renderer.link = function ({ href, title, tokens }) {
    const text = this.parser.parseInline(tokens)
    return safeLink(href) ? `<a href="${escapeHtml(href)}"${title ? ` title="${escapeHtml(title)}"` : ''}>${text}</a>` : text
  }
  return inlineRenderer = { purifier, marked: new Marked({ gfm: true, breaks: false, async: false, renderer }) }
}

/** Render answer prose without block wrappers so citation buttons can stay inline.
 * Block syntax such as list markers stays literal; callers keep line breaks. */
export function renderInlineMarkdown(markdown: string): string {
  const { marked, purifier } = inlineStack()
  return purifier.sanitize(marked.parseInline(markdown) as string, {
    ALLOWED_TAGS: INLINE_TAGS, ALLOWED_ATTR: INLINE_ATTRS, ALLOW_DATA_ATTR: false, ALLOW_ARIA_ATTR: false, FORBID_TAGS: INLINE_BLOCKED,
  })
}

export interface DraftResourceScope {
  documentId: string
  generationId: string | null
  resourceUrls: readonly string[]
  resourceBindings?: readonly { reference: string; url: string }[]
}

const HTML_TAGS = ['p', 'br', 'h1', 'h2', 'h3', 'h4', 'h5', 'h6', 'ul', 'ol', 'li', 'blockquote', 'pre', 'code', 'strong', 'em', 'b', 'i', 'del', 's', 'hr', 'a', 'img', 'table', 'caption', 'thead', 'tbody', 'tfoot', 'tr', 'td', 'th', 'span', 'div', 'sub', 'sup', 'kbd', 'samp']
const HTML_ATTRS = ['href', 'title', 'src', 'alt', 'colspan', 'rowspan', 'start', 'scope']
const MATH_TAGS = ['math', 'semantics', 'annotation', 'mrow', 'mi', 'mo', 'mn', 'mtext', 'msup', 'msub', 'msubsup', 'mfrac', 'mroot', 'msqrt', 'mover', 'munder', 'munderover', 'mspace', 'mtable', 'mtr', 'mtd', 'mpadded', 'mstyle', 'menclose', 'mphantom', 'mmultiscripts', 'mprescripts', 'none', 'svg', 'path', 'line']
const MATH_ATTRS = ['xmlns', 'display', 'encoding', 'mathvariant', 'accent', 'accentunder', 'stretchy', 'fence', 'separator', 'lspace', 'rspace', 'scriptlevel', 'displaystyle', 'columnalign', 'columnspacing', 'rowspacing', 'rowlines', 'columnlines', 'linethickness', 'notation', 'width', 'height', 'depth', 'voffset', 'viewBox', 'preserveAspectRatio', 'd', 'x1', 'x2', 'y1', 'y2', 'stroke', 'stroke-width', 'fill']
const UUID = '[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}'
const RESOURCE_PATH = new RegExp(`^/api/v1/documents/(${UUID})/generations/(${UUID})/resources/${UUID}$`, 'i')
const RESOURCE_REFERENCE = /^resource:\/\/[A-Za-z0-9_-]{22}$/

export const escapeHtml = (value: string) => value.replace(/[&<>"']/g, char => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' })[char]!)

/** Table headers added by the chunker live outside the evidence body. Use a
 * proven compatible suffix for display only; callers retain the original text. */
export function tableContextPreview(content: string, contextHeader = ''): { markdown: string; restoredTableHeader: boolean } {
  const context = contextHeader.trimEnd().split(/\r?\n/), separator = context.at(-1)?.trim() || '', header = context.at(-2)?.trim() || ''
  const first = content.trimStart().split(/\r?\n/, 1)[0] || ''
  const cells = (line: string) => line.replace(/^\||\|$/g, '').split(/(?<!\\)\|/).map(cell => cell.trim())
  const parts = cells(separator)
  if (!header.startsWith('|') || !first.startsWith('|') || parts.length < 1 || !parts.every(cell => /^:?-{3,}:?$/.test(cell)) || cells(header).length !== parts.length || cells(first).length !== parts.length) return { markdown: content, restoredTableHeader: false }
  // A body already beginning with its own header/separator needs no repair.
  const second = content.trimStart().split(/\r?\n/)[1]?.trim() || ''
  if (cells(second).every(cell => /^:?-{3,}:?$/.test(cell))) return { markdown: content, restoredTableHeader: false }
  return { markdown: `${header}\n${separator}\n${content.trimStart()}`, restoredTableHeader: true }
}

/** Only an exact stored resource in this document and generation may load. */
export function allowedResourceUrls(scope: DraftResourceScope): Set<string> {
  return new Set(scope.resourceUrls.filter(url => {
    const match = RESOURCE_PATH.exec(url)
    return !!match && match[1] === scope.documentId && match[2] === scope.generationId
  }))
}

function safeLink(href: string): boolean {
  if (!href || /[\u0000-\u0020\u007f]/.test(href)) return false
  if (href.startsWith('#')) return true
  try {
    const url = new URL(href)
    return ['https:', 'http:', 'mailto:'].includes(url.protocol) && !url.username && !url.password
  } catch { return false }
}

/** Raw HTML is cleaned before math/highlight output is added; only generated
 * KaTeX markup may retain its layout styles. The final pass cleans all output. */
export function renderDraftMarkdown(markdown: string, scope: DraftResourceScope): { html: string; notices: string[] } {
  const allowed = allowedResourceUrls(scope)
  const bindings = new Map<string, string | null>()
  for (const { reference, url } of scope.resourceBindings || []) {
    if (!RESOURCE_REFERENCE.test(reference) || !allowed.has(url)) continue
    // A malformed manifest must not pick an arbitrary image for one handle.
    bindings.set(reference, bindings.has(reference) && bindings.get(reference) !== url ? null : url)
  }
  const resolveImage = (source: string) => allowed.has(source) ? source : bindings.get(source) || null
  const purifier = createDOMPurify(window)
  const notices = new Set<string>()
  const missingImage = (alt: string) => `<span class="preview-resource-notice">图片未显示${alt ? `：${escapeHtml(alt)}` : ''}（未关联到本代次，或资源不可用）</span>`
  purifier.addHook('uponSanitizeAttribute', (node, data) => {
    if (data.attrName === 'src') {
      const url = node.nodeName.toLowerCase() === 'img' ? resolveImage(data.attrValue) : null
      if (url) data.attrValue = url
      else data.keepAttr = false
    }
    if (data.attrName === 'href' && (node.nodeName.toLowerCase() !== 'a' || !safeLink(data.attrValue))) data.keepAttr = false
    if (data.attrName === 'style' && /url\s*\(|expression\s*\(|@import|\\/i.test(data.attrValue)) data.keepAttr = false
    if (['colspan', 'rowspan'].includes(data.attrName) && !/^(?:[1-9]\d?|100)$/.test(data.attrValue)) data.keepAttr = false
  })
  const common = { ALLOW_DATA_ATTR: false, ALLOW_ARIA_ATTR: false, FORBID_TAGS: ['script', 'style', 'iframe', 'object', 'embed', 'form', 'input', 'button', 'video', 'audio', 'source', 'link', 'meta', 'base', 'template'] }
  const renderer = new Renderer()
  renderer.html = ({ text }) => purifier.sanitize(text, { ...common, ALLOWED_TAGS: HTML_TAGS, ALLOWED_ATTR: HTML_ATTRS })
  renderer.image = ({ href, text }) => {
    const url = resolveImage(href)
    if (!url) { notices.add('未验证的图片已阻止加载；可切换 Markdown 原文核对。'); return missingImage(text) }
    return `<img src="${escapeHtml(url)}" alt="${escapeHtml(text)}">`
  }
  renderer.link = function ({ href, title, tokens }) {
    const text = this.parser.parseInline(tokens)
    return safeLink(href) ? `<a href="${escapeHtml(href)}"${title ? ` title="${escapeHtml(title)}"` : ''}>${text}</a>` : text
  }
  renderer.code = ({ text, lang }) => {
    const language = (lang || '').split(/\s+/)[0] || ''
    let highlighted = escapeHtml(text)
    // Large/unknown code stays readable without an unbounded autodetection run.
    if (text.length <= 32_768 && language && hljs.getLanguage(language)) {
      try { highlighted = hljs.highlight(text, { language, ignoreIllegals: true }).value } catch { /* Plain text fallback. */ }
    }
    return `<pre><code class="hljs">${highlighted}</code></pre>`
  }
  renderer.checkbox = ({ checked }) => `<span>${checked ? '[x]' : '[ ]'}</span> `
  const marked = new Marked({ gfm: true, breaks: true, async: false, renderer })
  marked.use({ extensions: draftMathExtensions })
  const rendered = marked.parse(markdown) as string
  const fragment = purifier.sanitize(rendered, {
    ...common, ALLOWED_TAGS: [...HTML_TAGS, ...MATH_TAGS], ALLOWED_ATTR: [...HTML_ATTRS, ...MATH_ATTRS, 'class', 'style', 'aria-hidden'], RETURN_DOM_FRAGMENT: true,
  })
  fragment.querySelectorAll('a').forEach(link => {
    if (!link.hasAttribute('href')) return
    link.setAttribute('target', '_blank'); link.setAttribute('rel', 'noopener noreferrer'); link.setAttribute('referrerpolicy', 'no-referrer')
  })
  fragment.querySelectorAll('img').forEach(img => {
    if (!allowed.has(img.getAttribute('src') || '')) {
      const placeholder = document.createElement('span')
      placeholder.className = 'preview-resource-notice'
      placeholder.textContent = `图片未显示${img.alt ? `：${img.alt}` : ''}（未关联到本代次，或资源不可用）`
      img.replaceWith(placeholder); notices.add('未验证的图片已阻止加载；可切换 Markdown 原文核对。')
    } else {
      img.setAttribute('loading', 'lazy'); img.setAttribute('decoding', 'async'); img.setAttribute('referrerpolicy', 'no-referrer')
    }
  })
  fragment.querySelectorAll('table').forEach(table => {
    const scroll = document.createElement('div')
    scroll.className = 'rich-table-scroll'; scroll.tabIndex = 0; scroll.setAttribute('role', 'region'); scroll.setAttribute('aria-label', '表格，可横向滚动')
    table.replaceWith(scroll); scroll.append(table)
  })
  if (fragment.querySelector('.katex-error')) notices.add('部分公式无法渲染，已保留公式文本；可切换 Markdown 原文核对。')
  const container = document.createElement('div')
  container.append(fragment)
  return { html: container.innerHTML, notices: [...notices] }
}
