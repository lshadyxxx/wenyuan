// Phase 1 targeted browser assertions for /services and /capabilities.
// Loaded through Vite in a real browser: import('/tests/servicesCapabilities.browser.ts').
// The caller supplies the isolated /api/ fixture; this module only reads the
// rendered DOM and reports its findings. It is never part of the production build.

interface Check { label: string; ok: boolean; detail?: unknown }
interface AnyRecord { [key: string]: any }

const checks: Check[] = []
function begin() { checks.length = 0 }
function check(label: string, ok: unknown, detail?: unknown) {
  checks.push({ label, ok: !!ok, ...(detail === undefined ? {} : { detail }) })
}
const round = (value: number) => Math.round(value * 10) / 10

function element<T extends Element = HTMLElement>(selector: string): T | null {
  return document.querySelector<T>(selector)
}
function textOf(selector: string) {
  return (element(selector)?.textContent || '').replace(/\s+/g, ' ').trim()
}
function rectOf(node: Element | null) {
  if (!(node instanceof HTMLElement)) return null
  const r = node.getBoundingClientRect()
  return { x: round(r.x), y: round(r.y), width: round(r.width), height: round(r.height), right: round(r.right), bottom: round(r.bottom) }
}
function visible(node: Element | null): node is HTMLElement {
  if (!(node instanceof HTMLElement)) return false
  const style = getComputedStyle(node)
  return node.isConnected && style.display !== 'none' && style.visibility !== 'hidden' && node.getClientRects().length > 0
}
function inViewport(node: Element | null) {
  if (!(node instanceof HTMLElement)) return false
  const r = node.getBoundingClientRect()
  return r.top >= -1 && r.left >= -1 && r.bottom <= innerHeight + 1 && r.right <= innerWidth + 1
}
function describe(node: Element | null) {
  if (!(node instanceof HTMLElement)) return { present: false }
  return {
    present: true,
    tag: node.tagName.toLowerCase(),
    id: node.id || '',
    class: String(node.className || '').slice(0, 180),
    role: node.getAttribute('role') || '',
    ariaLabel: node.getAttribute('aria-label') || '',
    text: (node.textContent || '').replace(/\s+/g, ' ').trim().slice(0, 160),
    visible: visible(node),
    inViewport: inViewport(node),
    connected: node.isConnected,
    rect: rectOf(node),
  }
}
function focusState() {
  const active = document.activeElement
  const dialog = element('.cap-result-dialog')
  return {
    active: describe(active),
    dialogPresent: !!dialog,
    focusInDialog: !!(dialog && active && dialog.contains(active)),
    focusOnBody: active === document.body || active === document.documentElement,
    focusVisible: active instanceof HTMLElement ? active.matches(':focus-visible') : false,
  }
}
function pageOverflow() {
  const doc = document.documentElement
  const body = document.body
  return {
    docScrollWidth: doc.scrollWidth,
    docClientWidth: doc.clientWidth,
    bodyScrollWidth: body.scrollWidth,
    over: doc.scrollWidth > doc.clientWidth + 1,
    innerWidth,
    innerHeight,
  }
}
function waitFor(selector: string, timeout = 8000): Promise<HTMLElement> {
  return new Promise((resolve, reject) => {
    const found = element(selector)
    if (found) return resolve(found as HTMLElement)
    const started = performance.now()
    const timer = setInterval(() => {
      const node = element(selector)
      if (node) { clearInterval(timer); resolve(node as HTMLElement) }
      else if (performance.now() - started > timeout) { clearInterval(timer); reject(new Error('missing element: ' + selector)) }
    }, 50)
  })
}
function report(extra: AnyRecord = {}) {
  return {
    ok: checks.every(item => item.ok),
    checks,
    failed: checks.filter(item => !item.ok),
    viewport: { width: innerWidth, height: innerHeight, dpr: devicePixelRatio },
    path: location.pathname + location.search,
    ...extra,
  }
}
function pillOf(node: Element | null) {
  if (!(node instanceof HTMLElement)) return null
  return {
    text: (node.textContent || '').replace(/\s+/g, ' ').trim(),
    class: String(node.className || ''),
  }
}

// ---------- services ----------

export async function readServices(arg: { expect?: string } = {}) {
  begin()
  await waitFor('.services-page')
  const expect = arg.expect || 'degraded'
  await waitFor(expect === 'loading' ? '.sc-state-loading' : expect === 'unknown' ? '.sc-state-unknown' : '.sc-summary', 12000)
  const groups = [...document.querySelectorAll<HTMLElement>('.sc-group')].map(group => ({
    title: (group.querySelector('h2')?.textContent || '').trim(),
    note: (group.querySelector('.sc-group-head p')?.textContent || '').trim(),
    count: (group.querySelector('.sc-group-head > span')?.textContent || '').trim(),
    rows: [...group.querySelectorAll<HTMLElement>('.sc-service-row')].map(row => ({
      name: (row.querySelector('.sc-service-name')?.textContent || '').trim(),
      message: (row.querySelector('.sc-service-message > p')?.textContent || '').trim(),
      pill: pillOf(row.querySelector(':scope > .sc-pill')),
      engines: [...row.querySelectorAll<HTMLElement>('.sc-engines li')].map(engine => ({
        name: (engine.querySelector('.sc-engine-name')?.textContent || '').trim(),
        pill: pillOf(engine.querySelector('.sc-pill')),
        message: (engine.querySelector('.sc-engine-message')?.textContent || '').trim(),
      })),
    })),
  }))
  const flat = groups.flatMap(group => group.rows)
  const statusMap = Object.fromEntries(flat.map(row => [row.name, row.pill?.text || '']))
  const counts = Object.fromEntries([...document.querySelectorAll<HTMLElement>('.sc-counts > div')].map(item => [
    (item.querySelector('dt')?.textContent || '').trim(),
    Number((item.querySelector('dd')?.textContent || '').trim()),
  ]))
  const summaryPill = pillOf(element('.sc-summary-main .sc-pill'))
  const unknown = {
    present: !!element('.sc-state-unknown'),
    role: element('.sc-state-unknown')?.getAttribute('role') || '',
    text: textOf('.sc-state-unknown'),
    retry: !!element('.sc-state-unknown .sc-action'),
  }
  const loading = { present: !!element('.sc-state-loading'), text: textOf('.sc-state-loading') }
  const wrap = [...document.querySelectorAll<HTMLElement>('.sc-service-message > p, .sc-engine-message')]
    .map(node => ({
      text: (node.textContent || '').trim().slice(0, 60),
      scrollWidth: node.scrollWidth,
      clientWidth: node.clientWidth,
      wrapped: node.scrollWidth <= node.clientWidth + 1,
    }))

  if (expect === 'unknown') {
    check('unknown panel is visible', visible(element('.sc-state-unknown')))
    check('unknown panel has role=alert', unknown.role === 'alert')
    check('unknown text states the state cannot be read', unknown.text.includes('无法读取服务状态'))
    check('unknown text does not claim ready', !unknown.text.includes('基础服务就绪'))
    check('unknown retry action is present', unknown.retry)
    check('no summary is shown as if ready', !element('.sc-summary'))
    check('no status counts are shown', !element('.sc-counts'))
    check('live note reports the failure', textOf('.sc-live-note').includes('读取失败'))
    check('page has no horizontal overflow', !pageOverflow().over, pageOverflow())
    return report({ expect, groups, flat, counts, summaryPill, unknown, loading, wrap })
  }

  if (expect === 'loading') {
    check('loading panel is visible', loading.present)
    check('loading text says the request is pending', loading.text.includes('正在读取服务状态'))
    check('loading does not pre-render a ready summary', !element('.sc-summary'))
    const refresh = element<HTMLButtonElement>('.sc-page-head .sc-action')
    check('refresh button is disabled while loading', !!refresh && refresh.disabled)
    check('live note says refreshing', textOf('.sc-live-note').includes('正在读取服务状态'))
    return report({ expect, groups, flat, counts, summaryPill, unknown, loading, wrap })
  }

  check('service groups are rendered in the expected shape', groups.length === (expect === 'long' ? 3 : 2), groups.map(g => g.title))
  check('infrastructure group title', groups[0]?.title === '基础设施')
  check('capability group title', groups[1]?.title === '解析、索引与问答能力')
  check('infrastructure group lists four components',
    JSON.stringify(groups[0]?.rows.map(row => row.name)) === JSON.stringify(['业务数据库', '任务消息队列', '离线 Worker', '原文对象存储']),
    groups[0]?.rows.map(row => row.name))
  check('capability group lists parsing, indexing, qa',
    JSON.stringify(groups[1]?.rows.map(row => row.name)) === JSON.stringify(['文档解析', '文档索引', '知识问答']),
    groups[1]?.rows.map(row => row.name))
  check('summary pill states the interface status',
    summaryPill?.text === (expect === 'ready' ? '基础服务就绪' : '基础服务降级'), summaryPill)
  check('summary pill uses the matching tone',
    !!summaryPill?.class.includes(expect === 'ready' ? 'ready' : 'degraded'), summaryPill)
  check('summary explains infrastructure does not imply capabilities',
    textOf('.sc-summary-main p').includes('单项“就绪”不代表解析、索引或问答能力已配置或已接入'))
  check('last updated is shown after a successful read', textOf('.sc-live-note').startsWith('最后更新'), textOf('.sc-live-note'))
  check('page has no horizontal overflow', !pageOverflow().over, pageOverflow())
  check('every service message wraps locally', wrap.every(item => item.wrapped), wrap.filter(item => !item.wrapped))

  if (expect === 'degraded') {
    check('database is ready', statusMap['业务数据库'] === '就绪', statusMap['业务数据库'])
    check('broker is ready', statusMap['任务消息队列'] === '就绪', statusMap['任务消息队列'])
    check('worker is unavailable', statusMap['离线 Worker'] === '不可用', statusMap['离线 Worker'])
    check('storage is ready', statusMap['原文对象存储'] === '就绪', statusMap['原文对象存储'])
    check('parsing is ready', statusMap['文档解析'] === '就绪', statusMap['文档解析'])
    check('indexing is not configured', statusMap['文档索引'] === '未配置', statusMap['文档索引'])
    check('qa is not implemented', statusMap['知识问答'] === '未接入', statusMap['知识问答'])
    const parsing = groups[1]?.rows.find(row => row.name === '文档解析')
    check('parsing exposes two engine substatuses', parsing?.engines.length === 2, parsing?.engines)
    check('mineru engine is ready', parsing?.engines[0]?.name === 'MinerU Cloud' && parsing?.engines[0]?.pill?.text === '就绪', parsing?.engines[0])
    check('builtin engine is not configured', parsing?.engines[1]?.name === '内置引擎' && parsing?.engines[1]?.pill?.text === '未配置', parsing?.engines[1])
    check('counts keep ready separate', counts['就绪'] === 4, counts)
    check('counts keep unavailable separate', counts['不可用'] === 1, counts)
    check('counts keep not_configured separate', counts['未配置'] === 1, counts)
    check('counts keep not_implemented separate', counts['未接入'] === 1, counts)
    check('counts total all seven components', Object.values(counts).reduce((sum, value) => sum + value, 0) === 7, counts)
  }

  if (expect === 'ready') {
    check('all seven components are ready', flat.length === 7 && flat.every(row => row.pill?.text === '就绪'), flat.map(row => row.pill))
    check('ready counts stay total seven', counts['就绪'] === 7, counts)
    check('no unavailable component is shown', !counts['不可用'] && !counts['未配置'] && !counts['未接入'], counts)
  }

  if (expect === 'long') {
    check('unknown component gets its own group', groups.length === 3 && groups[2]?.title === '其他组件', groups.map(g => g.title))
    check('unknown component is shown by its key', groups[2]?.rows[0]?.name === 'custom_gateway', groups[2]?.rows[0]?.name)
    check('unknown component keeps its status', groups[2]?.rows[0]?.pill?.text === '未配置', groups[2]?.rows[0]?.pill)
    check('broker long message is preserved in the DOM', (flat.find(row => row.name === '任务消息队列')?.message || '').length > 300)
    check('long messages wrap without page overflow', !pageOverflow().over && wrap.every(item => item.wrapped), {
      overflow: pageOverflow(),
      bad: wrap.filter(item => !item.wrapped),
    })
    check('counts include the extra component', Object.values(counts).reduce((sum, value) => sum + value, 0) === 8, counts)
  }

  return report({ expect, groups, flat, counts, summaryPill, unknown, loading, wrap })
}

export function servicesLoading() {
  return {
    loading: visible(element('.sc-state-loading')),
    text: textOf('.sc-state-loading'),
    live: textOf('.sc-live-note'),
    summary: !!element('.sc-summary'),
    refreshDisabled: !!element<HTMLButtonElement>('.sc-page-head .sc-action')?.disabled,
    requests: (window as unknown as AnyRecord).__SC_FIXTURE__?.counts?.health || 0,
  }
}

// ---------- capabilities ----------

export async function readCapabilities(arg: { expect?: string } = {}) {
  begin()
  await waitFor('.capability-center')
  const expect = arg.expect || 'normal'
  if (expect === 'error') await waitFor('.sc-alert', 12000)
  else if (expect === 'empty') await waitFor('.sc-empty', 12000)
  else await waitFor('.cap-table tbody tr', 12000)
  const rows = [...document.querySelectorAll<HTMLElement>('.cap-table tbody tr')].map(row => ({
    name: (row.querySelector('.cap-name')?.textContent || '').trim(),
    source: (row.querySelector('.cap-source')?.textContent || '').trim(),
    origin: (row.querySelector('.cap-origin')?.textContent || '').trim(),
    description: (row.querySelector('.cap-desc')?.textContent || '').trim(),
    version: (row.querySelector('.cap-version')?.textContent || '').trim(),
    status: pillOf(row.querySelector('.sc-pill')),
    button: {
      text: (row.querySelector('.cap-test-button')?.textContent || '').trim(),
      ariaLabel: row.querySelector('.cap-test-button')?.getAttribute('aria-label') || '',
      disabled: !!row.querySelector<HTMLButtonElement>('.cap-test-button')?.disabled,
    },
  }))
  const tableWrap = element<HTMLElement>('.cap-table-wrap')
  const overflow = pageOverflow()
  const wrapMetrics = tableWrap ? {
    overflowX: getComputedStyle(tableWrap).overflowX,
    scrollWidth: tableWrap.scrollWidth,
    clientWidth: tableWrap.clientWidth,
    localScroll: tableWrap.scrollWidth > tableWrap.clientWidth + 1,
    ariaBusy: tableWrap.getAttribute('aria-busy'),
  } : null
  const cells = [...document.querySelectorAll<HTMLElement>('.cap-origin, .cap-desc, .cap-version, .cap-name')].map(node => ({
    class: String(node.className || ''),
    text: (node.textContent || '').trim().slice(0, 50),
    scrollWidth: node.scrollWidth,
    clientWidth: node.clientWidth,
    wrapped: node.scrollWidth <= node.clientWidth + 1,
  }))
  const state = {
    loading: visible(element('.sc-loading')),
    empty: { present: visible(element('.sc-empty')), text: textOf('.sc-empty') },
    error: { present: visible(element('.sc-alert')), text: textOf('.sc-alert'), role: element('.sc-alert')?.getAttribute('role') || '', retry: textOf('.sc-inline-action') },
    notice: { present: visible(element('.sc-notice')), text: textOf('.sc-notice'), role: element('.sc-notice')?.getAttribute('role') || '' },
    countLabel: textOf('.sc-list-head p'),
    caption: textOf('.cap-table caption'),
  }

  check('page has no horizontal overflow', !overflow.over, overflow)
  if (element('.cap-table-wrap')) {
    check('capability list region is keyboard focusable',
      element('.cap-table-wrap')?.getAttribute('tabindex') === '0' && element('.cap-table-wrap')?.getAttribute('role') === 'region',
      describe(element('.cap-table-wrap')))
  }

  if (expect === 'empty') {
    check('empty state is visible', state.empty.present)
    check('empty state explains the next action', state.empty.text.includes('重新扫描来源'))
    check('empty state is not an error', !state.error.present)
    check('no table is rendered', !element('.cap-table'))
    check('scan button remains enabled', !!element<HTMLButtonElement>('.sc-primary') && !element<HTMLButtonElement>('.sc-primary')!.disabled)
  } else if (expect === 'error') {
    check('error alert is visible with role=alert', state.error.present && state.error.role === 'alert')
    check('error text states the list failed', state.error.text.includes('能力列表暂时不可用'))
    check('retry action reads 重试读取', state.error.retry === '重试读取', state.error.retry)
    check('no table is shown while the initial read failed', !element('.cap-table tbody tr'))
    check('error is not also announced as a success notice', !state.notice.present)
  } else {
    check('the number of rows matches the fixture', rows.length === (expect === 'long' ? 3 : expect === 'scan-n' ? 5 : expect === 'test-fail' ? 5 : 4), rows.length)
    check('all rows are registered', rows.every(row => row.status?.text === '已注册'), rows.map(row => row.status))
    check('every test button has an accessible name', rows.every(row => row.button.ariaLabel.startsWith('执行测试：')), rows.map(row => row.button.ariaLabel))
    check('every origin path is present in full', rows.every(row => row.origin.length > 0))
    check('caption repeats the visible item count', state.caption.includes(String(rows.length)), state.caption)
    if (expect !== 'long') {
      check('list count label matches rows', state.countLabel.startsWith(String(rows.length) + ' 项'), state.countLabel)
      check('all cell text wraps locally', cells.every(cell => cell.wrapped), cells.filter(cell => !cell.wrapped))
    }
    if (expect === 'normal') {
      check('source labels map mcp', rows[0]?.source === 'MCP 工具', rows[0]?.source)
      check('source labels map skill', rows[1]?.source === 'Skill 能力', rows[1]?.source)
      check('full origin path is not abbreviated', rows[1]?.origin === 'skills/refund/policy.skill.yaml', rows[1]?.origin)
      check('version is shown verbatim', rows[0]?.version === '1.4.2', rows[0]?.version)
      check('description is shown', rows[0]?.description.startsWith('查询商品可用库存'))
      check('no success notice during a plain read', !state.notice.present)
      check('no error during a plain read', !state.error.present)
      check('table wrapper can scroll locally when narrow', wrapMetrics?.overflowX === 'auto', wrapMetrics)
    }
    if (expect === 'long') {
      check('long name is preserved', (rows[0]?.name.length || 0) > 20, rows[0]?.name.length)
      check('long origin path is preserved', rows[0]?.origin.length > 150, rows[0]?.origin.length)
      check('long version is preserved', rows[0]?.version.length > 80, rows[0]?.version.length)
      check('long description is preserved', rows[0]?.description.endsWith('END'), rows[0]?.description.slice(-20))
      check('long cells wrap without horizontal overflow', cells.filter(cell => cell.class.includes('cap-origin') || cell.class.includes('cap-desc') || cell.class.includes('cap-numeric')).every(cell => cell.wrapped), cells.filter(cell => !cell.wrapped))
      check('page still has no horizontal overflow', !pageOverflow().over, pageOverflow())
    }
    if (expect === 'scan-n') {
      check('scan success notice is green-tinted status text', state.notice.present && state.notice.role === 'status')
      check('scan success reports the scanned count', state.notice.text.includes('更新了 1 个能力'), state.notice.text)
      check('scan success reports the refreshed list size', state.notice.text.includes('当前列表 5 项'), state.notice.text)
      check('scanned entry appears after refresh', rows.some(row => row.name === '汇率换算'), rows.map(row => row.name))
      check('scan success is not shown as an error', !state.error.present)
    }
    if (expect === 'scan-zero') {
      check('zero-result scan is a success notice, not an error', state.notice.present && !state.error.present)
      check('zero-result scan says nothing new was found', state.notice.text.includes('未发现新的或变更的能力'), state.notice.text)
      check('zero-result scan keeps the existing four rows', rows.length === 4 && state.notice.text.includes('当前列表 4 项'), state.notice.text)
    }
    if (expect === 'scan-fail') {
      check('scan failure is an alert', state.error.present && state.error.role === 'alert')
      check('scan failure text identifies the scan', state.error.text.includes('扫描来源失败'), state.error.text)
      check('scan failure offers a scan retry', state.error.retry === '重试扫描', state.error.retry)
      check('scan failure keeps the existing rows', rows.length === 4, rows.length)
      check('scan failure is not announced as a success notice', !state.notice.present)
    }
    if (expect === 'test-fail') {
      check('test failure is an alert', state.error.present && state.error.role === 'alert')
      check('test failure text identifies the test', state.error.text.includes('测试执行失败'), state.error.text)
      check('test failure keeps the list', rows.length === 5, rows.length)
      check('test failure leaves no busy button', rows.every(row => !row.button.disabled), rows.map(row => row.button.disabled))
      check('test failure does not open a result dialog', !element('.cap-result-dialog'))
    }
  }

  return report({ expect, rows, state, wrapMetrics, cells, overflow })
}

export async function scanState() {
  return {
    notice: textOf('.sc-notice'),
    error: textOf('.sc-alert'),
    rows: document.querySelectorAll('.cap-table tbody tr').length,
    busy: textOf('.sc-primary'),
    scanDisabled: !!element<HTMLButtonElement>('.sc-primary')?.disabled,
  }
}

export function stickyActionState() {
  const button = element<HTMLElement>('.cap-test-button')
  const wrap = element<HTMLElement>('.cap-table-wrap')
  const cell = button?.closest('td')
  return {
    button: describe(button),
    visible: visible(button),
    inViewport: inViewport(button),
    wrapScrollLeft: wrap?.scrollLeft ?? null,
    wrapScrollWidth: wrap?.scrollWidth ?? null,
    wrapClientWidth: wrap?.clientWidth ?? null,
    position: cell ? getComputedStyle(cell).position : null,
  }
}

// ---------- dialog ----------

export async function dialogState(arg: { kind?: string; label?: string } = {}) {
  begin()
  await waitFor('.cap-result-dialog', 12000)
  const dialog = element<HTMLElement>('.cap-result-dialog')
  const overlay = element<HTMLElement>('.cap-result-overlay')
  const labelledby = dialog?.getAttribute('aria-labelledby') || ''
  const heading = labelledby ? document.getElementById(labelledby) : null
  const meta = [...(dialog?.querySelectorAll<HTMLElement>('.cap-result-meta > div') || [])].map(item => ({
    label: (item.querySelector('span')?.textContent || '').trim(),
    value: (item.querySelector('strong, .sc-pill')?.textContent || '').replace(/\s+/g, ' ').trim(),
  }))
  const focus = focusState()
  const body = dialog ? dialog.querySelector<HTMLElement>('.cap-result-body') : null
  const r = dialog ? dialog.getBoundingClientRect() : null
  const kindPill = pillOf(dialog?.querySelector('.cap-result-meta .sc-pill') || null)
  const note = dialog?.querySelector('.sc-result-note')
  const payload = dialog?.querySelector('.cap-payload pre')

  check('dialog exists with role=dialog', dialog?.getAttribute('role') === 'dialog', dialog?.getAttribute('role'))
  check('dialog is modal', dialog?.getAttribute('aria-modal') === 'true', dialog?.getAttribute('aria-modal'))
  check('dialog has an aria-labelledby target', !!heading, labelledby)
  check('dialog accessible name is the result heading', (heading?.textContent || '').includes('测试结果'), heading?.textContent)
  check('page background is inert while the dialog is open', document.querySelector('#app')?.hasAttribute('inert'), document.querySelector('#app')?.hasAttribute('inert'))
  check('dialog overlay uses the page-owned class', !!overlay, describe(overlay))
  check('dialog overlay centers the panel', !!overlay && getComputedStyle(overlay).justifyContent === 'center', overlay ? getComputedStyle(overlay).justifyContent : '')
  check('initial focus is inside the dialog', focus.focusInDialog, focus.active)
  check('initial focus is the close button', String(focus.active.class || '').includes('cap-dialog-close'), focus.active)
  check('initial focus is visible and in the viewport', !!focus.active.visible && !!focus.active.inViewport, focus.active)
  check('dialog is fully inside the viewport', !!r && r.left >= -1 && r.top >= -1 && r.right <= innerWidth + 1 && r.bottom <= innerHeight + 1, r ? { left: r.left, top: r.top, right: r.right, bottom: r.bottom } : null)
  check('dialog body can scroll locally', !!body && getComputedStyle(body).overflowY === 'auto', body ? getComputedStyle(body).overflowY : '')
  check('dialog body is a named keyboard scroll region', !!body && body.getAttribute('role') === 'region' && !!body.getAttribute('aria-label') && body.tabIndex === 0, body ? { role: body.getAttribute('role'), ariaLabel: body.getAttribute('aria-label'), tabIndex: body.tabIndex } : null)
  if (payload) check('payload is a named keyboard scroll region', payload.getAttribute('role') === 'region' && !!payload.getAttribute('aria-label') && (payload as HTMLElement).tabIndex === 0, { role: payload.getAttribute('role'), ariaLabel: payload.getAttribute('aria-label'), tabIndex: (payload as HTMLElement).tabIndex })
  check('dialog did not create page horizontal overflow', !pageOverflow().over, pageOverflow())
  check('metadata has four fields', meta.length === 4, meta)
  check('metadata labels are source/version/status/result type',
    JSON.stringify(meta.map(item => item.label)) === JSON.stringify(['来源', '版本', '状态', '结果类型']), meta.map(item => item.label))
  check('result kind shows the mapped label', !!arg.label && kindPill?.text === arg.label, { expected: arg.label, actual: kindPill })
  check('result kind uses its semantic tone', !!arg.kind && !!kindPill?.class.includes(arg.kind), { expected: arg.kind, actual: kindPill?.class })
  if (arg.kind === 'mock') {
    check('mock result shows a payload', !!payload && (payload.textContent || '').length > 20, payload?.textContent?.slice(0, 80))
    check('mock note says the payload is simulated', (note?.textContent || '').includes('不代表任何真实订单、库存或业务结果'), note?.textContent)
  }
  if (arg.kind === 'warning') {
    check('gap note says there is no executable result', (note?.textContent || '').includes('没有返回可执行的业务结果'), note?.textContent)
    check('gap result has no fake payload', !payload)
  }
  if (arg.kind === 'danger') {
    check('error note says no business result was produced', (note?.textContent || '').includes('未产生业务结果'), note?.textContent)
    check('error payload preserves the error message', (payload?.textContent || '').includes('upstream_timeout'), payload?.textContent)
  }
  return report({ focus, meta, kindPill, overlay: describe(overlay), dialog: describe(dialog), bodyScroll: body ? { scrollHeight: body.scrollHeight, clientHeight: body.clientHeight, overflowY: getComputedStyle(body).overflowY } : null })
}

export function activeState() {
  return focusState()
}

export function scrollRegionState() {
  const body = element<HTMLElement>('.cap-result-body')
  const payload = element<HTMLElement>('.cap-payload pre')
  const note = element<HTMLElement>('.sc-result-note')
  const metrics = (node: HTMLElement | null) => node ? {
    role: node.getAttribute('role') || '',
    ariaLabel: node.getAttribute('aria-label') || '',
    tabIndex: node.tabIndex,
    scrollTop: node.scrollTop,
    scrollHeight: node.scrollHeight,
    clientHeight: node.clientHeight,
    overflow: node.scrollHeight > node.clientHeight + 1,
    rect: rectOf(node),
    focused: document.activeElement === node,
  } : null
  const bodyRect = body?.getBoundingClientRect()
  const noteRect = note?.getBoundingClientRect()
  return {
    body: metrics(body),
    payload: metrics(payload),
    payloadTextLength: (payload?.textContent || '').length,
    noteVisibleAtBodyEnd: !!(bodyRect && noteRect && noteRect.top >= bodyRect.top - 1 && noteRect.bottom <= bodyRect.bottom + 1),
  }
}

export function vanishOpener() {
  const button = document.querySelector('.cap-table tbody tr .cap-test-button')
  const row = button?.closest('tr')
  if (!row) return { removed: false }
  const description = describe(button)
  row.remove()
  return { removed: true, opener: description, stillConnected: button?.isConnected || false }
}

export function closedState() {
  return {
    dialog: !!element('.cap-result-dialog'),
    overlay: !!element('.cap-result-overlay'),
    appInert: document.querySelector('#app')?.hasAttribute('inert') || false,
    focus: focusState(),
    path: location.pathname + location.search,
  }
}

export function lateState() {
  const fixture = (window as unknown as AnyRecord).__SC_FIXTURE__
  return {
    path: location.pathname + location.search,
    capabilityRoot: !!element('.capability-center'),
    servicesRoot: !!element('.services-page'),
    dialog: !!element('.cap-result-dialog'),
    overlay: !!element('.cap-result-overlay'),
    focus: focusState(),
    requestTail: (fixture?.requests || []).slice(-6),
    testPosts: (fixture?.requests || []).filter((item: AnyRecord) => /\/test$/.test(item.path) && item.method === 'POST').length,
    unmatched: (fixture?.unmatched || []).slice(),
    errors: (fixture?.errors || []).slice(),
  }
}

export function focusSnapshot() {
  return JSON.stringify(focusState().active)
}

// ---------- audit ----------

function parseRgb(value: string) {
  const match = String(value).match(/rgba?\(([^)]+)\)/)
  if (!match) return null
  const parts = match[1].split(',').map(Number)
  return { r: parts[0], g: parts[1], b: parts[2], a: parts.length > 3 ? parts[3] : 1 }
}
function luminance(color: { r: number; g: number; b: number }) {
  const channel = (value: number) => { const v = value / 255; return v <= 0.04045 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4 }
  return 0.2126 * channel(color.r) + 0.7152 * channel(color.g) + 0.0722 * channel(color.b)
}
function effectiveBackground(node: HTMLElement) {
  let current: HTMLElement | null = node
  while (current) {
    const color = parseRgb(getComputedStyle(current).backgroundColor)
    if (color && color.a > 0.05) return color
    current = current.parentElement
  }
  return { r: 255, g: 255, b: 255, a: 1 }
}
function contrastOf(node: HTMLElement) {
  const style = getComputedStyle(node)
  const fg = parseRgb(style.color)
  const bg = effectiveBackground(node)
  if (!fg) return null
  const la = luminance(fg), lb = luminance(bg)
  return Number(((Math.max(la, lb) + 0.05) / (Math.min(la, lb) + 0.05)).toFixed(2))
}

export function contrastAudit(selectors: string[]) {
  begin()
  const rows = selectors.map(selector => {
    const node = element<HTMLElement>(selector)
    if (!visible(node)) return { selector, missing: true }
    const style = getComputedStyle(node)
    return {
      selector,
      text: (node.textContent || '').replace(/\s+/g, ' ').trim().slice(0, 60),
      color: style.color,
      background: `rgba(${Object.values(effectiveBackground(node)).join(',')})`,
      fontSize: style.fontSize,
      fontWeight: style.fontWeight,
      ratio: contrastOf(node),
    }
  })
  const visibleRows = rows.filter(row => !row.missing)
  check('all audited text is visible', visibleRows.length === rows.length, rows.filter(row => row.missing))
  check('all audited text reaches 4.5:1 contrast', visibleRows.every(row => (row.ratio || 0) >= 4.5), visibleRows.filter(row => (row.ratio || 0) < 4.5))
  return report({ rows })
}

export function layoutAudit(arg: { primary: string; table?: boolean; longSelectors?: string[] }) {
  begin()
  const primary = element<HTMLElement>(arg.primary)
  const before = rectOf(primary)
  let reach = null
  if (primary) {
    primary.scrollIntoView({ block: 'center', inline: 'nearest' })
    const after = primary.getBoundingClientRect()
    reach = { rect: rectOf(primary), within: after.left >= -1 && after.top >= -1 && after.right <= innerWidth + 1 && after.bottom <= innerHeight + 1 }
  }
  const wrap = element<HTMLElement>('.cap-table-wrap')
  const longNodes = (arg.longSelectors || []).map(selector => {
    const node = element<HTMLElement>(selector)
    return node ? { selector, scrollWidth: node.scrollWidth, clientWidth: node.clientWidth, wrapped: node.scrollWidth <= node.clientWidth + 1 } : { selector, missing: true }
  })
  const overflow = pageOverflow()
  check('primary action exists', !!primary, arg.primary)
  check('primary action is reachable without page clipping', !!reach && reach.within, reach)
  check('page has no horizontal overflow', !overflow.over, overflow)
  if (arg.table) {
    check('table keeps its own horizontal scroll container', !!wrap && getComputedStyle(wrap).overflowX === 'auto', wrap ? { overflowX: getComputedStyle(wrap).overflowX, scrollWidth: wrap.scrollWidth, clientWidth: wrap.clientWidth } : null)
  }
  check('long values wrap locally', longNodes.every(node => node.missing || node.wrapped), longNodes.filter(node => !node.missing && !node.wrapped))
  return report({ primary: before, reach, wrap: wrap ? { scrollWidth: wrap.scrollWidth, clientWidth: wrap.clientWidth, overflowX: getComputedStyle(wrap).overflowX } : null, longNodes, overflow })
}

export function fixtureAudit() {
  begin()
  const fixture = (window as unknown as AnyRecord).__SC_FIXTURE__
  const requests = (fixture?.requests || []) as AnyRecord[]
  const summary: Record<string, number> = {}
  for (const request of requests) summary[request.method + ' ' + request.path] = (summary[request.method + ' ' + request.path] || 0) + 1
  check('fixture saw at least one auth identity read', requests.some(item => item.path === '/api/v1/auth/me'))
  check('no API request escaped the fixture', (fixture?.unmatched || []).length === 0, fixture?.unmatched)
  check('no page errors were recorded', (fixture?.errors || []).length === 0, fixture?.errors)
  return report({ summary, total: requests.length, unmatched: fixture?.unmatched || [], errors: fixture?.errors || [] })
}
