// Real chat component; isolated HTTP responses at its public network boundary.
import { createApp, nextTick } from 'vue'
import { createMemoryHistory, createRouter } from 'vue-router'
import LiveChatPage from '../src/pages/chat/ChatPage.vue'

export async function runCitationRegression() {
  const checks: string[] = [], root = document.createElement('div')
  const overlaysBeforeMount = new Set(document.querySelectorAll('.citation-overlay'))
  const drawersBeforeMount = new Set(document.querySelectorAll('.citation-drawer'))
  document.body.append(root)
  const originalFetch = window.fetch
  const hash = 'a'.repeat(64), sid = 'citation-session'
  let sourceStatus = 503, heads = 0
  const reference = { ref_no: 1, actual_text: '旧版正文七天。', knowledge_base_name: '旧知识库名称', document_name: '原规则.pdf',
    source_object_id: 'frozen-file', source_version: hash, source_page_count: 3, revision_id: 'rev-old', content_hash: hash,
    location_status: 'partial', page_ranges: [{ start: 2, end: 2 }], segments: [
      { chunk_id: 'chunk-old', chunk_seq: 4, revision_id: 'rev-old', revision: 2, actual_text: '旧版正文七天。', content_hash: hash, location_status: 'located', page_ranges: [{ start: 2, end: 2 }] },
      { chunk_id: 'chunk-other', chunk_seq: 5, revision_id: 'rev-other', revision: 1, actual_text: '需要购买凭证。', content_hash: hash, location_status: 'unavailable', page_ranges: [] },
    ] }
  const message = { id: 'citation-run', session_id: sid, role: 'assistant', request_id: 'req', user_message_id: null, retry_of_message_id: null,
    attempt_no: 1, content: '七天内退货。[1]购买凭证另见[2]。', run_state: 'succeeded', stage: 'finished', execution_context: {}, knowledge_references: [reference, { ...reference, ref_no: 2, location_status: 'unavailable', page_ranges: [], segments: [] }], diagnostics: {}, error: {}, last_seq: 1 }
  const session = { id: sid, title: '引用测试', channel: 'web', last_request_state: {} }
  const response = (body: unknown) => new Response(JSON.stringify(body), { headers: { 'Content-Type': 'application/json' } })
  window.fetch = async (input, init) => {
    const url = new URL(String(input), location.origin), path = url.pathname
    if (path === '/api/v1/knowledge-bases') return response([{ id: 'new-kb', name: '当前知识库名称' }])
    if (path === '/api/v1/skills') return response({ items: [] })
    if (path.endsWith('/skill-tasks')) return response({ items: [], active_task: null, selection_revision: 0 })
    if (path === '/api/v1/sessions') return response({ items: [session], next_cursor: null })
    if (path === '/api/v1/sessions/' + sid) return response(session)
    if (path.endsWith('/messages')) return response({ items: [message], next_cursor: null })
    if (path === '/api/v1/files/frozen-file' && init?.method === 'HEAD') {
      heads++; if (url.searchParams.get('version') !== hash) throw new Error('missing frozen source version')
      return new Response(null, { status: sourceStatus })
    }
    throw new Error('Unexpected request: ' + path)
  }
  const router = createRouter({ history: createMemoryHistory(), routes: [{ path: '/chat/:id?', component: { render: () => null } }] })
  await router.push('/chat/' + sid)
  const app = createApp(LiveChatPage).use(router)
  const until = async (test: () => unknown) => { const end = Date.now() + 5000; while (!test()) { if (Date.now() > end) throw new Error('Citation test timed out'); await new Promise(r => setTimeout(r, 10)) }; await nextTick() }
  const check = (value: unknown, label: string) => { if (!value) throw new Error(label); checks.push(label) }
  const isWide = () => !!root.querySelector('.evidence-rail[aria-label="引用证据"]')
  const evidenceRoot = () => isWide()
    ? root.querySelector<HTMLElement>('.evidence-rail[aria-label="引用证据"]')
    : document.querySelector<HTMLElement>('.citation-drawer[aria-label="引用原文"]')
  const evidenceText = () => evidenceRoot()?.textContent || ''
  const evidenceQuery = <T extends Element>(selector: string) => evidenceRoot()?.querySelector<T>(selector) ?? null
  const evidenceQueryAll = <T extends Element>(selector: string) => evidenceRoot() ? [...evidenceRoot()!.querySelectorAll<T>(selector)] : []
  const waitEvidence = async (predicate: (container: HTMLElement) => unknown) =>
    until(() => { const container = evidenceRoot(); return !!container && !!predicate(container) })
  const inlineCitation = (index: number) => {
    const element = root.querySelectorAll<HTMLButtonElement>('.inline-citation')[index]
    if (!element) throw new Error('Missing inline citation ' + index)
    return element
  }
  const clickCitation = async (index: number) => {
    inlineCitation(index).click()
    await until(() => !!evidenceRoot())
  }
  const clickTab = async (index: number) => {
    const tabs = evidenceRoot()?.querySelectorAll<HTMLButtonElement>('.citation-tab')
    const tab = tabs?.[index]
    if (!tab) throw new Error('Missing evidence tab ' + index)
    tab.click(); await nextTick()
  }
  const clickRetry = async () => {
    const container = evidenceRoot()
    const buttons = container ? [...container.querySelectorAll<HTMLButtonElement>('.citation-panel-actions button')] : []
    const retry = buttons.find(button => button.textContent?.includes('重新检查原件'))
    if (!retry) throw new Error('Missing source retry button')
    retry.click()
  }
  try {
    app.mount(root); await until(() => root.querySelector('.inline-citation'))
    check(!root.querySelector('.evidence-rail'), 'unused evidence does not reserve a column')
    check(!root.querySelector('.chat-content .topbar,.chat-header,.composer-caption'), 'redundant headers and footer do not occupy chat space')
    await clickCitation(0)
    await waitEvidence(container => container.querySelector('.citation-panel-copy h2')?.textContent?.includes('原规则.pdf'))
    check(evidenceText().includes('分块 5') && evidenceText().includes('修订 2'), 'each actual segment shows its frozen chunk number and revision')
    check(evidenceText().includes('旧版正文七天。') && evidenceText().includes('需要购买凭证。'), 'all used segment bodies are visible')
    check(evidenceQuery('.citation-panel-copy')?.textContent?.includes('知识库 · 旧知识库名称'), 'citation uses frozen knowledge base name')
    check(evidenceText().includes('部分正文无法定位到具体页'), 'mixed evidence does not claim fully reliable page mapping')
    await until(() => evidenceText().includes('原文件检查返回状态 503'))
    check(!evidenceQuery('.citation-source-link') && evidenceText().includes('旧版正文七天。'), 'source failure retains frozen evidence without a false-success link')
    sourceStatus = 200; await clickRetry()
    await waitEvidence(container => !!container.querySelector('.citation-source-link'))
    const link = evidenceQueryAll<HTMLAnchorElement>('.citation-source-link').find(anchor => !anchor.hash)
    check(!!link && link.href.endsWith('/api/v1/files/frozen-file?version=' + hash) && !link.hash, 'partial evidence defaults to whole frozen file')
    const pageLink = evidenceQuery<HTMLAnchorElement>('[aria-label="打开原文第 2 页"]')!
    check(pageLink?.hash === '#page=2', 'only verified source pages get PDF page links')
    check(heads === 2, 'source failure can be retried without reissuing a question')

    sourceStatus = 409; await clickTab(1); await clickTab(0)
    await waitEvidence(container => container.textContent?.includes('原文件版本与本轮引用不一致'))
    check(!evidenceQuery('.citation-source-link') && evidenceText().includes('旧版正文七天。'), 'source version mismatch retains frozen evidence without a source link')

    sourceStatus = 404; await clickTab(1); await clickTab(0)
    await waitEvidence(container => container.textContent?.includes('原文件当前不可访问（404）'))
    check(!evidenceQuery('.citation-source-link') && evidenceText().includes('旧版正文七天。'), 'deleted source retains frozen evidence without a source link')

    sourceStatus = 200; await clickTab(1)
    await waitEvidence(container => !!container.querySelector('.citation-source-link'))
    check(!evidenceQuery('[aria-label^="打开原文第"]') && evidenceText().includes('无法定位到具体页'), 'missing location opens whole original without a guessed page')
    if (isWide()) {
      evidenceQuery<HTMLButtonElement>('[aria-label="收起证据"]')!.click(); await nextTick()
      check(!root.querySelector('.evidence-rail') && !!root.querySelector('.evidence-reopen'), 'closing evidence frees the column and keeps a reopen action')
      root.querySelector<HTMLButtonElement>('.evidence-reopen')!.click()
      await until(() => !!evidenceRoot())
      check(evidenceQuery('[aria-selected="true"]')?.textContent?.includes('02'), 'reopening evidence preserves the selected source')
    }
    return { passed: checks.length, checks, wide: isWide() }
  } finally {
    try {
      app.unmount()
    } finally {
      root.remove()
      document.querySelectorAll('.citation-overlay').forEach(element => {
        if (!overlaysBeforeMount.has(element)) element.remove()
      })
      document.querySelectorAll('.citation-drawer').forEach(element => {
        if (!drawersBeforeMount.has(element)) element.remove()
      })
      window.fetch = originalFetch
    }
  }
}
