// Run in a real browser against this worktree's Vite server:
// await (await import('/tests/source-preview.browser.ts')).runSourcePreviewRegression()
// Synthetic originals are local buffers; file HTTP and citations are mocked.
// This proves rendering/UI behavior, not a live parser/model ingestion route.
import { createApp, h, nextTick, reactive } from 'vue'
import JSZip from 'jszip'
import * as XLSX from 'xlsx'
import SourcePreview from '../src/components/source/SourcePreview.vue'
import SourceReader from '../src/components/source/SourceReader.vue'
import TDesign from 'tdesign-vue-next'
import LiveCitationDrawer from '../src/components/chat/LiveCitationDrawer.vue'
import type { Evidence } from '../src/api/qa'
import { jsonLineRange, sanitizePreview } from '../src/components/source/previewModel'

const sleep = () => new Promise(r => setTimeout(r, 15))
const until = async (check: () => unknown) => { const end = Date.now() + 15000; while (!check()) { if (Date.now() > end) throw new Error('source-preview browser test timed out'); await sleep() }; await nextTick() }
const encode = (text: string) => new TextEncoder().encode(text)
const zip = async (files: Record<string, string>) => { const archive = new JSZip(); Object.entries(files).forEach(([name, text]) => archive.file(name, text)); return archive.generateAsync({ type: 'uint8array' }) }
const png = 'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+aLXcAAAAASUVORK5CYII='
const hash = 'a'.repeat(64)
export async function runSourcePreviewRegression() {
  const originalFetch = window.fetch, checks: string[] = [], requests: string[] = []
  const root = document.createElement('div'); document.body.append(root)
  root.style.cssText = 'position:relative;width:100%;max-width:375px;margin:0 auto;background:white;color:#234;z-index:99999'
  let body: Uint8Array = encode('first\nunique evidence\nlast'), status = 200, declaredLength = 0, delay = false
  let imageVersion = ''
  const props = reactive({ url: '/api/v1/files/frozen?version=' + hash, filename: 'source.txt', format: 'txt', location: { locator: { kind: 'line', line_start: 2, line_end: 2 }, mapping: 'exact' } as unknown, quote: 'unique evidence', precise: true, attemptId: '', generationId: '' })
  window.fetch = async (input, init) => {
    const url = new URL(String(input), location.origin)
    requests.push(url.href)
    if (url.origin !== location.origin || !url.pathname.startsWith('/api/v1/files/')) throw new Error('Unexpected external request: ' + url.href)
    if (url.searchParams.get('version') !== (imageVersion || hash)) throw new Error('Lost frozen source version')
    if (url.pathname.endsWith('/view')) {
      if (!imageVersion || url.searchParams.get('attempt_id') !== 'image-attempt' || url.searchParams.get('generation_id') !== 'image-generation') throw new Error('Lost frozen image identities')
      const resource = 'source.' + props.format
      return new Response(JSON.stringify({source_version:imageVersion,attempt_id:'image-attempt',generation_id:'image-generation',current:false,units:[{locator:{kind:'image',resource},text:''}],diagnostics:[],warnings:[],manifest:null,resources:[{reference:resource,sha256:imageVersion,media_type:props.format==='png'?'image/png':'image/jpeg',url:'/api/v1/documents/image/artifacts/original'}]}))
    }
    if (delay) await new Promise<void>((resolve, reject) => { init?.signal?.addEventListener('abort', () => reject(new DOMException('AbortError', 'AbortError'))); setTimeout(resolve, 200) })
    return new Response(init?.method === 'HEAD' ? null : new Uint8Array(body), { status, headers: { 'Content-Length': String(declaredLength || body.length) } })
  }
  const check = (value: unknown, label: string) => { if (!value) throw new Error(label); checks.push(label) }
  const app = createApp({ render: () => h(SourcePreview, props) })
  const ready = () => until(() => root.querySelector('[aria-busy="false"]'))
  async function show(format: string, data: Uint8Array, location: unknown, quote = '') {
    imageVersion = ''
    if (format === 'png' || format === 'jpg') {
      const digest = await crypto.subtle.digest('SHA-256', new Uint8Array(data))
      imageVersion = Array.from(new Uint8Array(digest)).map(v => v.toString(16).padStart(2,'0')).join('')
    }
    props.url = '/api/v1/files/frozen?version=' + (imageVersion || hash)
    props.attemptId = imageVersion ? 'image-attempt' : ''; props.generationId = imageVersion ? 'image-generation' : ''
    body = data; props.filename = 'source.' + (format === 'markdown' ? 'md' : format); props.format = format; props.location = location; props.quote = quote
    await nextTick(); await ready()
    check(!root.querySelector('[role="alert"]'), format + ' original preview succeeds')
  }
  const locate = (locator: object, mapping = 'exact', partial = false) => ({ locator, mapping, partial })
  const click = (selector: string) => { const button = root.querySelector<HTMLButtonElement>(selector); if (!button) throw new Error('Missing ' + selector); button.click() }
  try {
    app.mount(root); await ready()
    check(root.querySelector('mark')?.textContent === 'unique evidence', 'TXT line jump verifies unique text before exact highlight')
    check(root.querySelector('[data-source-target="true"]') === document.activeElement, 'keyboard focus reaches verified source target')
    props.precise = false; await nextTick(); await until(() => root.textContent?.includes('定位精度受限'))
    check(!root.querySelector('mark'), 'limited-precision evidence never receives original-text exact highlight')
    props.precise = true
    props.location = locate({ kind: 'line', line_start: 999, line_end: 1000 }); await nextTick(); await until(() => root.textContent?.includes('未找到此结构'))
    check(!root.querySelector('[data-source-target="true"]'), 'out-of-range lines remain unavailable without nearest-line guesses')
    await show('markdown', encode('# Heading\n![remote](https://invalid.test/image)\ntext'), locate({ kind: 'line', line_start: 2, line_end: 2 }))
    check(!root.querySelector('img'), 'Markdown source does not load referenced remote images')
    await show('html', encode('<html><script>window.__sourceExecuted=true</script><img src="https://invalid.test/evil"><iframe src="https://invalid.test/frame"></iframe></html>'), locate({ kind: 'block', block_index: 0, block_kind: 'paragraph' }))
    check(root.textContent?.includes('<script>') && !!root.querySelector('.hljs-tag'), 'HTML shows syntax-highlighted source')
    check(!root.querySelector('iframe,script,img,link') && !(window as unknown as { __sourceExecuted?: boolean }).__sourceExecuted, 'HTML never renders uploaded markup, scripts or frames')
    check(root.textContent?.includes('定位不可用'), 'HTML structural locator does not invent a source-line mapping')
    await show('json', encode('{\n  "设备": [\n    {"值": 42}\n  ]\n}'), locate({ kind: 'json_path', path: '$.设备[0].值' }), '42')
    check(root.querySelector('[data-source-target="true"]')?.getAttribute('aria-label') === '第 3 行', 'JSON path is resolved to actual unchanged source line')
    check(jsonLineRange('{"a":1,"a":2}', '$.a') === undefined, 'duplicate JSON keys are ambiguous and not jump targets')
    const docx = await zip({ 'word/document.xml': '<w:document xmlns:w="urn:w" xmlns:a="urn:a" xmlns:r="urn:r"><w:body><w:p><w:r><w:t>before</w:t></w:r></w:p><w:p><w:r><w:t>unique </w:t></w:r><w:r><w:b/><w:t>evidence</w:t></w:r></w:p><w:tbl><w:tr><w:tc><w:p><w:r><w:t>table evidence</w:t></w:r></w:p></w:tc></w:tr></w:tbl><w:p><a:blip r:link="external"/></w:p></w:body></w:document>', 'word/_rels/document.xml.rels': '<Relationships><Relationship Id="external" Target="https://invalid.test/docx-image" TargetMode="External"/></Relationships>' })
    await show('docx', docx, locate({ kind: 'block', block_index: 1, block_kind: 'paragraph' }), 'unique evidence')
    check(root.querySelector('mark')?.parentElement?.textContent?.includes('unique') && root.querySelectorAll('mark').length === 2, 'DOCX unique text highlight spans actual formatted text nodes')
    props.location = locate({ kind: 'block', block_index: 2, block_kind: 'table' }, 'region', true); await nextTick(); await until(() => root.textContent?.includes('部分覆盖'))
    check(!!root.querySelector('[data-source-target="true"] table') && !root.querySelector('mark'), 'DOCX table locator gives region and partial coverage without exact highlight')
    props.location = locate({ kind: 'block', block_index: 2, block_kind: 'paragraph' }); await nextTick(); await until(() => root.textContent?.includes('未找到此结构'))
    check(!root.querySelector('[data-source-target="true"]'), 'DOCX block-kind mismatch does not silently jump to another structure')
    const pptx = await zip({ 'ppt/presentation.xml': '<p:presentation xmlns:p="urn:p" xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"><p:sldIdLst><p:sldId id="256" r:id="rId3"/></p:sldIdLst></p:presentation>', 'ppt/_rels/presentation.xml.rels': '<Relationships><Relationship Id="rId3" Target="/ppt/slides/slide4.xml"/></Relationships>', 'ppt/slides/slide4.xml': '<p:sld xmlns:p="urn:p" xmlns:a="urn:a"><p:sp><a:p><a:r><a:t>visible evidence</a:t></a:r></a:p></p:sp></p:sld>', 'ppt/slides/_rels/slide4.xml.rels': '<Relationships><Relationship Id="rIdNotes" Target="../notesSlides/notesSlide2.xml"/><Relationship Id="ext" Target="https://invalid.test/pptx" TargetMode="External"/></Relationships>', 'ppt/notesSlides/notesSlide2.xml': '<p:notes xmlns:p="urn:p" xmlns:a="urn:a"><p:sp><p:ph type="body"/><a:p><a:r><a:t>notes evidence</a:t></a:r></a:p></p:sp></p:notes>' })
    await show('pptx', pptx, locate({ kind: 'slide', slide: 1, part: 'notes' }), 'notes evidence')
    check(root.querySelector('[data-source-target="true"]')?.textContent?.includes('演讲者备注') && root.querySelector('mark')?.textContent === 'notes evidence', 'PPTX notes target follows presentation relationship order, separate from visible content')
    const workbook = XLSX.utils.book_new(), sheet = XLSX.utils.aoa_to_sheet([['header', 'code'], ['row2', '00123'], ['row3', 42]])
    sheet['!rows'] = [ {}, { hidden: true } ]; sheet['!cols'] = [{}, { hidden: true }]
    XLSX.utils.book_append_sheet(workbook, sheet, '设备😀')
    const xlsx = new Uint8Array(XLSX.write(workbook, { type: 'array', bookType: 'xlsx', cellStyles: true }))
    await show('xlsx', xlsx, locate({ kind: 'sheet_row', sheet: '设备😀', row: 2, hidden: true }), '00123')
    check(root.querySelector('[data-source-target="true"]')?.textContent?.includes('00123'), 'XLSX uses exact sheet and original row without losing leading-zero strings')
    check(root.textContent?.includes('隐藏区域'), 'XLSX hidden areas are explicitly labelled')
    props.quote = 'B2'; await nextTick(); await until(() => root.textContent?.includes('结构区域定位'))
    check(!root.querySelector('mark'), 'XLSX cell address labels cannot masquerade as original quoted content')
    props.location = locate({ kind: 'sheet_row', sheet: 'other', row: 2 }); await nextTick(); await until(() => root.textContent?.includes('未找到此结构'))
    check(!root.querySelector('[data-source-target="true"]'), 'XLSX missing sheet does not fall back to another sheet with same row number')
    await show('csv', encode('a,b\r\n"multi\nline",00123\r\nend,42'), locate({ kind: 'sheet_row', sheet: '', row: 2 }), '00123')
    check(root.querySelector('[data-source-target="true"]')?.textContent?.includes('00123') && root.querySelectorAll('.source-unit').length === 3, 'CSV really jumps to logical record row, respecting quoted multiline fields')
    const raster = Uint8Array.from(atob(png), c => c.charCodeAt(0))
    await show('png', raster, locate({ kind: 'image', resource: 'source.png', bbox: [0, 0, 1, 1] }))
    check(root.querySelector('img')?.getAttribute('src')?.startsWith('blob:'), 'PNG displays original raster, with no fabricated OCR text highlight')
    props.location = locate({ kind: 'image', resource: 'other.png' }); await nextTick(); await until(() => root.textContent?.includes('未找到此结构'))
    check(!root.querySelector('[data-source-target="true"]'), 'different image resource does not falsely match original image')
    const jpeg = await new Promise<Uint8Array>(resolve => { const canvas = document.createElement('canvas'); canvas.width = canvas.height = 2; canvas.toBlob(async blob => resolve(new Uint8Array(await blob!.arrayBuffer())), 'image/jpeg') })
    await show('jpg', jpeg, locate({ kind: 'image', resource: 'source.jpg' }))
    check(!!root.querySelector('img'), 'JPG displays the original raster')
    const clean = sanitizePreview('<div><script>alert(1)</script><img src="https://invalid.test/remote" onerror="alert(2)"><span style="background:url(https://invalid.test/css)">ok</span><iframe></iframe></div>')
    check(!clean.includes('https:') && !clean.includes('onerror') && !clean.includes('<script') && !clean.includes('<iframe'), 'Office sanitizer strips external resources, active markup and CSS URLs')
    check(jsonLineRange('{"a":{"v":1},"a":{"v":2}}', '$.a.v') === undefined, 'duplicate JSON ancestor also prevents ambiguous descendant jump')
    await show('txt', encode(Array.from({ length: 161 }, (_, i) => 'line ' + (i + 1)).join(String.fromCharCode(10))), locate({ kind: 'line', line_start: 161, line_end: 161 }), 'line 161')
    check(root.querySelector('[data-source-target="true"]')?.textContent?.includes('line 161') && root.querySelectorAll('.source-unit').length === 1, 'locator jumps across virtual preview windows to original line 161')
    click('nav button'); await nextTick()
    check(root.querySelectorAll('.source-unit').length === 80 && root.textContent?.includes('line 81'), 'previous group browses original content without inventing page numbers')
    body = encode('not a ZIP'); props.filename = 'broken.docx'; props.format = 'docx'; await nextTick(); await ready()
    check(!!root.querySelector('[role="alert"]') && !!root.querySelector('a[download]'), 'damaged Office file fails visibly and still offers original download')
    body = encode('{invalid json'); props.filename = 'broken.json'; props.format = 'json'; await nextTick(); await ready()
    check(!!root.querySelector('[role="alert"]'), 'malformed JSON never produces a successful source preview')
    declaredLength = 26 * 1024 * 1024; props.filename = 'huge.txt'; props.format = 'txt'; await nextTick(); await ready()
    check(root.textContent?.includes('原文件超过预览上限') && !!root.querySelector('a[download]'), 'large original fails with explicit size limit and download recovery')
    declaredLength = 0; status = 409; click('[role="alert"] button'); await nextTick(); await ready()
    check(root.textContent?.includes('原文件版本不一致'), 'GET source-version mismatch has visible failure message')
    status = 200; body = encode('recovered'); click('[role="alert"] button'); await nextTick(); await ready()
    check(root.textContent?.includes('recovered'), 'preview failure can be retried successfully')
    delay = true; props.filename = 'cancel.txt'; await nextTick(); await until(() => root.textContent?.includes('正在读取')); click('[role="status"] button'); await ready()
    check(root.textContent?.includes('已取消'), 'slow fetch has visible loading and keyboard-operable cancel action')
    delay = false
    status = 404; click('[role="alert"] button'); await nextTick(); await ready()
    check(root.textContent?.includes('已删除或不可访问'), 'deleted source fails visibly with original evidence preserved')
    status = 200; body = encode('recovered again'); click('[role="alert"] button'); await nextTick(); await ready()
    check(root.textContent?.includes('recovered again'), 'deleted/unavailable source can be retried')
    check(requests.every(url => new URL(url).origin === location.origin), 'all preview fetches stay on the versioned same-origin source boundary')
    check(root.scrollWidth <= root.clientWidth + 1, 'preview fits 375px container without page-level horizontal overflow')
  } finally { app.unmount(); root.remove(); window.fetch = originalFetch }

  const citationRoot = document.createElement('div'); document.body.append(citationRoot)
  const evidence: Evidence = { ref_no: 1, actual_text: 'line evidence', knowledge_base_name: 'frozen KB', document_name: 'source.txt', source_format: 'txt', source_object_id: 'frozen', source_version: hash, revision_id: 'frozen-revision', content_hash: hash, location_status: 'located', source_locations: [{ locator: { kind: 'line', line_start: 2, line_end: 2 }, mapping: 'exact' }], segments: [{ chunk_id: 'chunk', revision_id: 'frozen-revision', actual_text: 'line evidence', content_hash: hash, location_status: 'located', source_locations: [{ locator: { kind: 'line', line_start: 2, line_end: 2 }, mapping: 'exact' }] }] }
  window.fetch = async (input, init) => { const url = new URL(String(input), location.origin); if (url.searchParams.get('version') !== hash) throw new Error('lost source version'); return new Response(init?.method === 'HEAD' ? null : encode('before\nline evidence\nafter')) }
  const citationApp = createApp(LiveCitationDrawer, { evidence })
  try {
    citationApp.mount(citationRoot); await until(() => citationRoot.querySelector('.citation-locators button'))
    ;(citationRoot.querySelector('.citation-locators button') as HTMLButtonElement).click()
    await until(() => citationRoot.querySelector('.source-preview mark'))
    check(citationRoot.querySelector('mark')?.textContent === 'line evidence', 'citation drawer opens versioned SourcePreview at the frozen segment locator')
    check(!citationRoot.textContent?.includes('原 PDF') && !citationRoot.querySelector('[href*="#page="]'), 'non-PDF citation never fabricates PDF page navigation')
  } finally { citationApp.unmount(); citationRoot.remove(); window.fetch = originalFetch }
  return { passed: checks.length, checks }
}


interface SourceFixture { format: string; filename: string; base64: string; location?: unknown; quote?: string }
// Also usable interactively for visual/keyboard QA; caller must invoke cleanup.
export async function mountSourceFixture(fixture: SourceFixture) {
  const originalFetch = window.fetch, root = document.createElement('div')
  root.style.cssText = 'position:fixed;inset:0;background:#f5f8f5;z-index:99999;overflow:auto;padding:12px'
  document.body.append(root)
  const bytes = Uint8Array.from(atob(fixture.base64), c => c.charCodeAt(0))
  window.fetch = async (input, init) => {
    const url = new URL(String(input), location.origin)
    if (url.pathname !== '/api/v1/files/fixture' || url.searchParams.get('version') !== hash) throw new Error('Unexpected fixture request')
    return new Response(init?.method === 'HEAD' ? null : bytes)
  }
  const evidence: Evidence = { ref_no: 1, actual_text: fixture.quote || '原件预览检查', content_hash: hash, knowledge_base_name: '合成样本回归', document_name: fixture.filename, source_format: fixture.format, source_object_id: 'fixture', source_version: hash, revision_id: 'fixture-revision', location_status: fixture.location ? 'located' : 'unavailable', source_locations: fixture.location ? [fixture.location as Evidence['source_locations'] extends (infer T)[] | undefined ? T : never] : [] }
  const app = createApp(LiveCitationDrawer, { evidence }); app.mount(root)
  const cleanup = () => { app.unmount(); root.remove(); window.fetch = originalFetch }
  try {
    await until(() => root.querySelector('.citation-source-preview'))
    ;(root.querySelector('.citation-locators button') || root.querySelector('.citation-source-preview') as HTMLElement).dispatchEvent(new MouseEvent('click', { bubbles: true }))
    await until(() => root.querySelector('.source-preview[aria-busy="false"]'))
    if (root.querySelector('.source-preview [role="alert"]')) throw new Error(root.querySelector('.source-preview [role="alert"]')?.textContent || 'Fixture failed')
    return { root, cleanup }
  } catch(error) { cleanup(); throw error }
}

export async function runSourceFixtureRegression(fixtures: SourceFixture[]) {
  const checks: string[] = []
  for (const fixture of fixtures) {
    const { root, cleanup } = await mountSourceFixture(fixture)
    try {
      if (!root.querySelectorAll('.source-unit').length) throw new Error('Empty fixture preview: ' + fixture.filename)
      if (fixture.location && !root.querySelector('[data-source-target="true"]')) throw new Error('Fixture target not found: ' + fixture.filename)
      if (root.querySelector('iframe')) throw new Error('Uploaded original must not be a frame')
      if (fixture.format === 'html' && root.querySelector('.source-unit img, .source-unit script')) throw new Error('HTML rendered instead of source')
      checks.push(fixture.filename + ': original rendered' + (fixture.location ? ', source structure verified' : ''))
    } finally { cleanup() }
  }
  return { passed: checks.length, checks }
}


// Covers the real, teleported reader dialog as well as the spreadsheet renderer.
export async function runSpreadsheetReaderRegression() {
  const originalFetch = window.fetch, checks: string[] = []
  const root = document.createElement('div'); document.body.append(root)
  const workbook = XLSX.utils.book_new()
  XLSX.utils.book_append_sheet(workbook, XLSX.utils.aoa_to_sheet([
    ['验收项目', '数量', '说明'],
    ...Array.from({ length: 80 }, (_, index) => [`独立样本-${index + 1}`, index + 1, '长说明，用于验证统一列宽与完整原文浏览。']),
  ]), '验收表')
  const bytes = new Uint8Array(XLSX.write(workbook, { type: 'array', bookType: 'xlsx' }))
  window.fetch = async () => new Response(bytes)
  const app = createApp(SourceReader, { url: '/api/v1/files/fixture?version=' + hash, filename: 'reader.xlsx', format: 'xlsx' })
  app.use(TDesign)
  try {
    app.mount(root)
    await until(() => document.querySelector('.original-reader-dialog .source-preview[aria-busy="false"] .source-unit'))
    const dialog = document.querySelector<HTMLElement>('.original-reader-dialog')!
    const preview = dialog.querySelector<HTMLElement>('.source-preview')!
    const body = dialog.querySelector<HTMLElement>('.t-dialog__body')!
    const check = (value: unknown, label: string) => { if (!value) throw new Error(label); checks.push(label) }
    await until(() => Math.abs(dialog.getBoundingClientRect().width - dialog.offsetWidth) < 1)
    const sheet = preview.querySelector<HTMLElement>('.source-sheet-scroll')!
    const scrollable = [body, preview, sheet].some(element => ['auto', 'scroll'].includes(getComputedStyle(element).overflowY) && element.scrollHeight > element.clientHeight)
    check(scrollable, 'long spreadsheet has a working vertical scroll container inside the reader dialog')
    check(sheet.scrollHeight > sheet.clientHeight && sheet.getBoundingClientRect().bottom <= body.getBoundingClientRect().bottom, 'spreadsheet scrollbars remain reachable inside the visible dialog: ' + JSON.stringify({ sheet: sheet.getBoundingClientRect().toJSON(), body: body.getBoundingClientRect().toJSON(), heights: [sheet.scrollHeight, sheet.clientHeight] }))
    const rows = Array.from(preview.querySelectorAll<HTMLElement>('.source-unit')).slice(0, 3)
    const columns = rows.map(row => Array.from(row.querySelectorAll('td')).map(cell => cell.getBoundingClientRect()))
    check(columns.every(row => row.length === 3 && row.every((cell, index) => Math.abs(cell.left - columns[0]![index]!.left) < 1 && Math.abs(cell.width - columns[0]![index]!.width) < 1)), 'spreadsheet header and data rows share aligned columns')
    check(Array.from(preview.querySelectorAll('thead th')).map(cell => cell.textContent).join(',') === '行,A,B,C', 'spreadsheet exposes original column letters separately from cell values')
    check(rows[1]!.querySelectorAll('td')[1]!.textContent === '1', 'spreadsheet numeric value excludes the cell-address annotation')

    const navigation = preview.querySelector<HTMLElement>('nav')!
    const bounds = navigation.getBoundingClientRect(), viewport = body.getBoundingClientRect()
    check(bounds.top >= viewport.top && bounds.bottom <= viewport.bottom && bounds.bottom <= innerHeight, 'preview range and next-group control are visible before scrolling')
    const next = Array.from(navigation.querySelectorAll('button')).find(button => button.textContent === '下一组')!
    next.click(); await nextTick()
    check(preview.textContent?.includes('独立样本-80') && preview.querySelectorAll('.source-unit').length === 1 && next.disabled, 'next group reaches original row 81 and disables at the final row')
    navigation.querySelector<HTMLButtonElement>('button')!.click(); await nextTick()
    check(preview.querySelectorAll('.source-unit').length === 80 && navigation.querySelector<HTMLButtonElement>('button')!.disabled, 'previous group restores the first 80 rows without losing the first row')


    return { passed: checks.length, checks }
  } finally { app.unmount(); root.remove(); window.fetch = originalFetch }
}
