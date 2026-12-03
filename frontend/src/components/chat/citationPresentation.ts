export interface CitationField { path: string; parents: string[]; label: string; value: string }
const labels: Record<string, string> = { title: '标题', date: '日期', overview: '概述' }
const pathToken = /\.([A-Za-z_][A-Za-z0-9_]*)|\[("(?:[^"\\]|\\.)*"|0|[1-9]\d*)\]/y

// Read paths as data; never construct objects from untrusted keys or evaluate a path.
function pathParts(text: string): { parts: string[]; end: number } | undefined {
  if (!text.startsWith('$')) return
  const parts: string[] = []
  let end = 1
  while (text[end] === '.' || text[end] === '[') {
    pathToken.lastIndex = end
    const token = pathToken.exec(text)
    if (!token || parts.length >= 128) return
    if (token[1] !== undefined) parts.push(token[1])
    else if (token[2]!.startsWith('"')) {
      try { parts.push(JSON.parse(token[2]!) as string) } catch { return }
    } else parts.push(`[${token[2]}]`)
    end = pathToken.lastIndex
  }
  return { parts, end }
}
function friendlyPart(part: string) { return Object.hasOwn(labels, part) ? labels[part]! : part }

// The source serializer emits one JSON scalar (or empty container) per JSONPath.
// A partial line, unfamiliar representation, or mixed prose keeps the entire text unchanged.
export function citationFields(text: string, format: string): CitationField[] | undefined {
  if (format.toLowerCase() !== 'json') return
  const rows: CitationField[] = []
  for (const line of text.split(/\r?\n/)) {
    if (!line.trim()) continue
    const path = pathParts(line)
    if (!path || line.slice(path.end, path.end + 2) !== ': ') return
    const raw = line.slice(path.end + 2).trim()
    let value = raw
    if (raw.startsWith('"')) {
      try { const decoded: unknown = JSON.parse(raw); if (typeof decoded !== 'string') return; value = decoded } catch { return }
    } else if (!/^(?:true|false|null|\[\]|\{\}|-?(?:0|[1-9]\d*)(?:\.\d+)?(?:[eE][+-]?\d+)?)$/.test(raw)) return
    rows.push({ path:line.slice(0,path.end), parents:path.parts.slice(0,-1).map(friendlyPart), label:friendlyPart(path.parts.at(-1) ?? '根值'), value })
  }
  return rows.length ? rows : undefined
}

export function citationPathLabel(path: string): string | undefined {
  const parsed = pathParts(path)
  if (!parsed || parsed.end !== path.length) return
  return parsed.parts.length ? parsed.parts.map(friendlyPart).join(' › ') : '根值'
}