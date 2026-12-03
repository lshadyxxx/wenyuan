// Run on this worktree's Vite development page:
// await (await import('/tests/upload-dialog.browser.ts')).runUploadDialogRegression()
// Uses real components and isolated HTTP fixtures; never uploads business data.
import { createApp, defineComponent, h, nextTick, ref } from 'vue'
import { createMemoryHistory, createRouter } from 'vue-router'
import { Button, Dialog } from 'tdesign-vue-next'
import UploadDialog from '../src/components/knowledge-base/UploadDialog.vue'
import DocumentList from '../src/components/knowledge-base/DocumentList.vue'
import ProcessingTasks from '../src/components/tasks/ProcessingTasks.vue'
import { taskDocumentParsers, type UploadCapabilities, type ProcessingTask } from '../src/api/documents'
import type { ApiSchemas } from '../src/api/generated'
import type { KnowledgeBase } from '../src/api/knowledgeBases'

export async function runUploadDialogRegression() {
  const checks: string[] = []
  function check(value: unknown, label: string) { if (!value) throw new Error(label); checks.push(label) }
  async function until(test: () => unknown) {
    const end = Date.now() + 6000
    while (!test()) {
      if (Date.now() > end) {
        const summaries = [...document.querySelectorAll('.task-format-summary')].map(item => (item.textContent || '').replace(/\s+/g, ' ').trim())
        throw new Error('Timed out: ' + String(test) + ' :: task-format-summary=' + JSON.stringify(summaries))
      }
      await new Promise(resolve => setTimeout(resolve, 10))
    }
    await nextTick()
  }
  const response = (data: unknown, status = 200) => new Response(JSON.stringify(data), { status, headers: { 'Content-Type': 'application/json' } })
  const engine = (engine: 'builtin' | 'mineru_cloud' | 'lightweight' | 'markitdown', available = true, reason: string | null = null): ApiSchemas['EngineCapability'] => ({
    engine, available, reason, options: engine === 'mineru_cloud' ? { mineru_mode: { values: ['vlm', 'pipeline'], default: 'pipeline' } } : {},
  })
  const cap: UploadCapabilities = { formats: [
    { format: 'pdf', extensions: ['.pdf'], default_engine: 'mineru_cloud', engines: [engine('builtin'), engine('mineru_cloud')] },
    { format: 'docx', extensions: ['.docx'], default_engine: 'builtin', engines: [engine('builtin'), engine('markitdown', false, '依赖尚未配置')] },
    { format: 'xlsx', extensions: ['.xlsx'], default_engine: 'builtin', engines: [engine('builtin')] },
    { format: 'txt', extensions: ['.txt'], default_engine: 'lightweight', engines: [engine('lightweight')] },
    { format: 'markdown', extensions: ['.md', '.markdown'], default_engine: 'lightweight', engines: [engine('lightweight'), engine('builtin')] },
    { format: 'png', extensions: ['.png'], default_engine: 'mineru_cloud', engines: [engine('mineru_cloud', false, 'MinerU 密钥不可用'), engine('builtin')] },
    { format: 'html', extensions: ['.html', '.htm'], default_engine: 'builtin', engines: [engine('builtin', false, '尚未验证，暂未开放')] },
  ], max_files: 5, max_file_bytes: 100, max_batch_bytes: 180, max_pdf_pages: 20, parsing_available: true, message: '按实际能力开放格式。' }
  const chunking = { strategy: 'auto', parent_child_enabled: true, parent_size: 4096, child_size: 384, chunk_size: 512, chunk_overlap: 80, token_limit: 0, languages: [], separators: [] }
  const defaults = { effective: chunking, overrides: {}, system_defaults: chunking, config_version: 1, preview_max_codepoints: 65536, preview_timeout_seconds: 5 }
  const kb: KnowledgeBase = { id: 'qa-upload-kb', name: '多格式测试库', description: '', type: 'document', processing_defaults: {}, config_version: 1, edit_version: 1, created_at: '2026-10-27T00:00:00Z', updated_at: '2026-10-27T00:00:00Z' }
  const actualFetch = window.fetch
  const originalApp = document.querySelector<HTMLElement>('#app'), originalDisplay = originalApp?.style.display
  if (originalApp) originalApp.style.display = 'none'
  const root = document.createElement('div'); document.body.append(root)
  const visible = ref(true), pinned = ref(true)
  let preflights = 0, rejectCheck = false, duplicate = false, uploadMode: 'ok' | 'unknown' | 'duplicate' = 'ok', uploaded = 0
  let manifest: Record<string, unknown> = {}, names: string[] = [], attempts: Record<string, unknown>[] = []
  let defaultsDelay = false, releaseDefaults: (() => void) | undefined
  const taskBase = { knowledge_base_id: kb.id, received_files: 1, parsed_pages: null, source_page_count: null,
    status: 'awaiting_parser', stage: 'waiting_parser_dispatch', mineru_mode: 'pipeline', created_at: kb.created_at, updated_at: kb.updated_at, started_at: null,
    dispatch_attempts: 0, dispatch_error_code: null, error_code: null, error_message: null, config_fingerprint: null }
  const tasks = [
    { ...taskBase, id: 'qa-upload-task-pdf', document_id: 'qa-upload-pdf', filename: '原文.pdf', format: 'pdf', source_page_count: 3, parsed_pages: 2 },
    { ...taskBase, id: 'qa-upload-task-docx', document_id: 'qa-upload-docx', filename: '报告.docx', format: 'docx' },
    { ...taskBase, id: 'qa-upload-task-txt', document_id: 'qa-upload-txt', filename: '旧文件.txt', format: 'txt' },
  ]
  const documents = tasks.map(task => ({ id: task.document_id, knowledge_base_id: kb.id, filename: task.filename, format: task.format, page_count: task.source_page_count,
    parser: task.format === 'docx' ? { engine: 'builtin', options: {}, sources: { engine: 'upload_override' } } : null,
    size_bytes: 20, created_at: kb.created_at, source_file_id: task.document_id + '-source', current_draft_set_id: null, task }))
  let pagedLookup = false, offsets: number[] = [], taskRequests = 0, failLookup = false
  window.fetch = async (input, init) => {
    const url = new URL(String(input), location.origin)
    if (url.pathname === '/api/v1/upload-capabilities') return response(cap)
    if (url.pathname === '/api/v1/knowledge-bases') return response([kb])
    if (url.pathname.endsWith('/processing-defaults') && url.pathname.includes('qa-upload-')) {
      // The server derives overrides from the knowledge base's saved processing
      // defaults. Keep the fixture in sync so inherited parser routes are real.
      const inherited = kb.processing_defaults as ApiSchemas['ProcessingDefaults']
      const effectiveDefaults = { ...defaults, overrides: inherited }
      if (defaultsDelay) { defaultsDelay = false; return new Promise(resolve => { releaseDefaults = () => resolve(response(effectiveDefaults)) }) }
      return response(effectiveDefaults)
    }
    if (url.pathname === `/api/v1/knowledge-bases/${kb.id}/uploads/check`) {
      preflights++
      if (rejectCheck) return response({ code: 'check_failed', message: '重复检查暂不可用', details: {} }, 503)
      return response({ duplicates: duplicate ? [{ file_index: 0, filename: '重复.pdf', reasons: ['same_name'] }] : [] })
    }
    if (url.pathname === `/api/v1/knowledge-bases/${kb.id}/uploads`) {
      const body = init?.body as FormData
      manifest = JSON.parse(String(body.get('manifest'))); attempts.push(manifest)
      names = body.getAll('files').map(file => (file as File).name)
      if (uploadMode === 'unknown') return response({ code: 'upload_not_confirmed', message: '上传结果尚未确认', details: {} }, 503)
      if (uploadMode === 'duplicate') return response({ code: 'duplicate_documents', message: '相同内容', details: { duplicates: [{ file_index: 0, filename: '重复.pdf', reasons: ['same_content'] }] } }, 409)
      return response({ batch_id: manifest.batch_id, documents: names.map((_, index) => ({ id: index })) }, 201)
    }
    if (url.pathname === `/api/v1/knowledge-bases/${kb.id}/documents`) {
      if (failLookup) throw new TypeError('engine metadata unavailable')
      const offset = Number(url.searchParams.get('offset')); offsets.push(offset)
      if (pagedLookup && !offset) return response({ items: Array.from({ length: 50 }, (_, i) => ({ id: 'other-' + i, parser: null })), total: 51 })
      return response({ items: documents, total: pagedLookup ? 51 : documents.length })
    }
    if (url.pathname === '/api/v1/tasks') { taskRequests++; return response({ items: tasks, total: tasks.length }) }
    return actualFetch(input, init)
  }
  const app = createApp(defineComponent({ setup: () => () => h(UploadDialog, { visible: visible.value, knowledgeBase: pinned.value ? kb : undefined, onClose: () => { visible.value = false }, onUploaded: (_id: string, count: number) => { uploaded = count } }) }))
  app.component('t-button', Button).component('t-dialog', Dialog)
  const form = () => document.querySelector<HTMLFormElement>('.live-upload-form')!
  const input = () => form().querySelector<HTMLInputElement>('input[type=file]')!
  const submit = () => form().querySelector<HTMLButtonElement>('button[type=submit]')!
  async function files(...values: [string, number][]) {
    const transfer = new DataTransfer()
    values.forEach(([name, size]) => transfer.items.add(new File(['x'.repeat(size)], name)))
    input().files = transfer.files; input().dispatchEvent(new Event('change', { bubbles: true })); await nextTick()
    await until(() => !form().textContent?.includes('正在检查同名文件'))
  }
  async function select(format: string, value: string) {
    const control = form().querySelector<HTMLSelectElement>('#upload-engine-' + format)!
    control.value = value; control.dispatchEvent(new Event('change', { bubbles: true })); await nextTick()
  }
  async function reopen() {
    visible.value = false; await nextTick(); visible.value = true; await nextTick()
    await until(() => !!form()?.querySelector('.upload-layout') && !form()?.textContent?.includes('正在读取服务端'))
  }
  let listApp: ReturnType<typeof createApp> | undefined
  try {
    app.mount(root)
    await until(() => !!form()?.querySelector('.upload-layout') && !form().textContent?.includes('正在读取服务端'))
    check(input().accept === '.pdf,.docx,.xlsx,.txt,.md,.markdown,.png', 'accept is derived solely from available capability formats and includes aliases')
    check(!form().querySelector('#upload-mode') && !form().querySelector('[id^=upload-engine-]') && submit().disabled, 'empty batch shows neither engine controls nor MinerU mode and cannot submit')
    const details = form().querySelector<HTMLDetailsElement>('.format-capabilities')!; details.open = true
    check(details.textContent?.includes('HTML') && details.textContent?.includes('尚未验证，暂未开放') && details.textContent?.includes('依赖尚未配置'), 'unavailable formats and engines retain backend reasons')
    const before = preflights
    const drop = new DataTransfer(); drop.items.add(new File(['blocked'], 'blocked.htm'))
    form().querySelector('.drop-zone')!.dispatchEvent(new DragEvent('drop', { bubbles: true, cancelable: true, dataTransfer: drop })); await nextTick()
    check(preflights === before && submit().disabled && form().textContent?.includes('尚未验证'), 'unavailable dropped format blocks preflight and submit with an explanation')
    await reopen(); await files(['unsupported.exe', 10]); check(submit().disabled && form().textContent?.includes('格式未开放'), 'unknown format is rejected without sending a check')
    await reopen(); await files(['pretend.pdf.exe', 10]); check(submit().disabled, 'double extension cannot bypass capability validation')
    await reopen(); await files(['empty.txt', 0]); check(submit().disabled && form().textContent?.includes('空文件'), 'empty files are rejected')
    await reopen(); await files(['large.txt', 101]); check(submit().disabled && form().textContent?.includes('单文件最多'), 'one byte over per-file limit is rejected')
    await reopen(); await files(['a.txt', 100], ['b.txt', 81]); check(submit().disabled && form().textContent?.includes('整批最多'), 'one byte over batch size limit is rejected')
    await reopen(); await files(...Array.from({ length: 6 }, (_, i) => [`${i}.txt`, 1] as [string, number])); check(submit().disabled && form().textContent?.includes('每批最多'), 'one file over batch count limit is rejected')
    await reopen(); await files(['原文.PDF', 20], ['报告.docx', 20], ['说明.txt', 20], ['补充.MARKDOWN', 20], ['数据.xlsx', 20])
    check(form().querySelectorAll('[id^=upload-engine-]').length === 5, 'mixed batch creates exactly one engine selector per format')
    // The engine selector intentionally keeps value='' for "inherit default";
    // the inherited capability default is rendered in the selected option and
    // the "当前/来源" hint. UI3 diagnostic evidence records value='' for both
    // PDF (default_engine=mineru_cloud) and DOCX (default_engine=builtin) both
    // before and after an extra wait, so this is not a timing race.
    const pdfEngine = form().querySelector<HTMLSelectElement>('#upload-engine-pdf')
    const docxEngine = form().querySelector<HTMLSelectElement>('#upload-engine-docx')
    const pdfDefault = form().querySelector<HTMLElement>('#upload-default-pdf')?.textContent || ''
    const docxDefault = form().querySelector<HTMLElement>('#upload-default-docx')?.textContent || ''
    check(
      pdfEngine?.value === '' && docxEngine?.value === '' &&
      (pdfEngine?.selectedOptions[0]?.textContent || '').includes('MinerU Cloud') &&
      (docxEngine?.selectedOptions[0]?.textContent || '').includes('内置引擎') &&
      pdfDefault.includes('MinerU Cloud') && docxDefault.includes('内置引擎'),
      'capability defaults are displayed for each format',
    )
    const docxEngineValues = [...(docxEngine?.options || [])].map(option => option.value)
    check(JSON.stringify(docxEngineValues) === JSON.stringify(['', 'builtin']), 'engine selector excludes unavailable combinations')
    check(form().querySelector<HTMLSelectElement>('#upload-mode')?.value === 'pipeline', 'MinerU mode uses backend default')
    check(!form().querySelector('#upload-pdf-force-scanned'), 'force scan switch is absent on MinerU route')
    await select('pdf', 'builtin')
    check(!form().querySelector('#upload-mode'), 'MinerU mode disappears when all routes use local engines')
    const forceScan = () => form().querySelector<HTMLInputElement>('#upload-pdf-force-scanned')!
    check(!!forceScan() && !forceScan().checked && !!forceScan().labels?.length, 'builtin PDF shows an accessible force scan switch off by default')
    forceScan().click(); await nextTick()
    check(forceScan().checked && form().textContent?.includes('模型费用'), 'force scan can be enabled with cost explanation')
    submit().click(); await until(() => uploaded === 5)
    check(!('mineru_mode' in manifest) && manifest.pdf_force_scanned === true, 'builtin PDF manifest saves force scanning without MinerU mode')
    check(JSON.stringify(manifest.parser_overrides) === JSON.stringify({ pdf: 'builtin' }) && names[0] === '原文.PDF', 'explicit format override is sent without rewriting defaults or filenames')
    await reopen(); uploaded = 0; await files(['a.pdf', 20], ['b.PDF', 20])
    check(form().querySelectorAll('[id^=upload-engine-]').length === 1, 'multiple files of same format share one selector')
    submit().click(); await until(() => uploaded === 2)
    check(manifest.mineru_mode === 'pipeline' && JSON.stringify(manifest.parser_overrides) === '{}' && !('pdf_force_scanned' in manifest), 'MinerU batch omits builtin PDF option and sends shared mode')
    await select('pdf', 'builtin')
    check(!forceScan().checked, 'new batch resets force scanning to off')
    forceScan().click(); await nextTick()
    await select('pdf', 'mineru_cloud'); check(!forceScan(), 'switch disappears on route change')
    await select('pdf', 'builtin'); check(!forceScan().checked, 'route change clears stale forced scanning')
    forceScan().click(); await nextTick()
    while (form().querySelector<HTMLButtonElement>('.selected-files button')) { form().querySelector<HTMLButtonElement>('.selected-files button')!.click(); await nextTick() }
    check(!form().querySelector('[id^=upload-engine-]') && !forceScan() && submit().disabled, 'removing last format removes its selector and disables empty batch')
    await files(['重新选择.pdf', 10])
    const readdedPdf = form().querySelector<HTMLSelectElement>('#upload-engine-pdf')
    check(readdedPdf?.value === '' && (readdedPdf?.selectedOptions[0]?.textContent || '').includes('MinerU Cloud'), 'readded format starts from default after its batch override is removed')
    await reopen(); await files(['扫描.png', 20])
    check(submit().disabled && form().querySelector<HTMLSelectElement>('#upload-engine-png')?.value === '' && form().textContent?.includes('MinerU 密钥不可用'), 'unavailable default does not silently fall back to another engine')
    await select('png', 'builtin'); check(!submit().disabled && !form().querySelector('#upload-mode') && !forceScan(), 'image route has no PDF force scan switch')
    await reopen(); rejectCheck = true; await files(['x.txt', 20])
    check(submit().disabled && form().textContent?.includes('重复检查暂不可用'), 'failed preflight blocks upload until retried')
    rejectCheck = false; [...form().querySelectorAll<HTMLButtonElement>('button')].find(item => item.textContent?.trim() === '重试检查')!.click()
    await until(() => !submit().disabled); check(!submit().disabled, 'retry recovers failed preflight')
    await reopen(); duplicate = true; await files(['重复.pdf', 20])
    check(submit().disabled && !!form().querySelector('.upload-duplicates'), 'duplicates require explicit confirmation')
    form().querySelector<HTMLInputElement>('.upload-duplicates input')!.click(); await nextTick(); check(!submit().disabled, 'duplicate confirmation enables import as a new document')
    duplicate = false; uploadMode = 'duplicate'; submit().click()
    await until(() => form().textContent?.includes('相同内容') && !form().textContent?.includes('正在上传并校验'))
    check(submit().disabled && !form().querySelector<HTMLInputElement>('.upload-duplicates input')!.checked, 'server content duplicate requires fresh explicit confirmation')
    await reopen(); uploadMode = 'unknown'; await files(['retry.pdf', 20]); await select('pdf', 'builtin'); forceScan().click(); await nextTick(); attempts = []; submit().click()
    await until(() => form().textContent?.includes('重试本批上传') && !submit().disabled)
    check(input().disabled && forceScan().disabled && forceScan().checked && [...form().querySelectorAll<HTMLSelectElement>('[id^=upload-engine-]')].every(item => item.disabled), 'unknown result freezes force scanning, files and engine choices')
    uploadMode = 'ok'; uploaded = 0; submit().click(); await until(() => uploaded === 1)
    check(attempts.length === 2 && JSON.stringify(attempts[0]) === JSON.stringify(attempts[1]), 'retry preserves identical batch id and manifest')
    kb.processing_defaults = { parser_overrides: { pdf: 'builtin' } }; await reopen(); await files(['inherited.pdf', 20])
    const inheritedPdf = form().querySelector<HTMLSelectElement>('#upload-engine-pdf')
    check(inheritedPdf?.value === '' && (inheritedPdf?.selectedOptions[0]?.textContent || '').includes('内置引擎') && (form().querySelector('#upload-default-pdf')?.textContent || '').includes('知识库默认') && !form().querySelector('#upload-mode') && !!forceScan() && !forceScan().checked, 'knowledge base builtin PDF route shows force scan off without inheriting force scan')
    kb.processing_defaults = {}
    defaultsDelay = true; visible.value = false; await nextTick(); visible.value = true; await nextTick(); await until(() => !!releaseDefaults)
    visible.value = false; await nextTick(); visible.value = true; await nextTick()
    await until(() => !!form()?.querySelector('.upload-layout') && !form().textContent?.includes('正在读取服务端'))
    releaseDefaults!(); await nextTick(); check(form().querySelectorAll('.selected-files > div').length === 0, 'late initialization response cannot restore a previous batch')
    await files(['a.txt', 100], ['b.txt', 80]); check(!submit().disabled, 'exact per-file and batch size limits remain valid')
    for (const control of form().querySelectorAll<HTMLInputElement | HTMLSelectElement>('input,select')) {
      check(!!control.getAttribute('aria-label') || !!control.labels?.length, 'form control has an accessible label: ' + (control.id || control.type))
    }
    const summary = form().querySelector<HTMLElement>('summary')!; summary.focus(); check(document.activeElement === summary, 'availability details can receive keyboard focus')
    const engineControl = form().querySelector<HTMLSelectElement>('#upload-engine-txt')!; engineControl.focus(); check(document.activeElement === engineControl, 'native engine control can receive keyboard focus')
    check(document.documentElement.scrollWidth <= window.innerWidth && form().scrollWidth <= form().clientWidth + 1, 'upload dialog has no horizontal overflow at current viewport ' + window.innerWidth)
    const availability = cap.formats.map(item => item.engines.map(engine => engine.available))
    cap.formats.forEach(item => item.engines.forEach(engine => { engine.available = false }))
    await reopen()
    check(input().accept === '' && input().disabled && submit().disabled && form().textContent?.includes('暂无可用格式'), 'no available formats disables file selection while retaining capability explanations')
    cap.formats.forEach((item, i) => item.engines.forEach((engine, j) => { engine.available = availability[i]![j]! }))
    pinned.value = false; await reopen()
    const target = form().querySelector<HTMLSelectElement>('#upload-kb')!
    check(!!target && target.value === '' && submit().disabled, 'unscoped upload requires an explicit knowledge base')
    target.value = kb.id; target.dispatchEvent(new Event('change', { bubbles: true }))
    await until(() => !form().textContent?.includes('正在读取服务端'))
    await files(['selected-target.txt', 10]); check(!submit().disabled, 'target selection loads defaults and checks files before enabling upload')
    const targetLabel = !!target.labels?.length
    check(targetLabel, 'knowledge base selector has an associated label')
    visible.value = false; await nextTick()
    pagedLookup = true; offsets = []; const lookup = await taskDocumentParsers(tasks as ProcessingTask[]); pagedLookup = false
    check(offsets.includes(50) && lookup['qa-upload-docx']?.engine === 'builtin', 'task engine lookup follows document pagination without guessing')
    const listRoot = document.createElement('div'); root.append(listRoot)
    listApp = createApp(DocumentList, { knowledgeBaseId: kb.id }); listApp.component('t-button', Button).component('t-dialog', Dialog); listApp.mount(listRoot)
    await until(() => listRoot.querySelectorAll('tbody tr').length === 3)
    const rows = listRoot.querySelectorAll('tbody tr')
    check(rows[0]!.textContent?.includes('3 页原文') && rows[0]!.textContent?.includes('解析 2 页'), 'PDF document still displays source and parsed page counts: ' + (rows[0]!.textContent || '').replace(/\s+/g, ' ').trim())
    check(rows[1]!.textContent?.includes('DOCX') && rows[1]!.textContent?.includes('内置引擎') && !rows[1]!.textContent?.includes('页原文') && !rows[1]!.textContent?.includes('MinerU'), 'non-PDF document displays format and actual engine with generic status copy: ' + (rows[1]!.textContent || '').replace(/\s+/g, ' ').trim())
    check(rows[2]!.textContent?.includes('引擎未记录'), 'legacy null parser is clearly marked instead of inferred')
    check(document.documentElement.scrollWidth <= window.innerWidth, 'document list has no viewport overflow at ' + window.innerWidth)
    listApp.unmount(); listApp = undefined; listRoot.replaceChildren()
    const router = createRouter({ history: createMemoryHistory(), routes: [{ path: '/', component: { render: () => null } }] }); await router.push('/'); await router.isReady()
    listApp = createApp(ProcessingTasks, { knowledgeBaseId: kb.id, knowledgeBaseName: kb.name }); listApp.use(router).component('t-button', Button); listApp.mount(listRoot)
    await until(() => listRoot.querySelectorAll('.processing-record').length === 3 && listRoot.textContent?.includes('内置引擎'))
    const records = listRoot.querySelectorAll('.processing-record')
    check(records[0]!.textContent?.includes('原文 3 页'), 'PDF task retains page facts')
    check(records[1]!.textContent?.includes('DOCX') && records[1]!.textContent?.includes('内置引擎') && !records[1]!.textContent?.includes('MinerU') && !records[1]!.textContent?.includes('原文  页'), 'non-PDF task uses real document parser and no PDF or MinerU-only assumptions')
    check(records[2]!.textContent?.includes('引擎未记录'), 'legacy task shows missing engine honestly')
    check(document.documentElement.scrollWidth <= window.innerWidth, 'task list has no viewport overflow at ' + window.innerWidth)
    const refresh = listRoot.querySelector<HTMLButtonElement>('[aria-label="刷新文档处理记录"]')!
    failLookup = true; refresh.click()
    await until(() => listRoot.textContent?.includes('实际引擎读取失败'))
    const failedEngineRecord = listRoot.querySelectorAll('.processing-record')[1]
    check(!!failedEngineRecord?.textContent?.includes('引擎读取失败') && !failedEngineRecord?.textContent?.includes('内置引擎'), 'failed engine lookup does not retain stale success')
    failLookup = false; refresh.click()
    await until(() => listRoot.querySelectorAll('.processing-record')[1]?.textContent?.includes('内置引擎'))
    check(listRoot.querySelectorAll('.processing-record')[1]?.textContent?.includes('内置引擎'), 'manual refresh recovers actual engine metadata')
    const beforeRequests = taskRequests, beforeLookups = offsets.length
    await until(() => taskRequests > beforeRequests)
    check(offsets.length === beforeLookups, 'unchanged task fingerprint reuses parser snapshot on quiet polling')
    return { passed: checks.length, viewport: window.innerWidth, checks }
  } finally {
    listApp?.unmount(); app.unmount(); root.remove(); window.fetch = actualFetch
    if (originalApp) originalApp.style.display = originalDisplay || ''
  }
}
