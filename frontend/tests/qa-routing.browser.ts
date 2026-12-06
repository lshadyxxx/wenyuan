// Actual ChatPage with controlled HTTP/SSE, not provider-semantic acceptance.
import { createApp, nextTick } from 'vue'
import { createMemoryHistory, createRouter } from 'vue-router'
import ChatPage from '../src/pages/chat/ChatPage.vue'

export async function runQaRoutingRegression(keepMounted = false) {
  const checks: string[] = [], requests: Record<string, any>[] = []
  const root = document.createElement('div'); document.body.append(root)
  const originalFetch = window.fetch, OriginalEvents = window.EventSource
  const sid = 'foundation-browser-session', rid = '00000000-0000-0000-0000-000000000001'
  const clarificationId = '00000000-0000-0000-0000-000000000002'
  const manifest = 'a'.repeat(64), candidateId = '00000000-0000-0000-0000-000000000003'
  const session = { id: sid, title: '基础 QA 交互夹具', channel: 'web', last_request_state: { knowledge_base_ids: ['kb-a'] } }
  const base = { session_id: sid, role: 'assistant', request_id: 'fixture', user_message_id: null, retry_of_message_id: null, attempt_no: 1, execution_context: {}, knowledge_references: [], diagnostics: {}, error: {}, last_seq: 0, stage: 'finished', run_state: 'succeeded' }
  const suggestion = { ...base, id: rid, content: '受控证据主题。', result_context: { version: 1, task_results: [{ task_id: 't1', outcome: 'ready', limitations: [] }], related_questions_status: 'ready', related_questions: [{ id: candidateId, question: '适用条件有哪些？', evidence_keys: ['e_fixture'], source_manifest_sha256: manifest }] }, turn_context: { state: 'frozen', run_id: rid, coverage: { evidence_keys: ['e_fixture'], evidence_review: { source_manifest_sha256: manifest } } } }
  const clarify = { ...base, id: clarificationId, content: '请确认平台。', result_context: { version: 1, task_results: [{ task_id: 't1', outcome: 'needs_clarification', limitations: [] }], clarification: { question: '哪个平台？' } } }
  const messages: any[] = [{ ...base, id: 'legacy', content: '旧消息没有伪造的任务结果。' }, clarify, suggestion]
  let current: any, runReads = 0
  const streams: FakeEvents[] = []
  class FakeEvents extends EventTarget {
    onopen: (() => void) | null = null
    onerror: (() => void) | null = null
    closed = false
    constructor(readonly url: string | URL) { super(); streams.push(this) }
    close() { this.closed = true }
  }
  const response = (value: unknown) => new Response(JSON.stringify(value), { headers: { 'Content-Type': 'application/json' } })
  window.EventSource = FakeEvents as unknown as typeof EventSource
  window.fetch = async (input, init) => {
    const path = new URL(String(input), location.origin).pathname
    if (path === '/api/v1/knowledge-bases') return response([{ id: 'kb-a', name: '资料甲' }, { id: 'kb-b', name: '资料乙' }])
    if (path === '/api/v1/sessions') return response({ items: [session], next_cursor: null })
    if (path === '/api/v1/sessions/' + sid) return response(session)
    if (path.endsWith('/messages')) return response({ items: messages, next_cursor: null })
    if (path.endsWith('/questions')) {
      requests.push(JSON.parse(String(init?.body)))
      current = { ...base, id: 'run-' + requests.length, content: '', stage: 'plan_request', run_state: 'queued' }
      messages.push(current)
      return response({ user_message: { ...base, id: 'user-' + requests.length, role: 'user', content: requests.at(-1)!.question }, assistant_message: current })
    }
    if (path.startsWith('/api/v1/runs/')) { runReads++; return response(current) }
    throw new Error('Unexpected request: ' + path)
  }
  const router = createRouter({ history: createMemoryHistory(), routes: [{ path: '/chat/:id?', component: { render: () => null } }] })
  await router.push('/chat/' + sid)
  const app = createApp(ChatPage).use(router)
  async function until(test: () => unknown) {
    const end = Date.now() + 5000
    while (!test()) { if (Date.now() > end) throw new Error('Timed out in QA routing browser regression'); await new Promise(resolve => setTimeout(resolve, 10)) }
    await nextTick()
  }
  const check = (value: unknown, label: string) => { if (!value) throw new Error(label); checks.push(label) }
  const button = (label: string) => {
    const found = [...root.querySelectorAll<HTMLButtonElement>('button')].find(item => item.textContent?.trim() === label)
    if (!found) throw new Error('Button missing: ' + label)
    return found
  }
  const draft = () => root.querySelector<HTMLTextAreaElement>('textarea')!
  async function fill(text: string) { draft().value = text; draft().dispatchEvent(new Event('input', { bubbles: true })); await nextTick() }
  function emit(kind: string, seq: number, data: any, stream = streams.at(-1)!) {
    stream.dispatchEvent(new MessageEvent(kind, { data: JSON.stringify({ version: 1, run_id: current.id, seq, data }) }))
  }
  function dispose() { app.unmount(); root.remove(); window.fetch = originalFetch; window.EventSource = OriginalEvents }
  try {
    app.mount(root)
    await until(() => !!root.querySelector('.related-questions button'))
    check(root.querySelectorAll('.task-result-details').length === 1 && root.textContent?.includes('哪个平台？'), 'a lone completed task summary is hidden; a non-ready task stays visible')
    await fill('保留中的用户草稿')
    button('适用条件有哪些？').click(); await nextTick()
    check(draft().value === '保留中的用户草稿' && requests.length === 0, 'suggestion click preserves nonempty draft and makes no request')
    button('保留草稿').click(); await nextTick()
    check(draft().value === '保留中的用户草稿', 'explicit keep leaves user draft unchanged')
    button('适用条件有哪些？').click(); await nextTick(); button('替换为此问题').click(); await nextTick()
    check(draft().value === '适用条件有哪些？' && requests.length === 0, 'explicit replace fills without posting')
    await fill('编辑后：资料乙的适用范围？')
    root.querySelector<HTMLButtonElement>('.composer-add-trigger')!.click(); await nextTick(); root.querySelector<HTMLButtonElement>('[role=menuitem][data-category=kb]')!.click(); await nextTick()
    const boxes = [...root.querySelectorAll<HTMLInputElement>('.chat-upload-options input')]
    boxes[0]!.click(); await nextTick(); boxes[1]!.click(); await nextTick(); button('完成选择').click(); await nextTick()
    root.querySelector<HTMLButtonElement>('[aria-label="发送问题"]')!.click()
    await until(() => requests.length === 1 && streams.length === 1)
    check(requests[0]!.question === '编辑后：资料乙的适用范围？' && requests[0]!.knowledge_base_ids.join() === 'kb-b', 'send uses edited question and current knowledge scope')
    check(requests[0]!.suggestion_of.run_id === rid && requests[0]!.suggestion_of.suggestion_id === candidateId, 'suggestion origin travels only on explicit send')
    const context = { version: 1, task_results: [{ task_id: 't1', outcome: 'needs_source', limitations: [] }] }
    emit('task_result', 1, { result_context: context }); await nextTick()
    const count = root.querySelectorAll('.task-result-details').length
    emit('task_result', 1, { result_context: { version: 1, task_results: [] } }); await nextTick()
    check(root.querySelectorAll('.task-result-details').length === count && root.textContent?.includes('还需要相关资料'), 'task_result sequence updates once and ignores duplicate events')
    current = { ...current, run_state: 'succeeded', stage: 'finished', last_seq: 3, result_context: context, content: '当前资料不足。' }
    messages[messages.length - 1] = current
    emit('answer_delta', 3, { delta: 'must not append across a sequence gap' })
    await until(() => runReads > 0 && root.textContent?.includes('当前资料不足。'))
    check(streams[0]!.closed && !root.textContent?.includes('must not append'), 'sequence gap recovers persisted result without duplicate output')
    check(requests.length === 1, 'reconnect does not repost the question')
    button('补充本任务条件').click(); await nextTick(); await fill('平台甲')
    button('取消关联，作为新问题').click(); await nextTick()
    check(draft().value === '平台甲', 'cancelling clarification keeps the draft')
    button('补充本任务条件').click(); await nextTick()
    root.querySelector<HTMLButtonElement>('[aria-label="发送问题"]')!.click()
    await until(() => requests.length === 2 && streams.length === 2)
    check(requests[1]!.clarification_of === clarificationId && !requests[1]!.suggestion_of, 'clarification and suggestion associations stay mutually exclusive')
    current = { ...current, run_state: 'succeeded', stage: 'finished', last_seq: 1, result_context: context, content: '平台条件已进入本次规划。' }
    messages[messages.length - 1] = current
    emit('snapshot', 1, { message: current })
    await until(() => streams[1]!.closed)
    check(requests[0]!.request_id !== requests[1]!.request_id, 'distinct explicit sends use distinct idempotency keys')
    await router.push('/chat'); await nextTick(); await router.push('/chat/' + sid)
    await until(() => root.textContent?.includes('平台条件已进入本次规划。'))
    check(root.textContent?.includes('还需要相关资料') && requests.length === 2, 'refresh restores saved task outcomes without creating a request')
    if (keepMounted) (window as any).__qaRoutingDispose = dispose
    return { passed: checks.length, checks, requests, runReads, scope: 'actual Vue components, controlled HTTP/SSE only' }
  } finally { if (!keepMounted) dispose() }
}
