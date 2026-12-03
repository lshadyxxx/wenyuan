import katex from 'katex'
import type { TokenizerAndRendererExtension } from 'marked'

// Marked tokenizers keep delimiters inside code spans/fences literal. This
// narrow bridge uses KaTeX directly because the upstream marked extension's
// peer range currently excludes the supported KaTeX 0.19 release.
const pairs = [{ open: '$$', close: '$$', display: true }, { open: '\\[', close: '\\]', display: true }, { open: '\\(', close: '\\)', display: false }, { open: '$', close: '$', display: false }]

function matchMath(source: string, block: boolean) {
  for (const pair of pairs) {
    if (block && !pair.display) continue
    if (!source.startsWith(pair.open)) continue
    let end = source.indexOf(pair.close, pair.open.length)
    while (end !== -1 && source[end - 1] === '\\') end = source.indexOf(pair.close, end + pair.close.length)
    if (end < 0 || end === pair.open.length) continue
    const text = source.slice(pair.open.length, end)
    if (!pair.display && text.includes('\n')) continue
    const raw = source.slice(0, end + pair.close.length)
    if (block && !/^(?:[ \t]*\n|[ \t]*$)/.test(source.slice(raw.length))) continue
    return { raw, text, displayMode: pair.display }
  }
  return undefined
}

export const draftMathExtensions: TokenizerAndRendererExtension[] = [true, false].map(block => ({
  name: block ? 'draftMathBlock' : 'draftMathInline',
  level: block ? 'block' : 'inline',
  start(source: string) { const match = source.search(block ? /\$\$|\\\[/ : /\$|\\[([]/); return match < 0 ? undefined : match },
  tokenizer(source: string) {
    const match = matchMath(source, block)
    return match ? { type: block ? 'draftMathBlock' : 'draftMathInline', ...match } : undefined
  },
  renderer(token) {
    // Bound pathological formula input before invoking the typesetter.
    if (token.text.length > 8192) return `<span class="katex-error">公式过长，请查看 Markdown 原文。</span>`
    try {
      return katex.renderToString(token.text, { displayMode: token.displayMode, throwOnError: true, trust: false, strict: 'ignore', maxExpand: 1000, maxSize: 20, output: 'htmlAndMathml' })
    } catch {
      const escaped = String(token.raw).replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;').replace(/'/g, '&#39;')
      return `<span class="katex-error">${escaped}</span>`
    }
  },
}))
