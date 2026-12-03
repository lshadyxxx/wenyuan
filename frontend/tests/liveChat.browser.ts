// Actual chat component with isolated HTTP/SSE; no model or business writes.
import { createApp, nextTick } from 'vue'
import { createMemoryHistory, createRouter } from 'vue-router'
import LiveChatPage from '../src/pages/chat/ChatPage.vue'

export async function runLiveChatRegression() {
  const checks: string[] = []
  const root = document.createElement('div')
  document.body.append(root)
  const originalFetch = window.fetch, OriginalEventSource = window.EventSource
  const sid = 'qa-live-session', rid = 'qa-live-run'
  let finalReads = 0, sessionReads = 0
  const session = { id: sid, title: '新对话', channel: 'web', last_request_state: { knowledge_base_ids: ['qa-live-kb'] } }
  const message = { id: rid, session_id: sid, role: 'assistant', request_id: 'qa-request', user_message_id: null,
    retry_of_message_id: null, attempt_no: 1, content: '可申请退货。[1]', run_state: 'running', stage: 'validate_citations',
    execution_context: {}, knowledge_references: [], diagnostics: {}, error: {}, last_seq: 0 }
  const response = (value: unknown) => new Response(JSON.stringify(value), { headers: { 'Content-Type': 'application/json' } })
  let stream: FakeEvents | undefined
  class FakeEvents extends EventTarget {
    onopen: (() => void) | null = null
    onerror: (() => void) | null = null
    closed = false
    constructor(_url: string | URL) { super(); stream = this }
    close() { this.closed = true }
  }
  window.EventSource = FakeEvents as unknown as typeof EventSource
  window.fetch = async input => {
    const path = new URL(String(input), location.origin).pathname
    if (path === '/api/v1/knowledge-bases') return response([{ id: 'qa-live-kb', name: '测试知识库' }])
    if (path === '/api/v1/sessions') return response({ items: [{ ...session, title: finalReads ? '退货条件' : session.title }], next_cursor: null })
    if (path === '/api/v1/sessions/' + sid) { sessionReads++; return response({ ...session, title: finalReads ? '退货条件' : session.title }) }
    if (path.endsWith('/messages')) return response({ items: [message], next_cursor: null })
    if (path === '/api/v1/runs/' + rid) { finalReads++; return response({ ...message, run_state: 'succeeded', stage: 'finished', last_seq: 1, diagnostics: { rerank: 'not_configured' } }) }
    throw new Error('Unexpected request: ' + path)
  }
  const router = createRouter({ history: createMemoryHistory(), routes: [{ path: '/chat/:id?', component: { render: () => null } }] })
  await router.push('/chat/' + sid)
  const app = createApp(LiveChatPage).use(router)
  async function until(test: () => unknown) {
    const end = Date.now() + 5000
    while (!test()) { if (Date.now() > end) throw new Error('Timed out waiting for chat terminal state'); await new Promise(resolve => setTimeout(resolve, 10)) }
    await nextTick()
  }
  function check(value: unknown, label: string) { if (!value) throw new Error(label); checks.push(label) }
  try {
    app.mount(root)
    await until(() => !!stream)
    stream!.dispatchEvent(new MessageEvent('run_finished', { data: JSON.stringify({ version: 1, run_id: rid, seq: 1, data: { run_state: 'succeeded', error: {} } }) }))
    await until(() => finalReads > 0)
    await until(() => root.textContent?.includes('未配置 ReRank'))
    check(root.textContent?.includes('处理完成'), 'terminal event refreshes the persisted final stage without page reload')
    check(root.textContent?.includes('未配置 ReRank，本轮使用融合排序。'), 'terminal snapshot displays persisted fallback diagnostics immediately')
    await until(() => root.querySelector('.chat-header h2')?.textContent === '退货条件')
    check(sessionReads >= 2, 'terminal event refreshes the server-generated session title')
    check(stream!.closed && root.textContent?.includes('已完成'), 'terminal SSE closes while the final answer stays visible')
    return { passed: checks.length, checks }
  } finally { app.unmount(); root.remove(); window.fetch = originalFetch; window.EventSource = OriginalEventSource }
}
