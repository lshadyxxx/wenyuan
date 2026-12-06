// Mounted production UI, isolated HTTP/SSE providers.
import { createApp, nextTick } from 'vue'
import { createMemoryHistory, createRouter } from 'vue-router'
import LiveChatPage from '../src/pages/chat/ChatPage.vue'

export async function runRecoveryRegression() {
  const checks: string[] = [], requests: any[] = [], streams: FakeEvents[] = []
  const root = document.createElement('div'); document.body.append(root)
  const savedFetch = window.fetch, SavedEvents = window.EventSource
  const sid = 'recovery-session', uid = 'original-user', rid = 'first-run'
  let messageReads = 0, failRetry = true, failSnapshot = false
  const context = { question: '原始问题', knowledge_base_ids: ['kb-a'] }
  const base = { session_id: sid, request_id: 'request-1', user_message_id: uid, retry_of_message_id: null,
    attempt_no: 1, execution_context: context, knowledge_references: [], diagnostics: {}, error: {}, last_seq: 0, stage: 'generate_answer' }
  const user: any = { ...base, id: uid, role: 'user', content: '原始问题', run_state: null }
  let run: any = { ...base, id: rid, role: 'assistant', content: '已保存部分', run_state: 'running' }
  let retry: any = null
  const session = { id: sid, title: '运行恢复验证', last_request_state: { knowledge_base_ids: ['kb-a'] } }
  class FakeEvents extends EventTarget {
    onopen: (() => void) | null = null; onerror: (() => void) | null = null; closed = false
    constructor(public url: string | URL) { super(); streams.push(this) }
    close() { this.closed = true }
  }
  const response = (value: unknown, status = 200) => new Response(JSON.stringify(value), { status, headers: { 'Content-Type': 'application/json' } })
  window.EventSource = FakeEvents as unknown as typeof EventSource
  window.fetch = async (input, init) => {
    const path = new URL(String(input), location.origin).pathname
    if (path === '/api/v1/skills') return response({ items: [] })
    if (path.endsWith('/skill-tasks')) return response({ items: [], active_task: null, selection_revision: 0 })
    if (path === '/api/v1/knowledge-bases') return response([{ id: 'kb-a', name: '原库' }, { id: 'kb-b', name: '新库' }])
    if (path === '/api/v1/sessions') return response({ items: [session], next_cursor: null })
    if (path === '/api/v1/sessions/' + sid) return response(session)
    if (path.endsWith('/messages')) { messageReads++; return response({ items: [user, run, ...(retry ? [retry] : [])], next_cursor: null }) }
    if (path.endsWith('/stop')) {
      requests.push({ path, body: init?.body })
      run = { ...run, run_state: 'cancelled', stage: 'finished', last_seq: 1, error: { message: '已停止' } }
      return response(run)
    }
    if (path.endsWith('/retry')) {
      requests.push({ path, body: JSON.parse(String(init?.body)) })
      if (failRetry) { failRetry = false; throw new Error('响应丢失，请重试') }
      retry = { ...base, id: 'second-run', role: 'assistant', retry_of_message_id: rid, attempt_no: 2, content: '', run_state: 'queued' }
      return response({ user_message: user, assistant_message: retry }, 202)
    }
    if (path.startsWith('/api/v1/runs/')) {
      if (failSnapshot) { failSnapshot = false; return response({ message: '快照读取失败' }, 503) }
      return response(path.endsWith('/second-run') ? retry : run)
    }
    throw new Error('Unexpected request: ' + path)
  }
  const router = createRouter({ history: createMemoryHistory(), routes: [{ path: '/chat/:id?', component: { render: () => null } }] })
  await router.push('/chat/' + sid)
  const app = createApp(LiveChatPage).use(router)
  const clock = Date.now
  const until = async (test: () => unknown) => {
    const deadline = clock() + 5000
    while (!test()) { if (clock() > deadline) throw new Error('Timed out recovery UI: ' + JSON.stringify({checks,requests,streams:streams.length,text:root.textContent})); await new Promise(r => setTimeout(r, 10)) }
    await nextTick()
  }
  const check = (value: unknown, label: string) => { if (!value) throw new Error(label); checks.push(label) }
  const click = (selector: string) => { const node = root.querySelector(selector) as HTMLElement; if (!node) throw new Error('Missing control: ' + selector); node.click() }
  const emit = (stream: FakeEvents, kind: string, seq: number, data: any, runId = 'second-run') => stream.dispatchEvent(new MessageEvent(kind, { data: JSON.stringify({ version: 1, run_id: runId, seq, data }) }))
  try {
    app.mount(root); await until(() => streams.length === 1)
    click('[aria-label="停止生成"]'); await until(() => root.textContent?.includes('已停止'))
    check(root.textContent?.includes('已保存部分') && streams[0].closed, 'stop preserves committed partial answer and closes its subscription')
    click('.composer-add-trigger'); await nextTick(); click('[role=menuitem][data-category=kb]'); await nextTick()
    for (const input of root.querySelectorAll<HTMLInputElement>('.kb-panel input[type=checkbox]')) { input.checked = input.value === 'kb-b'; input.dispatchEvent(new Event('change', { bubbles: true })) }
    click('.kb-done'); await nextTick()
    click('[aria-label="重试回答"]'); await until(() => root.textContent?.includes('无法连接后端服务'))
    click('[aria-label="重试回答"]'); await until(() => streams.length === 2)
    check(/^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/i.test(requests[2].body.request_id), 'retry sends a nonempty UUID request identity')
    check(requests[1].body.request_id === requests[2].body.request_id, 'retry resends stable request id after lost response')
    check(Object.keys(requests[2].body).join(',') === 'request_id' && requests[2].path.includes(rid), 'retry submits original run without next-question scope overrides')
    check(root.querySelectorAll('.user-message').length === 1, 'retry reuses original user question')
    check(!root.textContent?.includes('已保存部分') && root.textContent?.includes('第 2 次尝试'), 'latest attempt is default and old partial output stays collapsed')
    click('[aria-label="展开旧尝试"]'); await nextTick()
    check(root.textContent?.includes('已保存部分') && root.querySelectorAll('.assistant-message').length === 2, 'old attempts can be expanded with their saved state')
    const stream = streams[1]
    emit(stream, 'answer_delta', 1, { delta: '新回答' }); emit(stream, 'answer_delta', 1, { delta: '重复' })
    emit(stream, 'snapshot', 0, { message: { ...retry, content: '过期快照' } })
    await nextTick()
    check(Array.from(root.querySelectorAll('.answer-text')).at(-1)?.textContent === '新回答', 'duplicate events and stale snapshots do not overwrite current output')
    retry = { ...retry, content: '已恢复正文', last_seq: 4, run_state: 'running' }
    failSnapshot = true
    emit(stream, 'answer_delta', 3, { delta: '不应拼接' })
    await until(() => root.querySelector('[aria-label="恢复连接"]'))
    click('[aria-label="恢复连接"]'); await until(() => streams.length === 3)
    check(root.textContent?.includes('已恢复正文'), 'failed gap recovery offers explicit snapshot reconnect without new question')
    streams[0].onerror?.(); await nextTick()
    check(!root.textContent?.includes('连接中断'), 'late error callback from old subscription is ignored')
    const savedNow = Date.now
    try {
      const shifted = savedNow() + 16000
      Date.now = () => shifted
      await until(() => streams.length === 4)
      check(root.textContent?.includes('已恢复正文'), 'silent stalled stream recovers same persisted run without waiting for onerror')
    } finally { Date.now = savedNow }
    const current = streams[3]

    retry = { ...retry, content: '已恢复正文[1]', run_state: 'succeeded', stage: 'finished', last_seq: 6 }
    emit(current, 'answer_delta', 5, { delta: '[1]' })
    emit(current, 'run_finished', 6, { run_state: 'succeeded', error: {} })
    await until(() => current.closed && root.textContent?.includes('已完成'))
    check(!root.querySelector('[aria-label="重试回答"]'), 'successful latest attempt has no retry action')
    check(messageReads === 1 && requests.length === 3, 'SSE recovery neither reloads the whole conversation nor creates another question')
    return { passed: checks.length, checks }
  } finally { app.unmount(); root.remove(); window.fetch = savedFetch; window.EventSource = SavedEvents }
}
