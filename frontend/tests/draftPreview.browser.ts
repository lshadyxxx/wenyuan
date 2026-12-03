// Browser component regression with deliberately delayed/failed HTTP responses.
// Run on a disposable page; the original fetch and DOM are restored afterward.
import { createApp, defineComponent, h, nextTick, ref } from 'vue'
import { Button, Dialog } from 'tdesign-vue-next'
import DraftPreview from '../src/components/review/DraftPreview.vue'

export async function runDraftPreviewRegression() {
  const checks: string[] = [], calls: string[] = []
  const submitted: { chunk_id: string; accepted_warning_codes: string[] }[][] = []
  function check(condition: unknown, name: string) { if (!condition) throw new Error(name); checks.push(name) }
  async function until(test: () => unknown) {
    const deadline = Date.now() + 5000
    while (!test()) { if (Date.now() > deadline) throw new Error('Timed out waiting for component state'); await new Promise(resolve => setTimeout(resolve, 10)) }
    await nextTick()
  }
  const actualFetch = window.fetch, doc = ref('qa-preview-a'), root = document.createElement('div')
  root.id = 'draft-preview-regression'; document.body.append(root)
  let fail = false, empty = false, sparse = false, shrink = false, defer = false, warnOn = ''
  let batchMode: 'ok' | 'mixed' | 'network' = 'ok', batchCalls = 0
  const approved = new Set<string>()
  let finishDelayed: (() => void) | undefined
  const response = (data: unknown) => new Response(JSON.stringify(data), { status: 200, headers: { 'Content-Type': 'application/json' } })
  const chunkAt = (id: string, seq: number) => ({ id: id + '-' + seq, parent_id: null, seq, kind: 'child', content: `${id} body ${seq}`, context_header: '', source_locations: [], warnings: [], enabled: seq !== 120, revision_id: 'r-' + id + '-' + seq, edit_version: 1, confirmed_revision_id: null })
  window.fetch = async (input, init) => {
    const url = new URL(String(input), location.origin)
    const method = (init && init.method ? String(init.method) : 'GET').toUpperCase()
    if (url.pathname.startsWith('/api/v1/')) calls.push(method + ' ' + url.pathname + url.search)
    if (warnOn && url.pathname === '/api/v1/chunks/qa-preview-a-5/check') return response({ chunk: {}, check: { checks: [{ severity: 'warning', code: 'w1', message: '示例警告' }], blocker_count: 0, warning_count: 1, rules_version: 'test', body_hash: 'hash', id: 'check-w' } })
    if (url.pathname.startsWith('/api/v1/chunks/qa-preview-')) {
      if (url.pathname.endsWith('/confirm')) { const id = url.pathname.split('/')[4]!; return response({ chunk: { id, parent_id: null, seq: Number(id.split('-').pop()), kind: 'child', content: id + ' body', context_header: '', source_locations: [], warnings: [], enabled: true, revision_id: 'r-' + id, confirmed_revision_id: 'r-' + id } }) }
      return response({ chunk: {}, check: { checks: [], blocker_count: 0, warning_count: 0, rules_version: 'test', body_hash: 'hash', id: 'check' } })
    }
    if (!url.pathname.includes('/api/v1/documents/qa-preview-')) return actualFetch(input, init)
    const id = url.pathname.split('/')[4]!
    if (url.pathname.endsWith('/generations')) return response([])
    if (url.pathname.endsWith('/parsing')) return response({ id: id + '-attempt', mineru_mode: 'vlm', artifacts: [], retry_count: 0, wait_windows: [] })
    if (url.pathname.endsWith('/review')) {
      const offset = Number(url.searchParams.get('offset')), limit = Number(url.searchParams.get('limit')), total = 121
      const items = Array.from({ length: Math.max(0, Math.min(limit, total - offset)) }, (_, i) => ({ chunk: { ...chunkAt(id, offset + i), confirmed_revision_id: offset + i === 0 || approved.has(id + '-' + (offset + i)) ? 'r-' + id + '-' + (offset + i) : null }, check: { checks: [{ severity: 'warning', code: 'missing_page', message: '页码缺失' }, { severity: 'warning', code: 'short_content', message: '正文偏短' }], blocker_count: 0, warning_count: 2, rules_version: 'test', body_hash: 'hash', id: 'check-' + (offset + i) } }))
      return response({ items, total, limit, offset })
    }
    if (url.pathname.endsWith('/confirm')) {
      const payload = JSON.parse(String(init?.body))
      submitted.push(payload.items)
      batchCalls++
      await new Promise(resolve => setTimeout(resolve, 30))
      if (batchMode === 'network' && batchCalls === 2) throw new TypeError('simulated batch network failure')
      return response({ results: payload.items.map((item: { chunk_id: string; revision_id: string }) => {
        const seq = Number(item.chunk_id.split('-').pop())
        if (batchMode === 'mixed' && seq === 3) return { chunk_id: item.chunk_id, revision_id: item.revision_id, status: 'rejected', code: 'review_blocked', message: '正文为空，不能入库' }
        approved.add(item.chunk_id)
        return { chunk_id: item.chunk_id, revision_id: item.revision_id, status: 'confirmed', message: '已确认', confirmation: { chunk: { ...chunkAt(id, seq), confirmed_revision_id: item.revision_id, index_status: 'queued' } } }
      }) })
    }
    if (!url.pathname.endsWith('/chunks')) throw new Error('Unexpected test endpoint')
    if (fail) throw new TypeError('simulated network failure')
    const limit = Number(url.searchParams.get('limit')), offset = Number(url.searchParams.get('offset'))
    const total = empty ? 0 : shrink ? 3 : id === 'qa-preview-a' ? 121 : 2
    const count = sparse ? 0 : Math.max(0, Math.min(limit, total - offset))
    const items = Array.from({ length: count }, (_, i) => chunkAt(id, offset + i))
    const payload = { document_id: id, filename: id + '.pdf', source_file_id: id + '-source', draft_set_id: id + '-set', generation_id: null, is_current: true, core_version: 'test', items, parents: [], total, limit, offset, warnings: ['replacement_disabled_requires_review'] }
    if (defer && id === 'qa-preview-a') { defer = false; return new Promise(resolve => { finishDelayed = () => resolve(response(payload)) }) }
    return response(payload)
  }
  const app = createApp(defineComponent({ setup: () => () => h(DraftPreview, { documentId: doc.value }) }))
  app.component('t-button', Button).component('t-dialog', Dialog)
  const dialog = () => document.querySelector('.draft-preview-dialog')!
  const body = () => dialog()?.querySelector('.rich-markdown')?.textContent || ''
  const navRows = () => dialog()?.querySelectorAll('.draft-nav-item').length || 0
  function button(text: string) { const value = [...dialog().querySelectorAll<HTMLButtonElement>('button')].find(node => node.textContent?.trim() === text); if (!value) throw new Error('Missing button ' + text); return value }
  function buttonWith(text: string) { const value = [...dialog().querySelectorAll<HTMLButtonElement>('button')].find(node => node.textContent?.includes(text)); if (!value) throw new Error('Missing button ' + text); return value }
  function chip(label: string) { const value = [...dialog().querySelectorAll<HTMLButtonElement>('.draft-chip')].find(node => node.textContent?.includes(label)); if (!value) throw new Error('Missing chip ' + label); return value }
  try {
    app.mount(root)
    await until(() => body().includes('qa-preview-a body 0'))
    button('查看问题').click(); await nextTick()
    check(dialog().textContent!.includes('旧草稿中有已停用分块，替代内容保持停用，需人工核对后再启用。') && !dialog().textContent!.includes('replacement_disabled_requires_review'), 'replacement safety warning explains disabled drafts in Chinese')
    check(calls.some(url => url.includes('/chunks?limit=100&offset=0')) && calls.some(url => url.includes('/chunks?limit=100&offset=100')), 'fetch-all reads 121 chunks through sequential limit-100 pages')
    check(navRows() === 121, 'all chunks render in one view without pagination')
    check(!dialog().querySelector('.draft-pagination'), 'pagination controls are gone')
    chip('已确认').click()
    await nextTick()
    check(navRows() === 0 && dialog().textContent!.includes('该筛选下没有分块'), 'status filter narrows the list with an honest empty state')
    chip('全部').click()
    await nextTick()
    dialog().querySelector<HTMLButtonElement>('[aria-label="快捷确认分块 1"]')!.click()
    await until(() => dialog().querySelectorAll('.draft-nav-item .draft-dot.st-confirmed').length === 1)
    check(calls.some(url => url.includes('/chunks/qa-preview-a-0/confirm')), 'quick confirm posts confirmation and updates the row status in place')
    warnOn = 'a-5'
    dialog().querySelector<HTMLButtonElement>('[aria-label="快捷确认分块 6"]')!.click()
    await until(() => dialog().textContent!.includes('接受此警告'))
    check(body().includes('qa-preview-a body 5'), 'chunks with warnings open in the reading pane instead of confirming silently')
    warnOn = ''
    buttonWith('一键审核所有').click()
    await until(() => submitted.length > 0 || !!dialog()?.querySelector('.chunk-batch-review'))
    check(submitted.length > 0 && !dialog().querySelector('.chunk-batch-review'), 'one click submits approvals directly without a second confirmation screen')
    await until(() => dialog().querySelector('.draft-nav-progress')!.textContent!.includes('已确认 121 / 121'))
    check(submitted.length === 2 && submitted[0]!.length === 100 && submitted[1]!.length === 20, 'all 120 pending chunks are submitted in bounded batches, including the last page')
    check(submitted.flat().every(item => item.accepted_warning_codes.join(',') === 'missing_page,short_content'), 'one click explicitly accepts every warning on each reviewed revision')
    check(!submitted.flat().some(item => item.chunk_id === 'qa-preview-a-0'), 'already confirmed revisions are not submitted again')
    check(buttonWith('一键审核所有').disabled && dialog().querySelectorAll('.draft-dot.st-disabled').length === 1, 'confirmed disabled chunks stay disabled and do not remain pending')
    shrink = true
    button('刷新草稿').click()
    await until(() => navRows() === 3)
    check(dialog().querySelector('.draft-nav-progress')!.textContent!.includes('已确认 0 / 3'), 'shrunk total re-renders exactly the remaining chunks')
    empty = true
    button('刷新草稿').click()
    await until(() => !!dialog()?.querySelector('.empty-state'))
    check(dialog().querySelector('.empty-state')!.textContent!.includes('本草稿集合暂无分块'), 'empty collection displays an honest empty state')
    empty = false; sparse = true
    button('刷新草稿').click()
    await until(() => !!dialog()?.querySelector('.live-error'))
    check(dialog().querySelector('.live-error')!.textContent!.includes('当前分页数据已变化') && !body(), 'unexpected empty page asks retry without old content')
    sparse = false
    button('重试读取草稿').click()
    await until(() => !!body())
    fail = true
    button('刷新草稿').click()
    await until(() => !!dialog()?.querySelector('.live-error'))
    check(!body(), 'failed request removes old body')
    fail = false
    button('重试读取草稿').click()
    await until(() => !!body())
    check(body().includes('qa-preview-a'), 'retry recovers through same endpoint')
    defer = true
    button('刷新草稿').click()
    await until(() => !!finishDelayed)
    doc.value = 'qa-preview-b'
    await until(() => body().includes('qa-preview-b'))
    finishDelayed!()
    await new Promise(resolve => setTimeout(resolve, 20)); await nextTick()
    check(body().includes('qa-preview-b') && !body().includes('qa-preview-a'), 'late old document response cannot overwrite new document even when abort ignored')
    shrink = false
    doc.value = 'qa-preview-a'
    await until(() => body().includes('qa-preview-a body 0'))
    check(!body().includes('qa-preview-b') && navRows() === 121, 'switching back reloads the full view')
    batchMode = 'mixed'; batchCalls = 0; approved.clear(); submitted.length = 0
    buttonWith('一键审核所有').click()
    await until(() => submitted.length === 1)
    check(buttonWith('一键审核所有').disabled && button('刷新草稿').disabled && button('重新解析').disabled, 'batch submission locks duplicate clicks and draft navigation')
    await until(() => dialog().textContent!.includes('一键审核完成') && !buttonWith('一键审核所有').disabled)
    check(dialog().textContent!.includes('正文为空，不能入库') && dialog().querySelector('.draft-nav-progress')!.textContent!.includes('已确认 120 / 121'), 'one rejected chunk keeps its reason visible while every other chunk confirms')
    batchMode = 'ok'; submitted.length = 0
    buttonWith('一键审核所有').click()
    await until(() => buttonWith('一键审核所有').disabled && dialog().querySelector('.draft-nav-progress')!.textContent!.includes('已确认 121 / 121'))
    check(submitted.length === 1 && submitted[0]!.length === 1 && submitted[0]![0]!.chunk_id === 'qa-preview-a-3', 'retry submits only the remaining rejected revision')
    approved.clear(); submitted.length = 0; batchMode = 'network'; batchCalls = 0
    button('刷新草稿').click()
    await until(() => dialog().querySelector('.draft-nav-progress')?.textContent?.includes('已确认 0 / 121'))
    buttonWith('一键审核所有').click()
    await until(() => dialog().textContent!.includes('成功结果已保留'))
    check(dialog().querySelector('.draft-nav-progress')!.textContent!.includes('已确认 101 / 121') && !buttonWith('一键审核所有').disabled, 'network failure preserves first-batch approvals and releases the button for retry')
    return { passed: checks.length, checks }
  } finally {
    app.unmount(); root.remove(); window.fetch = actualFetch
  }
}
