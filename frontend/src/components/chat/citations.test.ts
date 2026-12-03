import { citationSpans, citationNumbers, citationParts, modelAnswerOffset } from './citations.ts'

/** No added test dependency: runnable with Node --experimental-strip-types. */
function equal(actual: unknown, expected: unknown, label: string) {
  if (JSON.stringify(actual) !== JSON.stringify(expected)) throw new Error(label + ': ' + JSON.stringify({ actual, expected }))
}
const lines = (...values: string[]) => values.join(String.fromCharCode(10))
const slash = String.fromCharCode(92)
const cases: [string, number[]][] = [
  ['$.items[0].id 与 $.items[1].id，结论[2]', [2]],
  ['items[0][1] $[1][2] [1][2].id，结论[3]', [3]],
  ['中文后引用[1][2]，另一个 [999]', [1, 2, 999]],
  ['Supported.[1] and [1] again.', [1, 1]],
  ['0.50 °C[1] 与 32 °F[2]，items[2] a.b[2] $.items[2] [999]', [1, 2, 999]],
  ['[0] [01] [-1] [1.0] [１２]', []],
  ['[1][2][3][4][5] 路径[1][2][3].id', [1, 2, 3, 4, 5]],
  [['~~~language', '[999]', '~~~', '[1]'].join(String.fromCharCode(13, 10)), [1]],
  ['转义 ' + slash + '[999]，偶数反斜杠 ' + slash + slash + '[1]', [1]],
  ['`[999] $.items[0]` 正文[1]', [1]],
  ['``含 ` [999] 的代码`` 正文[1]', [1]],
  [lines('`跨行', '[999]` 正文[1]'), [1]],
  ['未闭合 ` 普通文字[1]', [1]],
  [lines('```json', '{"key": [999]}', '```', '正文[1]'), [1]],
  [lines('   ~~~~', '[999]', '~~~', '[999]', '~~~~', '正文[1]'), [1]],
  [lines('```', '[999]', '未闭合代码[1]'), []],
  [lines('[1]', '```', '[999]', '```', '[2]'), [1, 2]],
  ['partial[999].txt 中文[1].txt 正文[2]', [2]],
  [String.raw`$["items"][1] $['items'][2] [0][1] 中文[3]`, [3]],
]
for (const [text, expected] of cases) {
  const spans = citationSpans(text)
  equal(spans.map(span => span.number), expected, text)
  equal([...citationNumbers(text)], [...new Set(expected)], 'unique ' + text)
  equal(spans.map(span => text.slice(span.start, span.end)), expected.map(number => '[' + number + ']'), 'offsets ' + text)
}
equal(citationSpans('中[1] `略[2]` [1][2]'), [{ start: 1, end: 4, number: 1 }, { start: 12, end: 15, number: 1 }, { start: 15, end: 18, number: 2 }], 'exact offsets')
const source = { ref_no: 1 }
const text = '📎 $.items[1].id `例[1]` 中文[1] 与[999]'
const parts = citationParts(text, [source])
equal(parts.map(part => part.text).join(''), text, 'lossless raw answer')
equal(parts.filter(part => part.ref).map(part => part.text), ['[1]'], 'only real known span becomes button')
const notice = '附件《[999]》只取得或采用部分内容。'
const withNotice = lines('本轮资料限制：', notice, '', '结论[1]')
const offset = modelAnswerOffset(withNotice, { limitations: [notice] })
equal(citationParts(withNotice, [source, { ref_no: 999 }], offset).filter(part => part.ref).map(part => part.ref?.ref_no), [1], 'notice filename never button')
equal(modelAnswerOffset(withNotice, { limitations: ['other'] }), 0, 'only exact frozen notice skipped')
for (let cut = 0; cut <= text.length; cut++) {
  const prefix = text.slice(0, cut)
  equal(citationParts(prefix, [source]).map(part => part.text).join(''), prefix, 'received prefix remains lossless ' + cut)
}
console.log('citation grammar: ' + cases.length + ' mirrored cases plus exact spans, raw text, known source and notice checks passed')

/** Real ChatPage + controlled HTTP/EventSource; no running API or model. */
export async function runCitationUiRegression() {
  const { installChat35ContextFixture } = await import('../../../tests/chat-upload35-context.browser.ts')
  const { nextTick } = await import('vue')
  const f = await installChat35ContextFixture()
  let checks = 0
  const check = (actual: unknown, expected: unknown, label: string) => { equal(actual, expected, label); checks++ }
  const buttons = () => [...f.root.querySelectorAll('.inline-citation')].map(button => button.textContent?.trim())
  try {
    const raw = '📎 $.items[0].id $.items[1].id items[2] `代码[1]` ' + slash + '[2] 中文[1][2] 0.50 °C[1] 未知[999]'
    f.answer.content = raw
    await f.reopen()
    check(buttons(), ['[1] 附件', '[2] 知识库', '[1] 附件'], 'real positions only, same number in path/code remains text')
    const textNodes = [...f.root.querySelector('.answer-text')!.childNodes].filter(node => node.nodeType !== Node.COMMENT_NODE).map(node => node instanceof HTMLButtonElement ? node.textContent!.split(' ')[0] : node.textContent).join('')
    check(textNodes, raw, 'visible segments preserve raw model text')
    f.context.coverage.limitations = [notice]
    f.answer.turn_context = structuredClone(f.context) as unknown as Record<string, unknown>
    f.answer.content = lines('本轮资料限制：', notice, '', '中文[1]')
    f.answer.source_references!.push({ ...f.answer.source_references![0], ref_no: 999 })
    f.context.cited_ref_nos = [1, 2, 999]
    f.answer.turn_context = structuredClone(f.context) as unknown as Record<string, unknown>
    await f.reopen()
    check(buttons(), ['[1] 附件'], 'notice filename excluded even with matching known and cited reference')
    f.answer.run_state = 'running'; f.answer.content = ''; f.answer.last_seq = 20
    f.context.cited_ref_nos = []
    f.answer.turn_context = structuredClone(f.context) as unknown as Record<string, unknown>
    await f.reopen()
    const stream = f.streams.at(-1)!
    let seq = 20
    const chunks = ['$.items[', '0].id `例[', '999]` 中文[', '1][2]']
    for (const delta of chunks) stream.emit('answer_delta', ++seq, { delta })
    stream.emit('context', ++seq, { ...structuredClone(f.context), cited_ref_nos: [1, 2] })
    stream.emit('run_finished', ++seq, { run_state: 'succeeded', error: {} })
    await nextTick()
    check(buttons(), ['[1] 附件', '[2] 知识库'], 'chunked SSE citations match complete answer')
    check(f.root.querySelector('.answer-text')?.textContent?.includes('$.items[0].id `例[999]`'), true, 'chunked SSE leaves path and code literal')
    f.answer.content = chunks.join(''); f.answer.run_state = 'succeeded'; f.answer.last_seq = seq
    f.answer.turn_context = { ...structuredClone(f.context), cited_ref_nos: [1, 2] } as unknown as Record<string, unknown>
    await f.reopen()
    check(buttons(), ['[1] 附件', '[2] 知识库'], 'snapshot restore matches streamed button positions')
    check(f.requests.some(request => request.path.endsWith('/questions')), false, 'no real question submission')
    return { passed: checks, scope: 'ChatPage HTTP/SSE fixtures only' }
  } finally { f.dispose() }
}
