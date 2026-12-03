import assert from 'node:assert/strict'
import {
  answerContainerId, answerListCitationId, citedReferences, contextCitationId,
  evidencePanelId, evidenceTabId, formatRefNo, inlineCitationId, pickReturnTarget,
  referenceGroups, selectionValid, type ReturnTargetEntry,
} from './evidenceSelection.ts'
import type { ChatMessage, CitationEvidence, TurnContext } from '../../api/qa.ts'

const reference = (refNo: number, name = 'doc-' + refNo): CitationEvidence => ({
  version: 2, source_kind: 'knowledge_base', ref_no: refNo, filename: name,
  source_format: 'pdf', source_hash: 'hash-' + refNo, attempt_id: 'attempt-' + refNo,
  generation_id: 'generation-' + refNo, actual_text: '正文 ' + refNo, content_hash: 'content-' + refNo,
  source_locations: [], location_status: 'located', precise_location: true, coverage: {},
  document_name: name, knowledge_base_name: '知识库', source_object_id: 'object-' + refNo,
  revision_id: 'revision-' + refNo,
})

const message = (overrides: Record<string, unknown> = {}): ChatMessage => ({
  id: 'message-1', role: 'assistant', content: '结论[1]，补充[2]，再次[1]，末[7]。',
  source_references: [reference(1), reference(2), reference(4), reference(7)],
  turn_context: { version: 2, run_id: 'message-1', state: 'frozen', cited_ref_nos: [1, 7] },
  ...overrides,
}) as unknown as ChatMessage

assert.deepEqual([1, 7, 12, 100].map(formatRefNo), ['01', '07', '12', '100'])
for (const invalid of [0, -1, 1.5, Number.NaN, Number.POSITIVE_INFINITY]) {
  assert.equal(formatRefNo(invalid), '', 'invalid display label ' + invalid)
}

type TestMessage = ChatMessage & {
  source_references?: CitationEvidence[]
  knowledge_references?: CitationEvidence[]
  turn_context?: { version: number; run_id: string; state: string; cited_ref_nos: number[] }
}
const refsFor = (value: ChatMessage) => {
  const item = value as TestMessage
  return (item.source_references?.length ? item.source_references : item.knowledge_references || []) as CitationEvidence[]
}
const contextFor = (value: ChatMessage): TurnContext | null => {
  const context = (value as TestMessage).turn_context
  return context?.version === 2 && context.run_id === value.id
    ? ({ cited_ref_nos: context.cited_ref_nos, coverage: {}, selected_knowledge_base_ids: [], selected_attachment_ids: [], retrieved: [], included: [], skipped: [], prompt_messages: [], frozen_at: null } as unknown as TurnContext)
    : null
}
const groupsFor = (value: ChatMessage) => {
  const references = refsFor(value)
  return referenceGroups(references, citedReferences(value, references, contextFor(value)))
}

const groups = groupsFor(message())
assert.deepEqual(groups.references.map(value => value.ref_no), [1, 2, 4, 7], 'frozen order and gaps')
assert.deepEqual(groups.cited.map(value => value.ref_no), [1, 7], 'parsed answer intersects frozen cited')
assert.deepEqual(groups.other.map(value => value.ref_no), [2, 4], 'uncited keeps original numbers')

const unfrozenNumbers = groupsFor(message({
  content: '结论[1]，补充[4]。',
  turn_context: { version: 2, run_id: 'message-1', state: 'frozen', cited_ref_nos: [] },
}))
assert.deepEqual(unfrozenNumbers.cited, [], 'empty frozen cited numbers must not upgrade parsed numbers')

const legacy = groupsFor(message({
  source_references: undefined,
  knowledge_references: [reference(1), reference(3)],
  content: '只有[1]。',
  turn_context: undefined,
}))
assert.deepEqual(legacy.references.map(value => value.ref_no), [1, 3], 'legacy references still group')
assert.deepEqual(legacy.cited.map(value => value.ref_no), [1], 'legacy answer parsing still applies')

const validRefs = [reference(1), reference(2), reference(4), reference(7)]
assert.equal(selectionValid(validRefs, { messageId: 'message-1', refNo: 4 }), true)
assert.equal(selectionValid(validRefs, { messageId: 'message-2', refNo: 4 }), true, 'ref list is already turn-scoped')
assert.equal(selectionValid(validRefs, { messageId: 'message-1', refNo: 3 }), false)
assert.equal(selectionValid(validRefs, null), false)

const entry = (id: string, kind: ReturnTargetEntry['kind'], refNo: number, order: number, connected = true, messageId = 'message-1'): ReturnTargetEntry =>
  ({ id, kind, refNo, order, connected, messageId })

const inlineFirst = entry(inlineCitationId('message-1', 1, 0), 'inline', 1, 0)
const inlineSecond = entry(inlineCitationId('message-1', 1, 4), 'inline', 1, 4)
const list = entry(answerListCitationId('message-1', 1), 'answer-list', 1, 0)
const container = entry(answerContainerId('message-1'), 'answer-container', 0, 0)
const foreign = entry(inlineCitationId('message-2', 1, 0), 'inline', 1, 0, true, 'message-2')

const selection = { messageId: 'message-1', refNo: 1 }
assert.equal(pickReturnTarget([foreign, inlineFirst, inlineSecond, list, container], selection, {
  messageId: 'message-1', refNo: 1, kind: 'inline', elementId: inlineSecond.id, occurrence: 4,
})?.id, inlineSecond.id, 'exact inline occurrence wins')
assert.equal(pickReturnTarget([foreign, inlineFirst, inlineSecond, list, container], selection, {
  messageId: 'message-1', refNo: 1, kind: 'inline', elementId: inlineSecond.id,
})?.messageId, 'message-1', 'foreign turns never win')
assert.equal(pickReturnTarget([foreign, { ...inlineSecond, connected: false }, inlineFirst, list, container], selection, {
  messageId: 'message-1', refNo: 1, kind: 'inline', elementId: inlineSecond.id,
})?.id, inlineFirst.id, 'disconnected origin falls back to first inline')
assert.equal(pickReturnTarget([foreign, list, container], selection)?.id, list.id, 'no inline falls back to answer list')
assert.equal(pickReturnTarget([foreign, container], selection)?.id, container.id, 'then the answer container')
assert.equal(pickReturnTarget([foreign], selection), undefined, 'another turn cannot satisfy the target')
assert.equal(pickReturnTarget([entry(inlineCitationId('message-1', 2, 0), 'inline', 2, 0), container], selection)?.id, container.id, 'another ref number cannot satisfy the target')

assert.match(inlineCitationId('message-1', 1, 2), /message-1.*1.*2/)
assert.notEqual(inlineCitationId('message-1', 1, 0), inlineCitationId('message-1', 1, 1), 'occurrence distinguishes duplicate citations')
assert.equal(contextCitationId('a/b c', 7), 'citation-context-a_b_c-7')
assert.match(evidenceTabId('message-1', 7), /message-1.*7/)
assert.match(evidencePanelId('message-1'), /message-1/)
assert.match(answerListCitationId('message-1', 7), /message-1.*7/)

console.log('evidence selection: display labels, frozen grouping, selection identity and return targets passed')
