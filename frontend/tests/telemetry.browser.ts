// Browser checks for the capability center trace and usage quota tabs.
// Loaded through Vite in a real browser on /login: import('/tests/telemetry.browser.ts').
// install() replaces window.fetch with an in-memory API, loads the admin identity
// and routes to /capabilities with the app's own router; no request reaches a backend.
// The caller sets the viewport and runs the exported checks. Never part of the build.

import { router } from '../src/router'
import { loadIdentity } from '../src/api/auth'
import { refreshAlerts } from '../src/api/telemetry'

interface Check { label: string; ok: boolean; detail?: unknown }
type AnyRecord = Record<string, any>

const checks: Check[] = []
const check = (label: string, ok: unknown, detail?: unknown) => { checks.push({ label, ok: !!ok, ...(detail === undefined ? {} : { detail }) }) }
const $ = <T extends Element = HTMLElement>(selector: string) => document.querySelector<T>(selector)
const $$ = <T extends Element = HTMLElement>(selector: string) => [...document.querySelectorAll<T>(selector)]
const text = (node: Element | null | undefined) => (node?.textContent || '').replace(/\s+/g, ' ').trim()
const sleep = (ms: number) => new Promise(resolve => setTimeout(resolve, ms))
async function until<T>(read: () => T, label: string, timeout = 5000): Promise<T> {
  const started = performance.now()
  for (;;) {
    const value = read()
    if (value) return value
    if (performance.now() - started > timeout) throw new Error(`timed out: ${label}`)
    await sleep(30)
  }
}
const settle = () => sleep(120)

// ---------- fixture ----------

const ADMIN = { id: '00000000-0000-4000-8000-000000000001', username: 'admin', role: 'admin', enabled: true, must_change_password: false, created_at: '2026-12-01T00:00:00Z' }
const ZHANG = { ...ADMIN, id: '00000000-0000-4000-8000-000000000002', username: 'zhangwei', role: 'member' }
const LINA = { ...ADMIN, id: '00000000-0000-4000-8000-000000000003', username: 'lina', role: 'member' }
const dateParts = new Intl.DateTimeFormat('en-CA', { timeZone: 'Asia/Shanghai', year: 'numeric', month: '2-digit', day: '2-digit' })
const today = () => dateParts.format(new Date())
const minutesAgo = (minutes: number) => new Date(Date.now() - minutes * 60000).toISOString()

function makeState() {
  const day = today(), month = `${day.slice(0, 8)}01`
  const alert = (id: string, values: AnyRecord) => ({ id, scope: 'account', account_id: ZHANG.id, username: 'zhangwei', period: 'day',
    period_start: day, level: 'alert', limit_tokens: 2_000_000, warn_ratio: 80, used_tokens: 2_100_000,
    triggered_at: minutesAgo(30), acknowledged_by: null, acknowledged_at: null, ...values })
  const run = (id: string, account: AnyRecord, values: AnyRecord = {}) => ({ id, account_id: account.id, username: account.username,
    started_at: minutesAgo(20), kind: 'qa', skill_name: null, model_calls: 3, tool_calls: 0, input_tokens: 1200, output_tokens: 300,
    cost_micro: 4800, currency: 'CNY', duration_ms: 5400, status: 'succeeded', error_code: null, error_message: null, missing_usage: 0, ...values })
  return {
    saveFails: false,
    requests: [] as AnyRecord[],
    unmatched: [] as AnyRecord[],
    quota: { workspace_day: 20_000_000, workspace_month: 400_000_000, account_day: 2_000_000, account_month: 30_000_000, warn_ratio: 80,
      updated_by: 'admin', updated_at: '2026-12-01T02:05:00Z' },
    alerts: [
      alert('a0000000-0000-4000-8000-000000000001', {}),
      alert('a0000000-0000-4000-8000-000000000002', { account_id: LINA.id, username: 'lina', level: 'warn', used_tokens: 1_700_000, triggered_at: minutesAgo(10) }),
      alert('a0000000-0000-4000-8000-000000000003', { period: 'month', period_start: month, limit_tokens: 30_000_000, used_tokens: 31_000_000, triggered_at: minutesAgo(5) }),
    ],
    usage: { date: day,
      day: { start: day, end: day, workspace_tokens: 4_100_000, workspace_missing_usage: 2, accounts: [
        { account_id: ZHANG.id, username: 'zhangwei', tokens: 2_100_000, missing_usage: 0 },
        { account_id: LINA.id, username: 'lina', tokens: 1_700_000, missing_usage: 2 }] },
      month: { start: month, end: day, workspace_tokens: 52_000_000, workspace_missing_usage: 5, accounts: [
        { account_id: ZHANG.id, username: 'zhangwei', tokens: 31_000_000, missing_usage: 0 },
        { account_id: LINA.id, username: 'lina', tokens: 12_000_000, missing_usage: 5 }] } },
    runs: [
      run('b0000000-0000-4000-8000-000000000001', ZHANG, { kind: 'skill', skill_name: '补货终审', model_calls: 4, tool_calls: 2 }),
      run('b0000000-0000-4000-8000-000000000002', LINA, { started_at: minutesAgo(40), status: 'interrupted', duration_ms: 1200, missing_usage: 1, output_tokens: null }),
      run('b0000000-0000-4000-8000-000000000003', ADMIN, { started_at: minutesAgo(60), status: 'running', duration_ms: null }),
      run('b0000000-0000-4000-8000-000000000004', ADMIN, { started_at: minutesAgo(80), status: 'failed',
        error_code: 'plan_invalid', error_message: '本轮任务规划未完成，请重试。', model_calls: 0,
        input_tokens: null, output_tokens: null, cost_micro: null, currency: null }),
    ],
  }
}
let state = makeState()

function spansOf(runId: string) {
  const run = state.runs.find(item => item.id === runId)!
  if (!run.model_calls && !run.tool_calls) return { run_id: runId, items: [] }
  const start = new Date(run.started_at).getTime()
  const at = (ms: number) => new Date(start + ms).toISOString()
  const base = { kind: 'chat', operation: 'chat', method: 'invoke', request_model: 'deepseek-chat', response_model: 'deepseek-chat', tool_name: null,
    input_tokens: 400, output_tokens: 80, cost_micro: 1200, currency: 'CNY', duration_ms: 900, first_token_ms: null, status: 'ok', error_code: null,
    finish_reason: 'stop', background: false }
  return { run_id: runId, items: [
    { ...base, id: 's1', purpose: 'plan', started_at: at(100) },
    { ...base, id: 's2', kind: 'tool', operation: 'execute_tool', purpose: 'skill_act', method: null, request_model: null, response_model: null,
      tool_name: 'erp.stock', input_tokens: null, output_tokens: null, cost_micro: null, currency: null, started_at: at(1200), status: 'error', error_code: 'tool_timeout' },
    { ...base, id: 's3', purpose: 'answer', method: 'stream', first_token_ms: 640, started_at: at(2400) },
    { ...base, id: 's4', purpose: 'memory_extract', background: true, input_tokens: null, started_at: at(5200) },
  ] }
}

function alertsView() {
  return { open: state.alerts.filter(item => !item.acknowledged_at), acknowledged: state.alerts.filter(item => item.acknowledged_at) }
}

function respond(status: number, body: unknown) {
  return new Response(JSON.stringify(body), { status, headers: { 'content-type': 'application/json' } })
}

function route(method: string, url: URL, body: AnyRecord | null): Response {
  const path = url.pathname
  if (path === '/api/v1/health/ready') return respond(200, { status: 'ready', components: {} })
  if (path === '/api/v1/sessions') return respond(200, { items: [], next_cursor: null })
  if (path === '/api/v1/auth/me') return respond(200, { account: ADMIN, expires_at: '2099-01-01T00:00:00Z', csrf_token: 'csrf' })
  if (path === '/api/v1/accounts') return respond(200, { items: [ADMIN, ZHANG, LINA] })
  if (path === '/api/v1/capabilities') return respond(200, { items: [], servers: [] })
  if (path === '/api/v1/telemetry/quota' && method === 'GET') return respond(200, state.quota)
  if (path === '/api/v1/telemetry/quota' && method === 'PUT') {
    if (state.saveFails) return respond(503, { code: 'service_unavailable', message: '服务暂时不可用', request_id: 'x', details: {} })
    state.quota = { ...state.quota, ...body, updated_by: 'admin', updated_at: new Date().toISOString() }
    return respond(200, state.quota)
  }
  if (path === '/api/v1/telemetry/usage') return respond(200, state.usage)
  if (path === '/api/v1/telemetry/alerts') return respond(200, alertsView())
  if (path === '/api/v1/telemetry/alerts/summary') return respond(200, { unread: alertsView().open.length })
  if (path === '/api/v1/telemetry/alerts/ack-all' && method === 'POST') {
    state.alerts.forEach(item => { if (!item.acknowledged_at) Object.assign(item, { acknowledged_by: 'admin', acknowledged_at: new Date().toISOString() }) })
    return respond(200, alertsView())
  }
  const ack = path.match(/^\/api\/v1\/telemetry\/alerts\/([^/]+)\/ack$/)
  if (ack && method === 'POST') {
    const item = state.alerts.find(entry => entry.id === ack[1])
    if (!item) return respond(404, { code: 'alert_not_found', message: '告警不存在', request_id: 'x', details: {} })
    Object.assign(item, { acknowledged_by: 'admin', acknowledged_at: new Date().toISOString() })
    return respond(200, alertsView())
  }
  if (path === '/api/v1/telemetry/runs') {
    const account = url.searchParams.get('account_id')
    const status = url.searchParams.get('status')
    const items = state.runs.filter(item => (!account || item.account_id === account) && (!status || item.status === status))
    return respond(200, { items, next_cursor: null })
  }
  const spans = path.match(/^\/api\/v1\/telemetry\/runs\/([^/]+)\/spans$/)
  if (spans) return respond(200, spansOf(spans[1]))
  state.unmatched.push({ method, path })
  return respond(200, { items: [] })
}

export async function install() {
  const original = window.fetch.bind(window)
  ;(window as AnyRecord).__TM_ORIGINAL_FETCH__ ||= original
  state = makeState()
  ;(window as AnyRecord).__TM_FIXTURE__ = state
  window.fetch = async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = new URL(typeof input === 'string' ? input : input instanceof URL ? input.href : input.url, location.origin)
    if (!url.pathname.startsWith('/api/')) return (window as AnyRecord).__TM_ORIGINAL_FETCH__(input, init)
    const method = (init?.method || 'GET').toUpperCase()
    const body = typeof init?.body === 'string' ? JSON.parse(init.body) : null
    state.requests.push({ method, path: url.pathname, query: Object.fromEntries(url.searchParams), body, csrf: (init?.headers as AnyRecord)?.['X-CSRF-Token'] })
    await sleep(15)
    return route(method, url, body)
  }
  await loadIdentity()
  await router.push('/capabilities')
  await until(() => $('.capability-center .tm-tabs'), 'capability tabs')
  await refreshAlerts()
  return { requests: state.requests.length }
}

async function openTab(name: string) {
  $<HTMLButtonElement>(`#cap-tab-${name}`)!.click()
  await until(() => $(`#cap-panel-${name}`), `panel ${name}`)
  await settle()
}
const keydown = (target: Element, key: string, altKey = false) => target.dispatchEvent(new KeyboardEvent('keydown', { key, altKey, bubbles: true, cancelable: true }))
const filters = () => $$<HTMLButtonElement>('.tm-filters [role=combobox]')
const listFor = (combo: Element) => document.getElementById(combo.getAttribute('aria-controls')!)!
const activeOption = (combo: Element) => document.getElementById(combo.getAttribute('aria-activedescendant')!)
const lastRunsQuery = () => [...state.requests].reverse().find(item => item.path === '/api/v1/telemetry/runs')?.query

// ---------- checks ----------

export async function tabs() {
  checks.length = 0
  await router.replace('/capabilities'); await settle()
  const list = $('.tm-tabs[role=tablist]')
  check('tab list has three tabs in order', $$('.tm-tabs [role=tab]').map(text).map(value => value.replace(/[，\d].*$/, '')).join('|') === '能力|链路追踪|用量额度',
    $$('.tm-tabs [role=tab]').map(text))
  check('tab list is labelled', list?.getAttribute('aria-label') === '能力中心分区')
  const first = $<HTMLButtonElement>('#cap-tab-capabilities')!
  first.focus()
  check('only the selected tab is in the tab order', $$('.tm-tabs [role=tab]').filter(node => node.tabIndex === 0).length === 1 && first.tabIndex === 0)
  keydown(first, 'ArrowRight'); await settle()
  check('ArrowRight selects and focuses the trace tab', $('#cap-tab-trace')?.getAttribute('aria-selected') === 'true' && document.activeElement?.id === 'cap-tab-trace')
  check('the trace choice is kept in ?tab=trace', location.search.includes('tab=trace'), location.search)
  check('the scan button is hidden outside the capability tab', !$('.capability-center .sc-page-head .sc-action'))
  keydown(document.activeElement!, 'End'); await settle()
  check('End selects the quota tab', document.activeElement?.id === 'cap-tab-quota' && location.search.includes('tab=quota'))
  keydown(document.activeElement!, 'ArrowRight'); await settle()
  check('ArrowRight wraps to the capability tab', document.activeElement?.id === 'cap-tab-capabilities' && !location.search.includes('tab='))
  keydown(document.activeElement!, 'ArrowLeft'); await settle()
  check('ArrowLeft wraps to the quota tab', document.activeElement?.id === 'cap-tab-quota')
  keydown(document.activeElement!, 'Home'); await settle()
  check('Home selects the capability tab', document.activeElement?.id === 'cap-tab-capabilities')
  check('each tab controls its panel', $$('.tm-tabs [role=tab]').every(node => node.getAttribute('aria-controls') === node.id.replace('tab', 'panel')))
  return report()
}

export async function badges() {
  checks.length = 0
  await openTab('quota')
  await until(() => $$('.tm-alerts .tm-alert').length, 'alerts')
  const nav = () => $('.main-nav button[aria-label^="能力中心"]')
  check('sidebar dot is shown with the count in its label', !!nav()?.querySelector('.nav-badge-dot') && nav()?.getAttribute('aria-label') === '能力中心，3 条未处理的用量提示', nav()?.getAttribute('aria-label'))
  check('quota tab shows the unread count', text($('#cap-tab-quota .tm-badge')) === '3' && text($('#cap-tab-quota')).includes('3 条未处理'))
  check('alerts show level, title, usage and crossing time', /告警每账户日额度 · zhangwei今日已用 2,100,000 token，额度 2,000,000（105%） · 达到额度于 今天 \d\d:\d\d/.test(text($('.tm-alert'))), text($('.tm-alert')))
  check('month alerts read 本月', $$('.tm-alert').some(node => text(node).includes('每账户月额度 · zhangwei') && text(node).includes('本月已用')))
  const ack = $$<HTMLButtonElement>('.tm-alert .tm-button').find(node => node.getAttribute('aria-label')?.includes('lina'))!
  ack.click()
  await until(() => text($('#cap-tab-quota .tm-badge')) === '2', 'badge 2')
  check('acknowledging one alert lowers the dot and tab counts', nav()?.getAttribute('aria-label') === '能力中心，2 条未处理的用量提示')
  check('focus moves to the alerts heading after acknowledging', document.activeElement?.id === 'tm-alerts-heading')
  check('the acknowledged alert moves to the folded list', text($('.tm-acked summary')) === '已知悉（1）' && text($('.tm-acked')).includes('admin 已知悉'))
  const ackRequest = [...state.requests].reverse().find(item => item.path.endsWith('/ack'))
  check('acknowledge sends the CSRF header', ackRequest?.csrf === 'csrf', ackRequest)
  $$<HTMLButtonElement>('.tm-link').find(node => text(node) === '全部标记为已知悉')!.click()
  await until(() => !$('#cap-tab-quota .tm-badge'), 'badge cleared')
  check('acknowledging all clears the dot and the tab badge', !nav()?.querySelector('.nav-badge-dot') && nav()?.getAttribute('aria-label') === '能力中心')
  check('empty state says every alert is acknowledged', text($('.tm-section .tm-state')).includes('已出现的提示都已知悉'), text($('.tm-section .tm-state')))
  return report()
}

export async function form() {
  checks.length = 0
  await openTab('quota')
  await until(() => $('#tm-account_day'), 'quota form')
  const input = (key: string) => $<HTMLInputElement>(`#tm-${key}`)!
  const type = (key: string, value: string) => { const node = input(key); node.value = value; node.dispatchEvent(new Event('input', { bubbles: true })) }
  const submit = () => $<HTMLButtonElement>('.tm-settings button[type=submit]')!.click()
  check('form shows the saved limits', input('workspace_day').value === '20000000' && input('warn_ratio').value === '80')
  const puts = () => state.requests.filter(item => item.method === 'PUT').length
  type('account_day', '5000'); type('account_month', '4000'); type('warn_ratio', '100')
  submit(); await settle()
  check('month below day is rejected on the month field', text($('#tm-account_month-error')) === '月额度不能小于日额度' && input('account_month').getAttribute('aria-invalid') === 'true')
  check('ratio outside 1-99 is rejected', text($('#tm-warn_ratio-error')) === '预警线请填 1–99 之间的整数')
  check('focus moves to the first invalid field', document.activeElement === input('account_month'))
  check('invalid input sends nothing', puts() === 0)
  type('account_day', '0'); type('account_month', ''); type('warn_ratio', '70')
  submit(); await settle()
  check('zero is rejected as not a positive integer', text($('#tm-account_day-error')) === '请填写正整数，或留空表示不启用')
  state.saveFails = true
  type('account_day', '1,500,000'); type('account_month', '')
  submit()
  await until(() => $('.tm-save-message.is-error'), 'save failure')
  check('a failed save shows an alert and keeps the input', $('.tm-save-message')?.getAttribute('role') === 'alert' && input('account_day').value === '1,500,000' && input('warn_ratio').value === '70',
    text($('.tm-save-message')))
  const sent = [...state.requests].reverse().find(item => item.method === 'PUT')?.body || {}
  check('the failed request carried the parsed values', JSON.stringify(Object.keys(sent).sort().map(key => [key, sent[key]])) ===
    JSON.stringify([['account_day', 1500000], ['account_month', null], ['warn_ratio', 70], ['workspace_day', 20000000], ['workspace_month', 400000000]]), sent)
  state.saveFails = false
  submit()
  await until(() => $('.tm-save-message:not(.is-error)'), 'save success')
  check('a retried save succeeds and shows the saved values', text($('.tm-save-message')) === '已保存，已按新阈值重新判断。' && input('account_day').value === '1500000' && input('account_month').value === '')
  check('focus returns to the save button', document.activeElement === $('.tm-settings button[type=submit]'))
  check('the editor and time are shown', /最后修改：admin · 今天 \d\d:\d\d/.test(text($('#tm-settings-heading')?.parentElement)))
  return report()
}

export async function viewRuns() {
  checks.length = 0
  state.alerts.forEach(item => Object.assign(item, { acknowledged_by: null, acknowledged_at: null }))
  await openTab('capabilities'); await openTab('quota')
  await until(() => $$('.tm-alert').length === 3, 'three alerts')
  const day = today()
  const button = (match: string) => $$('.tm-alert').find(node => text(node).includes(match))!.querySelector<HTMLButtonElement>('.tm-link')!
  button('每账户日额度 · zhangwei').click()
  await until(() => $('#cap-panel-trace .tm-runs, #cap-panel-trace .tm-state'), 'trace panel')
  check('day alert opens the trace tab filtered to the account and today', JSON.stringify(lastRunsQuery()) === JSON.stringify({ from: day, to: day, account_id: ZHANG.id, limit: '50' }), lastRunsQuery())
  check('the filters show the account and today', text(filters()[0]) === '今天' && text(filters()[1]) === ZHANG.username)
  check('focus lands on the trace tab', document.activeElement?.id === 'cap-tab-trace')
  await openTab('quota'); await until(() => $$('.tm-alert').length === 3, 'alerts again')
  button('每账户月额度 · zhangwei').click()
  await until(() => lastRunsQuery()?.from === `${day.slice(0, 8)}01`, 'month query')
  check('month alert filters to this month', JSON.stringify(lastRunsQuery()) === JSON.stringify({ from: `${day.slice(0, 8)}01`, to: day, account_id: ZHANG.id, limit: '50' }), lastRunsQuery())
  check('the range select shows 本月', text(filters()[0]) === '本月')
  await openTab('quota'); await until(() => $('.tm-missing'), 'missing note')
  $('.tm-missing .tm-link')!.click()
  await until(() => lastRunsQuery()?.missing_usage === 'true', 'missing query')
  check('the missing usage link filters to today and missing usage', JSON.stringify(lastRunsQuery()) === JSON.stringify({ from: day, to: day, missing_usage: 'true', limit: '50' }), lastRunsQuery())
  $$<HTMLButtonElement>('.tm-filters .tm-link').find(node => text(node) === '清除筛选')!.click()
  await until(() => !lastRunsQuery()?.missing_usage && !lastRunsQuery()?.account_id, 'cleared')
  check('clearing filters returns to today for all accounts', JSON.stringify(lastRunsQuery()) === JSON.stringify({ from: day, to: day, limit: '50' }))
  await until(() => $('.tm-runs tbody tr'), 'unfiltered rows')
  const rows = $$('.tm-runs tbody tr').map(row => [...row.querySelectorAll('td')].map(text))
  check('runs show the new status names', rows.some(row => row.includes('已中断')) && rows.some(row => row.includes('进行中')), rows.map(row => row[8]))
  check('a running run has no duration', rows.find(row => row.includes('进行中'))?.[7] === '—')
  check('a skill run is labelled with its name', rows.some(row => row[2] === 'Skill · 补货终审'))
  return report()
}

export async function selectMenus() {
  checks.length = 0
  await openTab('trace')
  const [range, account, status] = filters()
  check('all three comboboxes have labels', filters().map(combo => text(document.getElementById(combo.getAttribute('aria-labelledby')!))).join('|') === '时间范围|账户|状态')
  range.focus(); keydown(range, ' '); await settle()
  check('Space opens the range list with the selected option active', range.getAttribute('aria-expanded') === 'true' && listFor(range).role === 'listbox' && activeOption(range)?.getAttribute('aria-selected') === 'true')
  keydown(range, 'End'); await settle()
  check('End previews the month without changing the value', text(activeOption(range)) === '本月' && text(range) === '今天')
  keydown(range, 'Enter'); await settle()
  check('Enter commits month and closes', range.getAttribute('aria-expanded') === 'false' && text(range) === '本月' && lastRunsQuery().from === `${today().slice(0, 8)}01`, lastRunsQuery())
  account.focus(); keydown(account, 'ArrowDown', true); await settle()
  check('Alt+Down opens accounts', account.getAttribute('aria-expanded') === 'true' && text(activeOption(account)) === '全部账户')
  keydown(account, 'End'); keydown(account, 'ArrowUp'); await settle()
  check('Up moves to the previous account', text(activeOption(account)) === ZHANG.username)
  keydown(account, 'Escape'); await settle()
  check('Escape closes without committing and keeps focus', document.activeElement === account && account.getAttribute('aria-expanded') === 'false' && !account.hasAttribute('aria-activedescendant') && !lastRunsQuery().account_id)
  account.click(); await settle()
  listFor(account).querySelectorAll<HTMLElement>('[role=option]')[1].click(); await settle()
  check('clicking an account sends its id', lastRunsQuery().account_id === ADMIN.id && text(account) === ADMIN.username, lastRunsQuery())
  status.focus(); keydown(status, 'Enter'); await settle()
  check('Enter opens the status list', status.getAttribute('aria-expanded') === 'true' && text(activeOption(status)) === '全部状态')
  keydown(status, 'End'); keydown(status, 'Home'); keydown(status, 'ArrowDown'); keydown(status, 'ArrowDown'); await settle()
  check('Home and Down move the active option', text(activeOption(status)) === '出错' && !lastRunsQuery().status)
  keydown(status, 'Enter'); await settle()
  const query = lastRunsQuery()
  check('selecting failed retains month and account', query.status === 'failed' && query.account_id === ADMIN.id && query.from === `${today().slice(0, 8)}01` && query.to === today() && $$('.tm-runs tbody tr').length === 1, query)
  keydown(status, 'Enter'); await settle()
  check('the selected status is marked on reopen', text(listFor(status).querySelector('[role=option][aria-selected=true]')) === '出错')
  const tabAllowed = keydown(status, 'Tab'); await settle()
  check('Tab closes without trapping focus', tabAllowed && status.getAttribute('aria-expanded') === 'false')
  status.click(); await settle()
  $('#tm-runs-heading')!.dispatchEvent(new PointerEvent('pointerdown', { bubbles: true })); await settle()
  check('outside pointer closes the menu', status.getAttribute('aria-expanded') === 'false')
  $('.tm-filters .tm-link')!.click(); await settle()
  check('clear resets all filters and focuses the range', document.activeElement === range && filters().map(text).join('|') === '今天|全部账户|全部状态' && !lastRunsQuery().status && !lastRunsQuery().account_id)
  return report()
}

export async function drawer() {
  checks.length = 0
  await openTab('trace')
  await until(() => $$('.tm-runs [data-open]').length, 'run rows')
  const opener = $$<HTMLButtonElement>('.tm-runs [data-open]')[0]
  opener.focus(); opener.click()
  await until(() => $('.tm-drawer .tm-table tbody tr'), 'drawer rows')
  check('the drawer is a labelled modal dialog', $('.tm-drawer')?.getAttribute('role') === 'dialog' && $('.tm-drawer')?.getAttribute('aria-modal') === 'true' && text($('#tm-drawer-title')).startsWith('Skill · 补货终审'))
  check('focus enters the drawer on the close button', document.activeElement === $('.tm-drawer-close'))
  check('the page behind is inert', document.getElementById('app')?.hasAttribute('inert'))
  const rows = $$('.tm-drawer tbody tr').map(row => [...row.querySelectorAll('td')].map(text))
  check('calls are listed with purpose names and offsets', rows.map(row => row[2]).join('|') === '规划|执行步骤|回答|记忆抽取后台' && rows[0][1] === '+0.1s', rows.map(row => row.slice(0, 3)))
  check('tool calls show no tokens and keep the error code', rows[1][4] === '—' && rows[1][7].includes('tool_timeout'))
  check('streaming calls show the first token time', rows[2][6].includes('首字 0.6 秒'))
  check('a missing provider count reads 未返回', rows[3][4] === '未返回')
  check('the privacy note is shown', text($('.tm-privacy')).includes('不展示 prompt 和模型响应的全文'))
  document.activeElement!.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true, cancelable: true }))
  await settle()
  check('Esc closes the drawer', !$('.tm-drawer'))
  check('focus returns to the opener', document.activeElement === opener, document.activeElement?.outerHTML.slice(0, 120))
  const failed = $$('.tm-runs tbody tr').find(row => text(row.querySelector('.sc-pill')) === '出错')!
  const reason = failed.querySelector('.tm-reason')
  check('failed runs show the stored reason and code', text(reason) === '本轮任务规划未完成，请重试。' && reason?.getAttribute('title') === 'plan_invalid')
  failed.querySelector<HTMLButtonElement>('[data-open]')!.click()
  await until(() => $('.tm-drawer-body .tm-note, .tm-drawer-body table, .tm-drawer-body [role=alert]'), 'failed run drawer loaded')
  check('the drawer shows the failure reason and code', text($('.tm-drawer .tm-reason')).includes('失败原因：本轮任务规划未完成，请重试。') && text($('.tm-drawer .tm-reason code')) === 'plan_invalid')
  check('a run with no calls explains the empty state instead of showing a table', !$('.tm-drawer table') && text($('.tm-drawer-body')).includes('这次运行没有调用记录，可能发生在链路追踪启用之前。'))
  closeDrawer(); await settle()
  return report()
}

// Reopens the drawer so the caller can measure it at the current viewport.
export async function openDrawer() {
  await openTab('trace')
  await until(() => $$('.tm-runs [data-open]').length, 'run rows')
  $$<HTMLButtonElement>('.tm-runs [data-open]')[0].click()
  await until(() => $('.tm-drawer .tm-table tbody tr'), 'drawer rows')
}
export function closeDrawer() { $<HTMLButtonElement>('.tm-drawer-close')?.click() }

export async function layout(arg: { tab: string; drawer?: boolean }) {
  checks.length = 0
  if (arg.drawer) await openDrawer()
  else { await openTab(arg.tab); await settle() }
  const doc = document.documentElement
  const scrollers = new Set($$('.tm-table-wrap, .tm-drawer-body, .tm-tabs'))
  const overflowing = $$('.capability-center *, .tm-drawer *').filter(node => {
    if ([...scrollers].some(scroller => scroller !== node && scroller.contains(node))) return false
    const rect = node.getBoundingClientRect()
    return rect.width > 0 && rect.right > innerWidth + 1
  }).slice(0, 5).map(node => `${node.tagName.toLowerCase()}.${String(node.className).slice(0, 40)} right=${Math.round(node.getBoundingClientRect().right)}`)
  check(`no horizontal page overflow on ${arg.drawer ? 'drawer' : arg.tab} at ${innerWidth}px`, doc.scrollWidth <= doc.clientWidth + 1 && overflowing.length === 0,
    { scrollWidth: doc.scrollWidth, clientWidth: doc.clientWidth, overflowing })
  if (arg.tab === 'trace' && !arg.drawer) {
    for (const combo of filters()) {
      combo.click(); await settle()
      const list = listFor(combo)
      const rect = list.getBoundingClientRect()
      check(`${text(combo)} list fits at ${innerWidth}px`, rect.width > 0 && rect.left >= 0 && rect.right <= doc.clientWidth + 1 &&
        doc.scrollWidth <= doc.clientWidth + 1 && list.scrollWidth <= list.clientWidth + 1 && list.contains(document.elementFromPoint(rect.left + 10, rect.bottom - 10)), rect.toJSON())
      keydown(combo, 'Escape'); await settle()
    }
  }
  if (arg.drawer) {
    const rect = $('.tm-drawer')!.getBoundingClientRect()
    check('the drawer fits the viewport', rect.left >= -1 && rect.right <= innerWidth + 1, { left: rect.left, right: rect.right })
    closeDrawer(); await settle()
  }
  return report()
}

export function fixtureAudit() {
  checks.length = 0
  check('no API request escaped the fixture', state.unmatched.length === 0, state.unmatched)
  check('every write carried the CSRF header', state.requests.filter(item => item.method !== 'GET').every(item => item.csrf === 'csrf'))
  return report({ total: state.requests.length })
}

function report(extra: AnyRecord = {}) {
  return { ok: checks.every(item => item.ok), passed: checks.filter(item => item.ok).length, failed: checks.filter(item => !item.ok), labels: checks.map(item => `${item.ok ? 'ok' : 'FAIL'} ${item.label}`), viewport: innerWidth, ...extra }
}
