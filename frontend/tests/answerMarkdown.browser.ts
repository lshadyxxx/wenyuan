// Run in a real browser through Vite: import('/tests/answerMarkdown.browser.ts')
// then runAnswerMarkdownRegression(). No product route or test API is added.
import { createApp, nextTick } from 'vue'
import { createRouter, createMemoryHistory } from 'vue-router'
import ChatPage from '../src/pages/chat/ChatPage.vue'
import { planAnswerMarkdown, renderAnswerMarkdown } from '../src/utils/answerMarkdown'
import type { ChatMessage, CitationEvidence } from '../src/api/qa'
import '../src/styles/tokens.css'
import '../src/styles/workspace.css'
import '../src/styles/chat.css'
import '../src/styles/variants.css'
import '../src/styles/responsive.css'
import '../src/styles/live-workspace.css'

const uid = (n: number) => `00000000-0000-4000-8000-${String(n).padStart(12, '0')}`
const copy = <T>(value: T): T => JSON.parse(JSON.stringify(value))
const lines = (...values: string[]) => values.join('\n')

function equal(actual: unknown, expected: unknown, label: string) {
  if (JSON.stringify(actual) !== JSON.stringify(expected)) throw new Error(label + ': ' + JSON.stringify({ actual, expected }))
}
function check(value: unknown, label: string) { if (!value) throw new Error(label) }

function evidence(refNo: number, filename: string, actualText: string, n: number): CitationEvidence {
  return {
    version: 2, source_kind: 'knowledge_base', ref_no: refNo, filename, source_format: 'markdown',
    source_hash: 'a'.repeat(64), attempt_id: uid(100 + n), generation_id: uid(200 + n),
    actual_text: actualText, content_hash: 'b'.repeat(64), location_status: 'located', precise_location: true,
    source_locations: [], coverage: { complete: true, text_complete: true, available_units: 1, total_units: 1, limitations: [] },
    span_start: 0, span_end: actualText.length, text_offset_basis: 'normalized_full_text',
    knowledge_base_name: 'MD1 隔离知识库', document_name: filename, source_object_id: uid(300 + n),
    revision_id: uid(400 + n), source_version: 'c'.repeat(64), source_page_count: null, segments: [],
  } as unknown as CitationEvidence
}

const md1Content = lines(
  '### 退货条件',
  '',
  '1. 商品保持完好，附件齐全[1]。',
  '2. 保留购买凭证[2]，七天内提交申请[1]。',
  '3. 定制商品不适用[3]。',
  '',
  '| 情形 | 处理方式 |',
  '| --- | --- |',
  '| 七天无理由 | 可申请退货[1] |',
  '| 质量问题 | 需先检测[2] |',
  '',
  '```text',
  '示例代码中的 [1] 只是文本，不应生成引用按钮。',
  '```',
  '',
  '补充说明：未知编号[9]保持普通文本。',
  '超长未知[999999999999999999999]逐字保留。',
)
const conflictContent = lines(
  '[见 [1]](https://example.com/help)',
  '',
  '[1]: https://example.com/help',
)
const noticeLine = '附件《[1]说明.pdf》只取得或使用部分内容。'
const noticeContent = lines('本轮资料限制：', noticeLine, '', '[1] 开头引用，连续[2]，未知[9]保持原文。')
const longTableHeader = '| ' + Array.from({ length: 14 }, (_, i) => `列${i + 1}`).join(' | ') + ' |'
const longTableRule = '| ' + Array.from({ length: 14 }, () => '---').join(' | ') + ' |'
const longTableBody = '| ' + Array.from({ length: 14 }, (_, i) => `LONG-CONTENT-${i}-${'x'.repeat(18)}`).join(' | ') + ' |'
const longCode = [
  'const value = "' + 'code-'.repeat(120) + '"',
  'const second = 2',
  'console.log("[1]")',
].join('\n')
const longContent = lines('### 长表格与代码', '', longTableHeader, longTableRule, longTableBody, '', '```js', longCode, '```', '', '正文[1]。')
const streamContent = lines('### 流式完成', '', '流式正文[1]。')

interface Fixture {
  root: HTMLElement
  answer: ChatMessage
  conflictAnswer: ChatMessage
  noticeAnswer: ChatMessage
  cancelledAnswer: ChatMessage
  longAnswer: ChatMessage
  runningAnswer: ChatMessage
  noticeConflictAnswer: ChatMessage
  streams: { emit: (kind: string, seq: number, data: unknown) => void }[]
  requests: { path: string; method: string }[]
  ready: (test: () => unknown) => Promise<void>
  reopen: () => Promise<void>
  dispose: () => void
}

async function installFixture(): Promise<Fixture> {
  const oldFetch = window.fetch, OldSource = window.EventSource
  const requests: { path: string; method: string }[] = [], streams: any[] = []
  const session = { id: uid(1), title: 'MD1 块渲染隔离验证', last_request_state: { knowledge_base_ids: [uid(2)] }, channel: 'web', created_at: '2026-11-05T00:00:00Z', updated_at: '2026-11-05T00:00:00Z' }
  const kb = { id: uid(2), name: 'MD1 隔离知识库', document_count: 0 }
  const refsA = [evidence(1, 'MD1 来源一.md', 'MD1-SOURCE-ONE', 1), evidence(2, 'MD1 来源二.md', 'MD1-SOURCE-TWO', 2), evidence(3, 'MD1 来源三.md', 'MD1-SOURCE-THREE', 3), evidence(4, 'MD1 未引用来源.md', 'MD1-SOURCE-UNCITED', 4)]
  const refsB = [evidence(1, 'MD1 第二轮来源.md', 'MD1-SOURCE-TURN-TWO', 5)]
  const refsC = [evidence(1, 'MD1 未完成来源.md', 'MD1-SOURCE-CANCELLED', 6)]
  const refsD = [evidence(1, 'MD1 限制来源.md', 'MD1-SOURCE-NOTICE', 7), evidence(2, 'MD1 连续来源.md', 'MD1-SOURCE-NOTICE-TWO', 12)]
  const refsE = [evidence(1, 'MD1 冲突来源.md', 'MD1-SOURCE-CONFLICT', 8)]
  const refsF = [evidence(1, 'MD1 长内容来源.md', 'MD1-SOURCE-LONG', 9)]
  const refsG = [evidence(1, 'MD1 流式来源.md', 'MD1-SOURCE-STREAM', 10)]
  const refsH = [evidence(1, 'MD1 限制冲突来源.md', 'MD1-SOURCE-NOTICE-CONFLICT', 11)]
  const context = (id: string, cited: number[], limitations?: string[]) => ({
    version: 2, run_id: id, mode: 'combined', state: 'frozen',
    selected_knowledge_base_ids: [kb.id], selected_attachment_ids: [], retrieved: [], included: [], skipped: [], prompt_messages: [],
    cited_ref_nos: cited, coverage: limitations ? { complete: true, text_complete: true, limitations } : { complete: true },
    frozen_at: '2026-11-05T00:00:00Z',
  })
  const base = (id: string, requestId: string, seq: number, at: string) => ({
    session_id: session.id, request_id: requestId, retry_of_message_id: null, attempt_no: 1,
    execution_context: { knowledge_base_ids: [kb.id] }, attachments: [], diagnostics: {}, error: {},
    last_seq: seq, created_at: at, updated_at: at,
  })
  const user = (id: string, content: string, seq: number, at: string): ChatMessage => ({
    ...base(id, 'req-' + id, seq, at), id, role: 'user', user_message_id: null, content,
    run_state: null, stage: null, source_references: [], knowledge_references: [],
  }) as unknown as ChatMessage
  const answer = (id: string, userId: string, content: string, refs: CitationEvidence[], state: string, seq: number, at: string, cited: number[], limitations?: string[]): ChatMessage => ({
    ...base(id, 'req-' + id, seq, at), id, role: 'assistant', user_message_id: userId, content,
    run_state: state, stage: state === 'succeeded' ? 'finished' : 'generate_answer',
    source_references: copy(refs) as unknown as Record<string, unknown>[], knowledge_references: [],
    turn_context: context(id, cited, limitations) as unknown as Record<string, unknown>,
  }) as unknown as ChatMessage

  const item1 = user(uid(7), '请说明退货条件。', 1, '2026-11-05T00:00:01Z')
  const answer1 = answer(uid(6), item1.id, md1Content, refsA, 'succeeded', 6, '2026-11-05T00:00:02Z', [1, 2, 3])
  const item2 = user(uid(8), '另一个轮次也说明退货条件。', 7, '2026-11-05T00:00:03Z')
  const answer2 = answer(uid(9), item2.id, lines('### 第二条历史回答', '', '同号 [1] 在本轮指向另一份来源，用于验证切换不串轮。'), refsB, 'succeeded', 12, '2026-11-05T00:00:04Z', [1])
  const item3 = user(uid(10), '这条回答被停止了。', 13, '2026-11-05T00:00:05Z')
  const answer3 = answer(uid(11), item3.id, lines('### 未完成回答', '', '- 列表项[1]', '- 表格如下', '', '| 列 | 值 |', '| --- | --- |', '| A | [1] |', '', '```js', "console.log('[1]')", '```'), refsC, 'cancelled', 18, '2026-11-05T00:00:06Z', [1])
  const item4 = user(uid(12), '请给出带限制说明的回答。', 19, '2026-11-05T00:00:07Z')
  const answer4 = answer(uid(13), item4.id, noticeContent, refsD, 'succeeded', 24, '2026-11-05T00:00:08Z', [1, 2], [noticeLine])
  const item5 = user(uid(14), '这条回答包含链接定义冲突。', 25, '2026-11-05T00:00:09Z')
  const answer5 = answer(uid(15), item5.id, conflictContent, refsE, 'succeeded', 30, '2026-11-05T00:00:10Z', [1])
  const item6 = user(uid(16), '请展示长表格与代码。', 31, '2026-11-05T00:00:11Z')
  const answer6 = answer(uid(17), item6.id, longContent, refsF, 'succeeded', 36, '2026-11-05T00:00:12Z', [1])
  const item7 = user(uid(18), '请流式回答。', 37, '2026-11-05T00:00:13Z')
  const running = answer(uid(19), item7.id, '', refsG, 'running', 40, '2026-11-05T00:00:14Z', [1])
  const item8 = user(uid(20), '限制说明与正文链接定义组合。', 41, '2026-11-05T00:00:15Z')
  const noticeConflict = answer(uid(21), item8.id, lines('本轮资料限制：', noticeLine, '', '[1]: https://example.com/help', '', '正文[1]'), refsH, 'succeeded', 46, '2026-11-05T00:00:16Z', [1], [noticeLine])
  const items = [item1, answer1, item2, answer2, item3, answer3, item4, answer4, item5, answer5, item6, answer6, item7, running, item8, noticeConflict]
  const byId = new Map(items.map(item => [item.id, item]))
  let stopped = false

  class FixtureSource extends EventTarget {
    url: string
    closed = false
    onopen: (() => void) | null = null
    onerror: (() => void) | null = null
    constructor(url: string | URL) { super(); this.url = String(url); streams.push(this); queueMicrotask(() => this.onopen?.()) }
    close() { this.closed = true }
    emit(kind: string, seq: number, data: unknown) {
      this.dispatchEvent(new MessageEvent(kind, { data: JSON.stringify({ version: 1, run_id: running.id, seq, data }) }))
    }
  }
  const json = (data: unknown, status = 200) => new Response(JSON.stringify(copy(data)), { status, headers: { 'Content-Type': 'application/json' } })
  window.EventSource = FixtureSource as unknown as typeof EventSource
  window.fetch = async (input, init) => {
    const path = String(input), method = init?.method || 'GET'
    requests.push({ path, method })
    if (path === '/api/v1/knowledge-bases') return json([kb])
    if (path === '/api/v1/skills') return json({ items: [] })
    if (path.startsWith('/api/v1/sessions?')) return json({ items: [session], next_cursor: null })
    if (path.includes('/messages?')) return json({ items, next_cursor: null })
    if (path === `/api/v1/sessions/${session.id}`) return json(session)
    if (path.endsWith('/attachments')) return json({ items: [] })
    if (path === `/api/v1/runs/${running.id}`) return json(running)
    if (path === `/api/v1/runs/${running.id}/context`) return json(running.turn_context)
    if (path.endsWith('/stop')) { stopped = true; running.run_state = 'cancelled'; running.last_seq++; return json(running) }
    const match = /^\/api\/v1\/runs\/([^/]+)$/.exec(path)
    if (match && byId.has(match[1]!)) return json(byId.get(match[1]!))
    throw new Error('Unexpected MD1 fixture request: ' + method + ' ' + path)
  }
  const router = createRouter({ history: createMemoryHistory(), routes: [{ path: '/chat/:id?', component: ChatPage }] })
  await router.push('/chat/' + session.id); await router.isReady()
  const root = document.createElement('div'); root.id = 'md1-fixture'; document.body.append(root)
  const app = createApp(ChatPage); app.use(router); app.mount(root)
  const ready = async (test: () => unknown) => {
    const end = Date.now() + 10000
    while (!test()) {
      if (Date.now() > end) throw new Error('MD1 fixture wait timeout: ' + root.innerText.slice(0, 1200))
      await new Promise(resolve => setTimeout(resolve, 20))
    }
    await nextTick()
  }
  await ready(() => root.querySelectorAll('.answer-text').length === 8)
  return {
    root, answer: answer1, conflictAnswer: answer5, noticeAnswer: answer4, cancelledAnswer: answer3, longAnswer: answer6, runningAnswer: running, noticeConflictAnswer: noticeConflict,
    streams, requests, ready,
    async reopen() { await router.push('/chat'); await nextTick(); await router.push('/chat/' + session.id); await ready(() => root.querySelectorAll('.answer-text').length === 8) },
    dispose() { app.unmount(); root.remove(); window.fetch = oldFetch; window.EventSource = OldSource; equal(stopped, false, 'fixture never sent a real stop request') },
  }
}

function renderUnitChecks(): string[] {
  const passed: string[] = []
  const checkUnit = (value: unknown, label: string) => { if (!value) throw new Error(label); passed.push(label) }
  const host = document.createElement('div')
  document.body.append(host)
  try {
    const plan = planAnswerMarkdown('### 单元标题\n\n- 项目[1]\n\n| A | B |\n| --- | --- |\n| [2] | 正文 |\n\n```\n[1]\n```', [{ ref_no: 1 }, { ref_no: 2 }])
    const result = renderAnswerMarkdown(plan, { messageId: 'unit', ariaLabel: refNo => '引用 ' + refNo })
    checkUnit(result.mode === 'block' && result.fragment, 'unit: block render succeeds')
    host.append(result.fragment!)
    checkUnit(host.querySelector('h3')?.textContent === '单元标题', 'unit: heading')
    checkUnit(host.querySelectorAll('li').length === 1, 'unit: list')
    checkUnit(host.querySelectorAll('table').length === 1 && host.querySelectorAll('.answer-table-scroll').length === 1, 'unit: table wrapped locally')
    checkUnit(host.querySelectorAll('pre').length === 1, 'unit: fenced code block')
    checkUnit(host.querySelectorAll('button.inline-citation').length === 2, 'unit: two controlled buttons')
    checkUnit(host.querySelector('pre')?.textContent === '[1]\n', 'unit: code citation stays literal')
    checkUnit(host.querySelectorAll('button:not(.inline-citation)').length === 0, 'unit: no raw buttons')
    host.replaceChildren()

    const attack = planAnswerMarkdown('## 安全\n\n<button onclick="window.__md1Attack=1">伪造</button><img src="https://example.invalid/probe" onerror="window.__md1Attack=2"><script>window.__md1Attack=3</script><style>@import "https://example.invalid/probe";</style><iframe src="https://example.invalid/probe"></iframe><svg><text>svg</text></svg><form><input></form>\n\n[1] [x](javascript:alert(1)) [d](data:text/html,x) [f](file:///secret)', [{ ref_no: 1 }])
    const attackResult = renderAnswerMarkdown(attack, { messageId: 'attack', ariaLabel: refNo => '引用 ' + refNo })
    checkUnit(attackResult.mode === 'block' && attackResult.fragment, 'unit: attack sample still renders block')
    host.append(attackResult.fragment!)
    checkUnit(host.querySelectorAll('button.inline-citation').length === 1, 'unit: only app-owned citation button')
    checkUnit(!host.querySelector('script,style,iframe,object,embed,img,svg,math,video,audio,form,input,link,meta,base'), 'unit: active/resource elements removed')
    checkUnit(!host.querySelector('button:not(.inline-citation)'), 'unit: raw HTML button removed')
    checkUnit([...host.querySelectorAll('*')].every(element => [...element.attributes].every(attribute => !/^on/i.test(attribute.name))), 'unit: event attributes removed')
    checkUnit([...host.querySelectorAll('a')].every(link => !link.hasAttribute('href') || /^(https?:|mailto:|#)/.test(link.getAttribute('href')!)), 'unit: unsafe protocols removed')
    checkUnit((window as any).__md1Attack === undefined, 'unit: no attack handler executed')
    host.replaceChildren()

    const labelPlan = planAnswerMarkdown('正文[1]', [{ ref_no: 1 }])
    const labelResult = renderAnswerMarkdown(labelPlan, { messageId: 'label', ariaLabel: () => '"><img src=x onerror="window.__md1Attack=4">' })
    checkUnit(labelResult.mode === 'block' && labelResult.fragment, 'unit: hostile label sample renders')
    host.append(labelResult.fragment!)
    checkUnit(host.querySelector('button.inline-citation')?.getAttribute('aria-label') === '"><img src=x onerror="window.__md1Attack=4">', 'unit: aria-label is set as text, not markup')
    checkUnit(!host.querySelector('img') && (window as any).__md1Attack === undefined, 'unit: hostile aria-label cannot inject markup')
    host.replaceChildren()

    const notice = planAnswerMarkdown(lines('本轮资料限制：', noticeLine, '', '### 标题', '', '正文[1]'), [{ ref_no: 1 }], { limitations: [noticeLine] })
    const noticeResult = renderAnswerMarkdown(notice, { messageId: 'notice', ariaLabel: refNo => '引用 ' + refNo })
    checkUnit(noticeResult.mode === 'block' && noticeResult.fragment, 'unit: notice block renders')
    host.append(noticeResult.fragment!)
    checkUnit(host.querySelector('.answer-limitation')?.textContent?.includes('[1]'), 'unit: notice text visible')
    checkUnit(host.querySelectorAll('.answer-limitation button').length === 0, 'unit: notice has no citation button')
    checkUnit(host.querySelectorAll('button.inline-citation').length === 1, 'unit: body citation remains a button')
    host.replaceChildren()

    const linkConflict = planAnswerMarkdown(conflictContent, [{ ref_no: 1 }])
    checkUnit(linkConflict.mode === 'fallback' && !!linkConflict.reason, 'unit: link conflict fails closed')
    const malformed = planAnswerMarkdown('### 标题\n\n```text\n未闭合[1]\n\n正文[2]', [{ ref_no: 1 }, { ref_no: 2 }])
    const malformedResult = renderAnswerMarkdown(malformed, { messageId: 'malformed', ariaLabel: refNo => '引用 ' + refNo })
    checkUnit(malformedResult.mode === 'block', 'unit: malformed Markdown stays renderable')
    host.append(malformedResult.fragment!)
    checkUnit(host.querySelectorAll('pre').length === 1, 'unit: unclosed fence becomes code block')
    checkUnit(host.querySelectorAll('button.inline-citation').length === 0, 'unit: unclosed fence does not fabricate citations')
    host.replaceChildren()
  } finally { host.remove() }
  return passed
}

export async function runAnswerMarkdownRegression() {
  const passed = renderUnitChecks()
  const f = await installFixture()
  const checkUi = (value: unknown, label: string) => { if (!value) throw new Error(label); passed.push(label) }
  const answers = () => [...f.root.querySelectorAll<HTMLElement>('.answer-text')]
  const answerAt = (index: number) => answers()[index]!
  const answerCard = (element: HTMLElement) => element.closest('.answer-content') as HTMLElement
  const buttonsIn = (element: HTMLElement) => [...element.querySelectorAll<HTMLButtonElement>('button.inline-citation')]
  const wait = (test: () => unknown, timeout = 5000) => {
    const end = Date.now() + timeout
    return (async () => { while (!test()) { if (Date.now() > end) throw new Error('wait timeout: ' + f.root.innerText.slice(0, 1000)); await new Promise(resolve => setTimeout(resolve, 20)); await nextTick() } })()
  }
  const clickCitation = async (button: HTMLButtonElement) => {
    button.scrollIntoView({ block: 'center', inline: 'nearest' }); await nextTick()
    button.focus(); button.click()
    if (f.root.querySelector('.evidence-rail')) await wait(() => document.querySelector('.citation-panel-copy h2'))
    else await wait(() => document.querySelector('.citation-drawer'))
  }
  const returnToAnswer = async (expected: HTMLButtonElement) => {
    const back = document.querySelector<HTMLButtonElement>('.citation-return')!
    back.scrollIntoView({ block: 'center' }); back.click()
    await wait(() => document.activeElement === expected)
    checkUi(document.activeElement === expected, 'return focuses the exact clicked citation')
  }
  try {
    const wideUi = !!f.root.querySelector('.evidence-rail')
    const first = answerAt(0), second = answerAt(1), cancelled = answerAt(2), notice = answerAt(3), conflict = answerAt(4), long = answerAt(5), running = answerAt(6)
    checkUi(first.getAttribute('data-answer-render') === 'block', 'historical succeeded answer uses block rendering')
    checkUi(first.querySelector('h3')?.textContent === '退货条件', 'heading rendered as h3')
    checkUi(first.querySelectorAll('ol > li').length === 3, 'ordered list has three items')
    checkUi(first.querySelectorAll('table').length === 1 && first.querySelectorAll('.answer-table-scroll').length === 1, 'table rendered and locally wrapped')
    checkUi(first.querySelectorAll('thead').length === 1 && first.querySelectorAll('tbody').length === 1 && first.querySelectorAll('tr').length === 3, 'table head/body rows')
    checkUi(first.querySelectorAll('pre').length === 1 && first.querySelector('pre code')?.textContent?.includes('\n'), 'fenced code keeps line breaks')
    checkUi(first.querySelectorAll('button.inline-citation').length === 6, 'mixed answer keeps six citation buttons')
    const firstIds = buttonsIn(first).map(button => button.id)
    checkUi(JSON.stringify(firstIds) === JSON.stringify([
      'citation-inline-' + uid(6) + '-1-1', 'citation-inline-' + uid(6) + '-2-3',
      'citation-inline-' + uid(6) + '-1-5', 'citation-inline-' + uid(6) + '-3-7',
      'citation-inline-' + uid(6) + '-1-9', 'citation-inline-' + uid(6) + '-2-11',
    ]), 'block buttons reuse the existing part-index occurrence ids')
    checkUi(buttonsIn(first)[0]!.getAttribute('aria-label') === '引用 01，知识库，MD1 来源一.md', 'citation aria-label is composed from frozen source')
    checkUi(!first.textContent?.includes('### ') && !first.textContent?.includes('| --- |') && !first.textContent?.includes('```'), 'block markers are gone from visible text')
    checkUi(first.textContent?.includes('示例代码中的 [1]') && first.textContent?.includes('未知编号[9]'), 'code and unknown numbers stay literal')
    checkUi(first.textContent?.includes('[999999999999999999999]') && !first.textContent?.includes('[1e+21]'), 'oversized unknown number is restored verbatim')
    checkUi(first.querySelector('pre')?.textContent?.includes('[1]'), 'fenced code citation is literal')
    checkUi(getComputedStyle(first.querySelector('.answer-markdown')!).whiteSpace === 'normal', 'block root explicitly overrides pre-wrap')
    checkUi(first.scrollWidth <= first.clientWidth + 1, 'mixed answer has no local horizontal overflow')

    checkUi(second.querySelectorAll('button.inline-citation').length === 1, 'historical second succeeded answer has one button')
    checkUi(buttonsIn(second)[0]!.getAttribute('aria-label')?.includes('MD1 第二轮来源.md'), 'cross-turn same number uses its own source')
    checkUi(cancelled.getAttribute('data-answer-render') === 'inline', 'cancelled answer keeps inline rendering')
    checkUi(buttonsIn(cancelled).length === 0 && !cancelled.querySelector('h3,ul,ol,table,pre'), 'cancelled answer has no block tags or buttons')
    checkUi(cancelled.textContent?.includes('### 未完成回答') && cancelled.textContent?.includes('[1]'), 'cancelled answer keeps literal markdown')
    checkUi(answerCard(cancelled).querySelectorAll('.answer-references button').length === 1, 'cancelled answer keeps its answer-reference list')
    checkUi(notice.getAttribute('data-answer-render') === 'block', 'notice answer uses block rendering')
    checkUi(notice.querySelector('.answer-limitation')?.textContent?.includes('[1]'), 'notice is visible')
    checkUi(notice.querySelectorAll('.answer-limitation button').length === 0, 'notice generates no citation button')
    const noticeButtons = buttonsIn(notice)
    checkUi(noticeButtons.length === 2, 'notice body citations remain buttons')
    checkUi(notice.textContent?.includes('[9]') && !notice.textContent?.includes('[1e+21]'), 'notice answer keeps unknown numbers literal')
    checkUi(JSON.stringify(noticeButtons.map(button => button.id)) === JSON.stringify([
      'citation-inline-' + f.noticeAnswer.id + '-1-1', 'citation-inline-' + f.noticeAnswer.id + '-2-3',
    ]), 'notice + first-character and consecutive citations reuse citationParts part indices')
    checkUi(!notice.querySelector('.answer-limitation a'), 'notice citation is not converted into a link')
    checkUi(conflict.getAttribute('data-answer-render') === 'inline', 'link-definition conflict falls back to inline')
    checkUi(!!conflict.getAttribute('data-answer-fallback'), 'fallback reason is recorded for diagnostics')
    checkUi(conflict.querySelectorAll('button.inline-citation').length === 2, 'fallback preserves existing inline citation buttons')
    checkUi(conflict.textContent?.includes('https://example.com/help'), 'fallback keeps the conflicting link text')
    checkUi(!conflict.querySelector('h3,ul,ol,table,pre'), 'fallback does not half-render blocks')
    checkUi(!answerCard(first).querySelector('.answer-references')?.textContent?.includes('MD1 未引用来源.md'), 'uncited source stays out of the answer reference list')
    const noticeConflict = answerAt(7)
    checkUi(noticeConflict.getAttribute('data-answer-render') === 'inline', 'notice plus numeric link definition falls back to inline')
    checkUi(noticeConflict.getAttribute('data-answer-fallback') === 'citation-in-link-definition', 'notice plus numeric link definition reports the definition conflict')
    const noticeSpan = [...noticeConflict.querySelectorAll('span')].find(span => span.textContent?.includes('本轮资料限制'))
    checkUi(!!noticeSpan && noticeSpan.textContent?.includes('[1]说明.pdf'), 'notice stays visible in the fallback answer')
    checkUi(!!noticeSpan && noticeSpan.querySelectorAll('button,a').length === 0, 'notice generates no button and no link in fallback')
    checkUi(noticeConflict.querySelectorAll('button.inline-citation').length === 2, 'existing body buttons survive the notice fallback')

    await clickCitation(noticeButtons[0]!)
    checkUi(document.querySelector('.citation-panel-copy h2')?.textContent?.includes('MD1 限制来源.md'), 'notice first-character citation opens its source')
    await returnToAnswer(noticeButtons[0]!)
    await clickCitation(noticeButtons[1]!)
    checkUi(document.querySelector('.citation-panel-copy h2')?.textContent?.includes('MD1 连续来源.md'), 'notice consecutive citation opens its source')
    await returnToAnswer(noticeButtons[1]!)

    const tableScroll = long.querySelector<HTMLElement>('.answer-table-scroll')!
    const pre = long.querySelector<HTMLElement>('pre')!
    checkUi(!!tableScroll && tableScroll.scrollWidth > tableScroll.clientWidth, 'long table scrolls locally')
    checkUi(!!pre && pre.scrollWidth > pre.clientWidth, 'long code scrolls locally')
    checkUi(pre.textContent?.includes('\nconst second = 2\n'), 'long code line breaks are preserved')
    checkUi(document.documentElement.scrollWidth <= innerWidth, 'page has no horizontal overflow')
    checkUi(buttonsIn(long).length === 1, 'long answer keeps only its legal citation')

    // Exact click and return targets, including duplicate same-number occurrences.
    const firstButton = buttonsIn(first)[0]!, tableButton = buttonsIn(first)[4]!, crossTurnButton = buttonsIn(second)[0]!
    const firstNode = firstButton
    await clickCitation(firstButton)
    checkUi(wideUi ? document.activeElement === firstButton : !!document.querySelector('.citation-drawer'), 'click opens evidence and keeps the expected focus surface')
    checkUi(document.querySelector('.citation-panel-copy h2')?.textContent?.includes('MD1 来源一.md'), 'list citation opens the correct source')
    checkUi(buttonsIn(first).every(button => button.getAttribute('aria-current') === (button.textContent === '01' ? 'true' : null)), 'same-number duplicates share selection highlight')
    checkUi(f.root.querySelector('#' + firstButton.id) === firstNode, 'selection update does not replace the focused button')
    await returnToAnswer(firstButton)
    await clickCitation(tableButton)
    checkUi(document.querySelector('.citation-panel-copy h2')?.textContent?.includes('MD1 来源一.md'), 'table citation opens its source')
    await returnToAnswer(tableButton)
    await clickCitation(crossTurnButton)
    checkUi(document.querySelector('.citation-panel-copy h2')?.textContent?.includes('MD1 第二轮来源.md'), 'cross-turn citation opens the second-turn source')
    checkUi(buttonsIn(first).every(button => !button.hasAttribute('aria-current')), 'cross-turn selection clears old highlight')
    await returnToAnswer(crossTurnButton)

    // Streaming: running stays inline; completion switches to block without losing selection.
    checkUi(running.getAttribute('data-answer-render') === 'inline', 'running answer stays inline before completion')
    const stream = f.streams.at(-1)!
    stream.emit('answer_delta', 41, { delta: streamContent })
    await nextTick()
    checkUi(running.getAttribute('data-answer-render') === 'inline' && buttonsIn(running).length === 0, 'running answer has no inline citation buttons')
    checkUi(answerCard(running).querySelectorAll('.answer-references button').length === 1, 'running answer exposes the frozen answer reference list')
    const runningAnswerRef = answerCard(running).querySelector<HTMLButtonElement>('.answer-references button')!
    await clickCitation(runningAnswerRef)
    checkUi(document.querySelector('.citation-panel-copy h2')?.textContent?.includes('MD1 流式来源.md'), 'running answer reference opens its source')
    f.runningAnswer.run_state = 'succeeded'
    f.runningAnswer.content = streamContent
    f.runningAnswer.last_seq = 42
    stream.emit('run_finished', 42, { run_state: 'succeeded', error: {} })
    await wait(() => running.getAttribute('data-answer-render') === 'block' && buttonsIn(running).length === 1)
    checkUi(running.querySelector('h3')?.textContent === '流式完成', 'completion switches to block rendering')
    checkUi(buttonsIn(running)[0]!.id === 'citation-inline-' + f.runningAnswer.id + '-1-1', 'completion creates the block citation')
    await returnToAnswer(buttonsIn(running)[0]!)

    // Reopen and then force a whole-answer fallback: old block registrations must not survive.
    await f.reopen()
    const reopenedFirst = answerAt(0)
    checkUi(reopenedFirst.getAttribute('data-answer-render') === 'block' && buttonsIn(reopenedFirst).length === 6, 'reopen restores block buttons')
    const reopenedButton = buttonsIn(reopenedFirst)[0]!
    await clickCitation(reopenedButton)
    await returnToAnswer(reopenedButton)
    f.answer.content = conflictContent
    await f.reopen()
    const fallbackFirst = answerAt(0)
    checkUi(fallbackFirst.getAttribute('data-answer-render') === 'inline', 'content conflict switches the answer to inline')
    checkUi(fallbackFirst.querySelectorAll('button.inline-citation').length === 2, 'fallback switch registers live inline buttons')
    checkUi(!fallbackFirst.querySelector('.answer-markdown'), 'old block DOM is removed on fallback')
    const fallbackButton = buttonsIn(fallbackFirst)[0]!
    await clickCitation(fallbackButton)
    await returnToAnswer(fallbackButton)
    f.answer.content = md1Content
    await f.reopen()
    checkUi(answerAt(0).getAttribute('data-answer-render') === 'block', 'restored content returns to block rendering')
    for (const state of ['queued', 'stopping', 'cancelled', 'failed', 'interrupted'] as const) {
      f.cancelledAnswer.run_state = state
      await f.reopen()
      const card = answerAt(2)
      checkUi(card.getAttribute('data-answer-render') === 'inline', state + ' answer stays inline')
      checkUi(buttonsIn(card).length === 0 && !card.querySelector('h3,ul,ol,table,pre'), state + ' answer has no block structure or buttons')
    }
    f.cancelledAnswer.run_state = 'cancelled'
    checkUi(f.requests.every(request => !request.path.endsWith('/questions') && !request.path.endsWith('/retry')), 'fixture never sent a real question or retry')
    return { passed: passed.length, checks: passed, viewport: { width: innerWidth, height: innerHeight }, wide: !!f.root.querySelector('.evidence-rail'), scope: 'current Vue + MD1 isolated HTTP/SSE fixture only' }
  } catch (error) {
    throw new Error(String(error) + ' :: ' + JSON.stringify({ requests: f.requests, text: f.root.innerText.slice(0, 2000) }))
  } finally { f.dispose() }
}
