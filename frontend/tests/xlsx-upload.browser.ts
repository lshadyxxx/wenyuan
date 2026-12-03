// Run on this worktree's Vite page:
// await (await import('/tests/xlsx-upload.browser.ts')).runXlsxUploadRegression()
import { createApp, defineComponent, h, nextTick, reactive, ref } from 'vue'
import { Button, Dialog } from 'tdesign-vue-next'
import UploadDialog from '../src/components/knowledge-base/UploadDialog.vue'

export async function runXlsxUploadRegression() {
  const checks: string[] = []
  const check = (condition: unknown, label: string) => { if (!condition) throw new Error(label); checks.push(label) }
  async function until(test: () => unknown) {
    const end = Date.now() + 5000
    while (!test()) { if (Date.now() > end) throw new Error('Timed out: ' + test); await new Promise(resolve => setTimeout(resolve, 10)) }
    await nextTick()
  }
  const engine = (engine: string) => ({ engine, available: true, reason: null, options: {} })
  const cap = { formats: [
    { format: 'xlsx', extensions: ['.xlsx'], default_engine: 'builtin', engines: [engine('builtin'), engine('markitdown')] },
    { format: 'pdf', extensions: ['.pdf'], default_engine: 'builtin', engines: [engine('builtin'), engine('markitdown')] },
    { format: 'txt', extensions: ['.txt'], default_engine: 'lightweight', engines: [engine('lightweight')] },
  ], max_files: 5, max_file_bytes: 10000, max_batch_bytes: 20000, max_pdf_pages: 20, parsing_available: true, message: 'XLSX fixture capabilities' }
  const config = { strategy: 'auto', parent_child_enabled: true, parent_size: 4096, child_size: 384, chunk_size: 512, chunk_overlap: 80, token_limit: 0, languages: [], separators: [] }
  const defaults = { effective: config, overrides: {}, system_defaults: config, config_version: 1, preview_max_codepoints: 65536, preview_timeout_seconds: 5 }
  const kb = reactive({ id: 'en3-kb', name: 'XLSX 测试库', description: '', type: 'document' as const,
    processing_defaults: {} as Record<string, unknown>, config_version: 1, edit_version: 1, created_at: '2026-10-27T00:00:00Z', updated_at: '2026-10-27T00:00:00Z' })
  const actualFetch = window.fetch
  const response = (data: unknown, status = 200) => new Response(JSON.stringify(data), { status, headers: { 'Content-Type': 'application/json' } })
  let manifest: Record<string, unknown> = {}, uploads = 0, unknown = false
  window.fetch = async (input, init) => {
    const url = new URL(String(input), location.origin)
    if (url.pathname === '/api/v1/upload-capabilities') return response(cap)
    if (url.pathname.endsWith('/processing-defaults')) return response(defaults)
    if (url.pathname.endsWith('/uploads/check')) return response({ duplicates: [] })
    if (url.pathname.endsWith('/uploads')) {
      manifest = JSON.parse(String((init?.body as FormData).get('manifest'))); uploads++
      return unknown ? response({ code: 'unknown', message: '结果未知', details: {} }, 503) : response({ batch_id: manifest.batch_id, documents: [{ id: 'fixture' }] }, 201)
    }
    return actualFetch(input, init)
  }
  const visible = ref(true)
  const root = document.createElement('div'); document.body.append(root)
  const existing = document.querySelector<HTMLElement>('#app'), display = existing?.style.display
  if (existing) existing.style.display = 'none'
  const app = createApp(defineComponent({ setup: () => () => h(UploadDialog, { visible: visible.value, knowledgeBase: kb }) }))
  app.component('t-button', Button).component('t-dialog', Dialog)
  const form = () => document.querySelector<HTMLFormElement>('.live-upload-form')!
  const checkbox = () => form()?.querySelector<HTMLInputElement>('#upload-xlsx-header')
  async function files(...names: string[]) {
    const input = form().querySelector<HTMLInputElement>('input[type=file]')!
    const transfer = new DataTransfer(); names.forEach(name => transfer.items.add(new File(['fixture'], name)))
    input.files = transfer.files; input.dispatchEvent(new Event('change', { bubbles: true })); await nextTick()
    await until(() => !form().textContent?.includes('正在检查同名文件'))
  }
  async function submit() { const before = uploads; form().dispatchEvent(new Event('submit', { bubbles: true, cancelable: true })); await until(() => uploads > before); await until(() => !form().textContent?.includes('正在上传并校验')) }
  async function reopen() {
    visible.value = false; await nextTick(); visible.value = true; await nextTick()
    await until(() => !!form()?.querySelector('.upload-layout') && !form()?.textContent?.includes('正在读取服务端'))
  }
  try {
    app.mount(root)
    await until(() => !!form()?.querySelector('.upload-layout') && !form()?.textContent?.includes('正在读取服务端'))
    check(!checkbox(), 'empty batch has no XLSX header switch')
    await files('one.xlsx')
    check(!!checkbox() && !checkbox()!.checked && !!checkbox()!.labels?.length, 'builtin XLSX header switch defaults off and has a label')
    checkbox()!.click(); await nextTick(); await submit()
    check(manifest.xlsx_first_row_as_header === true, 'enabling switch sends true in the upload manifest')
    const select = form().querySelector<HTMLSelectElement>('#upload-engine-xlsx')!
    select.value = 'markitdown'; select.dispatchEvent(new Event('change', { bubbles: true })); await nextTick()
    check(!checkbox(), 'switch is hidden for MarkItDown XLSX')
    await submit(); check(!('xlsx_first_row_as_header' in manifest), 'non-builtin route omits XLSX header option')
    select.value = 'builtin'; select.dispatchEvent(new Event('change', { bubbles: true })); await nextTick()
    check(checkbox()!.checked, 'switch retains explicit choice when returning to builtin')
    unknown = true; await submit(); await until(() => !!checkbox()?.disabled)
    check(checkbox()!.disabled, 'unknown upload outcome locks header setting for idempotent retry')
    unknown = false; await reopen(); await files('one.xlsx'); await submit()
    check(!('xlsx_first_row_as_header' in manifest), 'untouched default is inherited rather than becoming an override')
    kb.processing_defaults.xlsx_first_row_as_header = true
    await reopen(); await files('one.xlsx')
    check(checkbox()!.checked, 'knowledge base true default is reflected in switch')
    checkbox()!.click(); await nextTick(); await submit()
    check(manifest.xlsx_first_row_as_header === false, 'explicit false overrides true knowledge base default')
    await reopen(); await files('only.txt'); check(!checkbox(), 'non-XLSX batch never shows header switch')
    delete kb.processing_defaults.xlsx_first_row_as_header
    await reopen(); await files('mixed.pdf', 'mixed.xlsx')
    const pdf = () => form().querySelector<HTMLInputElement>('#upload-pdf-force-scanned')
    check(!!pdf() && !!checkbox() && !pdf()!.checked && !checkbox()!.checked, 'mixed PDF and XLSX batch displays both independent switches')
    pdf()!.click(); checkbox()!.click(); await nextTick(); await submit()
    check(manifest.pdf_force_scanned === true && manifest.xlsx_first_row_as_header === true, 'mixed manifest includes both enabled options')
    checkbox()!.click(); await nextTick(); await submit()
    check(manifest.pdf_force_scanned === true && manifest.xlsx_first_row_as_header === false, 'changing XLSX option preserves PDF option')
    const pdfEngine = form().querySelector<HTMLSelectElement>('#upload-engine-pdf')!
    pdfEngine.value = 'markitdown'; pdfEngine.dispatchEvent(new Event('change', { bubbles: true })); await nextTick()
    check(!pdf() && !!checkbox(), 'changing PDF route hides only PDF switch')
    await submit()
    check(!('pdf_force_scanned' in manifest) && manifest.xlsx_first_row_as_header === false, 'non-builtin PDF route omits only PDF option')
    pdfEngine.value = 'builtin'; pdfEngine.dispatchEvent(new Event('change', { bubbles: true })); await nextTick()
    check(!pdf()!.checked && !checkbox()!.checked, 'returning to builtin PDF resets PDF without changing XLSX choice')
    return { passed: checks.length, checks }
  } finally {
    app.unmount(); root.remove(); window.fetch = actualFetch
    if (existing) existing.style.display = display || ''
  }
}
