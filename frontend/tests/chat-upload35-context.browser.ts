// U2: real Vue UI with A0/Q2 v2 HTTP/SSE fixtures only. No model, OCR, or live API.
import { createApp, nextTick } from 'vue'
import { createRouter, createMemoryHistory } from 'vue-router'
import ChatPage from '../src/pages/chat/ChatPage.vue'
import { messageReferences, type ChatMessage, type SourceReference, type TurnContext } from '../src/api/qa'
import '../src/styles/tokens.css'
import '../src/styles/workspace.css'
import '../src/styles/chat.css'
import '../src/styles/variants.css'
import '../src/styles/responsive.css'
import '../src/styles/live-workspace.css'
const id = (n: number) => `00000000-0000-4000-8000-${String(n).padStart(12, '0')}`
const copy = <T>(value: T): T => JSON.parse(JSON.stringify(value))
export async function installChat35ContextFixture() {
  const oldFetch = window.fetch, OldSource = window.EventSource
  const requests: { path: string; method: string }[] = [], streams: FixtureSource[] = []
  const session = { id: id(1), title: 'U2 固定契约验证', last_request_state: {}, channel: 'web', created_at: '', updated_at: '' }
  const text = `历史采用文字 <img src=x onerror="window.__u2Executed=true"> <script>window.__u2Executed=true</script>
中文与 emoji 📎`
  const common = { version: 2 as const, span_start: 0, span_end: 5, text_offset_basis: 'normalized_full_text' as const, source_hash: 'a'.repeat(64), attempt_id: id(10), generation_id: id(11), content_hash: 'b'.repeat(64), actual_text: text, location_status: 'partial', precise_location: false, coverage: { complete: false, total_units: 3, available_units: 2, missing: [{ locator: { kind: 'page', page: 2 }, message: '第2单元识别失败' }], limitations: ['派生结构不代表原件页码'], diagnostics: [{ code: 'recognition_failed', message: '部分成功，可核对成功单元' }] } }
  const sources: SourceReference[] = [
    { ...common, source_kind: 'attachment', ref_no: 1, attachment_id: id(3), session_id: session.id, filename: '历史附件_' + '很长的标识'.repeat(14) + '.txt', source_format: 'txt', source_locations: [{ start: 0, end: 5, span_start: 0, span_end: 5, text_offset_basis: 'normalized_full_text', locator: { kind: 'line', line_start: 1, line_end: 1 }, mapping: 'region', partial: true }] },
    { ...common, source_kind: 'knowledge_base', ref_no: 2, filename: '知识库.pdf', source_format: 'pdf', document_name: '知识库.pdf', knowledge_base_name: '产品文档', source_object_id: id(20), revision_id: id(21), source_version: 'a'.repeat(64), source_page_count: 4, source_locations: [], page_ranges: [{ start: 3, end: 3 }] },
    { ...common, source_kind: 'attachment', ref_no: 3, attachment_id: id(4), session_id: session.id, filename: '动画.gif', source_format: 'gif', source_locations: [] },
  ]
  const context: TurnContext = { version: 2, run_id: id(6), mode: 'combined', state: 'frozen', selected_knowledge_base_ids: [id(2)], selected_attachment_ids: [id(3), id(4), id(5)], retrieved: [{ source_kind: 'knowledge_base', ref_no: 2, actual_text: '候选正文' }], included: sources.map(s => ({ source_kind: s.source_kind, ref_no: s.ref_no, actual_text: s.actual_text })), skipped: [{ attachment_id: id(5), reason: 'wait_timeout', message: '60秒等待结束，未就绪已跳过' }], prompt_messages: [{ role: 'system', content: `精确系统消息
` + text }, { role: 'user', content: '比较两类资料 [1] [2]' }], cited_ref_nos: [1, 2], coverage: { complete: false, truncated: true, missing: ['第2单元'], prompt_messages_sha256: 'c'.repeat(64) }, frozen_at: '2026-10-28T00:00:00Z' }
  const user: ChatMessage = { id: id(7), session_id: session.id, request_id: id(8), role: 'user', user_message_id: null, retry_of_message_id: null, attempt_no: 1, content: '比较两类资料', run_state: null, stage: null, execution_context: { knowledge_base_ids: [id(2)], attachment_ids: [id(3)] }, attachments: [], knowledge_references: [], diagnostics: {}, error: {}, last_seq: 0, created_at: '2026-10-28T00:00:00Z', updated_at: '' }
  const answer: ChatMessage = { ...user, id: id(6), role: 'assistant', user_message_id: user.id, content: '附件 [1]，知识库 [2]，数字 [2026] 和未结构化 [9]。', run_state: 'succeeded', stage: 'finished', last_seq: 10, source_references: copy(sources) as unknown as Record<string, unknown>[], knowledge_references: [], turn_context: copy(context) as unknown as Record<string, unknown>, execution_context: { knowledge_base_ids: [id(2)], attachment_ids: [id(3)], attachment_selections: [{ attachment_id: id(3), attempt_id: id(10), generation_id: id(11), source_hash: 'a'.repeat(64) }] } }
  let expired = false, headStatus = 200, contextDelay = 0, runOverride: ChatMessage | undefined
  class FixtureSource extends EventTarget {
    url: string; closed = false; onopen: (() => void) | null = null; onerror: (() => void) | null = null
    constructor(url: string | URL) { super(); this.url = String(url); streams.push(this); queueMicrotask(() => this.onopen?.()) }
    close() { this.closed = true }
    emit(kind: string, seq: number, data: unknown) { this.dispatchEvent(new MessageEvent(kind, { data: JSON.stringify({ version: 1, run_id: answer.id, seq, data }) })) }
  }
  const json = (data: unknown, status = 200) => new Response(JSON.stringify(copy(data)), { status, headers: { 'Content-Type': 'application/json' } })
  window.EventSource = FixtureSource as unknown as typeof EventSource
  window.fetch = async (input, init) => {
    const path = String(input), method = init?.method || 'GET'; requests.push({ path, method })
    if (path === '/api/v1/knowledge-bases') return json([{ id: id(2), name: '产品文档', document_count: 1 }])
    if (path.startsWith('/api/v1/sessions?')) return json({ items: [session], next_cursor: null })
    if (path.includes('/messages?')) return json({ items: [user, answer], next_cursor: null })
    if (path === `/api/v1/sessions/${session.id}`) return json(session)
    if (path.endsWith('/attachments')) return json({ items: [] })
    if (path === `/api/v1/runs/${answer.id}/context`) { const value = copy(context); if (contextDelay) await new Promise(resolve => setTimeout(resolve, contextDelay)); return json(value) }
    if (path === `/api/v1/runs/${answer.id}`) return json(runOverride || answer)
    if (path.endsWith('/stop')) { answer.run_state = 'cancelled'; answer.last_seq++; return json(answer) }
    if (path.startsWith('/api/v1/files/') || path.includes('/original?')) {
      const status = expired && path.includes('/attachments/') ? 410 : headStatus
      if (method === 'HEAD') return new Response(null, { status })
      return new Response(`历史采用文字
第二行`, { status, headers: { 'Content-Type': 'text/plain' } })
    }
    throw new Error('Unexpected fixture request (live API forbidden): ' + method + ' ' + path)
  }
  const router = createRouter({ history: createMemoryHistory(), routes: [{ path: '/chat/:id?', component: ChatPage }] })
  await router.push('/chat/' + session.id); await router.isReady()
  const root = document.createElement('div'); root.id = 'u2-fixture'; document.body.append(root)
  const app = createApp(ChatPage); app.use(router); app.mount(root)
  const ready = async (test: () => unknown) => { const end = Date.now() + 10000; while (!test()) { if (Date.now() > end) throw new Error('Fixture wait timeout: ' + root.innerText); await new Promise(resolve => setTimeout(resolve, 20)) }; await nextTick() }
  await ready(() => root.querySelector('.context-entry'))
  return { root, router, answer, context, sources, requests, streams, ready, get expired() { return expired }, set expired(value: boolean) { expired = value }, set headStatus(value: number) { headStatus = value }, set contextDelay(value: number) { contextDelay = value }, set runOverride(value: ChatMessage | undefined) { runOverride = value }, async reopen() { await router.push('/chat'); await nextTick(); await router.push('/chat/' + session.id); await ready(() => root.querySelector('.context-entry')) }, dispose() { app.unmount(); root.remove(); window.fetch = oldFetch; window.EventSource = OldSource } }
}
export async function runChat35ContextRegression() {
  const f = await installChat35ContextFixture(), checks: string[] = []
  const check = (value: unknown, label: string) => { if (!value) throw new Error(label); checks.push(label) }
  const button = (label: string) => f.root.querySelector<HTMLButtonElement>(`button[aria-label="${label}"]`)!
  const openContext = async () => { const b = f.root.querySelector<HTMLButtonElement>('.context-entry')!; b.focus(); b.click(); await f.ready(() => f.root.querySelector('.turn-context-drawer')); return b }
  const close = async (label: string) => { button(label).click(); await nextTick(); await nextTick() }
  const key = (target: Element, key: string, shiftKey = false) => target.dispatchEvent(new KeyboardEvent('keydown', { key, shiftKey, bubbles: true, cancelable: true }))
  const fits = (el: HTMLElement) => el.scrollWidth <= el.clientWidth + 1
  try {
    check(f.root.querySelectorAll('.inline-citation').length === 2, '只有实际编号匹配的结构化引用成为正文按钮')
    check(f.root.querySelector('.answer-text')?.textContent?.includes('[2026]') && !button('查看附件引用 2026') && !button('查看附件引用 9'), '年份与无结构化来源数字保持纯文本')
    check(f.root.querySelector('.answer-references')?.textContent?.includes('附件') && f.root.querySelector('.answer-references')?.textContent?.includes('知识库'), '正文引用区分附件与知识库')
    check(!f.root.querySelector('.answer-references')?.textContent?.includes('动画.gif'), '送入但未引用来源不混入答案引用')
    const entry = await openContext()
    check(f.root.textContent?.includes('selected') && f.root.textContent.includes('retrieved') && f.root.textContent.includes('included') && f.root.textContent.includes('skipped') && f.root.textContent.includes('coverage'), '上下文分别展示选择、候选、纳入、跳过、覆盖')
    check(f.root.querySelector('.prompt-messages')?.textContent === JSON.stringify(f.context.prompt_messages, null, 2), 'prompt_messages精确展示原有逻辑消息')
    check(f.root.textContent?.includes('送入模型不证明模型实际依赖每个片段') && f.root.textContent.includes('Canonical'), '明确送入不等于逐段依赖及逻辑消息hash')
    check(f.root.querySelectorAll('.context-source').length === 3 && f.root.textContent?.includes('未标为答案引用'), '全部送模来源可查看并区分cited')
    check(f.root.textContent?.includes('60秒等待结束') && f.root.textContent.includes('truncated') && f.root.textContent.includes(id(10)), '跳过、截断、提交时冻结attempt完整可见')
    check(!f.root.querySelector('.turn-context-drawer script,.turn-context-drawer img') && !(window as any).__u2Executed, '上下文源资料以惰性纯文本显示')
    check(fits(f.root.querySelector('.turn-context-drawer')!) && fits(f.root.querySelector('.prompt-messages')!), '长内容和hash在当前viewport完整换行')
    const drawer = f.root.querySelector<HTMLElement>('.turn-context-drawer')!, first = button('关闭模型上下文'), last = [...drawer.querySelectorAll<HTMLButtonElement>('button')].at(-1)!
    first.focus(); key(first, 'Tab', true); check(document.activeElement === last, '上下文ShiftTab首项回到末项')
    last.focus(); key(last, 'Tab'); check(document.activeElement === first, '上下文Tab末项回到首项')
    key(drawer, 'Escape'); await f.ready(() => document.activeElement === entry); check(!f.root.querySelector('.turn-context-drawer') && document.activeElement === entry, 'Escape关闭上下文并返回入口焦点')
    await openContext(); (f.root.querySelector('.reference-overlay') as HTMLElement).click(); await f.ready(() => document.activeElement === entry); check(!f.root.querySelector('.turn-context-drawer'), '上下文外侧点击关闭')
    const cite = button('查看附件引用 1'); cite.focus(); cite.click(); await f.ready(() => f.root.querySelector('.citation-source-preview'))
    const request = f.requests.find(r => r.method === 'HEAD')!
    check(request.path.includes(`/sessions/${id(1)}/attachments/${id(3)}/original?`) && request.path.includes('version=' + 'a'.repeat(64)) && request.path.includes('attempt_id=' + id(10)) && request.path.includes('generation_id=' + id(11)), '附件原件URL固定session/aid/hash/attempt/generation')
    check(!request.path.includes('/files/') && !('source_object_id' in f.sources[0]!), '附件没有伪造Document/KB身份')
    check(f.root.textContent?.includes('历史采用文字') && !f.root.querySelector('.citation-drawer script') && !(window as any).__u2Executed, '采用文字安全渲染')
    f.root.querySelector<HTMLButtonElement>('.citation-source-preview')!.click(); await f.ready(() => f.root.querySelector('.source-jump-status'))
    check(f.root.textContent?.includes('定位不可用') || f.root.textContent?.includes('结构区域定位'), '原件预览不伪造精确高亮')
    check(f.root.textContent?.includes('规范化全文 offset') && f.root.textContent.includes('派生结构位置不代表原件页码'), '定位精度和派生来源限制明确')
    const citationDrawer = f.root.querySelector<HTMLElement>('.citation-drawer')!, cfirst = button('关闭引用'), clast = [...citationDrawer.querySelectorAll<HTMLElement>('button:not(:disabled),a[href],select,summary')].filter(el => el.getClientRects().length).at(-1)!
    cfirst.focus(); key(cfirst, 'Tab', true); check(document.activeElement === clast, '引用ShiftTab首项回到末项')
    clast.focus(); key(clast, 'Tab'); check(document.activeElement === cfirst, '引用Tab末项回到首项')
    key(citationDrawer, 'Escape'); await f.ready(() => document.activeElement === cite); check(document.activeElement === cite, '引用Escape关闭并返回引用按钮')
    f.expired = true; cite.click(); await f.ready(() => f.root.querySelector('.citation-drawer [role="alert"]'))
    check(f.root.textContent?.includes('需要重新上传才能查看原件') && f.root.textContent.includes('历史采用文字'), '410仍保留历史actual_text并提示重传原件')
    check(!f.root.querySelector('.citation-source-preview,.citation-source-link'), '过期不提供失效预览入口')
    await close('关闭引用'); f.expired = false
    await openContext(); const gif = [...f.root.querySelectorAll<HTMLButtonElement>('.context-source')].find(b => b.textContent?.includes('动画.gif'))!; gif.focus(); gif.click(); await f.ready(() => f.root.querySelector('.citation-source-preview'))
    check(f.root.textContent?.includes('GIF 仅识别首帧') && f.root.textContent.includes('第2单元识别失败'), 'GIF首帧和部分缺失诊断保留')
    await close('关闭引用'); await f.ready(() => document.activeElement === gif); check(document.activeElement === gif, '从上下文查看来源后返回原来源按钮焦点')
    await close('关闭模型上下文')
    f.sources[0]!.attempt_id = id(99); f.sources[0]!.generation_id = id(98)
    button('查看附件引用 1').click(); await f.ready(() => f.root.querySelector('.citation-source-preview'))
    check(f.requests.at(-1)!.path.includes('attempt_id=' + id(10)) && f.root.textContent?.includes('历史采用文字'), '当前重试变化不污染旧引用冻结代次')
    await close('关闭引用')
    check(messageReferences({ ...copy(f.answer), content: '年份 [2026] 与数字 [1]', source_references: [], knowledge_references: [] }).length === 0, 'plain数字[1]无structuredref不建立引用')
    const missing = copy(f.answer); delete missing.source_references; missing.knowledge_references = [copy(f.sources[1]!) as unknown as Record<string, unknown>]
    check(messageReferences(missing).length === 1, '旧knowledge_references兼容读取')
    f.answer.run_state = 'running'; f.answer.content = ''; f.answer.last_seq = 20; f.answer.turn_context = {}; f.answer.source_references = []
    await f.reopen(); const stream = f.streams.at(-1)!
    stream.emit('attachment_parsing', 21, { attachment_ids: [id(3)], ready_ids: [], skipped: [{ attachment_id: id(5), message: '60秒超时未就绪已跳过' }], waiting: false, timeout_seconds: 60 })
    stream.emit('context', 22, copy(f.context)); stream.emit('context', 21, { ...copy(f.context), state: 'pending' })
    stream.emit('references', 23, { references: [], sources: copy(f.sources).map(s => ({ ...s, attempt_id: id(10), generation_id: id(11) })) })
    stream.emit('stage_changed', 24, { stage: 'generate_answer' }); await nextTick()
    check(f.root.textContent?.includes('60秒超时未就绪已跳过'), '后续stage不会覆盖60秒附件等待结果')
    await openContext(); check(f.root.textContent?.includes('本轮上下文已冻结') && f.root.querySelectorAll('.context-source').length === 3, 'SSE context/references按单调seq更新且拒绝旧事件')
    await close('关闭模型上下文')
    stream.emit('snapshot', 23, { message: { ...copy(f.answer), last_seq: 23, turn_context: { ...copy(f.context), state: 'pending' } } })
    await nextTick(); await openContext(); check(f.root.textContent?.includes('本轮上下文已冻结'), '旧snapshot不能回退上下文')
    await close('关闭模型上下文')
    stream.emit('snapshot', 25, { message: { ...copy(f.answer), last_seq: 25, turn_context: copy(f.context), source_references: copy(f.sources), diagnostics: { attachment_parsing: { waiting: false, timeout_seconds: 60, ready_ids: [], skipped: [{ message: '60秒超时未就绪已跳过' }] } } } })
    await nextTick(); await openContext(); check(f.root.querySelectorAll('.context-source').length === 3, '较新snapshot同时恢复context与全部来源')
    await close('关闭模型上下文')
    f.answer.last_seq = 25; f.answer.turn_context = copy(f.context) as unknown as Record<string, unknown>; f.answer.source_references = copy(f.sources) as unknown as Record<string, unknown>[]; f.answer.diagnostics = { attachment_parsing: { ready_ids: [], skipped: [{ message: '60秒超时未就绪已跳过' }], waiting: false, timeout_seconds: 60 } }
    stream.onerror?.(); await f.ready(() => f.streams.length >= 2)
    check(f.streams.at(-1)!.url.endsWith(':25'), 'getRun断线恢复从最新seq重新订阅')
    await openContext(); check(f.root.querySelector('.prompt-messages')?.textContent === JSON.stringify(f.context.prompt_messages, null, 2), 'getRun重连保留精确冻结模型消息')
    await close('关闭模型上下文')
    const recoveredStream = f.streams.at(-1)!
    recoveredStream.emit('context', 26, copy(f.context))
    recoveredStream.emit('stage_changed', 27, { stage: 'generate_answer' }); await nextTick()
    f.runOverride = { ...copy(f.answer), last_seq: 24, turn_context: {}, source_references: [] }
    recoveredStream.onerror?.(); await f.ready(() => f.streams.length >= 3)
    check(f.streams.at(-1)!.url.endsWith(':27'), '较旧getRun响应不会回退SSE已收到的seq')
    await openContext(); check(f.root.querySelector('.prompt-messages')?.textContent === JSON.stringify(f.context.prompt_messages, null, 2), '较旧getRun不清空冻结context和来源')
    await close('关闭模型上下文'); f.runOverride = undefined
    f.answer.last_seq = 28; button('停止生成').click(); await f.ready(() => !button('停止生成'))
    check(f.requests.filter(r => r.path.endsWith('/stop')).length === 1 && !f.requests.some(r => r.path.includes('/attachments/') && r.method === 'POST'), 'stop只停止回答，不取消附件解析')
    f.answer.run_state = 'succeeded'; f.answer.content = '附件 [1]，知识库 [2]'; f.answer.last_seq = 30; f.answer.turn_context = {}; f.answer.source_references = copy(f.sources) as unknown as Record<string, unknown>[]
    await f.reopen(); await openContext(); await f.ready(() => f.root.querySelector('.prompt-messages'))
    check(f.requests.some(r => r.path.endsWith('/context')) && f.root.textContent?.includes('本轮上下文已冻结'), '缺少消息context时GET精确run context并展示')
    await close('关闭模型上下文')
    f.answer.run_state = 'running'; f.answer.last_seq = 40; f.answer.turn_context = {}; f.contextDelay = 150
    await f.reopen(); const fetchStream = f.streams.at(-1)!
    await openContext()
    const nextContext = { ...copy(f.context), prompt_messages: [{ role: 'user', content: '更新序号的精确消息' }] }
    fetchStream.emit('context', 41, nextContext)
    await new Promise(resolve => setTimeout(resolve, 200)); await nextTick()
    check(f.root.querySelector('.prompt-messages')?.textContent === JSON.stringify(nextContext.prompt_messages, null, 2), '迟到context GET不能覆盖更高seq的SSE上下文')
    await close('关闭模型上下文'); f.contextDelay = 0
    f.answer.run_state = 'succeeded'; f.answer.last_seq = 42; f.answer.turn_context = copy(f.context) as unknown as Record<string, unknown>
    f.answer.source_references![0]!.attempt_id = null; f.answer.source_references![0]!.generation_id = null
    await f.reopen(); const beforeMissing = f.requests.length
    button('查看附件引用 1').click(); await f.ready(() => f.root.querySelector('.citation-drawer [role="alert"]'))
    check(f.requests.length === beforeMissing && f.root.textContent?.includes('不能借用当前内容预览'), '历史身份缺失拒绝借用当前代次且保留采用文字')
    await close('关闭引用')
    check(f.requests.every(r => !r.path.endsWith('/questions') && !r.path.includes('/retry')), 'fixture没有真实发送问题或取消/重试附件解析')
    return { passed: checks.length, checks, viewport: { width: innerWidth, height: innerHeight }, scope: 'A0/Q2 frozen frontend fixture only; not live API/model/OCR integration' }
  } catch (error) { throw new Error(String(error) + ' :: ' + JSON.stringify({ checks, requests: f.requests, text: f.root.innerText })) } finally { f.dispose() }
}
