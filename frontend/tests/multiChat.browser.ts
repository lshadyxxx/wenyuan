// Mounted production chat; isolated HTTP/SSE contract regressions.
import { createApp, nextTick } from 'vue'
import { createMemoryHistory, createRouter } from 'vue-router'
import LiveChatPage from '../src/pages/chat/ChatPage.vue'

export async function runMultiChatRegression() {
  const checks: string[] = [], requests: any[] = [], reads: string[] = []
  const root = document.createElement('div'); document.body.append(root)
  const originalFetch = window.fetch, OriginalEventSource = window.EventSource
  const sid = 'multi-session', scope = ['kb-a', 'kb-b']
  let savedScope = [...scope], moreFails = true, stream: FakeEvents | undefined
  const sessions = [{ id: sid, title: '多库历史', channel: 'web', last_request_state: {} }]
  const reference = { ref_no: 1, actual_text: '旧版规则七天', knowledge_base_name: '旧规则库', document_name: '旧规则.pdf',
    source_object_id: 'old-source', revision_id: 'old-revision', content_hash: 'old-hash', page_ranges: [] }
  const message = (id: string, role: string, content: string, ids = scope) => ({ id, session_id: sid, role, request_id: id,
    user_message_id: null, retry_of_message_id: null, attempt_no: 1, content, run_state: role === 'assistant' ? 'succeeded' : null,
    stage: 'finished', execution_context: { knowledge_base_ids: [...ids] }, knowledge_references: role === 'assistant' ? [reference] : [], diagnostics: {}, error: {}, last_seq: 0 })
  const oldUser = message('old-user', 'user', '原来的问题'), oldAnswer = message('old-answer', 'assistant', '原来的回答[1]')
  let final: any = null
  const response = (value: unknown, status = 200) => new Response(JSON.stringify(value), { status, headers: { 'Content-Type': 'application/json' } })
  class FakeEvents extends EventTarget {
    onopen: (() => void) | null = null; onerror: (() => void) | null = null; closed = false
    constructor(_url: string | URL) { super(); stream = this }
    close() { this.closed = true }
  }
  window.EventSource = FakeEvents as unknown as typeof EventSource
  window.fetch = async (input, init) => {
    const url = new URL(String(input), location.origin), path = url.pathname; reads.push(url.search)
    if (path === '/api/v1/skills') return response({ items: [] })
    if (path.endsWith('/skill-tasks')) return response({ items: [], active_task: null, selection_revision: 0 })
    if (path === '/api/v1/knowledge-bases') return response([{ id: 'kb-a', name: '旧规则库' }, { id: 'kb-b', name: '新规则库' }])
    if (path === '/api/v1/sessions') {
      if (url.searchParams.has('cursor')) {
        if (moreFails) { moreFails = false; return response({ message: '历史读取失败，请重试' }, 503) }
        return response({ items: [...sessions, { ...sessions[0], id: 'older-session', title: '更早对话' }], next_cursor: null })
      }
      return response({ items: sessions, next_cursor: 'sessions-page-2' })
    }
    if (path === '/api/v1/sessions/' + sid) return response({ ...sessions[0], last_request_state: { knowledge_base_ids: savedScope } })
    if (path.endsWith('/messages')) return response(url.searchParams.has('cursor')
      ? { items: [message('earlier-user', 'user', '较早的问题'), oldUser], next_cursor: null }
      : { items: [oldUser, oldAnswer], next_cursor: 'messages-page-2' })
    if (path.endsWith('/questions')) {
      const body = JSON.parse(String(init?.body)); requests.push(body); savedScope = body.knowledge_base_ids
      const user = message('user-' + requests.length, 'user', body.question, savedScope)
      final = { ...message('answer-' + requests.length, 'assistant', '本轮回答[1]', savedScope), last_seq: 1 }
      return response({ user_message: user, assistant_message: { ...final, content: '', run_state: 'queued', stage: 'queued', last_seq: 0 } }, 202)
    }
    if (path.startsWith('/api/v1/runs/')) return response(final)
    throw new Error('Unexpected request: ' + path)
  }
  const router = createRouter({ history: createMemoryHistory(), routes: [{ path: '/chat/:id?', component: { render: () => null } }] })
  await router.push('/chat/' + sid)
  const app = createApp(LiveChatPage).use(router)
  async function until(test: () => unknown) {
    const end = Date.now() + 5000
    while (!test()) { if (Date.now() > end) throw new Error('Timed out: multi-chat regression after: ' + (checks.at(-1) || 'mount')); await new Promise(resolve => setTimeout(resolve, 10)) }
    await nextTick()
  }
  const check = (value: unknown, label: string) => { if (!value) throw new Error(label); checks.push(label) }
  const click = (selector: string) => { const node = root.querySelector(selector) as HTMLElement | null; if (!node) throw new Error('Missing control: ' + selector); node.click() }
  function select(id: string, value: boolean) {
    const input = root.querySelector(`input[value="${id}"]`) as HTMLInputElement
    input.checked = value; input.dispatchEvent(new Event('change', { bubbles: true }))
  }
  function type(value: string) { const input = root.querySelector('textarea')!; input.value = value; input.dispatchEvent(new Event('input', { bubbles: true })) }
  // Citations render as buttons, so compare the prose with the [n] markers and buttons removed.
  const prose = (node?: Element | null) => { const copy = node?.cloneNode(true) as Element | undefined; copy?.querySelectorAll('.inline-citation').forEach(button => button.remove()); return copy?.textContent?.trim() ?? '' }
  const plain = (text: string) => text.replace(/\[\d+\]/g, '')
  async function complete() {
    const current = stream!
    current.dispatchEvent(new MessageEvent('run_finished', { data: JSON.stringify({ version: 1, run_id: final.id, seq: 1, data: { run_state: 'succeeded', error: {} } }) }))
    await until(() => current.closed && prose(Array.from(root.querySelectorAll('.answer-text')).at(-1)) === plain(final.content))
  }
  try {
    app.mount(root); await until(() => root.textContent?.includes('原来的回答'))
    check(root.querySelectorAll('[aria-label="本轮已选"] .composer-tag').length === 2, 'restores all persisted selected knowledge bases')
    check(reads.some(q => q.includes('order=desc') && q.includes('limit=50')), 'initial history uses newest bounded message page')
    click('.older-messages'); await until(() => root.textContent?.includes('较早的问题'))
    check(root.querySelectorAll('.chat-turn').length === 3 && !root.querySelector('.older-messages'), 'older page prepends chronologically and deduplicates boundary messages')
    click('.history-more'); await until(() => root.textContent?.includes('历史读取失败'))
    check(root.textContent?.includes('多库历史'), 'history page error retains already loaded sessions')
    click('.history-more'); await until(() => root.textContent?.includes('更早对话'))
    check(root.querySelectorAll('.live-session-link').length === 2, 'retry loads session cursor and deduplicates existing sessions')
    click('.composer-add-trigger'); await nextTick(); click('[role=menuitem][data-category=kb]'); await nextTick()
    check(root.querySelectorAll('input:checked').length === 2, 'scope chooser exposes both checked knowledge bases')
    type('联合问题'); await nextTick(); click('[aria-label="发送问题"]'); await until(() => requests.length === 1 && !!stream)
    check(JSON.stringify(requests[0].knowledge_base_ids) === JSON.stringify(scope), 'one question submits full multi-KB scope')
    select('kb-a', false); await nextTick(); await complete()
    check(root.querySelectorAll('[aria-label="本轮已选"] .composer-tag').length === 1, 'terminal sync preserves next-question scope changed during generation')
    const previousStream = stream
    type('只问新规则'); await nextTick(); click('[aria-label="发送问题"]'); await until(() => requests.length === 2 && stream !== previousStream)
    check(JSON.stringify(requests[1].knowledge_base_ids) === JSON.stringify(['kb-b']), 'same session next question uses changed scope')
    await complete()
    check(prose(root.querySelector('.answer-text')) === plain(oldAnswer.content) && root.querySelectorAll('.chat-turn').length === 7, 'scope switching preserves previous answers and appended turns')
    click('.inline-citation'); await until(() => root.textContent?.includes('旧版规则七天'))
    check(root.textContent?.includes('old-revision') && root.textContent?.includes('旧规则.pdf'), 'old citation still opens frozen original revision after scope change')
    click('[aria-label="关闭引用"], [aria-label="收起证据"]'); await nextTick()
    select('kb-b', false); type('空范围'); await nextTick()
    check(!(root.querySelector('[aria-label="发送问题"]') as HTMLButtonElement).disabled && !root.querySelector('[aria-label="本轮已选"]') && prose(root.querySelector('.answer-text')) === plain(oldAnswer.content), 'empty scope falls back to plain chat without changing historical messages')
    // Narrow screens reach history through the navigation drawer's shared ChatHistory; the separate history drawer has no trigger.
    return { passed: checks.length, checks }
  } finally { app.unmount(); root.remove(); window.fetch = originalFetch; window.EventSource = OriginalEventSource }
}
