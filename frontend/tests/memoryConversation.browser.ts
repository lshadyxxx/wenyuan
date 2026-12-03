// Actual chat component with controlled HTTP/SSE. No model or user data writes.
import { createApp, nextTick } from 'vue'
import { createMemoryHistory, createRouter } from 'vue-router'
import ChatPage from '../src/pages/chat/ChatPage.vue'

export async function runMemoryConversationRegression(keepMounted = false) {
  const checks: string[] = []
  const root = document.createElement('div')
  document.body.append(root)
  const originalFetch = window.fetch, OriginalEvents = window.EventSource
  const sid = 'memory-conversation-session'
  const session = { id: sid, title: '称呼偏好', channel: 'web', last_request_state: { knowledge_base_ids: [] } }
  const base = { session_id: sid, request_id: 'request', user_message_id: null, retry_of_message_id: null,
    attempt_no: 1, run_state: 'succeeded', stage: 'finished', execution_context: {},
    knowledge_references: [], source_references: [], diagnostics: {}, error: {}, last_seq: 0 }
  const receipt = (id: string, messageId: string, status: string, message: string) => ({
    id, message_id: messageId, status, message, error_code: null, created_at: '2026-11-11T12:00:00Z', updated_at: '2026-11-11T12:00:00Z',
  })
  const result = { version: 1, task_results: [{ task_id: 't1', outcome: 'ready', actual_route: 'direct_response', limitations: [] }] }
  const messages: any[] = [
    { ...base, id: 'name-user', role: 'user', content: '记住一件事，每次回复我之前叫我大王',
      memory_receipt: receipt('saved-receipt', 'name-user', 'saved', '已保存到长期记忆。') },
    { ...base, id: 'name-answer', role: 'assistant', user_message_id: 'name-user', content: '大王，好的。', result_context: result },
  ]
  let current: any, requests = 0
  const streams: FakeEvents[] = []
  class FakeEvents extends EventTarget {
    onopen: (() => void) | null = null
    onerror: (() => void) | null = null
    constructor(_url: string | URL) { super(); streams.push(this) }
    close() {}
  }
  const response = (value: unknown) => new Response(JSON.stringify(value), { headers: { 'Content-Type': 'application/json' } })
  window.EventSource = FakeEvents as unknown as typeof EventSource
  window.fetch = async (input, init) => {
    const path = new URL(String(input), location.origin).pathname
    if (path === '/api/v1/knowledge-bases') return response([])
    if (path === '/api/v1/skills') return response({ items: [] })
    if (path === '/api/v1/sessions') return response({ items: [session], next_cursor: null })
    if (path === '/api/v1/sessions/' + sid) return response(session)
    if (path.endsWith('/skill-tasks')) return response({ active_task: null, items: [] })
    if (path.endsWith('/messages')) return response({ items: messages, next_cursor: null })
    if (path.endsWith('/questions')) {
      requests++
      const payload = JSON.parse(String(init?.body))
      const state = requests === 3 ? 'not_enabled' : requests === 4 ? 'sensitive_rejected' : 'saving'
      const notice = requests === 3 ? '长期记忆未开启，本条不会保存。'
        : requests === 4 ? '该内容未保存为长期记忆。' : '正在保存到长期记忆。'
      const user = { ...base, id: 'user-' + requests, role: 'user', content: payload.question,
        memory_receipt: receipt('receipt-' + requests, 'user-' + requests, state, notice) }
      current = { ...base, id: 'answer-' + requests, role: 'assistant', user_message_id: user.id,
        content: '', run_state: 'queued', stage: 'queued' }
      messages.push(user, current)
      return response({ user_message: user, assistant_message: current, memory_receipt: user.memory_receipt })
    }
    if (path.startsWith('/api/v1/memory/receipts/')) {
      const value = requests === 1
        ? receipt('receipt-1', 'user-1', 'saved', '已保存到长期记忆。')
        : receipt('receipt-2', 'user-2', 'failed', '这次未能保存长期记忆，请重试。')
      messages.find(item => item.id === value.message_id).memory_receipt = value
      return response(value)
    }
    if (path.startsWith('/api/v1/runs/')) return response(current)
    throw new Error('Unexpected request in memory regression ' + path)
  }
  const router = createRouter({ history: createMemoryHistory(), routes: [{ path: '/chat/:id?', component: { render: () => null } }] })
  await router.push('/chat/' + sid)
  const app = createApp(ChatPage).use(router)
  const check = (value: unknown, label: string) => { if (!value) throw new Error(label); checks.push(label) }
  async function until(test: () => unknown) {
    const end = Date.now() + 5000
    while (!test()) {
      if (Date.now() > end) throw new Error('Timed out in memory conversation regression')
      await new Promise(resolve => setTimeout(resolve, 10))
    }
    await nextTick()
  }
  async function send(text: string, output: string) {
    const expectedRequests = requests + 1
    const draft = root.querySelector<HTMLTextAreaElement>('textarea')!
    draft.value = text
    draft.dispatchEvent(new Event('input', { bubbles: true }))
    await nextTick()
    root.querySelector<HTMLButtonElement>('[aria-label="发送问题"]')!.click()
    await until(() => requests === expectedRequests && streams.length === expectedRequests && current?.id === 'answer-' + expectedRequests)
    current = { ...current, content: output, run_state: 'succeeded', stage: 'finished', result_context: result, last_seq: 1 }
    messages[messages.length - 1] = current
    streams.at(-1)!.dispatchEvent(new MessageEvent('snapshot', { data: JSON.stringify({
      version: 1, run_id: current.id, seq: 1, data: { message: current },
    }) }))
    await until(() => root.textContent?.includes(output))
  }
  function dispose() { app.unmount(); root.remove(); window.fetch = originalFetch; window.EventSource = OriginalEvents }
  try {
    app.mount(root)
    await until(() => root.textContent?.includes('大王，好的。'))
    const user = root.querySelector('.user-message')!
    check(user.textContent?.trim() === '记住一件事，每次回复我之前叫我大王', 'user message contains only the original text')
    check(!root.textContent?.includes('本轮知识库') && !root.textContent?.includes('管理个人记忆'), 'per-message scope and memory management metadata are removed')
    check(!root.textContent?.includes('已保存到长期记忆') && !root.querySelector('.memory-receipt'), 'saved receipts stay out of the conversation')
    check(root.querySelector('.answer-text')?.textContent?.trim() === '大王，好的。', 'normal assistant answer is preserved')
    await send('记住以后叫我小王', '小王，好的。')
    await new Promise(resolve => setTimeout(resolve, 1000))
    check(root.querySelectorAll('.answer-text')[1]?.textContent?.trim() === '小王，好的。', 'successful capture cannot replace or mutate an answer')
    check(!document.querySelector('.t-message'), 'successful capture produces no toast')
    await send('记住回复简短一点', '小王，好的，我会简短回复。')
    await until(() => document.body.textContent?.includes('这次未能保存长期记忆，请重试。'))
    check(root.querySelectorAll('.answer-text')[2]?.textContent?.trim() === '小王，好的，我会简短回复。', 'capture failure leaves the normal reply intact')
    check(document.querySelector('.t-message a')?.getAttribute('href') === '/memory', 'capture failure offers a single management action')
    const { MessagePlugin } = await import('tdesign-vue-next')
    MessagePlugin.closeAll()
    await send('记住用中文回复', '小王，好的，我会用中文回复。')
    await until(() => document.body.textContent?.includes('长期记忆未开启，本条不会保存。'))
    check(root.querySelectorAll('.answer-text')[3]?.textContent?.trim() === '小王，好的，我会用中文回复。', 'disabled memory permits a normal current turn reply')
    MessagePlugin.closeAll()
    await send('记住这条敏感内容', '小王，我会继续回答你的问题。')
    await until(() => document.body.textContent?.includes('该内容未保存为长期记忆。'))
    check(!root.textContent?.includes('该内容未保存为长期记忆'), 'sensitive capture notice stays outside answer content')
    MessagePlugin.closeAll()
    await router.push('/chat'); await nextTick(); await router.push('/chat/' + sid)
    await until(() => root.textContent?.includes('小王，好的，我会简短回复。'))
    check(!root.textContent?.includes('已保存到长期记忆') && !root.querySelector('.memory-receipt'), 'history reload keeps receipts hidden and answers stable')
    check(requests === 4, 'history reload does not submit duplicate requests')
    if (keepMounted) (window as any).__memoryConversationDispose = dispose
    return { passed: checks.length, checks, scope: 'actual Vue components with controlled HTTP/SSE' }
  } finally { if (!keepMounted) dispose() }
}
