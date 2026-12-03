/** Answer syntax mirrored in backend/app/modules/qa/citations.py.
 * Half-open UTF-16 offsets for String.slice; never rewrite the supplied text.
 * Membership is separate: unknown citations must reach backend validation.
 */
export type CitationSpan = { start: number; end: number; number: number }

function proseRanges(text: string): [number, number][] {
  const ranges: [number, number][] = []
  let start = 0, fence: string | undefined
  for (const match of text.matchAll(/^ {0,3}(`{3,}|~{3,})([^\r\n]*)(?:\r?\n|$)/gm)) {
    const marker = match[1]!, info = match[2]!
    if (!fence) {
      if (marker[0] === '`' && info.includes('`')) continue
      ranges.push([start, match.index!]); fence = marker
    } else if (marker[0] === fence[0] && marker.length >= fence.length && !info.trim()) {
      start = match.index! + match[0].length; fence = undefined
    }
  }
  if (!fence) ranges.push([start, text.length])
  return ranges
}

export function citationSpans(text: string): CitationSpan[] {
  const result: CitationSpan[] = []
  for (const [start, end] of proseRanges(text)) {
    const prose = text.slice(start, end)
    const ticks = [...prose.matchAll(/`+/g)], nextTick = new Map<number, number>(), seen = new Map<number, number>()
    for (let i = ticks.length - 1; i >= 0; i--) {
      const tick = ticks[i]!, length = tick[0].length
      if (seen.has(length)) nextTick.set(tick.index!, seen.get(length)!)
      seen.set(length, tick.index! + length)
    }
    let skipUntil = 0, pathEnd = -1, citationEnd = -1
    for (const token of prose.matchAll(/\\[\s\S]|`+|\[([0-9]+)\]/g)) {
      const left = token.index!, right = left + token[0].length
      if (left < skipUntil) continue
      if (token[0].startsWith('`')) { skipUntil = nextTick.get(left) ?? right; continue }
      if (token[1] === undefined) continue
      const degreeUnit = ['°C', '°F'].includes(prose.slice(Math.max(0, left - 2), left))
      const previous = left > 0 ? prose[left - 1]! : ''
      let isPath = left === pathEnd || (previous === ']' && left !== citationEnd) || (/[A-Za-z0-9_$]/.test(previous) && !degreeUnit)
      let tail = right
      const indices = /\[[0-9]+\]/y
      while (true) {
        indices.lastIndex = tail
        const index = indices.exec(prose)
        if (!index) break
        tail = indices.lastIndex
      }
      if (prose[tail] === '.' && /[A-Za-z0-9_$]/.test(prose[tail + 1] ?? '')) isPath = true
      if (isPath) { pathEnd = right; continue }
      if (token[1][0] !== '0') {
        result.push({ start: start + left, end: start + right, number: Number(token[1]) }); citationEnd = right
      }
    }
  }
  return result
}

export function citationNumbers(text: string): Set<number> {
  return new Set(citationSpans(text).map(span => span.number))
}

export function citationParts<T extends { ref_no: number }>(text: string, references: T[], offset = 0): { text: string; ref?: T }[] {
  const known = new Map(references.map(ref => [ref.ref_no, ref]))
  const parts: { text: string; ref?: T }[] = []
  let cursor = 0
  for (const span of citationSpans(text.slice(offset))) {
    const start = offset + span.start, end = offset + span.end, ref = known.get(span.number)
    if (!ref) continue
    if (start > cursor) parts.push({ text: text.slice(cursor, start) })
    parts.push({ text: text.slice(start, end), ref }); cursor = end
  }
  if (cursor < text.length || !parts.length) parts.push({ text: text.slice(cursor) })
  return parts
}

/** Exact backend-generated notice prefix, frozen in coverage; not model output. */
export function modelAnswerOffset(text: string, coverage?: Record<string, unknown>): number {
  const notices = coverage?.limitations
  if (!Array.isArray(notices) || !notices.length || !notices.every(value => typeof value === 'string')) return 0
  const prefix = '本轮资料限制：\n' + notices.join('\n') + '\n\n'
  return text.startsWith(prefix) ? prefix.length : 0
}
