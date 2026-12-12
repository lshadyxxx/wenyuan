import assert from 'node:assert/strict'
import { test } from 'node:test'
import {
  alertTitle, beijingDate, formatCost, formatDuration, formatWan, formatWhen, offsetSeconds, parseQuota, percent,
  periodRange, purposeLabel, quotaForm, quotaLevel, rangeDates, RUN_STATUS,
} from './telemetry.ts'

const EMPTY = { workspace_day: '', workspace_month: '', account_day: '', account_month: '', warn_ratio: '80' }

test('ranges use Beijing dates, including the hours when UTC is still the previous day', () => {
  // 2026-12-01 00:30 in Beijing is 2026-11-30 16:30 UTC.
  const now = new Date('2026-11-30T16:30:00Z')
  assert.equal(beijingDate(now), '2026-12-01')
  assert.deepEqual(rangeDates('today', now), { from: '2026-12-01', to: '2026-12-01' })
  assert.deepEqual(rangeDates('7d', now), { from: '2026-11-25', to: '2026-12-01' })
  assert.deepEqual(rangeDates('month', now), { from: '2026-12-01', to: '2026-12-01' })
  assert.deepEqual(rangeDates('month', new Date('2026-12-12T03:00:00Z')), { from: '2026-12-01', to: '2026-12-12' })
  assert.deepEqual(rangeDates('7d', new Date('2026-03-02T03:00:00Z')), { from: '2026-02-24', to: '2026-03-02' })
  assert.equal(periodRange('day'), 'today')
  assert.equal(periodRange('month'), 'month')
})

test('times read as today or month-day in Beijing time', () => {
  const now = new Date('2026-12-09T08:20:00Z')
  assert.equal(formatWhen('2026-12-09T01:12:00Z', now), '今天 09:12')
  assert.equal(formatWhen('2026-12-08T15:59:00Z', now), '12-08 23:59')
  assert.equal(formatWhen('2026-12-08T16:01:00Z', now), '今天 00:01')
  assert.equal(offsetSeconds('2026-12-09T01:12:02.400Z', '2026-12-09T01:12:00Z'), '+2.4s')
})

test('numbers, durations and cost', () => {
  assert.equal(formatWan(9999), '9,999')
  assert.equal(formatWan(15300), '1.5 万')
  assert.equal(formatWan(2_000_000), '200 万')
  assert.equal(formatWan(400_000_000), '4.00 亿')
  assert.equal(formatDuration(1234), '1.2 秒')
  assert.equal(formatDuration(125_000), '2 分 5 秒')
  assert.equal(formatDuration(null), '—')
  assert.equal(formatCost(1_234_000, 'CNY'), '¥1.23')
  assert.equal(formatCost(4800, 'CNY'), '¥0.0048')
  assert.equal(formatCost(0, 'CNY'), '¥0.00')
  assert.equal(formatCost(null, null), '—')
  assert.equal(percent(800, 1000), 80)
  assert.equal(percent(800, null), null)
})

test('status and purpose names', () => {
  assert.equal(RUN_STATUS.running.label, '进行中')
  assert.equal(RUN_STATUS.interrupted.label, '已中断')
  assert.equal(RUN_STATUS.failed.label, '出错')
  assert.equal(purposeLabel('skill_act'), '执行步骤')
  assert.equal(purposeLabel('retrieval_hyde'), '假设文档')
  assert.equal(purposeLabel('something_new'), 'something_new')
})

test('quota levels and alert titles', () => {
  assert.equal(quotaLevel(500, null, 80), 'unset')
  assert.equal(quotaLevel(799, 1000, 80), 'ok')
  assert.equal(quotaLevel(800, 1000, 80), 'warn')
  assert.equal(quotaLevel(1000, 1000, 80), 'alert')
  assert.equal(alertTitle({ scope: 'account', period: 'day', username: 'zhangwei' }), '每账户日额度 · zhangwei')
  assert.equal(alertTitle({ scope: 'workspace', period: 'month', username: null }), '工作空间月额度')
})

test('quota form parsing mirrors the backend rules', () => {
  assert.deepEqual(parseQuota({ ...EMPTY, workspace_day: '20,000,000', account_month: ' 3000 ' }).value, {
    workspace_day: 20_000_000, workspace_month: null, account_day: null, account_month: 3000, warn_ratio: 80 })
  assert.deepEqual(parseQuota({ ...EMPTY, workspace_day: '0' }).errors, { workspace_day: '请填写正整数，或留空表示不启用' })
  assert.deepEqual(parseQuota({ ...EMPTY, account_day: '1.5' }).errors, { account_day: '请填写正整数，或留空表示不启用' })
  assert.deepEqual(parseQuota({ ...EMPTY, account_day: '1000', account_month: '999' }).errors, { account_month: '月额度不能小于日额度' })
  assert.deepEqual(parseQuota({ ...EMPTY, warn_ratio: '100' }).errors, { warn_ratio: '预警线请填 1–99 之间的整数' })
  assert.deepEqual(parseQuota({ ...EMPTY, warn_ratio: '' }).errors, { warn_ratio: '预警线请填 1–99 之间的整数' })
  assert.equal(parseQuota({ ...EMPTY, warn_ratio: '1' }).value?.warn_ratio, 1)
  assert.deepEqual(quotaForm({ workspace_day: 10, workspace_month: null, account_day: null, account_month: 5, warn_ratio: 70 }),
    { workspace_day: '10', workspace_month: '', account_day: '', account_month: '5', warn_ratio: '70' })
})
