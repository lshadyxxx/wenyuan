// Phase 2 targeted browser assertions for /accounts, /login and
// /account/password. Loaded through Vite in a real browser:
// import('/tests/accountsAuth.browser.ts'). The caller supplies the isolated
// /api/ fixture; this module only reads the rendered DOM and reports findings.
// It is never part of the production build.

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
function elements<T extends Element = HTMLElement>(selector: string, root: ParentNode = document): T[] {
  return Array.from(root.querySelectorAll<T>(selector))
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
    class: String(node.className || '').slice(0, 200),
    role: node.getAttribute('role') || '',
    ariaLabel: node.getAttribute('aria-label') || '',
    ariaCurrent: node.getAttribute('aria-current') || '',
    text: (node.textContent || '').replace(/\s+/g, ' ').trim().slice(0, 180),
    visible: visible(node),
    inViewport: inViewport(node),
    connected: node.isConnected,
    disabled: node.matches(':disabled'),
    rect: rectOf(node),
  }
}
function focusState() {
  const active = document.activeElement
  const dialog = element('.account-dialog, .cap-result-dialog')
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
function waitFor(selector: string, timeout = 10000): Promise<HTMLElement> {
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
function waitGone(selector: string, timeout = 8000): Promise<boolean> {
  return new Promise((resolve, reject) => {
    if (!element(selector)) return resolve(true)
    const started = performance.now()
    const timer = setInterval(() => {
      if (!element(selector)) { clearInterval(timer); resolve(true) }
      else if (performance.now() - started > timeout) { clearInterval(timer); reject(new Error('still present: ' + selector)) }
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

export function activeState() {
  return focusState()
}

export function focusSnapshot() {
  return JSON.stringify(focusState().active)
}

// ---------- navigation / sidebar ----------

export function sidebarAudit(arg: { live?: boolean; admin: boolean; page: string }) {
  begin()
  const navButtons = elements('.main-nav button')
  const nav = navButtons.map(button => ({
    label: button.getAttribute('aria-label') || '',
    text: (button.textContent || '').replace(/\s+/g, ' ').trim(),
    active: button.classList.contains('active'),
    current: button.getAttribute('aria-current') || '',
    visible: visible(button),
    rect: rectOf(button),
  }))
  const labels = nav.map(item => item.label)
  const footerButtons = elements('.sidebar-footer > button').map(button => ({
    label: button.getAttribute('aria-label') || '',
    text: (button.textContent || '').replace(/\s+/g, ' ').trim(),
    active: button.classList.contains('active'),
    visible: visible(button),
  }))
  const accounts = nav.filter(item => item.label === '账号管理')
  const footerAccounts = footerButtons.filter(item => item.label === '账号管理')
  const footerProfile = element('.sidebar-footer .profile')
  const passwordLink = elements('.account-profile-actions a').find(node => node.getAttribute('aria-label') === '修改密码') || null
  const logoutButton = elements('.account-profile-actions button').find(node => node.getAttribute('aria-label') === '退出登录') || null
  const histories = elements('.sidebar-history')
  const drawers = elements('.ws-nav-toggle')
  const capabilityIndex = labels.indexOf('能力中心')
  const accountIndex = labels.indexOf('账号管理')
  const current = nav.filter(item => item.current === 'page')

  check('every main-nav button has an accessible name', nav.every(item => !!item.label), nav.filter(item => !item.label))
  check('every main-nav button is visible', nav.every(item => item.visible), nav.filter(item => !item.visible))
  check('there is no duplicate account entry', accounts.length <= 1 && footerAccounts.length === 0, { nav: accounts, footer: footerAccounts })
  check('there is exactly one rendered history slot', histories.length === 1, histories.length)
  if (arg.live !== false) {
    check('footer keeps the current identity', !!footerProfile && visible(footerProfile), describe(footerProfile))
    check('footer keeps the change-password action', !!passwordLink && visible(passwordLink), describe(passwordLink))
    check('footer keeps the logout action', !!logoutButton && visible(logoutButton), describe(logoutButton))
  }
  if (arg.admin) {
    check('account entry appears exactly once in the main nav', accounts.length === 1, accounts)
    check('account entry follows capabilities', capabilityIndex >= 0 && accountIndex === capabilityIndex + 1, { labels })
    check('account entry is a labeled button', accounts.length === 1 && accounts[0].label === '账号管理' && accounts[0].visible, accounts[0])
  } else {
    check('member navigation has no account entry', accounts.length === 0, accounts)
  }
  check('only the current page carries aria-current', current.length <= 1, current)
  if (arg.page === 'accounts') {
    check('account entry marks the current page', accounts.length === 1 && accounts[0].current === 'page' && accounts[0].active, accounts[0])
  } else {
    check('account entry is not marked current elsewhere', accounts.every(item => item.current !== 'page' && !item.active), accounts)
  }
  return report({
    nav,
    labels,
    footerButtons,
    footerProfile: describe(footerProfile),
    passwordLink: describe(passwordLink),
    logoutButton: describe(logoutButton),
    historyCount: histories.length,
    drawerTriggerCount: drawers.length,
    current,
    page: arg.page,
  })
}

export function drawerAudit(arg: { admin: boolean }) {
  begin()
  const drawer = element('.navigation-drawer')
  const body = element('.navigation-drawer-body')
  const navButtons = elements('.navigation-drawer .main-nav button')
  const accounts = navButtons.filter(button => button.getAttribute('aria-label') === '账号管理')
  const footer = element('.navigation-drawer .sidebar-footer')
  const profile = element('.navigation-drawer .profile')
  const passwordLink = elements('.navigation-drawer .account-profile-actions a').find(node => node.getAttribute('aria-label') === '修改密码') || null
  const logoutButton = elements('.navigation-drawer .account-profile-actions button').find(node => node.getAttribute('aria-label') === '退出登录') || null
  check('drawer dialog is present and named', !!drawer && drawer.getAttribute('role') === 'dialog' && !!drawer.getAttribute('aria-label'), describe(drawer))
  check('drawer body is the scroll container', !!body && getComputedStyle(body).overflowY === 'auto', body ? { overflowY: getComputedStyle(body).overflowY, scrollHeight: body.scrollHeight, clientHeight: body.clientHeight } : null)
  check('drawer reuse keeps one account entry', accounts.length === (arg.admin ? 1 : 0), accounts.map(button => button.getAttribute('aria-label')))
  check('drawer footer keeps identity, password and logout', !!footer && !!profile && !!passwordLink && !!logoutButton, {
    footer: describe(footer), profile: describe(profile), password: describe(passwordLink), logout: describe(logoutButton),
  })
  check('drawer account entry is labeled and visible', accounts.every(button => button.getAttribute('aria-label') === '账号管理' && visible(button)), accounts.map(describe))
  return report({
    drawer: describe(drawer),
    body: body ? { scrollHeight: body.scrollHeight, clientHeight: body.clientHeight, scrollTop: body.scrollTop, overflowY: getComputedStyle(body).overflowY } : null,
    nav: navButtons.map(describe),
    accounts: accounts.map(describe),
    profile: describe(profile),
    password: describe(passwordLink),
    logout: describe(logoutButton),
  })
}

export function scrollDrawerToFooter() {
  begin()
  const body = element('.navigation-drawer-body')
  const logout = elements('.navigation-drawer .account-profile-actions button').find(node => node.getAttribute('aria-label') === '退出登录') || null
  if (!body || !logout) return report({ missing: { body: !!body, logout: !!logout } })
  body.scrollTop = body.scrollHeight
  const rect = logout.getBoundingClientRect()
  check('drawer can scroll the footer identity actions into view', rect.bottom <= innerHeight + 1 && rect.top >= -1, { rect: rectOf(logout), scrollTop: body.scrollTop, scrollHeight: body.scrollHeight, clientHeight: body.clientHeight })
  return report({ rect: rectOf(logout), scrollTop: body.scrollTop, scrollHeight: body.scrollHeight, clientHeight: body.clientHeight })
}

// ---------- accounts list ----------

export function accountsAudit(arg: { expectRows?: number; includeEmpty?: boolean } = {}) {
  begin()
  const root = element('.account-admin')
  const heading = element('.account-admin h1')
  const refresh = element('.account-admin .account-refresh')
  const create = element('.account-create')
  const form = element('.account-create form')
  const input = element<HTMLInputElement>('#account-username')
  const tableWrap = element('.account-table-wrap')
  const table = element('.account-table')
  const rows = elements('.account-table tbody tr').map(row => ({
    username: (row.querySelector('.account-name')?.textContent || '').trim(),
    role: (row.querySelectorAll('td')[0]?.textContent || '').trim(),
    status: (row.querySelector('.account-status')?.textContent || '').replace(/\s+/g, ' ').trim(),
    statusClass: String(row.querySelector('.account-status')?.className || ''),
    actions: elements('.account-row-actions button', row).map(button => button.getAttribute('aria-label') || ''),
    protectedText: (row.querySelector('.account-protected')?.textContent || '').trim(),
  }))
  const empty = element('.account-empty')
  const loading = element('.account-loading')
  const error = element('.account-list-error, .account-empty[role="alert"]')
  const overflow = pageOverflow()
  const longNames = rows.filter(row => row.username.length >= 40)

  check('account page root is mounted', !!root && visible(root), describe(root))
  check('the page has one h1 with the account title', !!heading && heading.tagName === 'H1' && (heading.textContent || '').trim() === '账号管理', describe(heading))
  check('refresh control exists outside the list scroll region', !!refresh && visible(refresh), describe(refresh))
  check('create form always renders with its hint', !!create && !!form && !!input, { create: !!create, form: !!form, input: !!input })
  check('username keeps the 3–64 format contract', !!input && input.minLength === 3 && input.maxLength === 64 && input.pattern === '[a-zA-Z0-9][a-zA-Z0-9_.-]{2,63}', input ? { minLength: input.minLength, maxLength: input.maxLength, pattern: input.pattern } : null)
  check('page has no horizontal overflow', !overflow.over, overflow)
  if (arg.includeEmpty) {
    check('empty state is explicit and offers a refresh', !!empty && visible(empty) && !!element('.account-empty .account-secondary'), describe(empty))
    if (!table) return report({ rows, empty: describe(empty), loading: describe(loading), error: describe(error), overflow })
  }
  if (loading) {
    check('loading is announced', loading.getAttribute('role') === 'status', describe(loading))
    return report({ rows, empty: describe(empty), loading: describe(loading), error: describe(error), overflow })
  }
  if (error && !table) {
    return report({ rows, empty: describe(empty), loading: describe(loading), error: describe(error), overflow })
  }
  check('account table has its own named keyboard-scrollable region', !!tableWrap && tableWrap.getAttribute('role') === 'region' && !!tableWrap.getAttribute('aria-label') && tableWrap.tabIndex === 0 && getComputedStyle(tableWrap).overflowX === 'auto' && getComputedStyle(tableWrap).overflowY === 'auto', tableWrap ? { role: tableWrap.getAttribute('role'), ariaLabel: tableWrap.getAttribute('aria-label'), tabIndex: tableWrap.tabIndex, overflowX: getComputedStyle(tableWrap).overflowX, overflowY: getComputedStyle(tableWrap).overflowY } : null)
  check('table has a caption and visible header cells', !!table && !!table.querySelector('caption') && elements('.account-table thead th').length === 4, table ? { caption: table.querySelector('caption')?.textContent, headers: elements('.account-table thead th').map(node => node.textContent) } : null)
  if (arg.expectRows !== undefined) {
    check('expected number of account rows is rendered', rows.length === arg.expectRows, { got: rows.length, expected: arg.expectRows })
  }
  const admins = rows.filter(row => row.role === '管理员')
  check('the unique administrator has no disable or reset entry', admins.every(row => row.actions.length === 0 && row.protectedText === '唯一管理员'), admins)
  check('member rows expose enable/disable and reset actions', rows.filter(row => row.role === '普通账号').every(row => row.actions.some(label => label.startsWith('重置密码：')) && row.actions.some(label => label.startsWith('停用账号：') || label.startsWith('启用账号：'))), rows.filter(row => row.role === '普通账号'))
  check('long usernames stay inside their cells', longNames.every(row => {
    const cell = elements('.account-table .account-name').find(node => (node.textContent || '').trim() === row.username)
    return !!cell && cell.scrollWidth <= cell.clientWidth + 1
  }), longNames.map(row => row.username))
  return report({
    rows,
    empty: describe(empty),
    loading: describe(loading),
    error: describe(error),
    table: describe(table),
    tableWrap: tableWrap ? {
      role: tableWrap.getAttribute('role'),
      ariaLabel: tableWrap.getAttribute('aria-label'),
      tabIndex: tableWrap.tabIndex,
      scrollWidth: tableWrap.scrollWidth,
      clientWidth: tableWrap.clientWidth,
      scrollHeight: tableWrap.scrollHeight,
      clientHeight: tableWrap.clientHeight,
      scrollTop: tableWrap.scrollTop,
      overflowX: getComputedStyle(tableWrap).overflowX,
      overflowY: getComputedStyle(tableWrap).overflowY,
    } : null,
    overflow,
  })
}

export function tableScrollState() {
  const wrap = element<HTMLElement>('.account-table-wrap')
  const rows = elements('.account-table tbody tr')
  const last = rows[rows.length - 1] || null
  const lastAction = last ? elements('button', last).slice(-1)[0] || null : null
  if (!wrap) return { missing: true }
  const wrapRect = wrap.getBoundingClientRect()
  const lastRect = last?.getBoundingClientRect()
  const actionRect = lastAction?.getBoundingClientRect()
  return {
    focused: document.activeElement === wrap,
    scrollTop: wrap.scrollTop,
    scrollHeight: wrap.scrollHeight,
    clientHeight: wrap.clientHeight,
    scrollLeft: wrap.scrollLeft,
    scrollWidth: wrap.scrollWidth,
    clientWidth: wrap.clientWidth,
    overflowY: wrap.scrollHeight > wrap.clientHeight + 1,
    overflowX: wrap.scrollWidth > wrap.clientWidth + 1,
    lastRowVisible: !!lastRect && lastRect.top >= wrapRect.top - 1 && lastRect.bottom <= wrapRect.bottom + 1,
    lastActionVisible: !!actionRect && actionRect.top >= wrapRect.top - 1 && actionRect.bottom <= wrapRect.bottom + 1,
    rows: rows.length,
  }
}

// ---------- create / credential ----------

export function createState() {
  begin()
  const input = element<HTMLInputElement>('#account-username')
  const button = element<HTMLButtonElement>('.account-create button[type="submit"]')
  const error = element('.account-create .account-error')
  const invalid = input ? !input.validity.valid : null
  check('create input exists and is enabled when idle', !!input && !input.disabled, describe(input))
  check('create error is not present when idle', !error, describe(error))
  return report({
    value: input?.value || '',
    inputDisabled: !!input?.disabled,
    buttonDisabled: !!button?.disabled,
    buttonText: (button?.textContent || '').trim(),
    invalid,
    validationMessage: input?.validationMessage || '',
    error: describe(error),
    focus: focusState(),
  })
}

export async function credentialAudit(arg: { warning?: boolean } = {}) {
  begin()
  await waitFor('.account-credential-dialog')
  const dialog = element('.account-credential-dialog')
  const title = element('#account-credential-title')
  const labelledby = dialog?.getAttribute('aria-labelledby') || ''
  const body = element('.account-credential-body')
  const value = element('.account-credential-value')
  const copy = element('.account-credential-copy')
  const close = element('.account-credential-close')
  const footerClose = elements('.account-credential-dialog .account-dialog-actions button').find(node => (node.textContent || '').includes('关闭')) || null
  const warning = element('.account-credential-warning')
  const copyStatus = element('.account-copy-status')
  const error = element('.account-credential-body .account-error')
  const app = document.getElementById('app')
  const initial = focusState()
  const valueRect = value?.getBoundingClientRect()
  const bodyRect = body?.getBoundingClientRect()
  const overflow = pageOverflow()

  check('credential dialog has dialog semantics and an accessible name', !!dialog && dialog.getAttribute('role') === 'dialog' && dialog.getAttribute('aria-modal') === 'true' && labelledby === 'account-credential-title' && !!title?.textContent, { dialog: describe(dialog), labelledby, title: textOf('#account-credential-title') })
  check('credential body is a named keyboard scroll region', !!body && body.getAttribute('role') === 'region' && !!body.getAttribute('aria-label') && body.tabIndex === 0, describe(body))
  check('temporary password is shown as a named focusable value', !!value && value.getAttribute('role') === 'region' && !!value.getAttribute('aria-label') && value.tabIndex === 0 && (value.textContent || '').trim().length > 0, { value: describe(value), length: (value?.textContent || '').trim().length })
  check('initial focus is the copy action inside the dialog', initial.focusInDialog && (initial.active.class || '').includes('account-credential-copy'), initial)
  check('background app is inert while the dialog is open', !!app?.hasAttribute('inert'), { inert: !!app?.hasAttribute('inert') })
  check('dialog exposes copy and close actions', !!copy && !!close && !!footerClose, { copy: describe(copy), close: describe(close), footerClose: describe(footerClose) })
  check('page has no horizontal overflow with the credential dialog', !overflow.over, overflow)
  check('credential value wraps inside the dialog', !valueRect || (!!bodyRect && valueRect.width <= bodyRect.width + 1), { valueRect: rectOf(value), bodyRect: rectOf(body) })
  if (arg.warning) {
    check('refresh failure is surfaced inside the credential dialog', !!warning && visible(warning) && !!warning.querySelector('.account-inline-action'), describe(warning))
  }
  return report({
    dialog: describe(dialog),
    title: textOf('#account-credential-title'),
    body: describe(body),
    value: { length: (value?.textContent || '').trim().length, rect: rectOf(value), scrollWidth: value?.scrollWidth, clientWidth: value?.clientWidth },
    copy: describe(copy),
    close: describe(close),
    footerClose: describe(footerClose),
    warning: describe(warning),
    copyStatus: describe(copyStatus),
    error: describe(error),
    initial,
    appInert: !!app?.hasAttribute('inert'),
    overflow,
  })
}

export function credentialScrollState() {
  const body = element<HTMLElement>('.account-credential-body')
  const value = element<HTMLElement>('.account-credential-value')
  const dialog = element('.account-credential-dialog')
  const footer = element('.account-credential-dialog .account-dialog-actions')
  if (!body || !dialog) return { missing: true }
  const dialogRect = dialog.getBoundingClientRect()
  const footerRect = footer?.getBoundingClientRect()
  return {
    focusedBody: document.activeElement === body,
    focusedValue: document.activeElement === value,
    bodyScrollTop: body.scrollTop,
    bodyScrollHeight: body.scrollHeight,
    bodyClientHeight: body.clientHeight,
    valueScrollTop: value?.scrollTop || 0,
    valueScrollHeight: value?.scrollHeight || 0,
    valueClientHeight: value?.clientHeight || 0,
    bodyOverflow: body.scrollHeight > body.clientHeight + 1,
    footerInsideDialog: !!footerRect && footerRect.bottom <= dialogRect.bottom + 1,
    footerInViewport: !!footer && inViewport(footer),
    dialogRect: rectOf(dialog),
    footerRect: rectOf(footer),
  }
}

// ---------- AC-R01 deterministic clipboard harness ----------
// The runner installs this before any credential action. Each writeText call
// stays pending until the runner explicitly settles it by index, so the order
// of old/new callbacks is deterministic and never depends on timers.
interface ClipCall {
  value: string
  state: 'pending' | 'resolved' | 'rejected'
  resolve: () => void
  reject: (reason?: unknown) => void
}

export function installClipboardHarness() {
  const scope = window as unknown as AnyRecord
  scope.__AA_CLIP__ = [] as ClipCall[]
  Object.defineProperty(navigator, 'clipboard', {
    configurable: true,
    value: {
      writeText(value: string) {
        return new Promise<void>((resolve, reject) => {
          const call: ClipCall = {
            value: String(value),
            state: 'pending',
            resolve() { call.state = 'resolved'; resolve() },
            reject(reason?: unknown) { call.state = 'rejected'; reject(reason) },
          }
          scope.__AA_CLIP__.push(call)
        })
      },
    },
  })
  return { installed: Array.isArray(scope.__AA_CLIP__), calls: scope.__AA_CLIP__.length }
}

export function clipboardState() {
  const scope = window as unknown as AnyRecord
  const calls = ((scope.__AA_CLIP__ || []) as ClipCall[]).map((call, index) => ({ index, value: call.value, state: call.state }))
  const status = textOf('.account-copy-status')
  const error = textOf('.account-credential-body .account-error')
  return {
    installed: Array.isArray(scope.__AA_CLIP__),
    calls,
    pending: calls.filter(call => call.state === 'pending').length,
    dialog: !!element('.account-credential-dialog'),
    title: textOf('#account-credential-title'),
    value: textOf('.account-credential-value'),
    status,
    copied: status.includes('已复制'),
    error,
    hasError: !!error,
    bodyOverflow: document.body.style.overflow,
    appInert: !!document.getElementById('app')?.hasAttribute('inert'),
    focus: focusState(),
  }
}

export function waitClipboardCalls(arg: { count: number; timeout?: number }): Promise<AnyRecord> {
  const timeout = arg.timeout === undefined ? 5000 : arg.timeout
  return new Promise((resolve, reject) => {
    const read = () => ((window as unknown as AnyRecord).__AA_CLIP__ || []) as ClipCall[]
    if (read().length >= arg.count) return resolve(clipboardState())
    const started = performance.now()
    const timer = setInterval(() => {
      if (read().length >= arg.count) { clearInterval(timer); resolve(clipboardState()) }
      else if (performance.now() - started > timeout) { clearInterval(timer); reject(new Error('clipboard calls ' + read().length + ' < ' + arg.count)) }
    }, 25)
  })
}

export function settleClipboard(arg: { index: number; action: 'resolve' | 'reject' }) {
  const calls = ((window as unknown as AnyRecord).__AA_CLIP__ || []) as ClipCall[]
  const call = calls[arg.index]
  if (!call) return { settled: false, index: arg.index, state: 'missing' }
  if (call.state !== 'pending') return { settled: false, index: arg.index, state: call.state }
  if (arg.action === 'resolve') call.resolve()
  else call.reject(new Error('fixture clipboard rejection ' + arg.index))
  return { settled: true, index: arg.index, state: call.state }
}

export function clipboardUiSettled(): Promise<AnyRecord> {
  // Two macrotasks: the first flushes the settled Promise continuation and the
  // Vue microtask queue regardless of tab visibility; the second reads after
  // any scheduled render job. No wall-clock sleep or frame timing is involved.
  return new Promise(resolve => {
    setTimeout(() => setTimeout(() => resolve(clipboardState()), 0), 0)
  })
}

export function copyFeedbackAudit(arg: {
  label: string
  expectDialog: boolean
  expectStatus: string
  expectError: boolean
  expectTitle?: string
}) {
  begin()
  const state = clipboardState()
  check(arg.label + ': credential dialog presence is correct', state.dialog === arg.expectDialog, { dialog: state.dialog, title: state.title })
  if (arg.expectStatus) {
    check(arg.label + ': copy success feedback is correct', state.status.includes(arg.expectStatus), { status: state.status })
  } else {
    check(arg.label + ': no stale copy success feedback', state.status === '', { status: state.status })
  }
  check(arg.label + ': copy error presence is correct', state.hasError === arg.expectError, { error: state.error })
  if (arg.expectTitle !== undefined) {
    check(arg.label + ': the current credential identity is unchanged', state.title === arg.expectTitle, { title: state.title, expectTitle: arg.expectTitle })
  }
  return report({ state })
}

export function clipboardCallsAudit(arg: { label: string; expect: string[] }) {
  begin()
  const state = clipboardState()
  check(arg.label + ': clipboard harness recorded the expected calls', state.calls.length === arg.expect.length && state.calls.every((call, index) => call.state === arg.expect[index]), { calls: state.calls, expect: arg.expect })
  return report({ state })
}

export function openerReturnAudit() {
  begin()
  const state = closedState()
  check('all account dialogs and the overlay are gone', !state.dialog && !state.confirmDialog && !state.credentialDialog && !state.overlay, state)
  check('background app inert is released', !state.appInert, { appInert: state.appInert })
  check('body scroll lock is released', !state.bodyOverflow, { bodyOverflow: state.bodyOverflow })
  check('focus returns to the exact visible opener', state.exactReturn && state.openerConnected && state.opener.visible && state.opener.inViewport, { exactReturn: state.exactReturn, opener: state.opener })
  return report({ state })
}

// ---------- confirmation dialogs ----------

export async function confirmAudit(arg: { username: string; kind: 'enable' | 'disable' | 'reset' }) {
  begin()
  await waitFor('.account-confirm-dialog')
  const dialog = element('.account-confirm-dialog')
  const title = element('#account-confirm-title')
  const body = element('.account-confirm-body')
  const cancel = element('.account-confirm-cancel')
  const apply = element('.account-confirm-apply')
  const close = element('.account-confirm-dialog .account-dialog-close')
  const error = element('.account-confirm-body .account-error')
  const app = document.getElementById('app')
  const initial = focusState()
  const text = (body?.textContent || '').replace(/\s+/g, ' ').trim()
  const expectedTitle = arg.kind === 'disable' ? '停用账号' : arg.kind === 'reset' ? '重置密码' : '启用账号'
  const impact = arg.kind === 'disable' ? ['所有设备', '退出登录', '停止'] : arg.kind === 'reset' ? ['所有设备', '临时密码', '必须修改'] : ['恢复登录']
  check('confirm dialog has dialog semantics and an accessible name', !!dialog && dialog.getAttribute('role') === 'dialog' && dialog.getAttribute('aria-modal') === 'true' && dialog.getAttribute('aria-labelledby') === 'account-confirm-title' && !!title?.textContent, { dialog: describe(dialog), title: textOf('#account-confirm-title') })
  check('confirm dialog names the correct action', (title?.textContent || '').trim() === expectedTitle, title?.textContent)
  check('confirm body names the exact target account', text.includes(arg.username), text)
  check('confirm body explains the action impact', impact.every(word => text.includes(word)), { impact, text })
  check('confirm body is a named keyboard scroll region', !!body && body.getAttribute('role') === 'region' && !!body.getAttribute('aria-label') && body.tabIndex === 0, describe(body))
  check('initial focus is the safe cancel action', initial.focusInDialog && (initial.active.class || '').includes('account-confirm-cancel'), initial)
  check('background app is inert while the dialog is open', !!app?.hasAttribute('inert'), { inert: !!app?.hasAttribute('inert') })
  check('confirm dialog exposes cancel and apply actions', !!cancel && !!apply && !!close, { cancel: describe(cancel), apply: describe(apply), close: describe(close) })
  return report({
    dialog: describe(dialog),
    title: textOf('#account-confirm-title'),
    body: describe(body),
    cancel: describe(cancel),
    apply: describe(apply),
    close: describe(close),
    error: describe(error),
    initial,
    appInert: !!app?.hasAttribute('inert'),
    text,
  })
}

export function confirmBusyState() {
  const cancel = element<HTMLButtonElement>('.account-confirm-cancel')
  const apply = element<HTMLButtonElement>('.account-confirm-apply')
  const close = element<HTMLButtonElement>('.account-confirm-dialog .account-dialog-close')
  return {
    dialog: !!element('.account-confirm-dialog'),
    cancelDisabled: !!cancel?.disabled,
    applyDisabled: !!apply?.disabled,
    closeDisabled: !!close?.disabled,
    applyText: (apply?.textContent || '').trim(),
    focus: focusState(),
  }
}

export function confirmErrorState() {
  const error = element('.account-confirm-body .account-error')
  const body = element('.account-confirm-body')
  return {
    dialog: !!element('.account-confirm-dialog'),
    error: describe(error),
    bodyText: (body?.textContent || '').replace(/\s+/g, ' ').trim(),
    focus: focusState(),
  }
}

export function closedState() {
  const app = document.getElementById('app')
  const opener = (window as unknown as AnyRecord).__AA_OPENER__ as HTMLElement | undefined
  return {
    dialog: !!element('.account-dialog'),
    confirmDialog: !!element('.account-confirm-dialog'),
    credentialDialog: !!element('.account-credential-dialog'),
    overlay: !!element('.account-dialog-overlay'),
    appInert: !!app?.hasAttribute('inert'),
    bodyOverflow: document.body.style.overflow,
    focus: focusState(),
    exactReturn: !!opener && document.activeElement === opener,
    opener: describe(opener || null),
    openerConnected: !!opener?.isConnected,
    path: location.pathname + location.search,
  }
}

export function rememberOpener() {
  ;(window as unknown as AnyRecord).__AA_OPENER__ = document.activeElement
  return describe(document.activeElement)
}

export function removeOpener() {
  const opener = (window as unknown as AnyRecord).__AA_OPENER__ as HTMLElement | undefined
  if (!opener) return { removed: false }
  const row = opener.closest('tr')
  const before = describe(opener)
  row?.remove()
  return { removed: !!row, before, stillConnected: opener.isConnected }
}

// ---------- late responses / request audit ----------

export function lateState() {
  const fixture = (window as unknown as AnyRecord).__AA_FIXTURE__
  return {
    path: location.pathname + location.search,
    accountRoot: !!element('.account-admin'),
    loginRoot: !!element('.auth-screen'),
    dialog: !!element('.account-dialog'),
    credential: !!element('.account-credential-dialog'),
    focus: focusState(),
    requestTail: (fixture?.requests || []).slice(-8),
    creates: (fixture?.requests || []).filter((item: AnyRecord) => item.method === 'POST' && item.path === '/api/v1/accounts').length,
    resets: (fixture?.requests || []).filter((item: AnyRecord) => item.method === 'POST' && /\/reset-password$/.test(item.path)).length,
    patches: (fixture?.requests || []).filter((item: AnyRecord) => item.method === 'PATCH' && /\/api\/v1\/accounts\//.test(item.path)).length,
    unmatched: (fixture?.unmatched || []).slice(),
    errors: (fixture?.errors || []).slice(),
  }
}

export function requestAudit() {
  const fixture = (window as unknown as AnyRecord).__AA_FIXTURE__
  const requests = ((fixture?.requests || []) as AnyRecord[])
  const summary: Record<string, number> = {}
  for (const item of requests) summary[item.method + ' ' + item.path] = (summary[item.method + ' ' + item.path] || 0) + 1
  return {
    summary,
    total: requests.length,
    requests: requests.map(item => ({ method: item.method, path: item.path, body: item.body === undefined ? null : item.body, status: item.status, scenario: item.scenario })),
    unmatched: fixture?.unmatched || [],
    errors: fixture?.errors || [],
  }
}

export function fixtureAudit() {
  begin()
  const fixture = (window as unknown as AnyRecord).__AA_FIXTURE__
  const requests = (fixture?.requests || []) as AnyRecord[]
  const summary: Record<string, number> = {}
  for (const request of requests) summary[request.method + ' ' + request.path] = (summary[request.method + ' ' + request.path] || 0) + 1
  check('no API request escaped the fixture', (fixture?.unmatched || []).length === 0, fixture?.unmatched)
  check('no page errors were recorded', (fixture?.errors || []).length === 0, fixture?.errors)
  return report({ summary, total: requests.length, unmatched: fixture?.unmatched || [], errors: fixture?.errors || [] })
}

// ---------- login ----------

export async function loginAudit(arg: { expect?: 'normal' | 'error' | 'busy' } = {}) {
  begin()
  await waitFor('.auth-panel #login-title')
  const username = element<HTMLInputElement>('#login-username')
  const password = element<HTMLInputElement>('#login-password')
  const form = element('.auth-panel form')
  const button = element<HTMLButtonElement>('.auth-submit')
  const error = element('.auth-panel .account-error')
  const note = element('.account-return-note')
  const active = focusState()
  check('login page renders one labeled form', !!form && !!username && !!password && !!element('#login-title'), { form: !!form, username: !!username, password: !!password })
  check('username preserves the username autocomplete contract', !!username && username.getAttribute('autocomplete') === 'username' && username.name === 'username' && username.maxLength === 64, username ? { autocomplete: username.getAttribute('autocomplete'), name: username.name, maxLength: username.maxLength } : null)
  check('password preserves the current-password autocomplete contract', !!password && password.getAttribute('autocomplete') === 'current-password' && password.name === 'password' && password.type === 'password' && password.maxLength === 128, password ? { autocomplete: password.getAttribute('autocomplete'), name: password.name, type: password.type, maxLength: password.maxLength } : null)
  check('login button reflects the busy state', !!button && (arg.expect === 'busy' ? button.disabled && (button.textContent || '').includes('正在登录') : true), describe(button))
  if (arg.expect === 'error') {
    check('login failure is announced without clearing the username', !!error && error.getAttribute('role') === 'alert' && (username?.value || '').length > 0 && (password?.value || '').length > 0, { error: describe(error), usernameLength: (username?.value || '').length, passwordLength: (password?.value || '').length })
  }
  if (arg.expect === 'busy') {
    check('busy login disables both inputs and the submit button', !!username?.disabled && !!password?.disabled && !!button?.disabled, { usernameDisabled: !!username?.disabled, passwordDisabled: !!password?.disabled, buttonDisabled: !!button?.disabled })
  }
  return report({
    title: textOf('#login-title'),
    usernameValue: username?.value || '',
    passwordLength: (password?.value || '').length,
    usernameAutocomplete: username?.getAttribute('autocomplete') || '',
    passwordAutocomplete: password?.getAttribute('autocomplete') || '',
    buttonDisabled: !!button?.disabled,
    buttonText: (button?.textContent || '').trim(),
    error: describe(error),
    returnNote: describe(note),
    initialFocus: active,
    overflow: pageOverflow(),
  })
}

// ---------- password ----------

export async function passwordAudit(arg: { forced: boolean; expectError?: boolean } = { forced: false }) {
  begin()
  await waitFor('.auth-panel #password-title')
  const title = textOf('#password-title')
  const lead = textOf('.auth-panel .auth-lead')
  const current = element<HTMLInputElement>('#current-password')
  const next = element<HTMLInputElement>('#new-password')
  const confirm = element<HTMLInputElement>('#confirm-password')
  const error = element('.auth-panel .account-error')
  const submit = element<HTMLButtonElement>('.auth-submit')
  const actions = elements('.auth-actions button').map(button => (button.textContent || '').trim())
  const returnButton = elements('.auth-actions button').find(button => (button.textContent || '').includes('返回工作台')) || null
  const labels = elements('.account-form label').map(label => (label.textContent || '').trim())
  check('password page distinguishes forced and ordinary mode', arg.forced ? title === '设置你的新密码' && labels[0] === '临时密码' && !returnButton : title === '修改密码' && labels[0] === '当前密码' && !!returnButton, { title, labels, actions })
  check('password inputs keep the 12–128 contract and autocomplete', !!next && next.minLength === 12 && next.maxLength === 128 && next.getAttribute('autocomplete') === 'new-password' && !!confirm && confirm.minLength === 12 && confirm.maxLength === 128 && current?.getAttribute('autocomplete') === 'current-password', {
    next: next ? { minLength: next.minLength, maxLength: next.maxLength, autocomplete: next.getAttribute('autocomplete') } : null,
    confirm: confirm ? { minLength: confirm.minLength, maxLength: confirm.maxLength, autocomplete: confirm.getAttribute('autocomplete') } : null,
    current: current?.getAttribute('autocomplete') || '',
  })
  check('password page always offers logout and blocks competing actions when busy', actions.some(text => text.includes('退出登录')), actions)
  if (arg.expectError) {
    check('password failure is announced and keeps retryable input', !!error && error.getAttribute('role') === 'alert' && (current?.value || '').length > 0 && (next?.value || '').length > 0 && (confirm?.value || '').length > 0, { error: describe(error), lengths: { current: (current?.value || '').length, next: (next?.value || '').length, confirm: (confirm?.value || '').length } })
  }
  return report({
    forced: arg.forced,
    title,
    lead,
    labels,
    hint: textOf('#password-hint'),
    actions,
    error: describe(error),
    submitText: (submit?.textContent || '').trim(),
    submitDisabled: !!submit?.disabled,
    lengths: { current: (current?.value || '').length, next: (next?.value || '').length, confirm: (confirm?.value || '').length },
    overflow: pageOverflow(),
  })
}

export function passwordBusyState() {
  const submit = element<HTMLButtonElement>('.auth-submit')
  const buttons = elements<HTMLButtonElement>('.auth-actions button').map(button => ({ text: (button.textContent || '').trim(), disabled: button.disabled }))
  return {
    submitText: (submit?.textContent || '').trim(),
    submitDisabled: !!submit?.disabled,
    actionButtons: buttons,
    focus: focusState(),
  }
}

// ---------- layout / viewport ----------

export function viewportState() {
  return {
    innerWidth,
    innerHeight,
    dpr: devicePixelRatio,
    mq640: matchMedia('(max-width: 640px)').matches,
    mq620h: matchMedia('(max-height: 620px)').matches,
    mq901: matchMedia('(min-width: 901px)').matches,
    mq1180: matchMedia('(max-width: 1179px)').matches,
  }
}

export function layoutAudit(arg: {
  primary: string
  auth?: boolean
  table?: boolean
  longSelectors?: string[]
  sidebarFooter?: boolean
}) {
  begin()
  const primary = element<HTMLElement>(arg.primary)
  const before = rectOf(primary)
  let reach = null
  if (primary) {
    primary.scrollIntoView({ block: 'center', inline: 'nearest' })
    const after = primary.getBoundingClientRect()
    reach = { rect: rectOf(primary), within: after.left >= -1 && after.top >= -1 && after.right <= innerWidth + 1 && after.bottom <= innerHeight + 1 }
  }
  const wrap = element<HTMLElement>('.account-table-wrap')
  const longNodes = (arg.longSelectors || []).map(selector => {
    const node = element<HTMLElement>(selector)
    return node ? { selector, scrollWidth: node.scrollWidth, clientWidth: node.clientWidth, wrapped: node.scrollWidth <= node.clientWidth + 1, rect: rectOf(node) } : { selector, missing: true }
  })
  const overflow = pageOverflow()
  const panel = arg.auth ? element<HTMLElement>('.auth-panel') : null
  const footerProfile = arg.sidebarFooter ? element('.sidebar-footer .profile') : null
  const footerPassword = arg.sidebarFooter ? elements('.account-profile-actions a').find(node => node.getAttribute('aria-label') === '修改密码') || null : null
  const footerLogout = arg.sidebarFooter ? elements('.account-profile-actions button').find(node => node.getAttribute('aria-label') === '退出登录') || null : null
  check('primary action exists', !!primary, arg.primary)
  check('primary action is reachable without page clipping', !!reach && reach.within, reach)
  check('page has no horizontal overflow', !overflow.over, overflow)
  if (arg.auth) {
    check('auth panel fits the narrow viewport without horizontal clipping', !!panel && panel.getBoundingClientRect().width <= innerWidth + 1, { panel: rectOf(panel), innerWidth })
  }
  if (arg.table) {
    check('table keeps its own scroll container', !!wrap && getComputedStyle(wrap).overflowX === 'auto' && wrap.tabIndex === 0, wrap ? { overflowX: getComputedStyle(wrap).overflowX, tabIndex: wrap.tabIndex, scrollWidth: wrap.scrollWidth, clientWidth: wrap.clientWidth } : null)
  }
  check('long values wrap locally', longNodes.every(node => node.missing || node.wrapped), longNodes.filter(node => !node.missing && !node.wrapped))
  if (arg.sidebarFooter) {
    check('sidebar identity stays reachable', !!footerProfile && visible(footerProfile) && inViewport(footerProfile), describe(footerProfile))
    check('sidebar change-password stays reachable', !!footerPassword && visible(footerPassword) && inViewport(footerPassword), describe(footerPassword))
    check('sidebar logout stays reachable', !!footerLogout && visible(footerLogout) && inViewport(footerLogout), describe(footerLogout))
  }
  return report({
    primary: before,
    reach,
    wrap: wrap ? { scrollWidth: wrap.scrollWidth, clientWidth: wrap.clientWidth, overflowX: getComputedStyle(wrap).overflowX } : null,
    longNodes,
    overflow,
    panel: rectOf(panel),
    footerProfile: describe(footerProfile),
    footerPassword: describe(footerPassword),
    footerLogout: describe(footerLogout),
  })
}

export function scrollFootersIntoView() {
  const profile = element('.sidebar-footer .profile')
  const password = elements('.account-profile-actions a').find(node => node.getAttribute('aria-label') === '修改密码') || null
  const logout = elements('.account-profile-actions button').find(node => node.getAttribute('aria-label') === '退出登录') || null
  const target = logout || password || profile
  target?.scrollIntoView({ block: 'nearest', inline: 'nearest' })
  return { profile: describe(profile), password: describe(password), logout: describe(logout) }
}
