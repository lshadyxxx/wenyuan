// UI2 main-chain frame assertions.
// Loaded through Vite in a real browser: import('/tests/ui2Frame.browser.ts').
// The caller supplies the route and the isolated /api/ fixture; this file only
// reads the rendered DOM. It is never part of the production build.

interface CheckLog {
  label: string
  ok: true
  detail?: Record<string, unknown>
}

const checks: CheckLog[] = []

function round(value: number) {
  return Math.round(value * 100) / 100
}

function fail(message: string): never {
  throw new Error('UI2 assertion failed: ' + message)
}

function check(value: unknown, message: string): asserts value {
  if (!value) fail(message)
}

function equal(actual: unknown, expected: unknown, message: string) {
  if (JSON.stringify(actual) !== JSON.stringify(expected)) {
    fail(message + ': ' + JSON.stringify({ actual, expected }))
  }
}

function pass(label: string, detail?: Record<string, unknown>) {
  checks.push({ label, ok: true, ...(detail ? { detail } : {}) })
}

function report() {
  const fixtureWindow = window as unknown as { __UI0_UNMATCHED__?: unknown[]; __UI0_ERRORS__?: unknown[] }
  return {
    passed: checks.length,
    checks: checks.map(item => item.label),
    details: checks.slice(),
    viewport: { width: innerWidth, height: innerHeight, dpr: devicePixelRatio },
    wide: matchMedia('(min-width: 901px)').matches,
    fixture: {
      unmatched: Array.isArray(fixtureWindow.__UI0_UNMATCHED__) ? fixtureWindow.__UI0_UNMATCHED__.length : null,
      errors: Array.isArray(fixtureWindow.__UI0_ERRORS__) ? fixtureWindow.__UI0_ERRORS__.length : null,
    },
  }
}

function element<T extends Element = HTMLElement>(selector: string): T {
  const found = document.querySelector<T>(selector)
  if (!found) fail('missing element: ' + selector)
  return found
}

function elements<T extends Element = HTMLElement>(selector: string): T[] {
  return [...document.querySelectorAll<T>(selector)]
}

function styleOf(selector: string) {
  return getComputedStyle(element(selector))
}

function rectOf(selector: string) {
  return element(selector).getBoundingClientRect()
}

function assertNoOverflow(label: string) {
  const root = document.documentElement
  check(root.scrollWidth <= root.clientWidth + 1, label + ': document scrollWidth ' + root.scrollWidth + ' > clientWidth ' + root.clientWidth)
  pass(label, { scrollWidth: root.scrollWidth, clientWidth: root.clientWidth })
}

function assertTopbar() {
  const topbar = styleOf('.topbar')
  const height = rectOf('.topbar').height
  check(Math.abs(height - 64) <= 1, 'topbar height must be 64, got ' + round(height))
  equal(styleOf('.breadcrumbs').fontSize, '13px', 'breadcrumbs font-size')
  equal(styleOf('.breadcrumbs').color, 'rgb(83, 97, 89)', 'breadcrumbs color')
  pass('shared topbar', { height: round(height), topbarFont: topbar.fontSize, breadcrumb: styleOf('.breadcrumbs').fontSize })
}

function assertSecondary(selector: string, label: string) {
  const style = styleOf(selector), rect = rectOf(selector)
  equal(style.fontSize, '14px', label + ' font-size')
  equal(style.fontWeight, '600', label + ' font-weight')
  check(Math.abs(rect.height - 44) <= 1, label + ' height must be 44, got ' + round(rect.height))
  equal(style.backgroundColor, 'rgb(255, 253, 247)', label + ' background')
  equal(style.color, 'rgb(30, 43, 37)', label + ' color')
  pass(label, { fontSize: style.fontSize, fontWeight: style.fontWeight, height: round(rect.height) })
}

function assertPrimary(selector: string, label: string) {
  const style = styleOf(selector), rect = rectOf(selector)
  equal(style.fontSize, '14px', label + ' font-size')
  equal(style.fontWeight, '600', label + ' font-weight')
  check(Math.abs(rect.height - 44) <= 1, label + ' height must be 44, got ' + round(rect.height))
  equal(style.backgroundColor, 'rgb(23, 107, 74)', label + ' background')
  pass(label, { fontSize: style.fontSize, fontWeight: style.fontWeight, height: round(rect.height) })
}

function assertUi2Shell() {
  const shell = element('.shell')
  check(shell.classList.contains('ui2-frame'), 'main-chain shell is missing ui2-frame')
  check(!/ui2/i.test(document.body.className), 'body must not receive a UI2 class: ' + document.body.className)
  pass('explicit ui2 shell', { shell: shell.className, body: document.body.className })
}

export function resetUi2Checks() {
  checks.length = 0
}

/** Shared frame + page-specific operation hierarchy for the current route. */
export function runUi2FrameAssertions() {
  assertUi2Shell()
  assertTopbar()
  assertNoOverflow('frame overflow')

  if (document.querySelector('.kb-page-head')) {
    equal(styleOf('.kb-page-head h1').fontSize, '28px', '01 H1 size')
    equal(styleOf('.kb-page-head h1').fontWeight, '650', '01 H1 weight')
    assertSecondary('.kb-head-actions .t-button', '01 create secondary')
    assertPrimary('.kb-head-actions .kb-button-primary', '01 start primary')
  } else if (document.querySelector('.kb-detail-head')) {
    equal(styleOf('.kb-detail-head h1').fontSize, '28px', '01 detail H1 size')
    assertSecondary('.kb-detail-actions .t-button', '01 detail upload secondary')
    assertPrimary('.kb-detail-actions .kb-button-primary', '01 detail ask primary')
    equal(styleOf('.kb-back-link').fontSize, '13px', '01 detail back link')
  } else if (document.querySelector('.import-workbench')) {
    const header = rectOf('.import-workbench-header')
    check(header.height <= 150, '06 header height must be <=150, got ' + round(header.height))
    check(document.querySelectorAll('.import-process-guide').length === 1, '06 guide must not be duplicated')
    check(document.querySelector('.import-workbench-toolbar') !== null, '06 toolbar missing')
    check(document.querySelectorAll('.import-record-list').length === 1, '06 record list must stay single')
    assertPrimary('.import-primary-action', '06 upload primary')
    const grid = styleOf('.import-workbench-grid')
    const columnCount = grid.gridTemplateColumns.trim().split(/\s+/).length
    if (innerWidth >= 1180) {
      check(columnCount >= 2, '06 wide grid must keep two columns: ' + grid.gridTemplateColumns)
      equal(styleOf('.import-process-guide').position, 'sticky', '06 wide guide position')
    } else {
      equal(columnCount, 1, '06 narrow grid must be one column: ' + grid.gridTemplateColumns)
      equal(styleOf('.import-process-guide').position, 'static', '06 narrow guide position')
      const list = rectOf('.import-record-list'), guide = rectOf('.import-process-guide')
      check(list.width >= 700, '06 narrow list width must be >=700, got ' + round(list.width))
      check(guide.top > list.bottom, '06 narrow guide must be below the record list')
    }
  } else if (document.querySelector('.document-detail-page')) {
    equal(styleOf('.document-detail-title h1').fontSize, '22px', '02 document title size')
    equal(styleOf('.document-detail-title h1').fontWeight, '650', '02 document title weight')
    assertSecondary('.document-detail-actions .t-button', '02 view-original secondary')
    if (document.querySelector('.draft-confirmall .t-button')) assertPrimary('.draft-confirmall .t-button', '02 confirm-all primary')
    equal(styleOf('.page .section-tabs button').fontSize, '14px', '02 tabs font-size')
  } else if (document.querySelector('.chat-layout')) {
    check(document.querySelector('.reading-ui1') !== null, '03 reading-ui1 marker missing')
    equal(styleOf('#chat-title').fontSize, '14px', '03 chat title size')
    pass('03 chat layout')
  }

  return report()
}

function draftMetrics() {
  const reading = element('.draft-reading').getBoundingClientRect()
  const card = element('.draft-content-card').getBoundingClientRect()
  const heading = element('.draft-reading .rich-markdown h2').getBoundingClientRect()
  const paragraph = element('.draft-reading .rich-markdown p').getBoundingClientRect()
  const visible = (rect: DOMRect) => Math.max(0, Math.min(innerHeight, rect.bottom) - Math.max(0, rect.top))
  return {
    readingTop: reading.top,
    cardTop: card.top,
    headingTop: heading.top,
    headingVisible: visible(heading),
    paragraphTop: paragraph.top,
    paragraphVisible: visible(paragraph),
    readingWidth: reading.width,
    groups: elements('.draft-nav-group').length,
    quick: document.querySelector('.draft-mini') ? {
      fontSize: styleOf('.draft-mini').fontSize,
      width: rectOf('.draft-mini').width,
      height: rectOf('.draft-mini').height,
    } : null,
  }
}

/** 02 at 1023: skip button, group semantics, quick-confirm preservation and jump. */
export async function runUi2ReviewAssertions() {
  assertUi2Shell()
  assertNoOverflow('02 overflow')
  const skip = element<HTMLButtonElement>('.ui2-draft-skip')
  check(getComputedStyle(skip).display !== 'none', '02 skip must be visible at 1023')
  check(!skip.disabled, '02 skip must be enabled when a reading target exists')
  check(Math.abs(skip.getBoundingClientRect().height - 36) <= 1, '02 skip height must be 36')
  equal((skip.textContent || '').trim(), '跳到正文', '02 skip label')
  const before = draftMetrics()
  check(before.groups === 3, '02 must keep three group headings, got ' + before.groups)
  check(before.quick !== null, '02 quick-confirm control missing')
  // UI3-A approved desktop target: 12px, at least 44x30. The pre-UI3
  // 11px / 22.35 target remains asserted only below 901px.
  equal(before.quick?.fontSize, '12px', '02 quick-confirm font-size must be 12px on desktop')
  check((before.quick?.width || 0) >= 44, '02 quick-confirm width must be at least 44, got ' + round(before.quick?.width || 0))
  check((before.quick?.height || 0) >= 29.9, '02 quick-confirm height must be at least 30, got ' + round(before.quick?.height || 0))
  check(before.paragraphVisible === 0, '02 initial body should be below the fold at 1023, got ' + round(before.paragraphVisible))

  skip.click()
  await new Promise<void>(resolve => requestAnimationFrame(() => requestAnimationFrame(() => resolve())))
  await new Promise<void>(resolve => setTimeout(resolve, 160))
  const after = draftMetrics()
  check(after.readingTop <= 40, '02 skip did not move reading to the top: ' + round(after.readingTop))
  check(after.headingVisible >= 30, '02 skip did not reveal the first heading: ' + round(after.headingVisible))
  check(after.paragraphVisible >= 50, '02 skip did not reveal the first paragraph: ' + round(after.paragraphVisible))
  check(after.readingWidth >= 740, '02 reading width below 740: ' + round(after.readingWidth))
  check((document.activeElement as HTMLElement | null)?.classList.contains('draft-reading'), '02 focus did not move to .draft-reading')
  equal(after.groups, 3, '02 group headings changed after skip')
  assertNoOverflow('02 overflow after skip')
  pass('02 skip to body', {
    before: { readingTop: round(before.readingTop), paragraphVisible: round(before.paragraphVisible), groups: before.groups, quick: before.quick },
    after: { readingTop: round(after.readingTop), headingVisible: round(after.headingVisible), paragraphVisible: round(after.paragraphVisible), readingWidth: round(after.readingWidth), groups: after.groups },
  })
  return report()
}

/** 02 no-target states: absent when there is no draft/processing panel. */
export function runUi2ReviewNoTargetAssertions(kind: 'no-draft' | 'processing') {
  const skip = document.querySelector('.ui2-draft-skip')
  check(!skip, '02 skip must not render for ' + kind)
  pass('02 skip absent: ' + kind)
  return report()
}

async function waitForSelector<T extends Element = HTMLElement>(selector: string, timeout = 9000): Promise<T> {
  const started = performance.now()
  while (performance.now() - started < timeout) {
    const found = document.querySelector<T>(selector)
    if (found) return found
    await new Promise<void>(resolve => setTimeout(resolve, 50))
  }
  fail('timeout waiting for ' + selector)
}

/** 02 real slow draft load: skip renders disabled, click is a no-op, then enables. */
export async function runUi2SlowLoadingAssertions() {
  const skip = element<HTMLButtonElement>('.ui2-draft-skip')
  const fixtureWindow = window as unknown as { __UI0_ERRORS__?: unknown[] }
  check(!document.querySelector('.draft-reading'), 'slow loading: .draft-reading must still be absent')
  check((document.body.textContent || '').includes('正在读取持久化草稿'), 'slow loading: draft loading status is missing')
  check(skip.disabled, 'slow loading: skip must be disabled while the draft is loading')

  const errorsBefore = fixtureWindow.__UI0_ERRORS__?.length ?? 0
  skip.disabled = false
  skip.dispatchEvent(new MouseEvent('click', { bubbles: true }))
  skip.disabled = true
  await new Promise<void>(resolve => requestAnimationFrame(() => resolve()))
  check(!document.querySelector('.draft-reading'), 'slow loading: click must not create a target')
  equal(fixtureWindow.__UI0_ERRORS__?.length ?? 0, errorsBefore, 'slow loading: click raised a page error')

  const reading = await waitForSelector<HTMLElement>('.draft-reading')
  check(reading.getClientRects().length > 0, 'slow loading: reading must become visible')
  const enableStarted = performance.now()
  for (let index = 0; index < 30 && skip.disabled; index++) await new Promise<void>(resolve => setTimeout(resolve, 100))
  const waitedMs = Math.round(performance.now() - enableStarted)
  const current = document.querySelector<HTMLButtonElement>('.ui2-draft-skip')
  const rects = reading.getClientRects().length
  check(!skip.disabled, 'slow loading: skip must enable after the draft loads: ' + JSON.stringify({
    disabled: skip.disabled, sameNode: current === skip, readingRects: rects,
    readingDisplay: getComputedStyle(reading).display, statusText: document.querySelector('[role="status"]')?.textContent?.slice(0, 80),
  }))
  pass('02 slow draft loading gate', { disabledBeforeLoad: true, enabledAfterLoad: true, waitedMs })
  return report()
}

/** 02 real empty draft collection: no reading target, disabled skip, click is a no-op. */
export async function runUi2EmptyDraftAssertions() {
  const skip = element<HTMLButtonElement>('.ui2-draft-skip')
  const fixtureWindow = window as unknown as { __UI0_ERRORS__?: unknown[] }
  await waitForSelector('.embedded-draft-workspace .empty-state')
  check(!document.querySelector('.draft-reading'), 'empty draft: .draft-reading must not render')
  check((document.body.textContent || '').includes('本草稿集合暂无分块'), 'empty draft: empty-state copy is missing')
  check(skip.disabled, 'empty draft: skip must be disabled when the collection is empty')

  const errorsBefore = fixtureWindow.__UI0_ERRORS__?.length ?? 0
  skip.disabled = false
  skip.dispatchEvent(new MouseEvent('click', { bubbles: true }))
  skip.disabled = true
  await new Promise<void>(resolve => requestAnimationFrame(() => resolve()))
  check(!document.querySelector('.draft-reading'), 'empty draft: click must not create a target')
  equal(fixtureWindow.__UI0_ERRORS__?.length ?? 0, errorsBefore, 'empty draft: click raised a page error')
  await new Promise<void>(resolve => setTimeout(resolve, 150))
  check(skip.disabled, 'empty draft: skip must stay disabled')
  pass('02 empty draft collection gate', { readingAbsent: true, clickNoop: true })
  return report()
}

/** 02 empty/hidden reading: the button becomes disabled while no visible target exists. */
export async function runUi2ReviewEmptyAssertions() {
  const reading = element<HTMLElement>('.draft-reading')
  const skip = element<HTMLButtonElement>('.ui2-draft-skip')
  check(!skip.disabled, '02 skip must start enabled')
  reading.style.display = 'none'
  await new Promise<void>(resolve => setTimeout(resolve, 160))
  check(skip.disabled, '02 skip must disable when .draft-reading is not visible')
  reading.style.display = ''
  await new Promise<void>(resolve => setTimeout(resolve, 160))
  check(!skip.disabled, '02 skip must re-enable when .draft-reading is visible again')
  pass('02 skip empty/loading gate')
  return report()
}

/** 02 history draft: groups and read-only semantics survive the skip action. */
export async function runUi2ReviewHistoryAssertions() {
  const groups = elements('.draft-nav-group')
  check(groups.length === 3, '02 history must keep three parent-group headings, got ' + groups.length)
  check(document.querySelector('.preview-notice') !== null, '02 history read-only notice missing')
  check(document.querySelector('.draft-confirmall') === null, '02 history must not render batch confirm')
  check(document.querySelectorAll('.draft-mini').length === 0, '02 history must not render quick-confirm')
  check(document.querySelector<HTMLSelectElement>('select[aria-label="草稿版本"]')?.value === 'ui0-draft-history', '02 history selection did not apply')
  const skip = element<HTMLButtonElement>('.ui2-draft-skip')
  check(!skip.disabled, '02 history skip must stay enabled')
  skip.click()
  await new Promise<void>(resolve => requestAnimationFrame(() => requestAnimationFrame(() => resolve())))
  await new Promise<void>(resolve => setTimeout(resolve, 160))
  const after = draftMetrics()
  check(after.headingVisible >= 30, '02 history heading not visible after skip: ' + round(after.headingVisible))
  check(after.paragraphVisible >= 20, '02 history paragraph not visible after skip: ' + round(after.paragraphVisible))
  pass('02 history skip', { groups: groups.length, headingVisible: round(after.headingVisible), paragraphVisible: round(after.paragraphVisible) })
  return report()
}

/** Open navigation drawer: explicit Teleport surface, no body class, scoped styles. */
export function runUi2DrawerAssertions() {
  const overlay = element('.navigation-overlay')
  check(overlay.classList.contains('ui2-navigation-surface'), 'navigation overlay missing ui2-navigation-surface')
  check(!/ui2/i.test(document.body.className), 'body must not receive a UI2 class')
  const newChat = styleOf('.navigation-overlay .sidebar-content .new-chat')
  const newChatRect = rectOf('.navigation-overlay .sidebar-content .new-chat')
  equal(newChat.fontSize, '13px', 'drawer new-chat font-size')
  equal(newChat.fontWeight, '600', 'drawer new-chat font-weight')
  equal(newChat.backgroundColor, 'rgb(23, 107, 74)', 'drawer new-chat background')
  check(Math.abs(newChatRect.height - 40) <= 1, 'drawer new-chat height must be 40')
  equal(styleOf('.navigation-overlay .sidebar-content .main-nav button').fontSize, '13px', 'drawer nav font-size')
  equal(styleOf('.navigation-overlay .sidebar-content .sidebar-footer > button').fontSize, '12px', 'drawer footer font-size')
  equal(styleOf('.navigation-overlay .sidebar-content .profile small').fontSize, '10px', 'drawer profile font-size')
  equal(styleOf('.navigation-overlay .sidebar-content .history-heading').fontSize, '11px', 'drawer history heading font-size')
  check(!document.querySelector('.history-overlay.ui2-navigation-surface'), 'history overlay must not receive the navigation surface')
  pass('drawer scoped styles', { overlay: overlay.className, body: document.body.className, newChat: { fontSize: newChat.fontSize, background: newChat.backgroundColor, height: round(newChatRect.height) } })
  return report()
}

/** 900 baseline: ui2-frame exists but media-gated styles and skip do not apply. */
export function runUi2BaselineAssertions() {
  const skip = document.querySelector<HTMLButtonElement>('.ui2-draft-skip')
  check(skip, 'skip button placeholder missing at 900')
  equal(getComputedStyle(skip).display, 'none', 'skip must be hidden at 900')
  equal(skip.getClientRects().length, 0, 'skip must not occupy layout at 900')
  const page = styleOf('.page')
  equal(page.paddingLeft, '26px', '900 page paddingLeft must stay baseline')
  equal(page.paddingTop, '16px', '900 page paddingTop must stay baseline')
  equal(styleOf('.breadcrumbs').fontSize, '11px', '900 breadcrumb must stay baseline')
  element('.draft-mini')
  equal(styleOf('.draft-mini').fontSize, '11px', '900 quick-confirm must stay at the 11px baseline')
  check(Math.abs(rectOf('.draft-mini').height - 22.35) <= 0.3, '900 quick-confirm height must stay 22.35, got ' + round(rectOf('.draft-mini').height))
  check(Math.abs(rectOf('.draft-mini').width - 39.2) <= 0.6, '900 quick-confirm width must stay 39.2, got ' + round(rectOf('.draft-mini').width))
  pass('900 baseline', { padding: page.padding, breadcrumb: styleOf('.breadcrumbs').fontSize, quick: { font: styleOf('.draft-mini').fontSize, width: round(rectOf('.draft-mini').width), height: round(rectOf('.draft-mini').height) } })
  return report()
}

/** 901 active: the same page enters the UI2 branch. */
export function runUi2ActiveAssertions() {
  const skip = element<HTMLButtonElement>('.ui2-draft-skip')
  check(getComputedStyle(skip).display !== 'none', 'skip must be visible at 901')
  assertUi2Shell()
  assertNoOverflow('901 overflow')
  equal(styleOf('.draft-mini').fontSize, '12px', '901 quick-confirm must use the UI3-A desktop size')
  check(rectOf('.draft-mini').width >= 44 && rectOf('.draft-mini').height >= 29.9, '901 quick-confirm must be at least 44x30')
  pass('901 active branch', { skip: getComputedStyle(skip).display, quick: { width: round(rectOf('.draft-mini').width), height: round(rectOf('.draft-mini').height) } })
  return report()
}

/** Pages outside the five main-chain routes must not opt into UI2. */
export function runUi2NegativeGateAssertions() {
  const shell = document.querySelector('.shell')
  check(!shell?.classList.contains('ui2-frame'), 'non-main-chain shell must not receive ui2-frame: ' + (shell?.className || ''))
  check(document.querySelector('.ui2-frame') === null, 'ui2-frame must not appear outside the five routes')
  check(document.querySelector('.ui2-draft-skip') === null, 'non-main-chain page must not render the skip control')
  check(!/ui2/i.test(document.body.className), 'body must not receive a UI2 class')
  pass('negative gate', { shell: shell?.className || '(no shell)', body: document.body.className })
  return report()
}

/** History overlay must remain outside the navigation surface. */
export function runUi2HistoryOverlayAssertions() {
  const overlay = element('.reference-overlay.history-overlay')
  check(!overlay.classList.contains('ui2-navigation-surface'), 'history overlay must not have ui2-navigation-surface')
  check(document.querySelector('.history-drawer .sidebar-content') === null, 'history drawer must not contain sidebar-content')
  equal(getComputedStyle(element('.history-drawer')).backgroundColor, 'rgb(251, 253, 251)', 'history drawer background changed')
  pass('history overlay unaffected')
  return report()
}
