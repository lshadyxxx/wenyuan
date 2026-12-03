// UI3 test-baseline diagnosis for upload-dialog "capability defaults".
// Test-only: mounts the real UploadDialog with the same fixture and records the
// actual select values, display labels, capability/default responses, request
// order, and readiness timing. It does not change production code.
import { createApp, defineComponent, h, nextTick, ref } from 'vue'
import { Button, Dialog } from 'tdesign-vue-next'
import UploadDialog from '../src/components/knowledge-base/UploadDialog.vue'
import { type UploadCapabilities } from '../src/api/documents'
import type { ApiSchemas } from '../src/api/generated'
import type { KnowledgeBase } from '../src/api/knowledgeBases'

export async function runUploadDefaultsDiagnostic() {
  const started = performance.now()
  const timeline: Array<{ at: number; event: string; detail?: unknown }> = []
  const requests: Array<{ at: number; doneAt?: number; method: string; path: string; status?: number }> = []
  const record = (event: string, detail?: unknown) => timeline.push({ at: Number((performance.now() - started).toFixed(2)), event, ...(detail === undefined ? {} : { detail }) })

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
  const visible = ref(true)
  let capabilitiesResponse: unknown = null, defaultsResponse: unknown = null, capabilitiesAt: number | null = null, defaultsAt: number | null = null
  window.fetch = async (input, init) => {
    const url = new URL(String(input), location.origin)
    const method = init?.method || 'GET'
    const entry: { at: number; doneAt?: number; method: string; path: string; status?: number } = { at: Number((performance.now() - started).toFixed(2)), method, path: url.pathname }
    requests.push(entry)
    if (url.pathname === '/api/v1/upload-capabilities') {
      const result = response(cap); capabilitiesAt = Number((performance.now() - started).toFixed(2)); capabilitiesResponse = JSON.parse(JSON.stringify(cap)); entry.doneAt = capabilitiesAt; entry.status = 200; return result
    }
    if (url.pathname === '/api/v1/knowledge-bases') { const result = response([kb]); entry.doneAt = Number((performance.now() - started).toFixed(2)); entry.status = 200; return result }
    if (url.pathname === '/api/v1/knowledge-bases/qa-upload-kb/processing-defaults') {
      const result = response(defaults); defaultsAt = Number((performance.now() - started).toFixed(2)); defaultsResponse = JSON.parse(JSON.stringify(defaults)); entry.doneAt = defaultsAt; entry.status = 200; return result
    }
    if (url.pathname === '/api/v1/knowledge-bases/qa-upload-kb/uploads/check') { const result = response({ duplicates: [] }); entry.doneAt = Number((performance.now() - started).toFixed(2)); entry.status = 200; return result }
    return actualFetch(input, init)
  }

  const app = createApp(defineComponent({ setup: () => () => h(UploadDialog, { visible: visible.value, knowledgeBase: kb }) }))
  app.component('t-button', Button).component('t-dialog', Dialog)
  const form = () => document.querySelector<HTMLFormElement>('.live-upload-form')!
  const input = () => form().querySelector<HTMLInputElement>('input[type=file]')!
  async function until(test: () => unknown, timeout = 6000) {
    const end = Date.now() + timeout
    while (!test()) { if (Date.now() > end) throw new Error('Timed out: ' + String(test)); await new Promise(resolve => setTimeout(resolve, 10)) }
    await nextTick()
  }
  function snapshot(label: string) {
    const pdf = form().querySelector<HTMLSelectElement>('#upload-engine-pdf')
    const docx = form().querySelector<HTMLSelectElement>('#upload-engine-docx')
    const describe = (select: HTMLSelectElement | null) => select ? {
      value: select.value,
      selectedIndex: select.selectedIndex,
      selectedText: select.selectedOptions[0]?.textContent?.trim() || '',
      options: [...select.options].map(option => ({ value: option.value, text: option.textContent?.trim() || '', disabled: option.disabled })),
      disabled: select.disabled,
    } : null
    return {
      label,
      at: Number((performance.now() - started).toFixed(2)),
      layout: !!form()?.querySelector('.upload-layout'),
      loadingText: form()?.textContent?.includes('正在读取服务端') || false,
      pdf: describe(pdf),
      docx: describe(docx),
      pdfHint: form()?.querySelector('#upload-default-pdf')?.textContent?.trim() || '',
      docxHint: form()?.querySelector('#upload-default-docx')?.textContent?.trim() || '',
      selectedFormats: form()?.querySelectorAll('[id^=upload-engine-]').length || 0,
      checkingText: form()?.textContent?.includes('正在检查同名文件') || false,
      submitDisabled: form()?.querySelector<HTMLButtonElement>('button[type=submit]')?.disabled ?? null,
    }
  }

  try {
    record('mount')
    app.mount(root)
    await until(() => !!form()?.querySelector('.upload-layout') && !form().textContent?.includes('正在读取服务端'))
    record('ready', { capabilitiesAt, defaultsAt, requests: requests.map(item => ({ ...item })) })
    const afterInit = snapshot('after-initialize-and-defaults-ready')
    const transfer = new DataTransfer()
    for (const [name, size] of [['原文.PDF', 20], ['报告.docx', 20], ['说明.txt', 20], ['补充.MARKDOWN', 20], ['数据.xlsx', 20]] as [string, number][]) transfer.items.add(new File(['x'.repeat(size)], name))
    input().files = transfer.files
    input().dispatchEvent(new Event('change', { bubbles: true }))
    await nextTick()
    record('files-added')
    await until(() => !form().textContent?.includes('正在检查同名文件'))
    record('preflight-done')
    const afterFiles = snapshot('after-files-and-preflight')
    const afterWaitStart = performance.now()
    await new Promise(resolve => setTimeout(resolve, 1200))
    const afterWait = snapshot('after-extra-1200ms')
    record('extra-wait-done', { waitedMs: Number((performance.now() - afterWaitStart).toFixed(2)) })
    return {
      ok: true,
      startedAt: new Date(started).toISOString(),
      capabilitiesResponse,
      knowledgeBaseProcessingDefaults: kb.processing_defaults,
      defaultsResponse,
      requestTimeline: requests.map(item => ({ ...item })),
      timeline,
      afterInit,
      afterFiles,
      afterWait,
      conclusionInputs: {
        pdfCapabilityDefault: cap.formats.find(item => item.format === 'pdf')?.default_engine,
        docxCapabilityDefault: cap.formats.find(item => item.format === 'docx')?.default_engine,
        pdfActualValue: afterFiles.pdf?.value,
        docxActualValue: afterFiles.docx?.value,
        pdfDisplayedDefault: afterFiles.pdfHint,
        docxDisplayedDefault: afterFiles.docxHint,
        valueChangedAfterExtraWait: afterInit.pdf?.value !== afterWait.pdf?.value || afterInit.docx?.value !== afterWait.docx?.value || afterFiles.pdf?.value !== afterWait.pdf?.value || afterFiles.docx?.value !== afterWait.docx?.value,
        defaultsRequestedAt: requests.find(item => item.path.endsWith('/processing-defaults'))?.at ?? null,
        layoutReadyAt: timeline.find(item => item.event === 'ready')?.at ?? null,
      },
    }
  } finally {
    app.unmount(); root.remove(); window.fetch = actualFetch
    if (originalApp) originalApp.style.display = originalDisplay || ''
  }
}
