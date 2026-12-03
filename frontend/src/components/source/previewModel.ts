import createDOMPurify from 'dompurify'
import hljs from 'highlight.js/lib/common'
import { escapeHtml } from '../../utils/draftMarkdown'
import { readLocator, type SourceLocator } from '../../utils/sourceLocator'

export interface PreviewUnit { key: string; locator: SourceLocator; html: string; text: string; hidden?: boolean }
export interface PreviewModel { units: PreviewUnit[]; notices: string[] }
export const locatorKey = (locator: SourceLocator) => JSON.stringify(locator)
export const unit = (locator: SourceLocator, html: string, text: string, hidden = false): PreviewUnit => ({ key: locatorKey(locator), locator, html, text, hidden })
export const fileFormat = (name: string) => ({ md: 'markdown', htm: 'html', jpeg: 'jpg', yml: 'yaml' }[name.split('.').pop()?.toLowerCase() || ''] || name.split('.').pop()?.toLowerCase() || '')

// Same DOMPurify engine used by draftMarkdown; Office output is allowed a
// smaller vocabulary. Relationships, uploaded CSS, fonts and URLs never enter it.
export function sanitizePreview(html: string): string {
  const purifier = createDOMPurify(window)
  purifier.addHook('uponSanitizeAttribute', (_node, data) => {
    if (data.attrName === 'src' && !/^data:image\/(?:png|jpeg|gif|webp);base64,[a-z0-9+/=]+$/i.test(data.attrValue)) data.keepAttr = false
    if (data.attrName === 'style' && !data.attrValue.split(';').every(part => !part.trim() || /^(?:position:(?:relative|absolute)|(?:left|top|width|height|font-size):[0-9.]+(?:px|%)|color:#[0-9a-f]{6}|text-align:(?:left|right|center|justify))$/.test(part.trim()))) data.keepAttr = false
  })
  return purifier.sanitize(html, { ALLOWED_TAGS: ['p', 'br', 'span', 'small', 'strong', 'em', 'u', 's', 'h1', 'h2', 'h3', 'table', 'thead', 'tbody', 'tr', 'th', 'td', 'img', 'div', 'code', 'pre', 'sup', 'sub', 'mark'], ALLOWED_ATTR: ['class', 'colspan', 'rowspan', 'alt', 'src', 'style'], ALLOW_DATA_ATTR: false, ALLOW_ARIA_ATTR: false })
}

export function decodeText(buffer: ArrayBuffer, html = false, encoding?: string): { text: string; notices: string[] } {
  const bytes = new Uint8Array(buffer), notices: string[] = []
  const declared = bytes[0] === 0xff && bytes[1] === 0xfe ? 'utf-16le' : bytes[0] === 0xfe && bytes[1] === 0xff ? 'utf-16be'
    : bytes[0] === 0xef && bytes[1] === 0xbb && bytes[2] === 0xbf ? 'utf-8'
    : html ? /<meta\b[^>]*charset\s*=\s*["']?([\w-]+)/i.exec(new TextDecoder('ascii').decode(bytes.slice(0, 8192)))?.[1] : undefined
  const selected = declared || encoding
  const decode = (label: string) => new TextDecoder(label, { fatal: true }).decode(bytes)
  if (selected) return { text: decode(selected), notices: [`预览编码：${selected}${declared ? '（文件声明）' : '（手动选择）'}`] }
  try { return { text: decode('utf-8'), notices } } catch { /* Candidates are explicit; never accept arbitrary Latin-1. */ }
  for (const label of ['gb18030', 'big5']) {
    try { return { text: decode(label), notices: [`预览按 ${label} 回退解码，请核对文字；可改选编码。行定位仅在编码与解析结果一致时可靠。`] } } catch { /* next candidate */ }
  }
  throw new Error('无法可靠解码文本，请改选编码或下载核对。')
}

export function textModel(text: string, format: string): PreviewModel {
  const language = format === 'html' ? 'xml' : format === 'markdown' ? 'markdown' : format === 'json' ? 'json' : 'plaintext'
  const lines = text.split(/\r\n|\r|\n/)
  if (lines.length > 50000 || text.length > 2_000_000) throw new Error('文本超过预览上限（200 万字符或 5 万行），请下载原文件核对。')
  return { units: lines.map((line, i) => unit({ kind: 'line', line_start: i + 1, line_end: i + 1 },
    `<code>${line.length <= 8192 && hljs.getLanguage(language) ? hljs.highlight(line, { language, ignoreIllegals: true }).value : escapeHtml(line) || ' '}</code>`, line)), notices: format === 'html' ? ['HTML 仅显示源码；不会渲染页面、执行脚本或加载外部资源。结构块请在解析草稿中核对。'] : [] }
}

// Parse JSON source spans without reformatting or evaluating a path. Duplicate
// object keys have ambiguous identity and are deliberately not jump targets.
export function jsonLineRange(text: string, path: string): [number, number] | undefined {
  const parts: (string | number)[] = []
  if (!path.startsWith('$')) return
  let at = 1
  while (at < path.length) {
    if (path[at] === '.') {
      const start = ++at
      while (at < path.length && path[at] !== '.' && path[at] !== '[') at++
      const key = path.slice(start, at)
      if (!key) return
      parts.push(key)
    } else if (path[at] === '[') {
      at++; const start = at
      if (path[at] === '"') {
        at++
        while (at < path.length) { if (path.charCodeAt(at++) === 92) at++; else if (path[at - 1] === '"') break }
      } else { while (at < path.length && path[at] !== ']') at++ }
      if (path[at] !== ']') return
      const token = JSON.parse(path.slice(start, at)) as unknown
      if (typeof token !== 'string' && !(typeof token === 'number' && Number.isSafeInteger(token) && token >= 0)) return
      parts.push(token as string | number); at++
    } else return
  }
  JSON.parse(text) // Fail closed on malformed JSON.
  let i = 0
  const spans = new Map<string, [number, number] | null>()
  const ws = () => { while (/\s/.test(text[i] || '') && i < text.length) i++ }
  const string = () => { const start = i++; while (i < text.length) { const c = text[i++]; if (c?.charCodeAt(0) === 92) i++; else if (c === '"') break }; return JSON.parse(text.slice(start, i)) as string }
  function value(keys: (string | number)[], depth: number) {
    if (depth > 100) throw new Error('JSON 嵌套过深，无法安全定位。')
    ws(); const start = i
    if (text[i] === '{') {
      i++; ws()
      while (text[i] !== '}') { const key = string(); ws(); i++; value([...keys, key], depth + 1); ws(); if (text[i] !== ',') break; i++; ws() }
      i++
    } else if (text[i] === '[') {
      i++; ws(); let index = 0
      while (text[i] !== ']') { value([...keys, index++], depth + 1); ws(); if (text[i] !== ',') break; i++ }
      i++
    } else if (text[i] === '"') string()
    else { while (i < text.length && !/[\s,}\]]/.test(text[i]!)) i++ }
    const key = JSON.stringify(keys)
    spans.set(key, spans.has(key) ? null : [start, i])
  }
  value([], 0)
  const span = spans.get(JSON.stringify(parts))
  if (!span || parts.some((_part, i) => spans.get(JSON.stringify(parts.slice(0, i + 1))) === null)) return
  const line = (offset: number) => text.slice(0, offset).split(/\r\n|\r|\n/).length
  return [line(span[0]), line(span[1])]
}

export function matchingUnits(model: PreviewModel, raw: unknown, format: string, text = ''): PreviewUnit[] {
  const target = readLocator(raw)
  if (!target) return []
  if (target.kind === 'json_path' && format === 'json') {
    const range = jsonLineRange(text, target.path)
    return range ? model.units.filter(u => u.locator.kind === 'line' && u.locator.line_start >= range[0] && u.locator.line_end <= range[1]) : []
  }
  if (target.kind === 'line' && ['txt', 'markdown', 'json', 'xml', 'yaml', 'log'].includes(format)) {
    if (target.line_end > model.units.length) return []
    return model.units.filter(u => u.locator.kind === 'line' && u.locator.line_start >= target.line_start && u.locator.line_end <= target.line_end)
  }
  return model.units.filter(({ locator: loc }) => loc.kind === target.kind && (
    loc.kind === 'block' && target.kind === 'block' ? loc.block_index === target.block_index && loc.block_kind === target.block_kind
    : loc.kind === 'slide' && target.kind === 'slide' ? loc.slide === target.slide && loc.part === target.part
    : loc.kind === 'sheet_row' && target.kind === 'sheet_row' ? loc.sheet === target.sheet && loc.row === target.row
    : loc.kind === 'image' && target.kind === 'image' ? loc.resource === target.resource
    : loc.kind === 'json_path' && target.kind === 'json_path' ? loc.path === target.path : false))
}
