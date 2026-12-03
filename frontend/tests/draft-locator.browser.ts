// Real-browser component regression through Vite (no backend/provider writes).
// import('/tests/draft-locator.browser.ts').then(m => m.runDraftLocatorRegression())
// Locators/outcomes mirror backend/tests/unit/test_parsed_output.py and
// backend/tests/api/test_source_locators.py (PF-1); extra malformed inputs check fallbacks.
import { createApp, defineComponent, h, nextTick, ref } from 'vue'
import { Button, Dialog } from 'tdesign-vue-next'
import type { ApiSchemas } from '../src/api/generated'
import DraftPreview from '../src/components/review/DraftPreview.vue'
import RichDraftContent from '../src/components/review/RichDraftContent.vue'
import { draftContentParts, locatorLabel, parseStatus, sourceLocationView, type SourceLocator } from '../src/utils/sourceLocator'

const LOCATORS: SourceLocator[] = [
  { kind: 'page', page: 1 },
  { kind: 'sheet_row', sheet: '设备😀', row: 2, hidden: true },
  { kind: 'sheet_row', sheet: '', row: 1 },
  { kind: 'slide', slide: 2, part: 'visible' },
  { kind: 'slide', slide: 2, part: 'notes' },
  { kind: 'block', block_index: 0, block_kind: 'paragraph' },
  { kind: 'block', block_index: 3, block_kind: 'table' },
  { kind: 'line', line_start: 1, line_end: 5 },
  { kind: 'json_path', path: '$.items[0].名称' },
  { kind: 'image', resource: 'images/设备.png', bbox: [0.1, 0.2, 0.8, 0.9] },
]
const LABELS = ['第 1 页', '工作表「设备😀」· 第 2 行（隐藏区域）', '第 1 行', '第 2 张幻灯片 · 可见内容', '第 2 张幻灯片 · 演讲者备注', '第 1 块（段落）', '第 4 块（表格）', '第 1–5 行', 'JSON 路径 $.items[0].名称', '图片「images/设备.png」']
const FILENAMES = ['sample.pdf', 'sample.xlsx', 'sample.csv', 'sample.pptx', 'sample.pptx', 'sample.docx', 'sample.html', 'sample.txt', 'sample.json', 'sample.png']
const location = (locator: SourceLocator, length = 10): ApiSchemas['SourceLocation'] => ({ start: 0, end: length, locator, mapping: 'exact', partial: false })

export async function runDraftLocatorRegression(onPreview?: (stage: 'partial' | 'notes') => Promise<void>) {
  const checks: string[] = []
  function check(condition: unknown, name: string) { if (!condition) throw new Error(name); checks.push(name) }
  async function until(test: () => unknown) {
    const deadline = Date.now() + 6000
    while (!test()) { if (Date.now() > deadline) throw new Error('Timed out waiting for locator regression'); await new Promise(resolve => setTimeout(resolve, 10)) }
    await nextTick()
  }
  LOCATORS.forEach((locator, i) => check(locatorLabel(locator) === LABELS[i], 'Chinese locator: ' + locator.kind + '/' + i))
  check(locatorLabel({ kind: 'line', line_start: 3, line_end: 3 }) === '第 3 行', 'single line label')
  const original = '/api/v1/files/source'
  check(sourceLocationView({ page: 2, mapping: 'region', partial: true }, original).href === original + '#page=2', 'legacy PDF page fragment retained')
  check(sourceLocationView(location(LOCATORS[1]!), original).href === original, 'CSV/Office never invent a page fragment or claim row jumping')
  for (const locator of [{ kind: 'unknown', page: 1 }, { kind: 'page', page: 0 }, { kind: 'page', page: '1' }, { kind: 'page', page: true }, { kind: 'line', line_start: 5, line_end: 1 }]) {
    const view = sourceLocationView({ locator, page: 1 }, original)
    check(view.label.includes('不可用') && view.href === original, 'invalid locator cannot borrow legacy page: ' + JSON.stringify(locator))
  }
  check(sourceLocationView({ locator: LOCATORS[1], page: 1 }, original).label.includes('不可用'), 'conflicting PDF alias rejected')
  check(sourceLocationView({ ...location(LOCATORS[0]!), mapping: 'unrecognized', partial: true }, original).mapping.includes('映射未知') && sourceLocationView({ ...location(LOCATORS[0]!), partial: true }, original).mapping.includes('部分覆盖'), 'partial coverage is distinct from unknown mapping')
  check(parseStatus({}).text === '未提供分段状态', 'missing metadata never claims success')
  check(parseStatus({ segments: [null, { status: 'other' }], parse_diagnostics: [null] }).segments.length === 2, 'malformed open diagnostics fail safely')

  const actualFetch = window.fetch, root = document.createElement('div'), doc = ref('fe2-0')
  document.body.append(root)
  let currentIndex = 0, resultMode: 'partial' | 'full' | 'failed' | 'empty' | 'unverified' | 'missing' = 'partial'
  const content = '可见😀内容。\n\n演讲者备注：请核对设备。'.replace(/\n/g, String.fromCharCode(10))
  const visible = '可见😀内容。', notesStart = Array.from(visible + String.fromCharCode(10, 10)).length
  const mixedLocations: ApiSchemas['SourceLocation'][] = [
    { ...location({ kind: 'slide', slide: 2, part: 'visible' }, Array.from(visible).length), start: 100, end: 100 + Array.from(visible).length },
    { ...location({ kind: 'slide', slide: 2, part: 'notes' }, Array.from(content).length), start: 100 + notesStart, end: 100 + Array.from(content).length },
  ]
  const chunks = (i: number) => [{
    id: 'fe2-chunk-' + i, parent_id: null, kind: 'child', seq: 0, revision_id: 'rev-' + i, revision: 1, enabled: true,
    content: i === 10 ? content : `已验证的设备检验结果 ${i}。`, context_header: '', source_start: i === 10 ? 100 : 0, source_end: i === 10 ? 100 + Array.from(content).length : 18,
    source_locations: i === 10 ? mixedLocations : i === 11 ? [] : [location(LOCATORS[i]!, 18)], warnings: [], precise_location: true, edit_version: 1,
  }]
  const response = (data: unknown) => new Response(JSON.stringify(data), { headers: { 'Content-Type': 'application/json' } })
  const diagnostics = () => ({
    parse_outcome: resultMode === 'full' ? 'succeeded' : resultMode === 'failed' || resultMode === 'empty' ? 'failed' : 'partially_succeeded',
    segments: resultMode === 'empty' ? [{ locator: LOCATORS[9], status: 'empty' }] : resultMode === 'unverified' ? [{ locator: LOCATORS[0], status: 'ok', provider_status: 'unverified' }] : [
      { locator: LOCATORS[0], status: resultMode === 'failed' ? 'failed' : 'ok', ...(resultMode === 'failed' ? { error_code: 'recognition_failed' } : {}) },
      ...(resultMode === 'full' ? [] : [
        { locator: { kind: 'page', page: 3 }, status: 'failed', error_code: 'recognition_failed' },
        { locator: LOCATORS[1], status: 'failed', error_code: 'sheet_read_failed' },
        { locator: LOCATORS[3], status: 'failed', error_code: 'recognition_failed' },
        { locator: LOCATORS[9], status: 'failed', error_code: 'resource_missing' },
        { locator: LOCATORS[2], status: 'empty' },
      ]),
    ],
    parse_diagnostics: [
      { code: 'encoding_selected', severity: 'info', message: '采用明确声明的编码', details: { encoding: 'UTF-8', source: 'bom' } },
      { code: 'encoding_fallback', message: '未声明编码，使用候选编码', details: { encoding: 'GB18030', source: 'fallback' } },
      { code: 'encoding_failed', message: '无法可靠解码', severity: 'error' },
      { code: 'formula_cache_missing', message: 'B2 无公式缓存', locator: LOCATORS[1], details: { cell: 'B2' } },
      { code: 'hidden_region', message: '包含隐藏列', locator: LOCATORS[1], details: { columns: 'C:D' } },
      { code: 'resource_missing', message: '缺少图片', locator: LOCATORS[9], details: { reference: '../png/设备.png' } },
      { code: 'resource_ambiguous', message: '同名图片有两份', details: { filename: '设备.png' } },
      { code: 'recognition_failed', message: '第二张识别失败', locator: LOCATORS[3] },
      { code: 'future_diagnostic', message: '<img src=x onerror=window.fe2Attack=1>' },
    ],
  })
  window.fetch = async (input, init) => {
    const url = new URL(String(input), window.location.origin)
    if (!url.pathname.startsWith('/api/v1/')) return actualFetch(input, init)
    const row = chunks(currentIndex)[0]!
    if (url.pathname.endsWith('/chunks')) return response({ document_id: doc.value, filename: FILENAMES[currentIndex] || 'notes.pptx', source_file_id: 'source', draft_set_id: 'set', generation_id: 'gen', is_current: !url.searchParams.has('draft_set_id'), core_version: 'PF-1', items: resultMode === 'empty' ? [] : [row], parents: [], total: resultMode === 'empty' ? 0 : 1, offset: 0, limit: 100, warnings: ['formula_cache_missing'] })
    if (url.pathname.endsWith('/generations')) return response(resultMode === 'missing' ? [] : [{ id: 'gen', document_id: doc.value, status: 'completed', draft_set_id: 'history', created_at: '2026-10-27T00:00:00Z', is_current: false, resources: [], diagnostics: diagnostics() }])
    if (url.pathname.endsWith('/parsing')) return response({ id: 'attempt', parser: 'builtin', mineru_mode: '', artifacts: [], retry_count: 0, wait_windows: [] })
    if (url.pathname.endsWith('/check')) return response({ chunk: row, check: { checks: [], warning_count: 0, blocker_count: 0, rules_version: 'test', body_hash: 'hash', id: 'check' } })
    if (url.pathname.endsWith('/indexing')) return response({ status: 'unconfirmed', enabled: true, searchable: false, retry_count: 0 })
    if (url.pathname.includes('/chunks/fe2-chunk-')) return response(row)
    if (url.pathname.endsWith('/processing/preview')) return response({ chunking: {}, input_sha256: 'hash', current_children: 1, edited_children: 0, confirmed_children: 0, active_children: 0, disabled_children: 0, pipeline_version: 'PF-1', preview_token: 'preview' })
    throw new Error('Unexpected fixture request: ' + url.pathname)
  }
  const app = createApp(defineComponent({ setup: () => () => h(DraftPreview, { documentId: doc.value }) }))
  app.component('t-button', Button).component('t-dialog', Dialog)
  const dialog = () => document.querySelector('.draft-preview-dialog')!
  const report = () => dialog().querySelector('.draft-parse-report')!
  const source = () => dialog().querySelector('.draft-source')!
  const button = (label: string) => { const found = [...dialog().querySelectorAll<HTMLButtonElement>('button')].find(item => item.textContent?.trim() === label); if (!found) throw new Error('Missing button: ' + label); return found }
  async function reload() { button('刷新草稿').click(); await nextTick(); await until(() => !!dialog()?.querySelector('.draft-parse-report') && !dialog()?.textContent?.includes('正在读取持久化草稿')); }
  try {
    app.mount(root)
    await until(() => dialog()?.querySelector('.draft-source'))
    for (let i = 0; i < LOCATORS.length; i++) {
      if (i) { currentIndex = i; doc.value = 'fe2-' + i; await nextTick(); await until(() => dialog()?.querySelector('h3')?.textContent === FILENAMES[i] && !!dialog()?.querySelector('.draft-source')) }
      check(source().textContent!.includes(LABELS[i]!), 'draft UI locator ' + i)
      check(source().textContent!.includes('文字命中'), 'exact match label ' + i)
      check(source().querySelector('a')?.getAttribute('href') === original + (i === 0 ? '#page=1' : ''), 'source target ' + i)
      check(!source().textContent!.includes('undefined'), 'no undefined page ' + i)
      if (i) check(!dialog().querySelector('.draft-toolbar')!.textContent!.includes('PDF'), 'original action is format-neutral ' + i)
      if (i === 5 || i === 6) check(!source().textContent!.includes('页'), 'DOCX/HTML never claims a page ' + i)
    }
    check(report().textContent!.includes('部分解析成功') && report().querySelectorAll('[data-segment-status=failed]').length === 4, 'partial parse lists failed page/sheet/slide/resource')
    check(report().textContent!.includes('无文字') && report().textContent!.includes('解析成功'), 'ok, failed and empty segments remain distinct')
    for (const text of ['公式结果不可用', '隐藏区域', '编码回退', 'GB18030', '编码来源：候选编码回退', '同批资源缺失', '同批资源重名', '文字识别失败', 'BOM 声明', '单元格：B2', '列：C:D']) check(report().textContent!.includes(text), 'readable diagnostic: ' + text)
    check(!report().querySelector('img'), 'diagnostic text cannot inject HTML')
    await onPreview?.('partial')
    resultMode = 'full'; await reload(); check(report().querySelector('[role=status]')?.textContent === '完整解析成功', 'full parse outcome')
    resultMode = 'failed'; await reload(); check(report().querySelector('[role=status]')?.textContent === '解析失败', 'failed parse outcome')
    resultMode = 'unverified'; await reload(); check(report().textContent!.includes('部分解析成功') && report().textContent!.includes('覆盖未验证') && !report().querySelector('[data-segment-status=failed]'), 'unverified PDF coverage is not OCR failure')
    resultMode = 'missing'; await reload(); check(report().textContent!.includes('未提供分段状态'), 'missing generation cannot borrow other metadata')
    resultMode = 'empty'; await reload(); check(report().textContent!.includes('解析失败') && !!dialog().querySelector('.empty-state'), 'empty body never displayed as successful draft')
    resultMode = 'partial'; currentIndex = 10; doc.value = 'fe2-10'
    await until(() => dialog()?.querySelector('[data-content-part=notes]'))
    check(dialog().querySelector('[data-content-part=notes]')?.getAttribute('aria-label') === '第 2 张幻灯片 · 演讲者备注', 'speaker notes region is named for screen readers')
    check(dialog().querySelector('[data-content-part=notes] .rich-markdown')?.textContent?.includes('请核对设备') && !dialog().querySelector('[data-content-part=visible]')?.textContent?.includes('请核对设备'), 'mixed chunk separates notes from visible slide content')
    check(getComputedStyle(dialog().querySelector('[data-content-part=notes]')!).borderStyle === 'dashed', 'notes are visually distinct without relying on color')
    check(draftContentParts(content, mixedLocations, 100).map(part => part.content).join('') === content, 'Unicode source slicing preserves all body text')
    check(draftContentParts(content, mixedLocations, 100, false).length === 1 && draftContentParts(content, mixedLocations.map(loc => ({ ...loc, partial: true })), 100).length === 1, 'edited and partial locations never mislabel current body spans')
    await onPreview?.('notes')
    button('编辑 Markdown 正文').click(); await nextTick(); button('预览修改效果').click(); await nextTick()
    check(dialog().querySelector('.chunk-editor [role=note]')?.textContent?.includes('无法可靠按来源分段'), 'edit preview warns that source spans cannot follow edited text')
    button('取消编辑').click(); await nextTick()
    const select = dialog().querySelector<HTMLSelectElement>('[aria-label=草稿版本]')!
    select.value = 'history'; select.dispatchEvent(new Event('change', { bubbles: true }))
    await until(() => dialog()?.textContent?.includes('正在查看历史草稿') && !!dialog()?.querySelector('[data-content-part=notes]'))
    check(!dialog().querySelector('.chunk-review'), 'historical notes draft stays read-only')
    button('重建草稿').click(); await until(() => !!dialog()?.querySelector('.draft-rebuild'))
    check(dialog().querySelector('.draft-rebuild')!.textContent!.includes('解析产物') && !dialog().querySelector('.draft-rebuild')!.textContent!.includes('ZIP'), 'rebuild copy is engine-neutral')
    return checks
  } finally { app.unmount(); root.remove(); window.fetch = actualFetch }
}

// Screenshot-only fixture uses the same PF-1 shape; caller owns its cleanup.
export function mountDraftLocatorVisual() {
  const content = '已验证的设备检验结果😀。\n\n演讲者备注：说明现场检查范围。'.replace(/\n/g, String.fromCharCode(10))
  const split = Array.from('已验证的设备检验结果😀。' + String.fromCharCode(10, 10)).length
  const root = document.createElement('div'); root.style.cssText = 'max-width:760px;margin:32px auto;padding:20px;background:white'; document.body.append(root)
  const app = createApp(RichDraftContent, { content, scope: { documentId: 'visual', generationId: null, resourceUrls: [] }, sourceStart: 0, sourceLocations: [
    location({ kind: 'slide', slide: 2, part: 'visible' }, split),
    { ...location({ kind: 'slide', slide: 2, part: 'notes' }, Array.from(content).length), start: split },
  ] })
  app.mount(root)
  return () => { app.unmount(); root.remove() }
}
