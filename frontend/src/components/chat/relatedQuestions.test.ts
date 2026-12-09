import assert from 'node:assert/strict'
import { relatedQuestions, offerQuestion, continuationKey, taskResults, taskAnswerText, taskAnswerNotes, skillSuggestions } from './relatedQuestions.ts'
const candidate = { id: '00000000-0000-0000-0000-000000000001', question: '查看适用条件？', evidence_keys: ['e_key'], source_manifest_sha256: 'a'.repeat(64) }
const message = { id: 'run', run_state: 'succeeded', result_context: { version: 1, related_questions_status: 'ready', related_questions: [candidate] }, turn_context: { state: 'frozen', run_id: 'run', coverage: { evidence_keys: ['e_key'], evidence_review: { source_manifest_sha256: 'a'.repeat(64) } } } }
assert.deepEqual(relatedQuestions(message), [candidate])
assert.deepEqual(offerQuestion('我的未发送草稿', candidate), { draft: '我的未发送草稿', needsConfirmation: true })
assert.deepEqual(offerQuestion('我的未发送草稿', candidate, true), { draft: candidate.question, needsConfirmation: false })
assert.equal(offerQuestion('  ', candidate).draft, candidate.question)
for (const run_state of ['queued', 'running', 'failed', 'cancelled']) assert.deepEqual(relatedQuestions({ ...message, run_state }), [])
for (const changed of [{ id: 'bad' }, { evidence_keys: [] }, { evidence_keys: ['foreign'] }, { question: '' }, { source_manifest_sha256: 'b'.repeat(64) }]) assert.deepEqual(relatedQuestions({ ...message, result_context: { ...message.result_context, related_questions: [{ ...candidate, ...changed }] } }), [])
assert.equal(relatedQuestions({ ...message, result_context: { ...message.result_context, related_questions: [candidate, candidate] } }).length, 1)
assert.notEqual(continuationKey({ clarification_of: 'a' }), continuationKey({ clarification_of: 'b' }))
assert.equal(continuationKey(null), '')
assert.deepEqual(taskResults({}), [])
assert.deepEqual(taskResults({ version: 1, task_results: [{ task_id: 't1', outcome: 'technical_error', limitations: [] }, { task_id: 't2', outcome: 'invented' }] }), [{ task_id: 't1', outcome: 'technical_error', limitations: [] }])
console.log('related questions: provenance, draft preservation, explicit replacement and continuation checks passed')

const unavailable = { version: 1, task_results: [{ task_id: 't1', outcome: 'capability_gap', limitations: ['当前未交付该任务所需能力。'] }] }
const fallback = 't1：能力尚未交付；当前未交付该任务所需能力。'
assert.equal(taskAnswerText(fallback, unavailable), '目前还无法完成这个请求，所需功能暂不可用。')
assert.equal(taskAnswerText('今天是星期三。', unavailable), '今天是星期三。')
assert.equal(taskAnswerText(fallback + '\n业务回答内容', unavailable), fallback + '\n业务回答内容')
assert.equal(taskAnswerText(fallback, {}), fallback)
const incomplete = { version: 1, task_results: [{ task_id: 't1', outcome: 'coverage_gap', limitations: ['缺少合同附件。'] }] }
assert.equal(taskAnswerText('t1：资料覆盖不足；缺少合同附件。', incomplete), '现有资料不完整，暂时无法给出完整结论。\n缺少合同附件。')
const clarify = { version: 1, task_results: [{ task_id: 't1', outcome: 'needs_clarification', limitations: [] }], clarification: { question: '请补充采购数量。' } }
assert.equal(taskAnswerText('t1：需要澄清\n请补充采购数量。', clarify), '请补充采购数量。')
const memoryOperation = { ...unavailable, task_results: [{ ...unavailable.task_results[0], actual_route: 'memory_operation' }] }
assert.equal(taskAnswerText(fallback, memoryOperation), '请在个人记忆页查看和管理已保存的内容。')
assert.equal(taskAnswerText('大王，好的。', memoryOperation), '大王，好的。')
console.log('task fallback presentation: exact matching, readable limitations and original model answers passed')

assert.deepEqual(taskAnswerNotes(memoryOperation, '请在个人记忆页查看和管理已保存的内容。'), [])
assert.deepEqual(taskAnswerNotes(unavailable, taskAnswerText(fallback, unavailable)), [])
assert.deepEqual(taskAnswerNotes(unavailable, '这项请求暂时无法完成。'), ['目前还无法完成这个请求，所需功能暂不可用。'])
assert.deepEqual(taskAnswerNotes(incomplete, '已查阅现有合同正文。'), ['现有资料不完整，暂时无法给出完整结论。', '缺少合同附件。'])
assert.deepEqual(taskAnswerNotes(incomplete, '现有资料不完整，暂时无法给出完整结论。\n缺少合同附件。'), [])
assert.deepEqual(taskAnswerNotes(clarify, '请补充采购数量。'), [])
assert.deepEqual(taskAnswerNotes({ version: 1, task_results: [{ task_id: 't1', outcome: 'ready', limitations: [] }] }, '今天是星期三。'), [])
assert.deepEqual(taskAnswerNotes({ version: 1, task_results: [{ task_id: 't1', outcome: 'ready', limitations: ['缺少合同附件。', '缺少合同附件。'] }] }, '已查阅现有合同正文。'), ['缺少合同附件。'])
assert.deepEqual(taskAnswerNotes({ version: 1, task_results: [{ task_id: 't1', outcome: 'capability_gap' }] }, '待处理'), ['目前还无法完成这个请求，所需功能暂不可用。'])
const mixedResults = {
  version: 1,
  task_results: [
    memoryOperation.task_results[0],
    { task_id: 't2', outcome: 'needs_source', limitations: ['缺少合同附件。'] },
  ],
}
assert.deepEqual(taskAnswerNotes(mixedResults, '当前资料不足。'), [
  '请在个人记忆页查看和管理已保存的内容。',
  '还需要相关资料，才能回答这个问题。',
  '缺少合同附件。',
])
assert.deepEqual(taskAnswerNotes({ version: 1, task_results: [
  { task_id: 't1', outcome: 'ready', limitations: [] },
  { task_id: 't2', outcome: 'technical_error', limitations: [] },
] }, '第一项已完成。'), ['这次未能完成回答核验，请重试。'])
console.log('answer notes: readable explanations, concrete limitations and receipt-independent answers passed')

const skillFailure = { version: 1, task_results: [{ task_id: 't1', outcome: 'capability_gap',
  actual_route: 'skill_execution', limitations: [], error: { code: 'connector_unavailable', message: '远程连接失败，已尝试 3 次。' } }] }
assert.deepEqual(taskAnswerNotes(skillFailure, ''), ['远程连接失败，已尝试 3 次。'])
assert.deepEqual(taskAnswerNotes(skillFailure, '远程连接失败，已尝试 3 次。'), [])

const entry = '11111111-2222-4333-8444-555555555555'
const offerText = '这个问题可以交给「翻单终审评估」处理：查询待终审翻单并给出终审建议。'
const offer = { version: 1, task_results: [{ task_id: 't1', outcome: 'needs_skill_selection', actual_route: 'skill_suggestion',
  limitations: [offerText], skill_options: [{ entry_id: entry, name: '翻单终审评估' }], suggested_question: '评估 SOFA-M3 的翻单' }] }
assert.deepEqual(skillSuggestions(offer), [{ task_id: 't1', skill_options: [{ entry_id: entry, name: '翻单终审评估' }], suggested_question: '评估 SOFA-M3 的翻单' }])
assert.equal(taskAnswerText(offerText, offer), offerText)
assert.deepEqual(taskAnswerNotes(offer, offerText), [])
const mixed = { version: 1, task_results: [{ task_id: 't1', outcome: 'needs_source', limitations: [] }, offer.task_results[0]] }
assert.equal(taskAnswerText('t1：需要补充资料' + String.fromCharCode(10) + offerText, mixed), ['第 1 项请求', '还需要相关资料，才能回答这个问题。', '', '第 2 项请求', offerText].join(String.fromCharCode(10)))
for (const broken of [
  { ...offer.task_results[0], skill_options: [] },
  { ...offer.task_results[0], skill_options: [{ entry_id: 'not-a-uuid', name: 'x' }] },
  { ...offer.task_results[0], suggested_question: ' ' },
  { ...offer.task_results[0], outcome: 'capability_gap' },
]) assert.deepEqual(skillSuggestions({ version: 1, task_results: [broken] }), [])
console.log('skill suggestions: offer parsing, readable answer and malformed offers passed')
