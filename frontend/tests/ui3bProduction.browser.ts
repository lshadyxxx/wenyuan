// UI3-B production acceptance helpers and scenarios.
// Test-only: loaded through Vite against the actual KnowledgeBaseDetailPage,
// DocumentList and UploadDialog. No production hook is added for these tests;
// page setup bindings are read through Vue's dev-mode component instance only
// to simulate an old session callback that a real unmounted dialog cannot emit.
type AnyRecord = Record<string, any>
interface Check { label: string; ok: boolean; detail?: unknown }

export interface FocusDescription {
  tag: string
  id: string
  class: string
  text: string
  isBody: boolean
  inForm: boolean
  inDialog: boolean
  connected: boolean
  visible: boolean
  focusVisible: boolean
  rect: { x: number; y: number; width: number; height: number } | null
}

const round = (value: number) => Math.round(value * 100) / 100
const now = () => round(performance.now())

function pageInstance(): AnyRecord | null {
  let node = document.querySelector<HTMLElement & { __vueParentComponent?: AnyRecord }>('.kb-detail-page')
  let instance = node?.__vueParentComponent
  while (instance) {
    if (instance.setupState && 'uploadSession' in instance.setupState) return instance
    instance = instance.parent
  }
  return null
}

function setup(): AnyRecord | null {
  return pageInstance()?.setupState || null
}

function describe(element: Element | null | undefined): FocusDescription {
  if (!(element instanceof HTMLElement)) {
    return { tag: '', id: '', class: '', text: '', isBody: false, inForm: false, inDialog: false, connected: false, visible: false, focusVisible: false, rect: null }
  }
  const form = document.querySelector('.live-upload-form')
  const dialog = document.querySelector('.multi-format-upload-dialog')
  const rect = element.getBoundingClientRect()
  return {
    tag: element.tagName.toLowerCase(),
    id: element.id || '',
    class: String(element.className || '').slice(0, 160),
    text: (element.textContent || '').replace(/\s+/g, ' ').trim().slice(0, 80),
    isBody: element === document.body || element === document.documentElement,
    inForm: !!form?.contains(element),
    inDialog: !!dialog?.contains(element),
    connected: element.isConnected,
    visible: element.getClientRects().length > 0,
    focusVisible: element.matches(':focus-visible'),
    rect: { x: round(rect.x), y: round(rect.y), width: round(rect.width), height: round(rect.height) },
  }
}

export function readState() {
  const state = setup() || {}
  const dialog = document.querySelector<HTMLElement>('.multi-format-upload-dialog')
  return {
    at: now(),
    path: location.pathname + location.search,
    session: typeof state.uploadSession === 'number' ? state.uploadSession : null,
    showUpload: !!state.showUpload,
    uploadClosing: !!state.uploadClosing,
    closePending: !!state.uploadClosePending,
    userMoved: !!state.uploadUserMoved,
    releaseRestored: !!state.uploadReleaseRestored,
    businessModalActive: !!state.businessModalActive,
    opener: describe(state.uploadOpener),
    preOpenFocus: describe(state.uploadPreOpenFocus),
    active: describe(document.activeElement),
    dialogPresent: !!dialog,
    dialogVisible: !!dialog && dialog.getClientRects().length > 0,
    formPresent: !!document.querySelector('.live-upload-form'),
    scrollY: round(window.scrollY),
  }
}

export function installTrace() {
  const existing = (window as AnyRecord).__ui3bTraceStop
  if (typeof existing === 'function') existing()
  const started = performance.now()
  const events: AnyRecord[] = []
  const errors: AnyRecord[] = []
  const record = (event: string, detail?: AnyRecord) => events.push({ at: round(performance.now() - started), event, ...(detail ? { detail } : {}) })
  const onFocus = (event: FocusEvent) => record('focusin', { target: describe(event.target as Element), related: describe(event.relatedTarget as Element | null) })
  const onOut = (event: FocusEvent) => record('focusout', { target: describe(event.target as Element), related: describe(event.relatedTarget as Element | null) })
  const onError = (event: ErrorEvent) => errors.push({ at: round(performance.now() - started), type: 'error', message: event.message })
  const onRejection = (event: PromiseRejectionEvent) => errors.push({ at: round(performance.now() - started), type: 'unhandledrejection', reason: String(event.reason) })
  document.addEventListener('focusin', onFocus, true)
  document.addEventListener('focusout', onOut, true)
  window.addEventListener('error', onError)
  window.addEventListener('unhandledrejection', onRejection)
  let wasVisible = false
  const poll = window.setInterval(() => {
    const dialog = document.querySelector<HTMLElement>('.multi-format-upload-dialog')
    const visible = !!dialog && dialog.getClientRects().length > 0
    if (visible !== wasVisible) {
      record(visible ? 'dialog-visible' : 'dialog-hidden', { active: describe(document.activeElement) })
      wasVisible = visible
    }
  }, 10)
  const trace = { started, events, errors }
  ;(window as AnyRecord).__ui3bTrace = trace
  const stop = () => {
    window.clearInterval(poll)
    document.removeEventListener('focusin', onFocus, true)
    document.removeEventListener('focusout', onOut, true)
    window.removeEventListener('error', onError)
    window.removeEventListener('unhandledrejection', onRejection)
    ;(window as AnyRecord).__ui3bTraceStop = undefined
  }
  ;(window as AnyRecord).__ui3bTraceStop = stop
  return trace
}

function trace() {
  return (window as AnyRecord).__ui3bTrace as { started: number; events: AnyRecord[]; errors: AnyRecord[] } | undefined
}

async function waitFor(test: () => unknown, label: string, timeout = 9000) {
  const end = Date.now() + timeout
  while (!test()) {
    if (Date.now() > end) throw new Error('Timed out: ' + label + ' :: ' + JSON.stringify(readState()))
    await new Promise(resolve => setTimeout(resolve, 10))
  }
}

const sleep = (ms: number) => new Promise(resolve => setTimeout(resolve, ms))
function check(checks: Check[], value: unknown, label: string, detail?: unknown) {
  checks.push({ label, ok: !!value, ...(detail === undefined ? {} : { detail }) })
}
function result(id: string, name: string, checks: Check[], extra: AnyRecord = {}) {
  return { id, name, ok: checks.every(item => item.ok), checks, state: readState(), trace: trace() || null, errors: trace()?.errors || [], ...extra }
}

function activeInsideForm() {
  const form = document.querySelector('.live-upload-form')
  return !!form && !!document.activeElement && form.contains(document.activeElement)
}

function headerUploadIsActive() {
  const header = document.querySelector<HTMLElement>('.kb-detail-actions .t-button')
  return !!header && document.activeElement === header
}

async function waitOpen() {
  await waitFor(() => readState().showUpload && readState().formPresent, 'dialog open')
  await waitFor(() => activeInsideForm(), 'dialog form focus')
  await sleep(120)
  return readState()
}

async function openEntry(selector: string, options: { focusEntry?: boolean; ambient?: string } = {}) {
  if (options.ambient) document.querySelector<HTMLElement>(options.ambient)?.focus()
  const entry = document.querySelector<HTMLElement>(selector)
  if (!entry) throw new Error('Missing upload entry: ' + selector)
  const ambient = describe(document.activeElement)
  if (options.focusEntry) entry.focus()
  const beforeClick = describe(document.activeElement)
  entry.click()
  const opened = await waitOpen()
  return { selector, entry: describe(entry), ambient, beforeClick, opened }
}

function clickClose(mode: 'x' | 'footer' | 'esc') {
  if (mode === 'x') {
    const button = document.querySelector<HTMLElement>('.multi-format-upload-dialog .t-dialog__close')
    if (!button) throw new Error('dialog close X missing')
    button.click()
    return { mode, clicked: 'x', text: (button.textContent || '').trim() }
  }
  if (mode === 'footer') {
    const button = document.querySelector<HTMLButtonElement>('.live-upload-form .modal-footer .t-button:first-of-type')
    if (!button) throw new Error('footer close missing')
    button.click()
    return { mode, clicked: 'footer', text: (button.textContent || '').trim() }
  }
  const event = new KeyboardEvent('keydown', { key: 'Escape', bubbles: true, cancelable: true })
  document.dispatchEvent(event)
  return { mode, clicked: 'esc', trusted: event.isTrusted }
}

async function closeAndWait(mode: 'x' | 'footer' | 'esc', options: { settle?: number } = {}) {
  const startAt = now()
  const before = readState()
  clickClose(mode)
  await waitFor(() => readState().closePending, 'close pending')
  const pendingAt = now()
  await waitFor(() => !readState().closePending && !readState().uploadClosing, 'closed callback processed', 9000)
  const closedAt = now()
  await sleep(options.settle ?? 80)
  return { mode, startAt, pendingAt, closedAt, durationMs: round(closedAt - startAt), before, afterClosed: readState(), final: readState() }
}

async function closeAndSample(mode: 'x' | 'footer' | 'esc', windowMs = 2600, stepMs = 50) {
  const startRaw = performance.now()
  const startAt = round(startRaw)
  const before = readState()
  clickClose(mode)
  await waitFor(() => readState().closePending, 'close pending')
  const pendingAt = now()
  const samples: AnyRecord[] = []
  let closeAtMs: number | undefined
  while (performance.now() - startRaw <= windowMs) {
    const state = readState()
    const at = round(performance.now() - startRaw)
    samples.push({ at, state })
    if (closeAtMs === undefined && !state.closePending && !state.uploadClosing) closeAtMs = at
    await sleep(stepMs)
  }
  if (closeAtMs === undefined) {
    await waitFor(() => !readState().closePending && !readState().uploadClosing, 'closed callback processed', 9000)
    closeAtMs = round(performance.now() - startRaw)
  }
  const traceData = trace()
  const hiddenEvent = traceData?.events.find(item => item.event === 'dialog-hidden')
  const hiddenAt = hiddenEvent && typeof traceData?.started === 'number' ? round(traceData.started + hiddenEvent.at - startRaw) : undefined
  const closedAt = round(startRaw + closeAtMs)
  await sleep(80)
  return { mode, startAt, pendingAt, closedAt, durationMs: closeAtMs, hiddenAt, before, afterClosed: readState(), final: readState(), samples }
}

function focusTargets(events: AnyRecord[], selectorText: string) {
  return events.filter(item => item.event === 'focusin' && String(item.detail?.target?.text || '').includes(selectorText))
}

export async function runB01HeaderUnfocusedX() {
  const checks: Check[] = []
  installTrace()
  try {
    document.querySelector<HTMLElement>('.kb-back-link')?.focus()
    const open = await openEntry('.kb-detail-actions .t-button', { focusEntry: false })
    check(checks, open.opened.opener.text.includes('上传文件'), 'opener is the header upload entry', open.opened.opener)
    check(checks, open.opened.preOpenFocus.text.includes('返回全部知识库'), 'pre-open ambient focus is recorded separately', open.opened.preOpenFocus)
    const close = await closeAndSample('x')
    check(checks, close.before.showUpload === true, 'dialog was open before X close')
    check(checks, close.final.active.text.includes('上传文件') && close.final.active.class.includes('t-button'), 'final focus is the header upload opener', close.final.active)
    check(checks, !close.final.active.isBody, 'final focus is not BODY/HTML')
    check(checks, close.final.active.focusVisible, 'final focus is focus-visible')
    check(checks, close.final.userMoved === false && close.final.releaseRestored === true, 'release residue was not mistaken for user movement')
    const settledSamples = close.samples.filter(item => item.at >= close.durationMs)
    check(checks, settledSamples.length > 0 && settledSamples.every(item => item.state.active.text.includes('上传文件') && !item.state.active.isBody), 'focus samples after close remain on the opener through 2.6s', settledSamples)
    const held = readState()
    check(checks, held.active.text.includes('上传文件') && !held.active.isBody, 'focus remains on the opener through 2.6s', held)
    check(checks, (trace()?.errors || []).length === 0, 'no page errors')
    return result('B01', 'header unfocused activation -> X close', checks, { open, close, held })
  } finally { ;(window as AnyRecord).__ui3bTraceStop?.() }
}

export async function runB02EmptyUnfocusedX() {
  const checks: Check[] = []
  installTrace()
  try {
    document.querySelector<HTMLElement>('.kb-back-link')?.focus()
    const open = await openEntry('.kb-doc-empty .t-button', { focusEntry: false })
    check(checks, open.opened.opener.text.includes('上传文件') && open.opened.opener.class.includes('t-button'), 'opener is the empty-state upload entry', open.opened.opener)
    const close = await closeAndSample('x')
    check(checks, close.final.active.text.includes('上传文件'), 'final focus is the empty-state upload opener', close.final.active)
    check(checks, !close.final.active.isBody && close.final.active.focusVisible, 'empty-state final focus is visible and not BODY')
    check(checks, close.final.userMoved === false, 'release residue was not treated as user movement')
    const settledSamples = close.samples.filter(item => item.at >= close.durationMs)
    check(checks, settledSamples.length > 0 && settledSamples.every(item => item.state.active.text.includes('上传文件') && !item.state.active.isBody), 'empty-state focus samples after close remain on the opener through 2.6s', settledSamples)
    const held = readState()
    check(checks, held.active.text.includes('上传文件') && !held.active.isBody, 'empty-state focus remains through 2.6s', held)
    check(checks, (trace()?.errors || []).length === 0, 'no page errors')
    return result('B02', 'document-list empty state -> X close', checks, { open, close, held })
  } finally { ;(window as AnyRecord).__ui3bTraceStop?.() }
}

export function prepareB03Pointer() {
  installTrace()
  const ambient = document.querySelector<HTMLElement>('.kb-tabs button')
  ambient?.focus()
  const entry = document.querySelector<HTMLElement>('.kb-detail-actions .t-button')
  if (!entry) throw new Error('missing header upload entry')
  const rect = entry.getBoundingClientRect()
  return { center: { x: rect.x + rect.width / 2, y: rect.y + rect.height / 2 }, ambient: describe(ambient), entry: describe(entry) }
}

export async function completeB03Pointer(prepared: AnyRecord) {
  const checks: Check[] = []
  try {
    const opened = await waitOpen()
    check(checks, opened.opener.text.includes('上传文件'), 'real pointer activation uses header opener', opened.opener)
    check(checks, opened.preOpenFocus.text.includes('上传文件'), 'pointer activation focused the entry before open', opened.preOpenFocus)
    const close = await closeAndWait('x')
    check(checks, close.final.active.text.includes('上传文件') && !close.final.active.isBody, 'real pointer close returns to the header opener', close.final.active)
    const headerFocuses = focusTargets(trace()?.events || [], '上传文件').filter(item => item.at >= close.startAt - 20)
    check(checks, headerFocuses.length <= 1, 'no duplicate header focus after close', headerFocuses)
    check(checks, Math.abs(close.final.scrollY - close.before.scrollY) <= 2, 'no scroll jump after pointer close', { before: close.before.scrollY, after: close.final.scrollY })
    return result('B03', 'header entry real pointer -> X close', checks, { prepared, opened, close })
  } finally { ;(window as AnyRecord).__ui3bTraceStop?.() }
}

export function prepareB04Keyboard() {
  installTrace()
  const entry = document.querySelector<HTMLElement>('.kb-detail-actions .t-button')
  if (!entry) throw new Error('missing header upload entry')
  entry.focus()
  return { entry: describe(entry), active: describe(document.activeElement) }
}

export async function afterB04Open() {
  const opened = await waitOpen()
  return { opened }
}

export async function finishB04Keyboard() {
  const checks: Check[] = []
  try {
    await waitFor(() => readState().closePending, 'keyboard close pending')
    await waitFor(() => !readState().closePending && !readState().uploadClosing, 'keyboard closed callback processed')
    await sleep(80)
    const final = readState()
    check(checks, final.active.text.includes('上传文件') && !final.active.isBody, 'keyboard Enter/Escape returns to header opener', final.active)
    check(checks, final.active.focusVisible, 'keyboard close final focus is focus-visible')
    check(checks, final.userMoved === false && final.releaseRestored === true, 'keyboard release residue is not user movement')
    check(checks, (trace()?.errors || []).length === 0, 'no page errors')
    return result('B04', 'header entry keyboard Enter -> Escape close', checks, { final })
  } finally { ;(window as AnyRecord).__ui3bTraceStop?.() }
}

export async function runB05ClosePaths() {
  const checks: Check[] = []
  const paths: AnyRecord[] = []
  installTrace()
  try {
    for (const mode of ['x', 'footer', 'esc'] as const) {
      document.querySelector<HTMLElement>('.kb-tabs button')?.focus()
      const open = await openEntry('.kb-detail-actions .t-button', { focusEntry: false })
      const close = await closeAndWait(mode)
      paths.push({ mode, open: open.opened, close })
      check(checks, close.final.active.text.includes('上传文件') && !close.final.active.isBody, mode + ' close returns to the same header opener', close.final.active)
      check(checks, Math.abs(close.final.scrollY - close.before.scrollY) <= 2, mode + ' close has no scroll jump', { before: close.before.scrollY, after: close.final.scrollY })
      const repeats = focusTargets(trace()?.events || [], '上传文件').filter(item => item.at >= close.startAt - 20)
      check(checks, repeats.length <= 1, mode + ' close has no duplicate header focus', repeats)
    }
    const scopes = paths.map(item => item.close.before.session)
    check(checks, new Set(scopes).size === paths.length, 'each close path used its own session', scopes)
    check(checks, (trace()?.errors || []).length === 0, 'no page errors')
    return result('B05', 'X / footer / Escape close paths', checks, { paths })
  } finally { ;(window as AnyRecord).__ui3bTraceStop?.() }
}

export async function runB06UserMove() {
  const checks: Check[] = []
  installTrace()
  try {
    document.querySelector<HTMLElement>('.kb-tabs button')?.focus()
    await openEntry('.kb-detail-actions .t-button', { focusEntry: false })
    clickClose('x')
    await waitFor(() => readState().closePending, 'close pending before user move')
    const moveAt = now()
    await sleep(200)
    const back = document.querySelector<HTMLElement>('.kb-back-link')
    back?.focus()
    const moved = readState()
    check(checks, moved.active.text.includes('返回全部知识库'), 'user focus moved to the back link during close', { moveAt, sampledAt: moved.at })
    await waitFor(() => !readState().closePending && !readState().uploadClosing, 'close processed after user move', 9000)
    await sleep(120)
    const final = readState()
    check(checks, final.active.text.includes('返回全部知识库'), 'final focus stays on the user target', final.active)
    check(checks, final.userMoved === true, 'page marked the focus as user movement')
    check(checks, !final.active.text.includes('上传文件'), 'page did not steal focus back to the upload opener')
    check(checks, (trace()?.errors || []).length === 0, 'no page errors')
    return result('B06', 'user moves focus during close', checks, { moved, final, trace: trace() })
  } finally { ;(window as AnyRecord).__ui3bTraceStop?.() }
}

export async function runB07OpenerInvalid() {
  const checks: Check[] = []
  installTrace()
  try {
    document.querySelector<HTMLElement>('.kb-back-link')?.focus()
    const open = await openEntry('.kb-doc-empty .t-button', { focusEntry: false })
    const opener = document.querySelector<HTMLElement>('.kb-doc-empty .t-button')
    if (opener) opener.style.display = 'none'
    const close = await closeAndWait('x')
    check(checks, headerUploadIsActive(), 'invalid empty-state opener falls back to the header upload', close.final.active)
    check(checks, !close.final.active.isBody && close.final.active.focusVisible, 'fallback focus is visible and not BODY')
    check(checks, (trace()?.errors || []).length === 0, 'no page errors')
    return result('B07', 'opener hidden -> visible fallback', checks, { open, close })
  } finally { ;(window as AnyRecord).__ui3bTraceStop?.() }
}

export async function runB07bBackLinkFallback() {
  const checks: Check[] = []
  installTrace()
  try {
    document.querySelector<HTMLElement>('.kb-tabs button')?.focus()
    const header = document.querySelector<HTMLElement>('.kb-detail-actions .t-button')
    if (!header) throw new Error('missing header upload')
    header.style.display = 'none'
    header.click()
    const opened = await waitOpen()
    check(checks, opened.opener.connected === true, 'hidden header was still the explicit opener')
    const close = await closeAndWait('x')
    check(checks, close.final.active.text.includes('返回全部知识库'), 'no visible upload entry falls back to the back link', close.final.active)
    check(checks, !close.final.active.isBody, 'final focus is not BODY')
    check(checks, (trace()?.errors || []).length === 0, 'no page errors')
    return result('B07b', 'opener removed and no upload fallback -> back link', checks, { close })
  } finally { ;(window as AnyRecord).__ui3bTraceStop?.() }
}

export async function runB07cOffscreenOpener() {
  const checks: Check[] = []
  installTrace()
  const spacer = document.createElement('div')
  let beforeScroll = 0
  try {
    spacer.dataset.ui3bTest = 'offscreen-spacer'
    spacer.style.height = '1500px'
    document.querySelector('.kb-detail-page')?.append(spacer)
    window.scrollTo(0, document.documentElement.scrollHeight)
    await sleep(100)
    const header = document.querySelector<HTMLElement>('.kb-detail-actions .t-button')
    const rectBefore = header?.getBoundingClientRect()
    beforeScroll = round(window.scrollY)
    check(checks, !!rectBefore && (rectBefore.bottom <= 0 || rectBefore.top >= innerHeight), 'header opener is outside the viewport before close', rectBefore ? { top: round(rectBefore.top), bottom: round(rectBefore.bottom), innerHeight, scrollY: beforeScroll } : null)
    header?.click()
    await waitOpen()
    clickClose('x')
    await waitFor(() => readState().closePending, 'offscreen close pending')
    await waitFor(() => !readState().closePending && !readState().uploadClosing, 'offscreen close processed')
    await sleep(150)
    const rectAfter = document.querySelector<HTMLElement>('.kb-detail-actions .t-button')?.getBoundingClientRect()
    const final = readState()
    check(checks, final.active.text.includes('上传文件'), 'offscreen opener received focus', final.active)
    check(checks, !!rectAfter && rectAfter.top >= -1 && rectAfter.bottom <= innerHeight + 1, 'offscreen opener was scrolled into view', rectAfter ? { top: round(rectAfter.top), bottom: round(rectAfter.bottom), scrollY: final.scrollY } : null)
    check(checks, final.scrollY < beforeScroll, 'page scrolled toward the opener', { before: beforeScroll, after: final.scrollY })
    check(checks, (trace()?.errors || []).length === 0, 'no page errors')
    return result('B07c', 'opener outside viewport -> focus and scroll into view', checks, { spacer: true, beforeScroll, rectBefore: rectBefore ? { top: round(rectBefore.top), bottom: round(rectBefore.bottom) } : null, rectAfter: rectAfter ? { top: round(rectAfter.top), bottom: round(rectAfter.bottom) } : null, final })
  } finally {
    spacer.remove()
    document.querySelector<HTMLElement>('.kb-detail-actions .t-button')?.style.removeProperty('display')
    ;(window as AnyRecord).__ui3bTraceStop?.()
  }
}

export async function runB08RouteChanged() {
  const checks: Check[] = []
  installTrace()
  try {
    document.querySelector<HTMLElement>('.kb-tabs button')?.focus()
    await openEntry('.kb-detail-actions .t-button', { focusEntry: false })
    const back = document.querySelector<HTMLElement>('.kb-back-link')
    back?.click()
    await waitFor(() => location.pathname === '/', 'route changed to /', 10000)
    await sleep(2600)
    const final = readState()
    check(checks, final.path === '/', 'route stayed on /', final.path)
    check(checks, !final.dialogPresent && !final.dialogVisible, 'upload dialog is gone after page unmount')
    check(checks, !final.active.text.includes('上传文件'), 'old page header did not receive focus after route change', final.active)
    check(checks, (trace()?.errors || []).length === 0, 'no page errors during route change')
    return result('B08', 'route changes while upload is open', checks, { final })
  } finally { ;(window as AnyRecord).__ui3bTraceStop?.() }
}

export async function runB09StaleAfterBOpen() {
  const checks: Check[] = []
  installTrace()
  try {
    document.querySelector<HTMLElement>('.kb-tabs button')?.focus()
    const a = (await openEntry('.kb-detail-actions .t-button', { focusEntry: false })).opened.session
    clickClose('x')
    await waitFor(() => readState().closePending, 'A close pending')
    await sleep(30)
    const b = (await openEntry('.kb-detail-actions .t-button', { focusEntry: false })).opened.session
    check(checks, typeof a === 'number' && typeof b === 'number' && b > a, 'B has a new immutable session', { a, b })
    const page = setup()
    if (!page) throw new Error('page setup missing')
    page.handleUploadClosed(a)
    const afterA = readState()
    check(checks, afterA.session === b, 'B session remains current after A callback', afterA.session)
    check(checks, afterA.showUpload === true && afterA.formPresent, 'B dialog is still open after A callback')
    check(checks, afterA.active.inForm, 'B keeps focus inside its form', afterA.active)
    page.closeUpload(a)
    const afterStaleClose = readState()
    check(checks, afterStaleClose.showUpload === true && afterStaleClose.formPresent, 'stale closeUpload did not close B')
    check(checks, afterStaleClose.businessModalActive === true, 'B still protects business navigation', afterStaleClose.businessModalActive)
    await sleep(300)
    check(checks, readState().active.inForm, 'B focus stays inside the form after the stale callback')
    const close = await closeAndWait('x')
    check(checks, close.final.active.text.includes('上传文件') && !close.final.active.isBody, 'B restores its own header opener', close.final.active)
    check(checks, (trace()?.errors || []).length === 0, 'no page errors')
    return result('B09', 'A close -> B open -> A late callback', checks, { a, b, afterA, afterStaleClose, close })
  } finally { ;(window as AnyRecord).__ui3bTraceStop?.() }
}

export async function runB09bStaleDuringBClose() {
  const checks: Check[] = []
  installTrace()
  try {
    document.querySelector<HTMLElement>('.kb-tabs button')?.focus()
    const a = (await openEntry('.kb-detail-actions .t-button', { focusEntry: false })).opened.session
    clickClose('x')
    await waitFor(() => readState().closePending, 'A close pending')
    await sleep(25)
    const b = (await openEntry('.kb-detail-actions .t-button', { focusEntry: false })).opened.session
    clickClose('x')
    await waitFor(() => readState().closePending, 'B close pending')
    const page = setup()
    if (!page) throw new Error('page setup missing')
    page.handleUploadClosed(a)
    const during = readState()
    check(checks, during.session === b, 'B session remains current while A arrives', during.session)
    check(checks, during.closePending === true && during.uploadClosing === true, 'A callback did not clear B close protection', { closePending: during.closePending, closing: during.uploadClosing })
    check(checks, during.businessModalActive === true, 'business navigation stays protected while B closes', during.businessModalActive)
    await waitFor(() => !readState().closePending && !readState().uploadClosing, 'B close completes', 9000)
    await sleep(100)
    const final = readState()
    check(checks, final.active.text.includes('上传文件') && !final.active.isBody, 'only B restores the header opener after its own closed callback', final.active)
    check(checks, final.businessModalActive === false, 'business navigation protection clears after B closes', final.businessModalActive)
    check(checks, (trace()?.errors || []).length === 0, 'no page errors')
    return result('B09b', 'A late callback while B is closing', checks, { a, b, during, final })
  } finally { ;(window as AnyRecord).__ui3bTraceStop?.() }
}

function installRequestLogger() {
  const existing = (window as AnyRecord).__ui3bRequestLogger
  if (existing) return existing
  const original = window.fetch
  const requests: AnyRecord[] = []
  const attempts: AnyRecord[] = []
  ;(window as AnyRecord).__ui3bRequests = requests
  ;(window as AnyRecord).__ui3bUploadAttempts = attempts
  window.fetch = async (input, init) => {
    const url = new URL(String(input), location.origin)
    const entry: AnyRecord = { at: now(), method: init?.method || 'GET', path: url.pathname }
    requests.push(entry)
    if (url.pathname.endsWith('/uploads') && entry.method === 'POST' && init?.body instanceof FormData) {
      const manifest = JSON.parse(String(init.body.get('manifest') || '{}'))
      const files = init.body.getAll('files')
      attempts.push({ at: now(), batch_id: manifest.batch_id, fileCount: files.length, files: files.map(item => (item as File).name), parser_overrides: manifest.parser_overrides, manifest })
    }
    const response = await original(input, init)
    entry.status = response.status
    entry.doneAt = now()
    return response
  }
  ;(window as AnyRecord).__ui3bRequestLogger = original
  return window.fetch
}

function addFile(name: string, size = 2048) {
  const input = document.querySelector<HTMLInputElement>('.live-upload-form input[type=file]')
  if (!input) throw new Error('file input missing')
  const transfer = new DataTransfer()
  transfer.items.add(new File([new Uint8Array(size)], name))
  input.files = transfer.files
  input.dispatchEvent(new Event('change', { bubbles: true }))
}

async function waitSubmitReady() {
  await waitFor(() => {
    const button = document.querySelector<HTMLButtonElement>('.live-upload-form button[type=submit]')
    return !!button && !button.disabled && !document.querySelector('.live-upload-form')?.textContent?.includes('正在检查同名文件')
  }, 'upload submit ready', 10000)
}

export async function runB10BusyClose() {
  const checks: Check[] = []
  installTrace()
  try {
    installRequestLogger()
    const original = window.fetch
    let posts = 0
    window.fetch = async (input, init) => {
      const url = new URL(String(input), location.origin)
      if (url.pathname.endsWith('/uploads') && (init?.method || 'GET') === 'POST') {
        posts++
        return new Promise(() => {})
      }
      return original(input, init)
    }
    document.querySelector<HTMLElement>('.kb-tabs button')?.focus()
    await openEntry('.kb-detail-actions .t-button', { focusEntry: false })
    addFile('ui3b-busy.pdf')
    await waitSubmitReady()
    const submit = document.querySelector<HTMLButtonElement>('.live-upload-form button[type=submit]')
    submit?.click()
    await waitFor(() => document.querySelector('.live-upload-form')?.textContent?.includes('正在上传并校验'), 'busy state')
    const controls = {
      closeXPresent: !!document.querySelector('.multi-format-upload-dialog .t-dialog__close'),
      footerCloseDisabled: !!document.querySelector<HTMLButtonElement>('.live-upload-form .modal-footer .t-button:first-of-type')?.disabled,
      dialogVisible: readState().dialogVisible,
      businessModalActive: readState().businessModalActive,
    }
    check(checks, posts === 1, 'exactly one upload POST was sent', posts)
    check(checks, controls.closeXPresent === false, 'X is not rendered while submitting')
    check(checks, controls.footerCloseDisabled === true, 'footer close is disabled while submitting')
    check(checks, controls.dialogVisible === true && controls.businessModalActive === true, 'dialog and business protection remain active while submitting', controls)
    clickClose('esc')
    await sleep(400)
    const afterEsc = readState()
    check(checks, afterEsc.showUpload === true && afterEsc.formPresent, 'Escape does not close during submission')
    check(checks, posts === 1, 'Escape did not send or cancel another upload request', posts)
    check(checks, (trace()?.errors || []).length === 0, 'no page errors')
    return result('B10', 'submit in progress close protection', checks, { controls, afterEsc, posts })
  } finally { ;(window as AnyRecord).__ui3bTraceStop?.() }
}

export async function runB11UnknownClose() {
  const checks: Check[] = []
  installTrace()
  try {
    installRequestLogger()
    const original = window.fetch
    let posts = 0
    window.fetch = async (input, init) => {
      const url = new URL(String(input), location.origin)
      if (url.pathname.endsWith('/uploads') && (init?.method || 'GET') === 'POST') {
        posts++
        return new Response(JSON.stringify({ code: 'upload_not_confirmed', message: '上传结果尚未确认', details: {} }), { status: 503, headers: { 'Content-Type': 'application/json' } })
      }
      return original(input, init)
    }
    document.querySelector<HTMLElement>('.kb-tabs button')?.focus()
    await openEntry('.kb-detail-actions .t-button', { focusEntry: false })
    addFile('ui3b-unknown.pdf')
    await waitSubmitReady()
    document.querySelector<HTMLButtonElement>('.live-upload-form button[type=submit]')?.click()
    await waitFor(() => document.querySelector('.live-upload-form')?.textContent?.includes('重试本批上传'), 'unknown result state', 10000)
    const unknown = {
      note: document.querySelector('.live-upload-form')?.textContent?.includes('上传结果暂未确认') || false,
      submitText: (document.querySelector<HTMLButtonElement>('.live-upload-form button[type=submit]')?.textContent || '').trim(),
      closeEnabled: !document.querySelector<HTMLButtonElement>('.live-upload-form .modal-footer .t-button:first-of-type')?.disabled,
      xPresent: !!document.querySelector('.multi-format-upload-dialog .t-dialog__close'),
    }
    check(checks, unknown.note && unknown.submitText.includes('重试本批上传'), 'unknown result keeps the explicit retry copy', unknown)
    check(checks, unknown.closeEnabled && unknown.xPresent, 'unknown result allows close and X')
    check(checks, (document.querySelector('.live-upload-form .selected-files')?.textContent || '').includes('ui3b-unknown.pdf'), 'unknown result keeps the selected file')
    clickClose('esc')
    await waitFor(() => !readState().showUpload, 'unknown result closed by Escape')
    await waitFor(() => !readState().closePending && !readState().uploadClosing, 'unknown close processed')
    await sleep(100)
    const final = readState()
    check(checks, posts === 1, 'unknown result did not auto-repeat the upload', posts)
    check(checks, final.active.text.includes('上传文件') && !final.active.isBody, 'unknown close restores the opener', final.active)
    check(checks, (trace()?.errors || []).length === 0, 'no page errors')
    return result('B11', 'unknown result -> close', checks, { unknown, final, posts })
  } finally { ;(window as AnyRecord).__ui3bTraceStop?.() }
}

export async function runB11bUnknownRetrySameBatch() {
  const checks: Check[] = []
  installTrace()
  try {
    installRequestLogger()
    const original = window.fetch
    const requests = ((window as AnyRecord).__ui3bRequests || []) as AnyRecord[]
    const loggedAttempts = ((window as AnyRecord).__ui3bUploadAttempts || []) as AnyRecord[]
    let mode: 'unknown' | 'ok' = 'unknown'
    let posts = 0
    window.fetch = async (input, init) => {
      const url = new URL(String(input), location.origin)
      if (url.pathname.endsWith('/uploads') && (init?.method || 'GET') === 'POST') {
        posts++
        const entry: AnyRecord = { at: now(), method: 'POST', path: url.pathname }
        requests.push(entry)
        if (init?.body instanceof FormData) {
          const manifest = JSON.parse(String(init.body.get('manifest') || '{}'))
          const files = init.body.getAll('files')
          loggedAttempts.push({ at: now(), batch_id: manifest.batch_id, fileCount: files.length, files: files.map(item => (item as File).name), parser_overrides: manifest.parser_overrides, manifest })
        }
        const status = mode === 'unknown' ? 503 : 201
        entry.status = status
        entry.doneAt = now()
        if (mode === 'unknown') return new Response(JSON.stringify({ code: 'upload_not_confirmed', message: '上传结果尚未确认', details: {} }), { status, headers: { 'Content-Type': 'application/json' } })
        return new Response(JSON.stringify({ batch_id: 'ui3b-batch', documents: [{ id: 'ui3b-uploaded' }] }), { status, headers: { 'Content-Type': 'application/json' } })
      }
      return original(input, init)
    }
    document.querySelector<HTMLElement>('.kb-tabs button')?.focus()
    await openEntry('.kb-detail-actions .t-button', { focusEntry: false })
    addFile('ui3b-retry.pdf')
    await waitSubmitReady()
    const submit = () => document.querySelector<HTMLButtonElement>('.live-upload-form button[type=submit]')
    submit()?.click()
    await waitFor(() => document.querySelector('.live-upload-form')?.textContent?.includes('重试本批上传'), 'unknown before retry', 10000)
    mode = 'ok'
    submit()?.click()
    await waitFor(() => !readState().showUpload, 'successful retry closes dialog', 10000)
    await waitFor(() => !readState().closePending && !readState().uploadClosing, 'successful retry close processed')
    await sleep(120)
    const attempts = ((window as AnyRecord).__ui3bUploadAttempts || []) as AnyRecord[]
    const final = readState()
    check(checks, posts === 2 && attempts.length === 2, 'unknown retry sends exactly two upload attempts', { posts, attempts })
    check(checks, attempts[0]?.batch_id === attempts[1]?.batch_id, 'retry reuses the same batch_id', attempts.map(item => item.batch_id))
    check(checks, JSON.stringify(attempts[0]?.manifest) === JSON.stringify(attempts[1]?.manifest), 'retry reuses the identical manifest')
    check(checks, attempts[0]?.fileCount === 1, 'retry keeps the same file count', attempts[0]?.fileCount)
    check(checks, final.active.text.includes('上传文件') && !final.active.isBody, 'successful retry restores the opener', final.active)
    check(checks, (trace()?.errors || []).length === 0, 'no page errors')
    return result('B11b', 'unknown result -> same-batch retry', checks, { attempts, final, posts })
  } finally { ;(window as AnyRecord).__ui3bTraceStop?.() }
}

export async function runB13RequestAudit() {
  const checks: Check[] = []
  const requests = ((window as AnyRecord).__ui3bRequests || []) as AnyRecord[]
  const attempts = ((window as AnyRecord).__ui3bUploadAttempts || []) as AnyRecord[]
  const relevant = requests.filter(item => item.path.includes('/knowledge-bases/kb-main') || item.path === '/api/v1/upload-capabilities')
  const allowed = new Set([
    '/api/v1/upload-capabilities',
    '/api/v1/knowledge-bases/kb-main/processing-defaults',
    '/api/v1/knowledge-bases/kb-main/uploads/check',
    '/api/v1/knowledge-bases/kb-main/uploads',
    '/api/v1/knowledge-bases/kb-main/documents',
  ])
  const unknown = relevant.filter(item => !allowed.has(item.path))
  check(checks, unknown.length === 0, 'no new upload/KB API path was used', unknown)
  const posts = relevant.filter(item => item.path === '/api/v1/knowledge-bases/kb-main/uploads' && item.method === 'POST')
  check(checks, posts.length === 2 && posts.every(item => item.status === 201 || item.status === 503), 'upload POST semantics are the two retry attempts only', posts)
  check(checks, attempts.length === 2 && attempts[0]?.batch_id === attempts[1]?.batch_id, 'request log preserves the same batch id', attempts.map(item => ({ batch_id: item.batch_id, fileCount: item.fileCount, files: item.files })))
  check(checks, requests.some(item => item.path.endsWith('/uploads/check') && item.method === 'POST'), 'preflight check still precedes upload')
  check(checks, requests.some(item => item.path.endsWith('/documents') && item.method === 'GET'), 'document refresh still follows upload success')
  return result('B13', 'request and data semantics', checks, { requests, attempts })
}

export async function runB12SuccessFallback() {
  const checks: Check[] = []
  installTrace()
  try {
    installRequestLogger()
    const original = window.fetch
    let uploaded = false
    let posts = 0
    window.fetch = async (input, init) => {
      const url = new URL(String(input), location.origin)
      if (url.pathname === '/api/v1/knowledge-bases/kb-empty/uploads' && (init?.method || 'GET') === 'POST') {
        posts++
        uploaded = true
        return new Response(JSON.stringify({ batch_id: 'ui3b-success-batch', documents: [{ id: 'ui3b-success-doc' }] }), { status: 201, headers: { 'Content-Type': 'application/json' } })
      }
      if (url.pathname === '/api/v1/knowledge-bases/kb-empty/documents' && (init?.method || 'GET') === 'GET' && uploaded) {
        return new Response(JSON.stringify({ items: [{
          id: 'ui3b-success-doc', knowledge_base_id: 'kb-empty', batch_id: 'ui3b-success-batch', filename: '上传成功.pdf', format: 'pdf', size_bytes: 2048,
          page_count: 1, created_at: '2026-11-08T00:00:00Z', source_file_id: 'ui3b-success-source', current_draft_set_id: null,
          task: { id: 'ui3b-success-task', knowledge_base_id: 'kb-empty', document_id: 'ui3b-success-doc', filename: '上传成功.pdf', format: 'pdf', received_files: 1,
            parsed_pages: null, source_page_count: 1, status: 'awaiting_parser', stage: 'waiting_parser_dispatch', mineru_mode: 'pipeline', created_at: '2026-11-08T00:00:00Z',
            updated_at: '2026-11-08T00:00:00Z', started_at: null, dispatch_attempts: 0, dispatch_error_code: null, error_code: null, error_message: null, config_fingerprint: null },
        }], total: 1, limit: 50, offset: 0 }), { status: 200, headers: { 'Content-Type': 'application/json' } })
      }
      return original(input, init)
    }
    document.querySelector<HTMLElement>('.kb-back-link')?.focus()
    const open = await openEntry('.kb-doc-empty .t-button', { focusEntry: false })
    addFile('ui3b-success.pdf')
    await waitSubmitReady()
    document.querySelector<HTMLButtonElement>('.live-upload-form button[type=submit]')?.click()
    await waitFor(() => !readState().showUpload, 'successful upload closes dialog', 10000)
    await waitFor(() => !readState().closePending && !readState().uploadClosing, 'successful upload close processed')
    await waitFor(() => !!document.querySelector('.kb-upload-notice'), 'upload notice visible')
    await waitFor(() => !document.querySelector('.kb-doc-empty .t-button'), 'empty-state upload entry removed after refresh', 10000)
    await sleep(150)
    const final = readState()
    const notice = (document.querySelector('.kb-upload-notice')?.textContent || '').replace(/\s+/g, ' ').trim()
    check(checks, posts === 1, 'successful upload sent one POST', posts)
    check(checks, notice.includes('已接收 1 份文件'), 'upload notice is visible with the received count', notice)
    check(checks, !document.querySelector('.kb-doc-empty .t-button'), 'empty-state opener disappeared after the document list refresh')
    check(checks, headerUploadIsActive(), 'focus falls back to the header upload after the empty opener disappears', final.active)
    check(checks, !final.active.isBody && final.active.focusVisible, 'success fallback focus is visible and not BODY')
    check(checks, (trace()?.errors || []).length === 0, 'no page errors')
    return result('B12', 'successful upload -> close focus fallback', checks, { open, notice, final, posts })
  } finally { ;(window as AnyRecord).__ui3bTraceStop?.() }
}

export async function runSupplementaryBlankClick() {
  const checks: Check[] = []
  installTrace()
  try {
    document.querySelector<HTMLElement>('.kb-tabs button')?.focus()
    await openEntry('.kb-detail-actions .t-button', { focusEntry: false })
    clickClose('x')
    await waitFor(() => readState().closePending, 'blank-click close pending')
    await sleep(30)
    const before = readState()
    const tracedBeforeBlank = (trace()?.events || []).length
    const blank = document.querySelector<HTMLElement>('.kb-detail-desc')
    blank?.click()
    await sleep(50)
    const blankFocusEvents = (trace()?.events || []).slice(tracedBeforeBlank).filter(item => item.event === 'focusin')
    const during = readState()
    await waitFor(() => !readState().closePending && !readState().uploadClosing, 'blank-click close processed')
    await sleep(100)
    const final = readState()
    check(checks, blankFocusEvents.length === 0, 'non-focusable blank click emitted no focusin before close restore', blankFocusEvents)
    check(checks, final.userMoved === false, 'blank click is not recorded as a focus move')
    check(checks, final.active.text.includes('上传文件') && !final.active.isBody, 'blank click does not block the close restore', final.active)
    return result('SUP-blank', 'programmatic click on non-focusable blank during close', checks, { before, during, final, note: 'The blank click is delivered directly to the page element, has no focus target, and emits no focusin; the page therefore treats it as no user focus move and restores the opener. This is recorded separately from B06 focusin checks.' })
  } finally { ;(window as AnyRecord).__ui3bTraceStop?.() }
}

export async function clickCloseAndReturnBlankPoint() {
  installTrace()
  document.querySelector<HTMLElement>('.kb-tabs button')?.focus()
  await openEntry('.kb-detail-actions .t-button', { focusEntry: false })
  clickClose('x')
  await waitFor(() => readState().closePending, 'blank pointer close pending')
  const blank = document.querySelector<HTMLElement>('.kb-detail-desc')
  if (!blank) throw new Error('blank description target missing after close start')
  const rect = blank.getBoundingClientRect()
  const point = { x: rect.x + Math.min(rect.width / 2, 160), y: rect.y + rect.height / 2 }
  return { point, blank: describe(blank), topAtPoint: describe(document.elementFromPoint(point.x, point.y)), closePending: readState().closePending }
}

export async function finishSupplementaryBlankPointer() {
  const checks: Check[] = []
  try {
    const during = readState()
    await waitFor(() => !readState().closePending && !readState().uploadClosing, 'blank pointer close processed')
    await sleep(100)
    const final = readState()
    const focusEvents = (trace()?.events || []).filter(item => item.event === 'focusin')
    check(checks, final.active.text.includes('上传文件') && !final.active.isBody, 'real pointer at the blank coordinates does not block close restore', final.active)
    check(checks, final.userMoved === false, 'real pointer at the blank coordinates is not recorded as user movement')
    return result('SUP-blank-pointer', 'real pointer at blank coordinates while close transition remains', checks, { during, final, focusEvents, note: 'The runner records topAtPoint (close start) and topBeforeClick (immediately before the real click). If the closing dialog still covers the page, the pointer does not reach the blank; SUP-blank separately records programmatic delivery to the blank and its no-focusin semantics. This scenario is not evidence that a real blank click occurred when the topmost element is the dialog.' })
  } finally { ;(window as AnyRecord).__ui3bTraceStop?.() }
}

function noticeText() {
  return (document.querySelector('.kb-upload-notice')?.textContent || '').replace(/\s+/g, ' ').trim()
}

function currentKbId() {
  const matched = /^\/knowledge-bases\/([^/]+)/.exec(location.pathname)
  return matched?.[1] || ''
}

function countDocumentGets(kbId: string) {
  const requests = ((window as AnyRecord).__ui3bRequests || []) as AnyRecord[]
  return requests.filter(item => item.method === 'GET' && item.path === `/api/v1/knowledge-bases/${kbId}/documents`).length
}

function staleUploadResponse(status: number) {
  if (status === 201) return new Response(JSON.stringify({ batch_id: 'ui3b-stale-batch', documents: [{ id: 'ui3b-stale-document' }] }), { status, headers: { 'Content-Type': 'application/json' } })
  return new Response(JSON.stringify({ code: 'upload_not_confirmed', message: '上传结果尚未确认', details: {} }), { status, headers: { 'Content-Type': 'application/json' } })
}

async function prepareStalePendingUpload() {
  installRequestLogger()
  const requests = ((window as AnyRecord).__ui3bRequests || []) as AnyRecord[]
  const attempts = ((window as AnyRecord).__ui3bUploadAttempts || []) as AnyRecord[]
  const original = window.fetch
  const kbId = currentKbId()
  const pending: AnyRecord = { kbId, requests, attempts, entry: undefined, resolveHttp: undefined }
  window.fetch = async (input, init) => {
    const url = new URL(String(input), location.origin)
    if (url.pathname.endsWith('/uploads') && (init?.method || 'GET') === 'POST') {
      const entry: AnyRecord = { at: now(), method: 'POST', path: url.pathname }
      requests.push(entry)
      pending.entry = entry
      if (init?.body instanceof FormData) {
        const manifest = JSON.parse(String(init.body.get('manifest') || '{}'))
        const files = init.body.getAll('files')
        attempts.push({ at: now(), batch_id: manifest.batch_id, fileCount: files.length, files: files.map(item => (item as File).name), manifest })
      }
      return new Promise<Response>(resolve => {
        pending.resolveHttp = (status: number) => {
          entry.status = status
          entry.doneAt = now()
          resolve(staleUploadResponse(status))
        }
      })
    }
    return original(input, init)
  }
  document.querySelector<HTMLElement>('.kb-tabs button')?.focus()
  const opened = await openEntry('.kb-detail-actions .t-button', { focusEntry: false })
  addFile('ui3b-stale.pdf')
  await waitSubmitReady()
  const before = readState()
  const docsBefore = countDocumentGets(kbId)
  const noticeBefore = noticeText()
  document.querySelector<HTMLButtonElement>('.live-upload-form button[type=submit]')?.click()
  await waitFor(() => document.querySelector('.live-upload-form')?.textContent?.includes('正在上传并校验'), 'stale upload pending', 10000)
  if (!pending.resolveHttp) throw new Error('pending upload resolver missing')
  pending.resolve = (status: number) => (pending.resolveHttp as (status: number) => void)(status)
  ;(window as AnyRecord).__ui3bPendingUpload = pending
  return { kbId, session: before.session, route: before.path, docsBefore, noticeBefore, opened: opened.opened, attempts }
}

async function resolvePendingUpload(status: number, settleMs = 900, countKbId?: string) {
  const pending = (window as AnyRecord).__ui3bPendingUpload as AnyRecord | undefined
  if (!pending?.resolve) throw new Error('no pending upload')
  pending.resolve(status)
  await sleep(60)
  const immediate = readState()
  await sleep(Math.max(0, settleMs - 60))
  return {
    immediate,
    final: readState(),
    docs: countDocumentGets(countKbId || String(pending.kbId)),
    notice: noticeText(),
    requests: pending.requests as AnyRecord[],
    attempts: pending.attempts as AnyRecord[],
    path: location.pathname,
  }
}

async function navigateToKnowledgeBase(id: string, name: string) {
  const page = setup()
  if (!page?.router) throw new Error('page router missing')
  await page.router.push('/knowledge-bases/' + id)
  await waitFor(() => location.pathname === '/knowledge-bases/' + id, 'route to ' + id, 10000)
  await waitFor(() => (document.querySelector('.kb-detail-head h1')?.textContent || '').includes(name), 'detail ' + name, 12000)
  await sleep(450)
  return readState()
}

async function navigateHome() {
  const page = setup()
  if (!page?.router) throw new Error('page router missing')
  await page.router.push('/')
  await waitFor(() => location.pathname === '/', 'route to /', 10000)
  await waitFor(() => !!document.querySelector('.kb-page-head'), 'knowledge list page', 10000)
  await sleep(350)
  return readState()
}

export async function runStaleCrossKbSuccess() {
  const checks: Check[] = []
  installTrace()
  try {
    const prepared = await prepareStalePendingUpload()
    const b = await navigateToKnowledgeBase('kb-import', '产品与运营知识库')
    const bDocs = countDocumentGets('kb-import')
    const resolved = await resolvePendingUpload(201, 900, 'kb-import')
    check(checks, b.path === '/knowledge-bases/kb-import', 'route reached B before resolving A', b)
    check(checks, resolved.path === '/knowledge-bases/kb-import', 'stale A success did not navigate back to A', resolved)
    check(checks, resolved.notice === '', 'stale A success did not write a notice on B', resolved.notice)
    check(checks, resolved.docs === bDocs, 'stale A success did not refresh B documents', { before: bDocs, after: resolved.docs })
    check(checks, resolved.final.session !== prepared.session, 'A session was invalidated on cross-KB navigation', { a: prepared.session, b: resolved.final.session })
    check(checks, !resolved.final.dialogVisible && !resolved.final.showUpload, 'stale A success did not open or close a dialog on B', resolved.final)
    check(checks, (trace()?.errors || []).length === 0, 'no page errors')
    return result('STALE-cross-success', 'A upload pending -> route B -> A success arrives', checks, { prepared, b, bDocs, resolved })
  } finally { ;(window as AnyRecord).__ui3bTraceStop?.() }
}

export async function runStaleCrossKbFailure() {
  const checks: Check[] = []
  installTrace()
  try {
    const prepared = await prepareStalePendingUpload()
    const b = await navigateToKnowledgeBase('kb-import', '产品与运营知识库')
    const bDocs = countDocumentGets('kb-import')
    const resolved = await resolvePendingUpload(503, 900, 'kb-import')
    check(checks, resolved.path === '/knowledge-bases/kb-import', 'stale A failure did not navigate back to A', resolved)
    check(checks, resolved.notice === '', 'stale A failure did not write a notice on B', resolved.notice)
    check(checks, resolved.docs === bDocs, 'stale A failure did not refresh B documents', { before: bDocs, after: resolved.docs })
    check(checks, !resolved.final.dialogVisible && !resolved.final.showUpload, 'stale A failure did not open a dialog on B', resolved.final)
    check(checks, resolved.final.session !== prepared.session, 'cross-KB navigation invalidated the A session after failure', { old: prepared.session, current: resolved.final.session })
    check(checks, (trace()?.errors || []).length === 0, 'no page errors')
    return result('STALE-cross-failure', 'A upload pending -> route B -> A failure arrives', checks, { prepared, b, bDocs, resolved })
  } finally { ;(window as AnyRecord).__ui3bTraceStop?.() }
}

export async function runStaleAwayAndBack() {
  const checks: Check[] = []
  installTrace()
  try {
    const prepared = await prepareStalePendingUpload()
    await navigateToKnowledgeBase('kb-import', '产品与运营知识库')
    const a = await navigateToKnowledgeBase('kb-main', '欧盟合规与清关')
    const aDocs = countDocumentGets('kb-main')
    const resolved = await resolvePendingUpload(201)
    check(checks, resolved.path === '/knowledge-bases/kb-main', 'A->B->A kept the current route A', resolved)
    check(checks, resolved.notice === '', 'A->B->A stale callback wrote no notice', resolved.notice)
    check(checks, resolved.docs === aDocs, 'A->B->A stale callback did not refresh A documents', { before: aDocs, after: resolved.docs })
    check(checks, !resolved.final.dialogVisible && !resolved.final.showUpload, 'A->B->A stale callback did not open a dialog', resolved.final)
    check(checks, resolved.final.session !== prepared.session, 'A->B->A invalidated the old session', { old: prepared.session, current: resolved.final.session })
    check(checks, (trace()?.errors || []).length === 0, 'no page errors')
    return result('STALE-away-back', 'A->B->A without reopening upload', checks, { prepared, a, aDocs, resolved })
  } finally { ;(window as AnyRecord).__ui3bTraceStop?.() }
}

export async function runStaleWhileBOpen() {
  const checks: Check[] = []
  installTrace()
  try {
    const prepared = await prepareStalePendingUpload()
    const b = await navigateToKnowledgeBase('kb-import', '产品与运营知识库')
    const bOpen = await openEntry('.kb-detail-actions .t-button', { ambient: '.kb-tabs button' })
    const bSession = bOpen.opened.session
    const bDocs = countDocumentGets('kb-import')
    const resolved = await resolvePendingUpload(201, 900, 'kb-import')
    const final = readState()
    check(checks, final.path === '/knowledge-bases/kb-import', 'B route stayed current', final.path)
    check(checks, final.session === bSession, 'B kept its current session', { bSession, current: final.session })
    check(checks, final.showUpload === true && final.dialogVisible === true, 'B dialog stayed open', final)
    check(checks, final.active.inForm, 'B kept focus inside its form', final.active)
    check(checks, final.businessModalActive === true, 'B protection stayed active', final.businessModalActive)
    check(checks, noticeText() === '', 'stale A success wrote no notice while B is open')
    check(checks, countDocumentGets('kb-import') === bDocs, 'stale A success did not refresh B documents while B is open')
    check(checks, (trace()?.errors || []).length === 0, 'no page errors')
    const close = await closeAndWait('x')
    check(checks, close.final.active.text.includes('上传文件') && !close.final.active.isBody, 'B still closes and restores its own opener', close.final.active)
    return result('STALE-while-b-open', 'A stale success while B dialog is open', checks, { prepared, b, bOpen, bSession, bDocs, resolved, close })
  } finally { ;(window as AnyRecord).__ui3bTraceStop?.() }
}

export async function runStaleWhileBClosing() {
  const checks: Check[] = []
  installTrace()
  try {
    const prepared = await prepareStalePendingUpload()
    const b = await navigateToKnowledgeBase('kb-import', '产品与运营知识库')
    const bOpen = await openEntry('.kb-detail-actions .t-button', { ambient: '.kb-tabs button' })
    const bSession = bOpen.opened.session
    const bDocs = countDocumentGets('kb-import')
    clickClose('x')
    await waitFor(() => readState().closePending, 'B close pending')
    const beforeResolve = readState()
    const resolved = await resolvePendingUpload(201, 300, 'kb-import')
    const during = resolved.immediate
    check(checks, beforeResolve.closePending === true && beforeResolve.uploadClosing === true, 'B was closing before A callback', beforeResolve)
    check(checks, during.session === bSession, 'A callback did not replace B session while B closes', { bSession, during: during.session })
    check(checks, during.closePending === true && during.uploadClosing === true, 'A callback did not clear B close protection', during)
    check(checks, during.businessModalActive === true, 'A callback did not clear B business protection', during.businessModalActive)
    await waitFor(() => !readState().closePending && !readState().uploadClosing, 'B close completed', 9000)
    await sleep(100)
    const final = readState()
    check(checks, final.path === '/knowledge-bases/kb-import', 'B route stayed current after stale A callback', final.path)
    check(checks, final.active.text.includes('上传文件') && !final.active.isBody, 'B restored only its own opener after close', final.active)
    check(checks, noticeText() === '', 'stale A success wrote no notice while B closed')
    check(checks, countDocumentGets('kb-import') === bDocs, 'stale A success did not refresh B documents while B closed')
    check(checks, (trace()?.errors || []).length === 0, 'no page errors')
    return result('STALE-while-b-closing', 'A stale success while B is closing', checks, { prepared, b, bOpen, bSession, bDocs, beforeResolve, resolved, final })
  } finally { ;(window as AnyRecord).__ui3bTraceStop?.() }
}

export async function runStaleAfterUnmount() {
  const checks: Check[] = []
  installTrace()
  try {
    const prepared = await prepareStalePendingUpload()
    const home = await navigateHome()
    const resolved = await resolvePendingUpload(201)
    check(checks, home.path === '/', 'page unmounted to the knowledge list before A callback')
    check(checks, resolved.path === '/', 'stale A success did not navigate back after page unmount', resolved)
    check(checks, resolved.notice === '', 'stale A success wrote no notice after page unmount')
    check(checks, !resolved.final.dialogPresent && !resolved.final.dialogVisible, 'stale A success opened no dialog after page unmount', resolved.final)
    check(checks, (trace()?.errors || []).length === 0, 'no page errors')
    return result('STALE-after-unmount', 'A upload pending -> page unmounted -> A success', checks, { prepared, home, resolved })
  } finally { ;(window as AnyRecord).__ui3bTraceStop?.() }
}

export async function runStaleAfterPermissionChange() {
  const checks: Check[] = []
  installTrace()
  let restoreIdentity: (() => void) | undefined
  try {
    const prepared = await prepareStalePendingUpload()
    const auth = await import('../src/api/auth')
    const original = auth.identity.value
    if (!original) throw new Error('auth identity missing')
    restoreIdentity = () => { auth.identity.value = original }
    auth.identity.value = { ...original, account: { ...original.account, role: 'member' } } as typeof original
    await waitFor(() => !document.querySelector('.multi-format-upload-dialog'), 'permission change unmounted dialog', 5000)
    await sleep(250)
    const resolved = await resolvePendingUpload(201)
    check(checks, resolved.path === '/knowledge-bases/kb-main', 'permission change kept the current route', resolved.path)
    check(checks, resolved.notice === '', 'stale A success wrote no notice after permission loss')
    check(checks, !resolved.final.dialogVisible && !resolved.final.showUpload, 'stale A success reopened no dialog after permission loss', resolved.final)
    check(checks, resolved.final.session !== prepared.session, 'permission loss invalidated the old session', { old: prepared.session, current: resolved.final.session })
    check(checks, (trace()?.errors || []).length === 0, 'no page errors')
    return result('STALE-permission', 'A upload pending -> permission lost -> A success', checks, { prepared, resolved })
  } finally {
    restoreIdentity?.()
    ;(window as AnyRecord).__ui3bTraceStop?.()
  }
}

export async function runStaleAfterLoadDetail() {
  const checks: Check[] = []
  installTrace()
  try {
    const prepared = await prepareStalePendingUpload()
    const page = setup()
    if (!page) throw new Error('page setup missing')
    await page.loadDetail()
    await waitFor(() => (document.querySelector('.kb-detail-head h1')?.textContent || '').includes('欧盟合规与清关'), 'detail reloaded', 12000)
    await sleep(350)
    const aDocs = countDocumentGets('kb-main')
    const resolved = await resolvePendingUpload(201)
    check(checks, resolved.path === '/knowledge-bases/kb-main', 'page reload kept the current route', resolved.path)
    check(checks, resolved.notice === '', 'stale A success wrote no notice after page reload')
    check(checks, resolved.docs === aDocs, 'stale A success did not refresh documents after page reload', { before: aDocs, after: resolved.docs })
    check(checks, !resolved.final.dialogVisible && !resolved.final.showUpload, 'stale A success reopened no dialog after page reload', resolved.final)
    check(checks, resolved.final.session !== prepared.session, 'page reload invalidated the old session', { old: prepared.session, current: resolved.final.session })
    check(checks, (trace()?.errors || []).length === 0, 'no page errors')
    return result('STALE-after-reload', 'A upload pending -> page loadDetail/reload -> A success', checks, { prepared, aDocs, resolved })
  } finally { ;(window as AnyRecord).__ui3bTraceStop?.() }
}

export async function runSupplementaryVifUnmount() {
  const checks: Check[] = []
  installTrace()
  let restoreIdentity: (() => void) | undefined
  try {
    document.querySelector<HTMLElement>('.kb-tabs button')?.focus()
    await openEntry('.kb-detail-actions .t-button', { focusEntry: false })
    const before = readState()
    const auth = await import('../src/api/auth')
    const original = auth.identity.value
    if (!original) throw new Error('auth identity missing')
    restoreIdentity = () => { auth.identity.value = original }
    auth.identity.value = { ...original, account: { ...original.account, role: 'member' } } as typeof original
    await waitFor(() => !document.querySelector('.multi-format-upload-dialog'), 'v-if unmounted upload wrapper', 5000)
    await sleep(250)
    const during = readState()
    const page = setup()
    check(checks, during.showUpload === false, 'v-if unmount discarded the open session', during.showUpload)
    check(checks, during.closePending === false && during.uploadClosing === false, 'v-if unmount cleared close tracking')
    check(checks, !page?.uploadFocusListener, 'v-if unmount removed the focus listener')
    check(checks, !during.dialogPresent && !during.dialogVisible, 'upload dialog is gone while non-admin', during)
    restoreIdentity()
    await sleep(250)
    const restored = readState()
    check(checks, !restored.dialogVisible && !restored.showUpload, 'restoring admin does not reopen the discarded dialog')
    check(checks, (trace()?.errors || []).length === 0, 'no page errors during v-if unmount')
    return result('SUP-vif', 'v-if unmount while upload is open', checks, { before, during, restored })
  } finally {
    restoreIdentity?.()
    ;(window as AnyRecord).__ui3bTraceStop?.()
  }
}
