import assert from 'node:assert/strict'
import { MAX_ACTIVITIES, parseRunEvents } from './runEvents.ts'

const RUN = '11111111-1111-1111-1111-111111111111'
const OTHER = '22222222-2222-2222-2222-222222222222'
const label = (stage: string) => ({ retrieve: '检索资料', generate_answer: '生成回答' }[stage] || stage)
const compaction = (value: any) => value?.status === 'updated' ? `已压缩 ${value.covered_rounds} 轮` : '正在压缩更早的对话'

function event(kind: string, seq: number, data: any, runId = RUN, seconds = seq) {
  const time = new Date(Date.UTC(2026, 10, 3, 0, 0, seconds)).toISOString()
  return `id: ${runId}:${seq}\nevent: ${kind}\ndata: ${JSON.stringify({ version: 1, run_id: runId, seq, time, data })}\n\n`
}

const normal = [
  event('stage_changed', 1, { stage: 'retrieve' }),
  event('activity', 2, { text: '正在检索资料' }),
  event('stage_changed', 3, { stage: 'generate_answer' }),
  event('activity', 4, { text: '正在生成回答' }),
  event('run_finished', 5, { run_state: 'succeeded' }),
].join('')
const parsed = parseRunEvents(normal, RUN, 'failed', label, compaction)
assert.equal(parsed.rows.length, 4)
assert.deepEqual(parsed.rows.map(row => row.text), ['检索资料', '正在检索资料', '生成回答', '正在生成回答'])
assert.deepEqual(parsed.rows.map(row => row.duration), [1000, 1000, 1000, 0])
assert.equal(parsed.finished, 'succeeded')
assert.ok(parsed.rows.every(row => row.status === 'done'))
assert.equal(new Set(parsed.rows.map(row => row.key)).size, parsed.rows.length)

// A failed terminal run marks the last replay row warn instead of looking successful.
const failed = parseRunEvents(normal.replace('"succeeded"', '"failed"'), RUN, undefined, label, compaction)
assert.equal(failed.finished, 'failed')
assert.equal(failed.rows.at(-1)?.status, 'warn')
assert.ok(failed.rows.slice(0, -1).every(row => row.status === 'done'))

// Empty bodies produce no rows; the caller turns that into a visible retry error.
assert.deepEqual(parseRunEvents('', RUN, 'succeeded', label, compaction), { rows: [], finished: 'succeeded' })

// Malformed JSON, foreign run ids and unrelated event kinds are skipped.
const noisy = [
  'event: activity\ndata: {not json}\n\n',
  event('activity', 6, { text: '别处的事件' }, OTHER),
  event('snapshot', 7, { message: {} }),
  event('activity', 8, { text: '本轮事件' }),
].join('')
const filtered = parseRunEvents(noisy, RUN, 'succeeded', label, compaction)
assert.deepEqual(filtered.rows.map(row => row.text), ['本轮事件'])

// Long histories stay bounded by MAX_ACTIVITIES while keys remain unique.
const long = Array.from({ length: 120 }, (_, index) => event('activity', index + 1, { text: `步骤 ${index + 1}` })).join('')
const bounded = parseRunEvents(long, RUN, 'succeeded', label, compaction).rows.slice(-MAX_ACTIVITIES)
assert.equal(bounded.length, MAX_ACTIVITIES)
assert.equal(bounded.at(-1)?.text, '步骤 120')
assert.equal(new Set(bounded.map(row => row.key)).size, bounded.length)

// Compaction started/updated collapses while adjacent, and renders when interleaved.
const compacted = [
  event('history_compaction', 1, { status: 'started', rounds: 4 }),
  event('history_compaction', 2, { status: 'updated', covered_rounds: 4 }),
  event('stage_changed', 3, { stage: 'retrieve' }),
].join('')
const compactRows = parseRunEvents(compacted, RUN, 'succeeded', label, compaction).rows
assert.deepEqual(compactRows.map(row => row.text), ['正在压缩更早的对话', '检索资料'])

console.log('run events: empty/malformed/foreign/failed/long replay checks passed')
