// U1 browser fixture: real ChatPage + frozen A0 HTTP/SSE shapes. No backend/model/OCR calls.
import { createApp, nextTick } from 'vue'
import { createRouter, createMemoryHistory } from 'vue-router'
import ChatPage from '../src/pages/chat/ChatPage.vue'
import type { ApiSchemas } from '../src/api/generated'
import { attachmentBlocked, attachmentExpired } from '../src/composables/chatUploadAttachments'
import { uploadAttachments } from '../src/api/attachments'
import '../src/styles/tokens.css'
import '../src/styles/workspace.css'
import '../src/styles/chat.css'
import '../src/styles/variants.css'
import '../src/styles/responsive.css'
import '../src/styles/live-workspace.css'

type Attachment = ApiSchemas['AttachmentResponse']
type Message = ApiSchemas['MessageResponse']
const uuid = (index: number) => `00000000-0000-4000-8000-${String(index).padStart(12, '0')}`
export async function installChat35ComposerFixture() {
  const originalFetch = window.fetch, OriginalSource = window.EventSource
  const calls: { path: string; method: string; body?: any }[] = [], uploads = new Map<string, ApiSchemas['AttachmentUploadResult']>()
  const attachments = new Map<string, Attachment>(), messages: Message[] = [], streams: FixtureSource[] = []
  let serial = 100, createCount = 0, failUpload = true, failQuestion = false, loseUpload = false, snapshotFailure = false, questionDelay = 0
  const stamp = () => new Date().toISOString()
  const session: ApiSchemas['SessionResponse'] = { id: uuid(1), title: '附件验证会话', channel: 'web', last_request_state: {}, created_at: stamp(), updated_at: stamp() }
  const kbs = [{ id: uuid(2), name: '产品文档', document_count: 3 }, { id: uuid(3), name: '客户支持', document_count: 2 }]
  function attachment(clientId: string, filename: string): Attachment {
    const item: Attachment = { id: uuid(serial++), session_id: session.id, workspace_id: uuid(4), batch_id: uuid(5), client_id: clientId, filename, format: 'txt', media_type: 'text/plain', size_bytes: 12, source_hash: 'a'.repeat(64), parser: 'lightweight', parse_status: 'parsing', attempt_id: uuid(serial++), generation_id: null, coverage: { complete: false, total_units: 2, available_units: 0, missing: [], limitations: [] }, diagnostics: [], error: null, expires_at: new Date(Date.now() + 86400000).toISOString(), created_at: stamp() }
    attachments.set(item.id, item); return item
  }
  const json = (data: unknown, status = 200) => new Response(JSON.stringify(data), { status, headers: { 'Content-Type': 'application/json' } })
  function message(role: 'user' | 'assistant', body: ApiSchemas['QuestionCreate'], userId: string | null = null): Message {
    return { id: uuid(serial++), session_id: session.id, request_id: body.request_id, role, user_message_id: userId, retry_of_message_id: null, attempt_no: 1, content: role === 'user' ? body.question : '', run_state: role === 'assistant' ? 'running' : null, stage: role === 'assistant' ? 'build_context' : null, execution_context: { knowledge_base_ids: body.knowledge_base_ids || [], attachment_ids: body.attachment_ids || [] }, attachments: role === 'user' ? (body.attachment_ids || []).map(id => ({ attachment_id: id, filename: attachments.get(id)!.filename })) : [], knowledge_references: [], diagnostics: {}, error: {}, last_seq: 0, created_at: stamp(), updated_at: stamp(), turn_context: role === 'assistant' ? { version: 2, run_id: uuid(serial), mode: body.attachment_ids?.length ? body.knowledge_base_ids?.length ? 'combined' : 'attachment' : body.knowledge_base_ids?.length ? 'knowledge_base' : 'plain', state: 'pending', selected_knowledge_base_ids: body.knowledge_base_ids || [], selected_attachment_ids: body.attachment_ids || [], retrieved: [], included: [], skipped: [], prompt_messages: [], cited_ref_nos: [], coverage: {}, frozen_at: null } : {} }
  }
  class FixtureSource extends EventTarget {
    url: string; closed = false; onopen: ((event: Event) => void) | null = null; onerror: ((event: Event) => void) | null = null
    constructor(url: string | URL) { super(); this.url = String(url); streams.push(this); queueMicrotask(() => this.onopen?.(new Event('open'))) }
    close() { this.closed = true }
    emit(kind: string, data: unknown) {
      const id = this.url.match(/runs\/([^/]+)/)![1]!, item = messages.find(row => row.id === id)!
      item.last_seq++
      if (kind === 'attachment_parsing') item.diagnostics.attachment_parsing = data
      if (kind === 'context') item.turn_context = data as Record<string, unknown>
      this.dispatchEvent(new MessageEvent(kind, { data: JSON.stringify({ version: 1, run_id: id, seq: item.last_seq, data }) }))
    }
  }
  window.EventSource = FixtureSource as unknown as typeof EventSource
  window.fetch = async (input, init) => {
    const path = String(input), method = init?.method || 'GET'
    const body = typeof init?.body === 'string' ? JSON.parse(init.body) : undefined
    calls.push({ path, method, body })
    if (path === '/api/v1/knowledge-bases') return json(kbs)
    if (path === '/api/v1/skills') return json({ items: [
      { id: 'demo-profit', name: 'new-product-profit', display_name: '新品利润核算', executable: true },
      { id: 'demo-compare', name: 'supplier-quote-compare', display_name: '询报价比价', executable: false },
    ] })
    if (path.startsWith('/api/v1/sessions?')) return json({ items: createCount ? [session] : [], next_cursor: null })
    if (path === '/api/v1/sessions' && method === 'POST') { createCount++; return json(session, 201) }
    if (path.endsWith('/attachments') && method === 'POST') {
      if (!(init?.body instanceof FormData)) throw new Error('Expected multipart body')
      if (new Headers(init.headers).has('Content-Type')) throw new Error('Multipart boundary must be browser generated')
      const manifest = JSON.parse(String(init.body.get('manifest'))), files = init.body.getAll('files') as File[]
      calls[calls.length - 1]!.body = { manifest, filenames: files.map(file => file.name) }
      if (files.length !== manifest.client_ids.length || new Set(manifest.client_ids).size !== files.length) throw new Error('Manifest identity mismatch')
      let result = uploads.get(manifest.request_id)
      if (!result) {
        result = { request_id: manifest.request_id, batch_id: uuid(5), items: files.map((file, i) => file.name.includes('bad') && failUpload ? { client_id: manifest.client_ids[i], filename: file.name, error: { code: 'invalid_file', message: '文件结构校验失败' }, attachment: null } : { client_id: manifest.client_ids[i], filename: file.name, attachment: attachment(manifest.client_ids[i], file.name), error: null }) }
        uploads.set(manifest.request_id, result)
      }
      if (loseUpload) { loseUpload = false; throw new TypeError('Fixture lost upload response after accepting it') }
      return json(result, 202)
    }
    if (path.endsWith('/attachments') && method === 'GET') return json({ items: [...attachments.values()] })
    if (path.includes('/attachments/')) {
      const id = path.split('/attachments/')[1]!.split('/')[0]!, current = attachments.get(id)
      if (!current) return json({ code: 'not_found', message: '附件不存在' }, 404)
      if (attachmentExpired(current)) return json({ code: 'attachment_expired', message: '附件过期' }, 410)
      if (path.endsWith('/retry')) {
        if (body.expected_attempt_id !== current.attempt_id) throw new Error('Retry must pin expected attempt')
        current.attempt_id = uuid(serial++); current.parse_status = 'queued'; current.error = null
      }
      return json(current, path.endsWith('/retry') ? 202 : 200)
    }
    if (path.endsWith('/questions')) {
      if (questionDelay) await new Promise(resolve => setTimeout(resolve, questionDelay))
      if (failQuestion) { failQuestion = false; return json({ code: 'fixture_unavailable', message: '问题请求失败，请重试' }, 503) }
      const old = messages.find(row => row.request_id === body.request_id && row.role === 'assistant')
      if (old) return json({ assistant_message: old, user_message: messages.find(row => row.id === old.user_message_id) })
      const user = message('user', body), answer = message('assistant', body, user.id)
      messages.push(user, answer); session.last_request_state = { knowledge_base_ids: body.knowledge_base_ids || [] }
      return json({ user_message: user, assistant_message: answer }, 202)
    }
    if (path.includes('/messages?')) return json({ items: messages, next_cursor: null })
    if (path === `/api/v1/sessions/${session.id}`) return json(session)
    if (path.startsWith('/api/v1/runs/')) {
      const id = path.split('/runs/')[1]!.split('/')[0]!, item = messages.find(row => row.id === id)
      if (!item) return json({ message: 'Unknown fixture run' }, 404)
      if (path.endsWith('/stop')) { item.run_state = 'cancelled'; item.stage = 'finished' }
      else if (snapshotFailure) return json({ message: 'Fixture reconnect temporarily unavailable' }, 503)
      return json(item)
    }
    throw new Error(`Unexpected fixture request: ${method} ${path}`)
  }
  const oldRoot = document.querySelector('#app') as HTMLElement & { __vue_app__?: { unmount(): void } }
  oldRoot.__vue_app__?.unmount()
  oldRoot.replaceChildren()
  const router = createRouter({ history: createMemoryHistory(), routes: [{ path: '/chat/:id?', component: ChatPage }] })
  await router.push('/chat'); await router.isReady()
  const app = createApp(ChatPage).use(router); app.mount(oldRoot)
  await ready(() => !!oldRoot.querySelector('textarea') && calls.some(row => row.path === '/api/v1/knowledge-bases'))
  return { calls, attachments, messages, streams, router, root: oldRoot, get createCount() { return createCount }, set failUpload(value: boolean) { failUpload = value }, set failQuestion(value: boolean) { failQuestion = value }, set loseUpload(value: boolean) { loseUpload = value }, set snapshotFailure(value: boolean) { snapshotFailure = value }, set questionDelay(value: number) { questionDelay = value }, async reset() { await router.push('/chat'); await nextTick() }, dispose() { app.unmount(); window.fetch = originalFetch; window.EventSource = OriginalSource } }
}
async function ready(predicate: () => unknown) {
  const deadline = Date.now() + 6000
  while (!predicate()) { if (Date.now() > deadline) throw new Error('Fixture wait timed out'); await new Promise(resolve => setTimeout(resolve, 20)); await nextTick() }
}
export async function runChat35ComposerRegression() {
  const fixture = await installChat35ComposerFixture(), { root } = fixture, checks: string[] = []
  const check = (value: unknown, name: string) => { if (!value) throw new Error(name); checks.push(name) }
  const button = (label: string) => root.querySelector<HTMLButtonElement>(`button[aria-label="${label}"]`)!
  const input = () => root.querySelector<HTMLTextAreaElement>('textarea')!
  const type = async (value: string) => { input().value = value; input().dispatchEvent(new Event('input', { bubbles: true })); await nextTick() }
  const add = async (names: string[]) => { const picker = root.querySelector<HTMLInputElement>('input[type=file]')!, data = new DataTransfer(); names.forEach(name => data.items.add(new File(['附件 fixture 中文'], name, { type: 'text/plain' }))); picker.files = data.files; picker.dispatchEvent(new Event('change', { bubbles: true })); await nextTick() }
  const questionCalls = () => fixture.calls.filter(row => row.path.endsWith('/questions'))
  const uploadCalls = () => fixture.calls.filter(row => row.path.endsWith('/attachments') && row.method === 'POST')
  const stop = async () => { button('停止生成').click(); await ready(() => !fixture.messages.some(row => row.run_state === 'running')); await nextTick() }
  try {
    check(!root.querySelector('input[type=checkbox]') && root.textContent?.includes('直接聊聊'), '新会话默认空知识库，显示普通对话')
    check(root.querySelector('.chat-upload-empty .chat-upload-composer'), '首问使用居中共享输入组件')
    check(document.documentElement.scrollWidth <= innerWidth + 1 && root.querySelector('.composer')!.getBoundingClientRect().right <= innerWidth + 1, '当前视口输入区无横向溢出')
    const starters = () => Array.from(root.querySelectorAll<HTMLButtonElement>('.starter'))
    await ready(() => starters()[0]?.textContent?.includes('新品利润核算'))
    check(starters().length === 3 && !root.querySelector('.chat-starters')?.textContent?.includes('询报价比价') && !root.querySelector('.chat-starters')?.textContent?.includes('翻单终审'), '首屏仅显示可用且获授权的技能示例')
    const example = starters()[0]!.querySelector('.starter-text')!.textContent
    await type('我的草稿')
    starters()[0]!.click(); await nextTick()
    check(input().value === '我的草稿' && !root.querySelector('.composer-tag.skill'), '替换草稿前保留原文和技能选择')
    root.querySelector<HTMLButtonElement>('.draft-confirm button')!.click(); await nextTick()
    check(input().value === '我的草稿' && !root.querySelector('.draft-confirm'), '可取消替换草稿')
    starters()[0]!.click(); await nextTick()
    root.querySelector<HTMLButtonElement>('.draft-confirm button:last-child')!.click(); await nextTick(); await nextTick()
    check(input().value === example && document.activeElement === input() && !!root.querySelector('.composer-tag.skill'), '采用示例选中对应技能并聚焦输入框')
    check(!fixture.createCount && !questionCalls().length && root.querySelector<HTMLInputElement>('input[type=file]')?.disabled, '采用示例不自动发送，技能和附件保持互斥')
    button('清除技能选择').click(); await nextTick()
    root.querySelector<HTMLButtonElement>('.rotate')!.click(); await nextTick()
    check(starters()[0]?.querySelector('.starter-text')?.textContent !== example && input().value === example, '换一换只更新示例')
    const shortcut = root.querySelector<HTMLButtonElement>('.start-action:nth-of-type(2)')!
    shortcut.click(); await nextTick(); await nextTick()
    check(document.activeElement?.getAttribute('aria-label') === '搜索知识库' && !root.querySelector('[role=menu]'), '知识库快捷入口直接聚焦搜索框')
    document.activeElement!.dispatchEvent(new KeyboardEvent('keydown', { key:'Escape', bubbles:true }))
    await nextTick()
    check(document.activeElement === shortcut && !root.querySelector('.kb-panel'), '快捷入口 Escape 直接返回对应按钮')
    await type('比较这两个文件'); await add(['good.txt', 'bad.txt'])
    check(root.querySelector('.chat-starters h2')?.textContent === '围绕文件提问', '已选附件展示文件分析示例')
    check(fixture.createCount === 0 && uploadCalls().length === 0, '本地选文件不提前创建会话或上传')
    button('发送问题').click(); button('发送问题').click()
    await ready(() => root.textContent?.includes('文件结构校验失败'))
    check(fixture.createCount === 1 && questionCalls().length === 0 && input().value === '比较这两个文件', '首问部分失败保留同一会话与草稿，重复点击只创建一次')
    check(button('发送问题').disabled && root.textContent?.includes('good.txt') && root.textContent.includes('已上传 · 解析中'), '成功项保留，单项明确失败阻止发送')
    const first = uploadCalls()[0]!
    check(fixture.calls.findIndex(row => row.path === '/api/v1/sessions' && row.method === 'POST') < fixture.calls.indexOf(first), '首问严格创建会话后再 multipart 上传')
    fixture.failUpload = false; button('重试附件 bad.txt').click()
    await ready(() => !button('发送问题').disabled)
    check(uploadCalls().length === 2 && uploadCalls()[1]!.body.filenames.join() === 'bad.txt' && fixture.createCount === 1, '单项重试不重传成功项，不重复创建会话')
    const addTrigger = root.querySelector<HTMLButtonElement>('.composer-add-trigger')!
    addTrigger.focus(); addTrigger.click(); await nextTick()
    const kbItem = root.querySelector<HTMLButtonElement>('[role=menuitem][data-category=kb]')!
    kbItem.click(); await nextTick()
    const search = root.querySelector<HTMLInputElement>('[aria-label="搜索知识库"]')!
    search.value = '产品'; search.dispatchEvent(new Event('input', { bubbles: true })); await nextTick()
    check(root.querySelectorAll('.chat-upload-options label').length === 1, '知识库搜索过滤可连续复选')
    const checkbox = root.querySelector<HTMLInputElement>('.chat-upload-options input')!; checkbox.click(); await nextTick()
    const escape = () => document.activeElement!.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true, cancelable: true }))
    escape(); await nextTick()
    check(!root.querySelector('.kb-panel') && document.activeElement === kbItem, '知识库列表 Escape 返回一级菜单并聚焦类别')
    escape(); await nextTick()
    check(!root.querySelector('[role=menu]') && document.activeElement === addTrigger, '再次 Escape 收起菜单并还原入口焦点')
    check(root.textContent?.includes('产品文档'), '已选知识库显示标签')
    fixture.failQuestion = true; button('发送问题').click()
    await ready(() => root.textContent?.includes('问题请求失败'))
    const failedRequest = questionCalls()[0]!.body
    check(input().value === '比较这两个文件' && root.querySelectorAll('[aria-label="待发送附件"] .chat-upload-card').length === 2, '问题接口失败保留全部草稿与成功附件')
    button('发送问题').click(); await ready(() => !!root.querySelector('.chat-turn'))
    check(questionCalls()[1]!.body.request_id === failedRequest.request_id && questionCalls()[1]!.body.attachment_ids.length === 2, '问题失败同 payload 复用幂等 request_id 和附件 ID')
    check(!root.querySelector('.chat-upload-empty') && root.querySelectorAll('.chat-upload-composer').length === 1 && !root.querySelector('[aria-label="待发送附件"]'), '首问成功后输入移到底部，清空待发附件并保留消息卡片')
    button('移除知识库 产品文档').click(); await nextTick()
    check((fixture.messages[0]!.execution_context.knowledge_base_ids as string[]).length === 1 && !root.querySelector('[aria-label="本轮已选"]'), '草稿选择变化不修改已提交本轮冻结范围')
    const stream = fixture.streams.at(-1)!
    stream.emit('attachment_parsing', { attachment_ids: failedRequest.attachment_ids, ready_ids: [], skipped: [], waiting: true, timeout_seconds: 60 }); await nextTick()
    check(root.textContent?.includes('正在等待附件解析（最多 60 秒）'), 'SSE 附件等待事件中文展示，不冒充已经读完')
    stream.emit('attachment_parsing', { attachment_ids: failedRequest.attachment_ids, ready_ids: [failedRequest.attachment_ids[0]], skipped: [{ attachment_id: failedRequest.attachment_ids[1], filename: 'bad.txt', reason: 'timeout', message: '解析未就绪，已跳过' }], waiting: false, timeout_seconds: 60 }); await nextTick()
    check(root.textContent?.includes('跳过 1 项：解析未就绪，已跳过'), 'SSE 超时显示已就绪与跳过数量')
    const context: ApiSchemas['TurnContext'] = { version: 2, run_id: fixture.messages[1]!.id, mode: 'combined', state: 'frozen', selected_knowledge_base_ids: failedRequest.knowledge_base_ids, selected_attachment_ids: failedRequest.attachment_ids, retrieved: [], included: [], skipped: [], prompt_messages: [], cited_ref_nos: [], coverage: {}, frozen_at: new Date().toISOString() }
    stream.emit('context', context); await nextTick()
    check(fixture.messages[1]!.turn_context?.state === 'frozen', 'SSE context 保持冻结结构')
    stream.onerror?.(new Event('error')); await nextTick()
    check(root.textContent?.includes('连接中断，正在恢复'), '断线保留后台运行状态')
        fixture.snapshotFailure = true
    await ready(() => root.textContent?.includes('恢复连接失败'))
    check(root.textContent?.includes('回答仍在后台执行') && !!button('恢复连接'), '快照恢复失败保留运行状态并显示手动恢复入口')
    fixture.snapshotFailure = false
    button('恢复连接').click()
    await ready(() => fixture.streams.length >= 2)
    check(fixture.streams.at(-1)!.url.includes(`after=${fixture.messages[1]!.id}:3`), '重连读取消息快照并从 last_seq 续接')
    await stop()
    check(fixture.attachments.size === 2 && [...fixture.attachments.values()].every(item => item.parse_status === 'parsing'), '停止仅取消回答，附件解析不被停止')
    const aid = [...fixture.attachments.keys()][0]!, filename = fixture.attachments.get(aid)!.filename
    button(`再次用于本轮 ${filename}`).click(); await ready(() => !!root.querySelector('[aria-label="待发送附件"]'))
    const uploadsBefore = uploadCalls().length
    const composerRect = root.querySelector('.chat-upload-composer')!.getBoundingClientRect()
    check(composerRect.bottom <= innerHeight + 1, '追问输入和附件操作位于当前视口内')
    await type('继续看这个文件'); button('发送问题').click(); await ready(() => questionCalls().length === 3 && fixture.messages.length === 4)
    check(uploadCalls().length === uploadsBefore && questionCalls().at(-1)!.body.attachment_ids.join() === aid && questionCalls().at(-1)!.body.knowledge_base_ids.length === 0, '再次用于本轮复用有效 aid，空知识库保持空数组')
    await stop()
    fixture.attachments.get(aid)!.expires_at = new Date(Date.now() - 1000).toISOString()
    button(`再次用于本轮 ${filename}`).click(); await ready(() => root.textContent?.includes('文件已过期，请移除后重新上传'))
    check(!root.querySelector('[aria-label="待发送附件"]'), '服务端 410 到期阻止复用并明确提示重传')
    await fixture.reset(); await fixture.router.push('/chat/' + uuid(1)); await ready(() => !!root.querySelector('.chat-turn'))
    check((fixture.messages[0]!.execution_context.knowledge_base_ids as string[]).length === 1 && !root.querySelector('[aria-label="本轮已选"]') && root.textContent?.includes('停止'), '重开会话恢复上一问草稿范围，历史冻结范围和已停止状态不变')
    await type('你好，普通聊天'); fixture.questionDelay = 120
        button('发送问题').click(); input().dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', bubbles: true })); button('发送问题').click()
    root.querySelector<HTMLButtonElement>('.composer-add-trigger')!.click(); await nextTick(); root.querySelector<HTMLButtonElement>('[role=menuitem][data-category=kb]')!.click(); await nextTick()
    root.querySelector<HTMLInputElement>('.chat-upload-options input')!.click(); await nextTick()
    root.querySelector<HTMLButtonElement>('.kb-done')!.click(); await nextTick()
    await ready(() => fixture.messages.length === 6)
    check(questionCalls().length === 4 && questionCalls().at(-1)!.body.attachment_ids.length === 0 && questionCalls().at(-1)!.body.knowledge_base_ids.length === 0, '无附件空知识库完全普通聊天，重复发送只提交一次')
        check(root.querySelector('[aria-label="本轮已选"]')?.textContent?.includes('产品文档'), '请求进行中修改草稿知识库保留到下一问，当前请求仍为空范围')
    button('移除知识库 产品文档').click(); await nextTick()
    await stop(); fixture.questionDelay = 0
    await add(['failure.txt']); await ready(() => [...fixture.attachments.values()].some(item => item.filename === 'failure.txt'))
    const failed = [...fixture.attachments.values()].find(item => item.filename === 'failure.txt')!
    failed.parse_status = 'failed'; failed.error = { code: 'parser_error', message: '解析未成功' }
    await ready(() => !!button('重试附件 failure.txt'))
    check(button('发送问题').disabled, '后台解析明确失败阻止发送')
    button('重试附件 failure.txt').click(); await ready(() => failed.parse_status === 'queued')
    check(fixture.calls.some(row => row.path.endsWith('/retry') && row.body.expected_attempt_id), '解析失败重试携带 expected_attempt_id')
    failed.parse_status = 'no_text_content'; await ready(() => root.textContent?.includes('已完成识别，未发现可提取文字'))
    check(!button('重试附件 failure.txt') && button('发送问题').disabled, 'no_text_content 区分识别完成无文字，不提供无意义重试')
    button('移除附件 failure.txt').click(); await nextTick()
    fixture.loseUpload = true; await add(['uncertain.txt']); await ready(() => !!button('重试附件 uncertain.txt'))
    const ambiguous = uploadCalls().at(-1)!.body
    button('重试附件 uncertain.txt').click(); await ready(() => !button('重试附件 uncertain.txt'))
    check(JSON.stringify(uploadCalls().at(-1)!.body) === JSON.stringify(ambiguous), '上传回包丢失按原 request_id/client_ids/完整 multipart 重放')
    button('移除附件 uncertain.txt').click(); await nextTick()
    const partial = [...fixture.attachments.values()].find(item => item.filename === 'bad.txt')!
    partial.parse_status = 'partially_ready'; partial.coverage = { complete: false, total_units: 3, available_units: 2, missing: [{ page: 2 }], limitations: ['第 2 页不可用'] }
    await new Promise(resolve => setTimeout(resolve, 2200)); await nextTick()
    check(root.textContent?.includes('部分解析成功 · 非全文') && root.textContent.includes('第 2 页不可用'), '部分解析覆盖和缺失范围明确显示')
    await type('输入法'); input().dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', isComposing: true, bubbles: true })); await nextTick()
    check(questionCalls().length === 4, '输入法组合 Enter 不误发')
    check(!attachmentBlocked({ clientId: 'x', filename: 'q', attachment: { ...partial, parse_status: 'queued' } }) && !attachmentBlocked({ clientId: 'x', filename: 'p', attachment: { ...partial, parse_status: 'parsing' } }), 'queued/parsing 可提交')
        await add(Array.from({ length: 21 }, (_, index) => `limit-${index}.txt`))
    check(root.textContent?.includes('每轮最多选择 20 个附件') && !root.querySelector('[aria-label="待发送附件"]'), '单轮 21 项拒绝且不创建部分草稿')
    const probe = new File(['probe'], 'probe.txt'); const probeId = uuid(999)
    const result = await uploadAttachments(uuid(1), uuid(998), [{ clientId: probeId, file: probe }])
    check(result.items[0]!.client_id === probeId, 'API multipart 与 A0 逐文件 client_id 契约一致')
    return { passed: checks.length, checks, scope: 'A0 frontend API fixture only; A1/Q2 live integration not tested', createCount: fixture.createCount }
  } catch (error) { throw new Error(String(error) + ' :: ' + JSON.stringify({ checks, calls: fixture.calls.slice(-8), streams: fixture.streams.map(item => ({ url: item.url, closed: item.closed })), text: root.innerText })) } finally { fixture.dispose() }
}
