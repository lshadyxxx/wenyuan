import assert from 'node:assert/strict'
import { test } from 'node:test'
import { filters, mergeItems, visibleText } from './memoryWorkbench.ts'

test('combined filters use display state before pagination', () => {
  assert.deepEqual(filters('project', 'active', 50), { topicId: 'project', status: 'active', offset: 50, limit: 50, matchStatus: 'display' })
  assert.equal(filters('', '').matchStatus, undefined)
})
test('page merge replaces duplicates in place', () => {
  const first = { id: 'a', version: 1 }, last = { id: 'a', version: 2 }
  assert.deepEqual(mergeItems([first], [last, { id: 'b', version: 1 }]), [last, { id: 'b', version: 1 }])
})
test('deleted, revoked and redacted items do not expose cached values', () => {
  const item = { status: 'active', current_revision: { text: 'old', value: { text: 'raw' } } }
  assert.equal(visibleText({ ...item, status: 'deleted' }), '')
  assert.equal(visibleText({ ...item, status: 'invalidated' }), '来源已撤销')
  assert.equal(visibleText({ ...item, current_revision: { ...item.current_revision!, redacted: true } }), '正文已脱敏或不可用')
})
