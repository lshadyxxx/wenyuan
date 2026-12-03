import type { ApiSchemas } from '../api/generated'

export type SourceLocator = ApiSchemas['SourceLocation']['locator']
type SourceLocation = ApiSchemas['SourceLocation']
const object = (value: unknown): Record<string, unknown> => value && typeof value === 'object' && !Array.isArray(value) ? value as Record<string, unknown> : {}
const positive = (value: unknown): value is number => typeof value === 'number' && Number.isSafeInteger(value) && value > 0
const nonblank = (value: unknown): value is string => typeof value === 'string' && !!value.trim()

// Generation diagnostics are open JSON; validate before displaying a location.
export function readLocator(value: unknown): SourceLocator | undefined {
  const item = object(value)
  switch (item.kind) {
    case 'page': if (positive(item.page)) return item as SourceLocator; break
    case 'sheet_row': if (typeof item.sheet === 'string' && positive(item.row) && (item.hidden == null || typeof item.hidden === 'boolean')) return item as SourceLocator; break
    case 'slide': if (positive(item.slide) && (item.part === 'visible' || item.part === 'notes')) return item as SourceLocator; break
    case 'block': if (typeof item.block_index === 'number' && Number.isSafeInteger(item.block_index) && item.block_index >= 0 && (item.block_kind === 'paragraph' || item.block_kind === 'table')) return item as SourceLocator; break
    case 'line': if (positive(item.line_start) && positive(item.line_end) && item.line_end >= item.line_start) return item as SourceLocator; break
    case 'json_path': if (nonblank(item.path)) return item as SourceLocator; break
    case 'image': if (nonblank(item.resource)) return item as SourceLocator; break
  }
}

export function locatorLabel(value: unknown): string {
  const item = readLocator(value)
  if (!item) return '来源位置不可用（未知或无效定位）'
  switch (item.kind) {
    case 'page': return `第 ${item.page} 页`
    case 'sheet_row': return `${item.sheet ? `工作表「${item.sheet}」· ` : ''}第 ${item.row} 行${item.hidden ? '（隐藏区域）' : ''}`
    case 'slide': return `第 ${item.slide} 张幻灯片 · ${item.part === 'notes' ? '演讲者备注' : '可见内容'}`
    case 'block': return `第 ${item.block_index + 1} 块（${item.block_kind === 'table' ? '表格' : '段落'}）`
    case 'line': return item.line_start === item.line_end ? `第 ${item.line_start} 行` : `第 ${item.line_start}–${item.line_end} 行`
    case 'json_path': return `JSON 路径 ${item.path}`
    case 'image': return `图片「${item.resource}」`
  }
}

export function sourceLocationLocator(value: unknown): SourceLocator | undefined {
  const item = object(value)
  // A tagged unknown locator must never fall back to the legacy page alias.
  const locator = item.locator == null ? readLocator({ kind: 'page', page: item.page, bbox: item.bbox }) : readLocator(item.locator)
  if (!locator || (item.page != null && (locator.kind !== 'page' || item.page !== locator.page))) return undefined
  return locator
}

export function sourceFileLabel(filename: string) { return /\.pdf$/i.test(filename) ? '原 PDF' : '原文件' }

export function sourceLocationView(location: unknown, url: string, precise = true) {
  const item = object(location), locator = sourceLocationLocator(location)
  const mapping = !locator ? '无法确认来源对应关系' : item.mapping === 'exact' ? (precise ? '文字命中' : '定位精度受限，仅用于原结构核对')
    : item.mapping === 'region' ? '结构区域定位' : '映射未知，无法确认匹配方式'
  const coverage = item.partial === true ? '部分覆盖，仍有正文未定位' : ''
  const box = object(locator).bbox ?? item.bbox
  const bbox = Array.isArray(box) && box.length === 4 && box.every(v => typeof v === 'number' && Number.isFinite(v) && v >= 0 && v <= 1)
    && box[0] < box[2] && box[1] < box[3] ? box as number[] : undefined
  return {
    label: locatorLabel(locator), mapping: [mapping, coverage].filter(Boolean).join(' · '), bbox,
    // PDF is the only URL fragment target. Other kinds must be verified by
    // SourcePreview against the versioned original before claiming a jump.
    target: locator, href: locator?.kind === 'page' ? `${url}#page=${locator.page}` : url,
    action: locator?.kind === 'page' ? '查看原 PDF' : '打开原文件核对',
  }
}

const diagnosticLabels: Record<string, string> = {
  encoding_selected: '已采用文本编码', encoding_fallback: '编码回退：请核对文字是否正确', encoding_failed: '文本编码识别失败，无法可靠解码',
  formula_cache_missing: '公式结果不可用：文件未提供公式缓存值，未重算或猜测结果', hidden_region: '已提取隐藏区域，请核对隐藏工作表、行或列',
  resource_missing: '同批资源缺失，保留原引用文字', resource_ambiguous: '同批资源重名，无法唯一匹配，保留原引用文字',
  recognition_failed: '文字识别失败，请核对对应来源',
  coverage_limited: '内容覆盖受限，请核对未纳入的区域', conversion_applied: '已转换为派生内容，位置仅适用于派生结构',
  safety_content_omitted: '已省略活动内容或外部资源，请核对覆盖范围',
}
export function parsingNotice(code: string) { return diagnosticLabels[code] || `处理提示（${code}）` }
const detailLabels: Record<string, string> = { encoding: '采用编码', source: '编码来源', cell: '单元格', cells: '单元格', column: '列', columns: '列', sheet: '工作表', row: '行', reference: '引用', resource: '资源', filename: '文件名' }
const sourceLabels: Record<string, string> = { bom: 'BOM 声明', charset: 'HTML charset 声明', html_charset: 'HTML charset 声明', default: '默认编码', fallback: '候选编码回退', user: '用户指定', override: '用户指定' }
export function parseDiagnostics(value: unknown) {
  return (Array.isArray(value) ? value : []).map(raw => {
    const item = object(raw), code = typeof item.code === 'string' ? item.code : 'unknown'
    const details = Object.entries(object(item.details)).filter(([, v]) => ['string', 'number', 'boolean'].includes(typeof v))
      .map(([key, v]) => `${detailLabels[key] || key}：${key === 'source' ? sourceLabels[String(v)] || String(v) : String(v)}`).join(' · ')
    return { code, title: parsingNotice(code), message: typeof item.message === 'string' ? item.message : '',
      severity: item.severity === 'error' ? '错误' : item.severity === 'info' ? '提示' : '警告',
      location: item.locator == null ? '' : locatorLabel(item.locator), details }
  })
}

export function parseStatus(diagnostics: Record<string, unknown> = {}, generationStatus?: string) {
  const segments = (Array.isArray(diagnostics.segments) ? diagnostics.segments : []).map(raw => {
    const item = object(raw), unverified = item.provider_status === 'unverified'
    return { label: locatorLabel(item.locator), status: item.status,
      text: item.status === 'failed' ? '解析失败' : unverified ? '覆盖未验证' : item.status === 'ok' ? '解析成功' : item.status === 'empty' ? '无文字' : '状态未知',
      error: typeof item.error_code === 'string' ? (diagnosticLabels[item.error_code] || `处理失败（${item.error_code}）`) : '', unverified }
  })
  const outcome = diagnostics.parse_outcome
  const text = outcome === 'succeeded' ? '完整解析成功' : outcome === 'partially_succeeded' ? '部分解析成功'
    : outcome === 'failed' || generationStatus === 'failed' ? '解析失败'
    : segments.length ? '解析结果状态未知' : '未提供分段状态'
  return { text, segments, diagnostics: parseDiagnostics(diagnostics.parse_diagnostics) }
}

export type DraftContentPart = { content: string; label: string; notes: boolean }
export function draftContentParts(content: string, locations: SourceLocation[] = [], sourceStart?: number, precise = true): DraftContentPart[] {
  const plain = [{ content, label: '', notes: false }]
  const slideLocations = locations.map(location => ({ location, locator: sourceLocationLocator(location) }))
    .filter(item => item.locator?.kind === 'slide')
  if (!slideLocations.length) return plain
  const text = Array.from(content) // Backend offsets count Unicode code points, not UTF-16 units.
  const start = sourceStart
  if (!precise || typeof start !== 'number' || !Number.isSafeInteger(start)
    || !slideLocations.every(({ location }) => location.mapping === 'exact' && !location.partial && Number.isSafeInteger(location.start) && Number.isSafeInteger(location.end)
      && location.start >= start && location.end > location.start && location.end <= start + text.length)) return plain
  const boundaries = [...new Set([start, start + text.length, ...slideLocations.flatMap(({ location }) => [location.start, location.end])])].sort((a, b) => a - b)
  const parts: DraftContentPart[] = []
  for (let i = 0; i < boundaries.length - 1; i++) {
    const from = boundaries[i]!, to = boundaries[i + 1]!
    const hits = slideLocations.filter(({ location }) => location.start <= from && location.end >= to)
    const labels = [...new Set(hits.map(({ locator }) => locatorLabel(locator)))]
    if (labels.length > 1) return plain // Conflicting spans remain intact, with source labels outside the body.
    const label = labels[0] || '', notes = hits.some(({ locator }) => locator?.kind === 'slide' && locator.part === 'notes')
    const previous = parts.at(-1), value = text.slice(from - start, to - start).join('')
    if (previous && previous.label === label) previous.content += value
    else parts.push({ content: value, label, notes })
  }
  return parts
}
