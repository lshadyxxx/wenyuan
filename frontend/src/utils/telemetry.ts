// Formatting and mapping for the trace and usage quota tabs. Periods follow Beijing time,
// the same windows the backend uses for usage and quota judgement.

export type RunStatus = 'running' | 'succeeded' | 'failed' | 'cancelled' | 'interrupted'
export type SpanStatus = 'ok' | 'error' | 'cancelled'
export type TraceRange = 'today' | '7d' | 'month'
export type QuotaLevel = 'warn' | 'alert'
export type QuotaFields = { workspace_day: number | null; workspace_month: number | null; account_day: number | null; account_month: number | null; warn_ratio: number }
export type QuotaField = keyof QuotaFields
export type QuotaForm = Record<QuotaField, string>

const ZONE = 'Asia/Shanghai'
const numbers = new Intl.NumberFormat('zh-CN')
const dateParts = new Intl.DateTimeFormat('en-CA', { timeZone: ZONE, year: 'numeric', month: '2-digit', day: '2-digit' })
const clock = new Intl.DateTimeFormat('zh-CN', { timeZone: ZONE, hour: '2-digit', minute: '2-digit', hourCycle: 'h23' })

export const RUN_STATUS: Record<RunStatus, { label: string; tone: string }> = {
  running: { label: '进行中', tone: 'neutral' },
  succeeded: { label: '成功', tone: 'good' },
  failed: { label: '出错', tone: 'danger' },
  cancelled: { label: '已取消', tone: 'neutral' },
  interrupted: { label: '已中断', tone: 'warning' },
}
export const SPAN_STATUS: Record<SpanStatus, { label: string; tone: string }> = {
  ok: { label: '成功', tone: 'good' },
  error: { label: '出错', tone: 'danger' },
  cancelled: { label: '已取消', tone: 'neutral' },
}
export type TraceFilter = { range: TraceRange; account: string; status: string; missing: boolean }
export const DEFAULT_FILTER: TraceFilter = { range: 'today', account: '', status: '', missing: false }
export const RANGE_LABELS: Record<TraceRange, string> = { today: '今天', '7d': '近 7 天', month: '本月' }

// Interface names from the technical design, section 4.
export const PURPOSE_LABELS: Record<string, string> = {
  plan: '规划', repair: '规划修复', rewrite: '改写', compaction: '压缩', answer: '回答', review: '评审', verify: '校验',
  retrieval_analyze: '检索分析', retrieval_hyde: '假设文档', retrieval_refine: '检索细化', retrieval_judge: '检索判断',
  skill_relation: 'Skill 关联判断', skill_intent: 'Skill 意图', skill_consult: 'Skill 咨询', skill_inputs: '参数整理',
  skill_act: '执行步骤', skill_compose: '结果整理', skill_repair: '结果修复', memory_extract: '记忆抽取', unlabeled: '未标注',
}
export function purposeLabel(purpose: string) { return PURPOSE_LABELS[purpose] || purpose }

export function formatNumber(value: number | null | undefined) { return value === null || value === undefined ? '—' : numbers.format(value) }

// Large token counts in 万 / 亿, as on the usage cards.
export function formatWan(value: number) {
  if (value >= 1e8) return `${(value / 1e8).toFixed(2)} 亿`
  if (value >= 1e4) return `${(value / 1e4).toFixed(value >= 1e6 ? 0 : 1)} 万`
  return numbers.format(value)
}

export function percent(used: number, limit: number | null | undefined) { return limit ? Math.round(used / limit * 100) : null }

export function formatDuration(ms: number | null | undefined) {
  if (ms === null || ms === undefined) return '—'
  if (ms >= 60000) return `${Math.floor(ms / 60000)} 分 ${Math.round(ms % 60000 / 1000)} 秒`
  return `${(ms / 1000).toFixed(1)} 秒`
}

export function formatCost(micro: number | null | undefined, currency: string | null | undefined) {
  if (micro === null || micro === undefined) return '—'
  // Single runs usually cost well under one yuan; two decimals would read as ¥0.00.
  const value = micro / 1e6
  return `${currency === 'CNY' || !currency ? '¥' : `${currency} `}${value.toFixed(value > 0 && value < 1 ? 4 : 2)}`
}

export function beijingDate(value: Date) { return dateParts.format(value) }

// "今天 09:12" for today, "12-08 09:12" otherwise, both in Beijing time.
export function formatWhen(value: string | Date, now = new Date()) {
  const date = typeof value === 'string' ? new Date(value) : value
  const day = beijingDate(date)
  const time = clock.format(date)
  return day === beijingDate(now) ? `今天 ${time}` : `${day.slice(5)} ${time}`
}
export function formatClock(value: string | Date) { return clock.format(typeof value === 'string' ? new Date(value) : value) }

export function offsetSeconds(start: string, runStart: string) {
  return `+${Math.max(0, (new Date(start).getTime() - new Date(runStart).getTime()) / 1000).toFixed(1)}s`
}

// Inclusive Beijing dates for the runs query.
export function rangeDates(range: TraceRange, now = new Date()) {
  const to = beijingDate(now)
  if (range === 'today') return { from: to, to }
  if (range === 'month') return { from: `${to.slice(0, 8)}01`, to }
  const [year, month, day] = to.split('-').map(Number)
  return { from: new Date(Date.UTC(year, month - 1, day - 6)).toISOString().slice(0, 10), to }
}
export function periodRange(period: 'day' | 'month'): TraceRange { return period === 'day' ? 'today' : 'month' }

export function quotaLevel(used: number, limit: number | null | undefined, ratio: number): QuotaLevel | 'ok' | 'unset' {
  if (!limit) return 'unset'
  if (used >= limit) return 'alert'
  return used * 100 >= limit * ratio ? 'warn' : 'ok'
}
export const LEVEL_PILL: Record<QuotaLevel | 'ok' | 'unset', { label: string; tone: string }> = {
  alert: { label: '告警', tone: 'danger' }, warn: { label: '预警', tone: 'warning' },
  ok: { label: '正常', tone: 'good' }, unset: { label: '未设置', tone: 'neutral' },
}

export function alertTitle(alert: { scope: string; period: string; username?: string | null }) {
  return `${alert.scope === 'workspace' ? '工作空间' : '每账户'}${alert.period === 'day' ? '日' : '月'}额度${alert.username ? ` · ${alert.username}` : ''}`
}

const LIMIT_FIELDS = ['workspace_day', 'workspace_month', 'account_day', 'account_month'] as const

export function quotaForm(value: QuotaFields): QuotaForm {
  return Object.fromEntries((Object.keys(value) as QuotaField[]).map(key => [key, value[key] === null ? '' : String(value[key])])) as QuotaForm
}

// Client-side check mirroring the backend rules. Thousands separators and spaces are ignored.
export function parseQuota(form: QuotaForm): { value?: QuotaFields; errors: Partial<Record<QuotaField, string>> } {
  const errors: Partial<Record<QuotaField, string>> = {}
  const value = { warn_ratio: 0 } as QuotaFields
  for (const key of LIMIT_FIELDS) {
    const raw = form[key].replace(/[,，\s]/g, '')
    if (raw === '') value[key] = null
    else if (!/^\d+$/.test(raw) || Number(raw) < 1 || !Number.isSafeInteger(Number(raw))) errors[key] = '请填写正整数，或留空表示不启用'
    else value[key] = Number(raw)
  }
  for (const scope of ['workspace', 'account'] as const) {
    const day = value[`${scope}_day`], month = value[`${scope}_month`]
    if (!errors[`${scope}_day`] && !errors[`${scope}_month`] && day && month && month < day) errors[`${scope}_month`] = '月额度不能小于日额度'
  }
  const ratio = form.warn_ratio.trim()
  if (!/^\d+$/.test(ratio) || Number(ratio) < 1 || Number(ratio) > 99) errors.warn_ratio = '预警线请填 1–99 之间的整数'
  else value.warn_ratio = Number(ratio)
  return Object.keys(errors).length ? { errors } : { value, errors }
}
