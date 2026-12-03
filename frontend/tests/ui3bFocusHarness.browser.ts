// UI3-B isolated timing harness. Test-only: mounts the real UploadDialog and
// therefore the real useModalFocus, with page-level session/focus logic copied
// from the proposed UI3-B design. It does not modify production or shared files.
//
// Run on this worktree's Vite page:
// await (await import('/tests/ui3bFocusHarness.browser.ts')).runUi3bFocusHarness()
import { createApp, defineComponent, h, nextTick, ref } from 'vue'
import { Button, Dialog } from 'tdesign-vue-next'
import UploadDialog from '../src/components/knowledge-base/UploadDialog.vue'
import type { UploadCapabilities } from '../src/api/documents'
import type { ApiSchemas } from '../src/api/generated'
import type { ChunkDefaults } from '../src/api/chunking'
import type { KnowledgeBase } from '../src/api/knowledgeBases'

type LogEntry = {
  at: number
  event: string
  session?: number
  focus: string
  detail?: Record<string, any>
}

type Slot = { id: number; visible: boolean }

type HostControls = {
  ready(): boolean
  open(sourceSelector?: string): number
  openReplacing(sourceSelector?: string): number
  close(session?: number): void
  setRoute(path: string): void
  state(): {
    active: number
    slots: Slot[]
    route: string
    focus: string
    scrollY: number
    closePending: boolean
    userMoved: boolean
    releaseRestored: boolean
    preOpenFocus: string
    opener: string
    log: LogEntry[]
  }
  clearLog(): void
}

const kb: KnowledgeBase = {
  id: 'ui3b-kb', name: 'UI3-B 隔离验证库', description: '', type: 'document',
  processing_defaults: {}, config_version: 1, edit_version: 1,
  created_at: '2026-11-07T00:00:00Z', updated_at: '2026-11-07T00:00:00Z',
}

const engine = (engine: 'builtin' | 'mineru_cloud' | 'lightweight' | 'markitdown', available = true, reason: string | null = null): ApiSchemas['EngineCapability'] => ({
  engine, available, reason,
  options: engine === 'mineru_cloud' ? { mineru_mode: { values: ['vlm', 'pipeline'], default: 'pipeline' } } : {},
})

const capabilities: UploadCapabilities = {
  formats: [
    { format: 'pdf', extensions: ['.pdf'], default_engine: 'mineru_cloud', engines: [engine('builtin'), engine('mineru_cloud')] },
    { format: 'txt', extensions: ['.txt'], default_engine: 'builtin', engines: [engine('builtin')] },
  ],
  max_files: 5, max_file_bytes: 512 * 1024, max_batch_bytes: 1024 * 1024,
  max_pdf_pages: 20, parsing_available: true, message: '隔离验证能力，不连接真实服务。',
}

const chunking: ChunkDefaults['effective'] = {
  strategy: 'auto', parent_child_enabled: true, parent_size: 4096, child_size: 384,
  chunk_size: 512, chunk_overlap: 80, token_limit: 0, languages: [], separators: [],
}
const defaults: ChunkDefaults = {
  effective: chunking, overrides: {}, system_defaults: chunking,
  config_version: 1, preview_max_codepoints: 65536, preview_timeout_seconds: 5,
}

function elementLabel(element: Element | null): string {
  if (!element) return 'NULL'
  if (element === document.body) return 'BODY'
  if (element === document.documentElement) return 'HTML'
  const id = element.id ? '#' + element.id : ''
  const className = typeof element.className === 'string'
    ? '.' + element.className.trim().split(/\s+/).filter(Boolean).join('.')
    : ''
  return element.tagName.toLowerCase() + id + className
}

function visibleTarget(element: Element | null | undefined): element is HTMLElement {
  if (!element || !(element instanceof HTMLElement) || !element.isConnected) return false
  if (element.getClientRects().length === 0) return false
  if (getComputedStyle(element).visibility === 'hidden') return false
  if (element.matches(':disabled')) return false
  if (element.closest('[hidden], [inert], [aria-hidden="true"]')) return false
  return true
}

const SessionDialog = defineComponent({
  name: 'Ui3bSessionDialog',
  props: {
    session: { type: Number, required: true },
    visible: { type: Boolean, required: true },
    knowledgeBase: { type: Object as () => KnowledgeBase, required: true },
  },
  emits: ['close', 'uploaded', 'closed'],
  setup(props, { emit }) {
    return () => h(UploadDialog, {
      visible: props.visible,
      knowledgeBase: props.knowledgeBase,
      onClose: () => emit('close'),
      onUploaded: (id: string, count: number) => emit('uploaded', id, count),
      onClosed: () => emit('closed', props.session),
    })
  },
})

const Host = defineComponent({
  name: 'Ui3bFocusHost',
  setup() {
    const slots = ref<Slot[]>([])
    const routePath = ref('/knowledge-bases/ui3b-kb')
    const log = ref<LogEntry[]>([])
    const started = performance.now()
    let active = 0
    let opener: HTMLElement | undefined
    let preOpenFocus: HTMLElement | undefined
    let openRoute = ''
    let closePending = false
    let userMoved = false
    let releaseRestored = false
    let closeListener: ((event: FocusEvent) => void) | undefined

    function record(event: string, detail?: Record<string, any>, session?: number) {
      log.value.push({
        at: Number((performance.now() - started).toFixed(1)),
        event, session, focus: elementLabel(document.activeElement), detail,
      })
    }
    function removeListener() {
      if (closeListener) document.removeEventListener('focusin', closeListener, true)
      closeListener = undefined
    }
    function resetTracking() {
      removeListener()
      closePending = false
      userMoved = false
      releaseRestored = false
    }
    function open(sourceSelector?: string, replace = false): number {
      resetTracking()
      if (replace) slots.value = []
      active += 1
      const source = sourceSelector ? document.querySelector<HTMLElement>(sourceSelector) : null
      opener = source || undefined
      preOpenFocus = document.activeElement instanceof HTMLElement ? document.activeElement : undefined
      openRoute = routePath.value
      slots.value.push({ id: active, visible: true })
      record('open', {
        opener: elementLabel(opener || null),
        preOpenFocus: elementLabel(preOpenFocus || null),
        route: openRoute,
        replacedSession: replace ? true : undefined,
      }, active)
      return active
    }
    function openReplacing(sourceSelector?: string): number {
      return open(sourceSelector, true)
    }
    function beginClose(session: number) {
      const slot = slots.value.find(item => item.id === session)
      if (!slot || !slot.visible) return
      closePending = true
      userMoved = false
      releaseRestored = false
      removeListener()
      closeListener = event => {
        if (!closePending) return
        const target = event.target as HTMLElement | null
        if (!target || target === document.body || target === document.documentElement) return
        const dialog = document.querySelector('.multi-format-upload-dialog')
        if (dialog?.contains(target)) return
        if (!releaseRestored && target === preOpenFocus) {
          releaseRestored = true
          record('release-restore', { target: elementLabel(target), trusted: event.isTrusted }, session)
          return
        }
        userMoved = true
        record('user-focus', { target: elementLabel(target), trusted: event.isTrusted }, session)
      }
      document.addEventListener('focusin', closeListener, true)
      record('close-start', undefined, session)
      slot.visible = false
      void nextTick(() => {
        if (!closePending) return
        if (preOpenFocus && document.activeElement === preOpenFocus) {
          releaseRestored = true
          record('release-restore-nexttick', { target: elementLabel(document.activeElement) }, session)
        }
      })
    }
    function restore(session: number) {
      const activeElement = document.activeElement
      const dialog = document.querySelector('.multi-format-upload-dialog')
      const residue = !activeElement || activeElement === document.body || activeElement === document.documentElement ||
        (!!dialog && dialog.contains(activeElement)) || activeElement === preOpenFocus
      record('restore-check', { residue, active: elementLabel(activeElement) }, session)
      if (!residue) {
        record('restore-skip-nonresidue', undefined, session)
        return
      }
      const candidates = [
        opener,
        document.querySelector<HTMLElement>('.kb-detail-actions .t-button'),
        document.querySelector<HTMLElement>('.kb-doc-empty .t-button'),
        document.querySelector<HTMLElement>('.kb-back-link'),
      ]
      const target = candidates.find(visibleTarget)
      if (!target) {
        record('restore-no-target', undefined, session)
        return
      }
      target.focus({ preventScroll: true })
      const rect = target.getBoundingClientRect()
      const outside = rect.bottom <= 0 || rect.top >= innerHeight || rect.right <= 0 || rect.left >= innerWidth
      if (outside) target.scrollIntoView({ block: 'nearest', inline: 'nearest' })
      const after = target.getBoundingClientRect()
      record('restore-focus', {
        target: elementLabel(target), usedOpener: target === opener,
        outsideBeforeScroll: outside,
        rectBefore: { top: +rect.top.toFixed(1), bottom: +rect.bottom.toFixed(1) },
        rectAfter: { top: +after.top.toFixed(1), bottom: +after.bottom.toFixed(1) },
        scrollY: +window.scrollY.toFixed(1),
      }, session)
    }
    function removeSlot(session: number) {
      slots.value = slots.value.filter(item => item.id !== session)
    }
    function handleClosed(session: number) {
      record('closed-event', undefined, session)
      removeSlot(session)
      if (session !== active) {
        record('closed-stale-skip', {
          active, closePending,
          slots: slots.value.map(item => ({ ...item })),
        }, session)
        return
      }
      if (!closePending) {
        record('closed-no-pending', undefined, session)
        return
      }
      closePending = false
      removeListener()
      if (routePath.value !== openRoute) {
        record('route-skip', { openRoute, route: routePath.value }, session)
        return
      }
      if (userMoved) {
        record('user-move-skip', undefined, session)
        return
      }
      restore(session)
    }
    function close(session = active) {
      beginClose(session)
    }
    function setRoute(path: string) {
      routePath.value = path
      record('route-change', { path })
    }
    function state() {
      return {
        active, slots: slots.value.map(item => ({ ...item })), route: routePath.value,
        focus: elementLabel(document.activeElement), scrollY: window.scrollY,
        closePending, userMoved, releaseRestored,
        preOpenFocus: elementLabel(preOpenFocus || null), opener: elementLabel(opener || null),
        log: log.value.map(item => ({ ...item })),
      }
    }

    const controls: HostControls = {
      ready: () => true, open, openReplacing, close, setRoute, state,
      clearLog: () => { log.value = [] },
    }
    ;(window as unknown as { __ui3bHost: HostControls }).__ui3bHost = controls

    return () => h('div', { class: 'ui3b-harness', style: 'min-height:2200px;padding:16px;' }, [
      h('div', { style: 'display:flex;gap:8px;margin-bottom:12px;' }, [
        h('button', {
          id: 'ambient-control', class: 't-button', type: 'button',
          onClick: () => {},
        }, '筛选控件'),
      ]),
      h('div', { class: 'kb-detail-actions', style: 'display:flex;gap:8px;' }, [
        h('button', {
          id: 'header-upload', class: 't-button', type: 'button',
          onClick: (event: MouseEvent) => openFrom(event),
        }, '上传文件'),
      ]),
      h('div', { class: 'kb-doc-empty', style: 'margin-top:12px;' }, [
        h('button', {
          id: 'empty-upload', class: 't-button', type: 'button',
          onClick: (event: MouseEvent) => openFrom(event),
        }, '上传文件'),
      ]),
      h('a', {
        class: 'kb-back-link', href: '#', style: 'display:inline-block;margin-top:12px;',
        onClick: (event: MouseEvent) => event.preventDefault(),
      }, '返回全部知识库'),
      h('div', { style: 'height:1700px;' }, ''),
      h('button', {
        id: 'offscreen-opener', class: 't-button', type: 'button',
        onClick: (event: MouseEvent) => openFrom(event),
      }, '页面底部上传入口'),
      h('div', { style: 'height:300px;' }, ''),
      ...slots.value.map(slot => h(SessionDialog, {
        key: slot.id,
        session: slot.id,
        visible: slot.visible,
        knowledgeBase: kb,
        onClose: () => beginClose(slot.id),
        onClosed: (session: number) => handleClosed(session),
      })),
    ])

    function openFrom(event: MouseEvent) {
      const source = event.currentTarget instanceof HTMLElement ? event.currentTarget : undefined
      resetTracking()
      active += 1
      opener = source
      preOpenFocus = document.activeElement instanceof HTMLElement ? document.activeElement : undefined
      openRoute = routePath.value
      slots.value.push({ id: active, visible: true })
      record('open', {
        opener: elementLabel(opener || null),
        preOpenFocus: elementLabel(preOpenFocus || null),
        route: openRoute,
      }, active)
    }
  },
})

type ScenarioResult = {
  name: string
  ok: boolean
  assertions: { ok: boolean; message: string; detail?: unknown }[]
  state?: ReturnType<HostControls['state']>
  error?: string
}

export async function runUi3bFocusHarness() {
  const actualFetch = window.fetch
  const originalApp = document.querySelector<HTMLElement>('#app')
  const originalDisplay = originalApp?.style.display
  if (originalApp) originalApp.style.display = 'none'
  const root = document.createElement('div')
  root.id = 'ui3b-harness-root'
  document.body.append(root)
  window.fetch = async (input, init) => {
    const url = new URL(String(input), location.origin)
    const response = (body: unknown, status = 200) => new Response(JSON.stringify(body), {
      status, headers: { 'Content-Type': 'application/json' },
    })
    if (url.pathname === '/api/v1/upload-capabilities') return response(capabilities)
    if (url.pathname === '/api/v1/knowledge-bases') return response([kb])
    if (url.pathname === `/api/v1/knowledge-bases/${kb.id}/processing-defaults`) return response(defaults)
    if (url.pathname === `/api/v1/knowledge-bases/${kb.id}/uploads/check`) return response({ duplicates: [] })
    if (url.pathname === `/api/v1/knowledge-bases/${kb.id}/uploads`) {
      return response({ batch_id: 'ui3b-batch', documents: [] }, 201)
    }
    return actualFetch(input, init)
  }

  const scenarios: ScenarioResult[] = []
  const checks: string[] = []

  function expect(result: ScenarioResult, condition: unknown, message: string, detail?: unknown) {
    const ok = Boolean(condition)
    result.assertions.push({ ok, message, detail })
    if (ok) checks.push(result.name + ': ' + message)
    else throw new Error(message)
  }
  async function waitFor(test: () => unknown, timeout = 6000, label = 'condition') {
    const start = Date.now()
    while (Date.now() - start < timeout) {
      if (test()) return
      await new Promise(resolve => setTimeout(resolve, 20))
    }
    throw new Error('Timed out: ' + label)
  }
  function hasLog(state: ReturnType<HostControls['state']>, event: string, session?: number) {
    return state.log.some(item => item.event === event && (session === undefined || item.session === session))
  }
  function logFor(state: ReturnType<HostControls['state']>, event: string, session?: number) {
    return state.log.find(item => item.event === event && (session === undefined || item.session === session))
  }

  async function withHost(name: string, run: (api: HostControls, result: ScenarioResult) => Promise<void>) {
    const result: ScenarioResult = { name, ok: false, assertions: [] }
    const app = createApp(Host)
    app.component('t-button', Button).component('t-dialog', Dialog)
    app.mount(root)
    try {
      await nextTick()
      await waitFor(() => !!(window as unknown as { __ui3bHost?: HostControls }).__ui3bHost, 2000, 'host ready')
      const api = (window as unknown as { __ui3bHost: HostControls }).__ui3bHost
      await run(api, result)
      result.state = api.state()
      result.ok = true
    } catch (error) {
      result.error = String(error && (error as Error).stack || error)
      result.state = (window as unknown as { __ui3bHost?: HostControls }).__ui3bHost?.state()
    } finally {
      app.unmount()
      root.replaceChildren()
      await nextTick()
    }
    scenarios.push(result)
  }

  async function openAndWait(api: HostControls, selector?: string) {
    const session = api.open(selector)
    await waitFor(() => !!document.querySelector('.live-upload-form'), 5000, 'upload form')
    await new Promise(resolve => setTimeout(resolve, 120))
    return session
  }
  async function closeAndWait(api: HostControls, session: number) {
    api.close(session)
    await waitFor(() => !api.state().slots.some(item => item.id === session), 6000, 'session closed')
  }

  try {
    // S1: ambient focus on another control, programmatic open without focusing the upload entry.
    await withHost('ambient-unfocused-open', async (api, result) => {
      const ambient = document.querySelector<HTMLElement>('#ambient-control')!
      ambient.focus()
      const session = await openAndWait(api)
      expect(result, api.state().preOpenFocus.includes('#ambient-control'), 'pre-open focus captured on ambient control')
      await closeAndWait(api, session)
      const state = api.state()
      expect(result, state.focus.includes('#header-upload'), 'final focus is header upload fallback', state.focus)
      expect(result, hasLog(state, 'release-restore', session), 'useModalFocus release residue observed as release-restore')
      expect(result, !hasLog(state, 'user-focus', session), 'release residue is not classified as user move')
      expect(result, logFor(state, 'restore-focus', session)?.detail?.target === 'button#header-upload.t-button', 'restore used header upload', logFor(state, 'restore-focus', session))
    })

    // S2: focused trigger, explicit opener; no double jump.
    await withHost('focused-opener', async (api, result) => {
      const header = document.querySelector<HTMLElement>('#header-upload')!
      header.focus()
      header.click()
      const session = api.state().active
      await waitFor(() => !!document.querySelector('.live-upload-form'), 5000, 'upload form')
      await new Promise(resolve => setTimeout(resolve, 120))
      await closeAndWait(api, session)
      const state = api.state()
      expect(result, state.focus.includes('#header-upload'), 'final focus is explicit opener', state.focus)
      expect(result, logFor(state, 'restore-focus', session)?.detail?.usedOpener === true, 'restore used explicit opener')
      expect(result, state.log.filter(item => item.event === 'restore-focus').length === 1, 'exactly one restore focus action')
    })

    // S3: empty-state entry passes its own opener.
    await withHost('empty-state-opener', async (api, result) => {
      const empty = document.querySelector<HTMLElement>('#empty-upload')!
      empty.focus()
      empty.click()
      const session = api.state().active
      await waitFor(() => !!document.querySelector('.live-upload-form'), 5000, 'upload form')
      await new Promise(resolve => setTimeout(resolve, 120))
      await closeAndWait(api, session)
      const state = api.state()
      expect(result, state.focus.includes('#empty-upload'), 'final focus is empty-state opener', state.focus)
      expect(result, logFor(state, 'restore-focus', session)?.detail?.usedOpener === true, 'restore used empty-state opener')
    })

    // S4: user moves focus during the real close transition; restore must skip.
    await withHost('user-move-during-close', async (api, result) => {
      const ambient = document.querySelector<HTMLElement>('#ambient-control')!
      const back = document.querySelector<HTMLElement>('.kb-back-link')!
      ambient.focus()
      const session = await openAndWait(api)
      api.close(session)
      await new Promise(resolve => setTimeout(resolve, 150))
      back.focus()
      await waitFor(() => !api.state().slots.some(item => item.id === session), 6000, 'session closed')
      const state = api.state()
      expect(result, document.activeElement === back, 'user focus target retained', state.focus)
      expect(result, hasLog(state, 'user-focus', session), 'user focus event observed')
      expect(result, hasLog(state, 'user-move-skip', session), 'restore skipped after user move')
      expect(result, !hasLog(state, 'restore-focus', session), 'no restore focus after user move')
    })

    // S5: route changes before the close callback; no old-page restore.
    await withHost('route-changed', async (api, result) => {
      const ambient = document.querySelector<HTMLElement>('#ambient-control')!
      ambient.focus()
      const session = await openAndWait(api)
      api.close(session)
      await new Promise(resolve => setTimeout(resolve, 120))
      api.setRoute('/')
      await waitFor(() => !api.state().slots.some(item => item.id === session), 6000, 'session closed')
      const state = api.state()
      expect(result, hasLog(state, 'route-skip', session), 'route change skips restore')
      expect(result, !hasLog(state, 'restore-focus', session), 'no restore after route change')
      expect(result, !state.focus.includes('#header-upload'), 'old-page header not focused', state.focus)
    })

    // S6: opener becomes invalid; fallback order picks visible header entry.
    await withHost('invalid-opener-fallback', async (api, result) => {
      const ambient = document.querySelector<HTMLElement>('#ambient-control')!
      const offscreen = document.querySelector<HTMLElement>('#offscreen-opener')!
      ambient.focus()
      const session = await openAndWait(api, '#offscreen-opener')
      offscreen.style.display = 'none'
      await closeAndWait(api, session)
      const state = api.state()
      expect(result, state.focus.includes('#header-upload'), 'fallback focuses visible header upload', state.focus)
      expect(result, logFor(state, 'restore-focus', session)?.detail?.usedOpener === false, 'invalid opener not used')
    })

    // S7: valid opener below the viewport; focus it and scroll into view.
    await withHost('offscreen-opener-scroll', async (api, result) => {
      window.scrollTo(0, 0)
      const ambient = document.querySelector<HTMLElement>('#ambient-control')!
      ambient.focus()
      const session = await openAndWait(api, '#offscreen-opener')
      await closeAndWait(api, session)
      const state = api.state()
      const offscreen = document.querySelector<HTMLElement>('#offscreen-opener')!
      const restored = logFor(state, 'restore-focus', session)?.detail as { rectAfter?: { top: number; bottom: number }; scrollY?: number } | undefined
      const rect = offscreen.getBoundingClientRect()
      expect(result, document.activeElement === offscreen, 'offscreen opener focused', state.focus)
      expect(result, !!restored?.rectAfter && restored.rectAfter.top >= -1 && restored.rectAfter.bottom <= innerHeight + 1, 'offscreen opener scrolled into view', { restored, rectNow: { top: rect.top, bottom: rect.bottom }, innerHeight })
      expect(result, (restored?.scrollY || 0) > 0, 'page scrolled', restored?.scrollY)
    })

    // S8: close A -> open B -> A late @closed. A must not close or steal B.
    await withHost('stale-a-after-b-open', async (api, result) => {
      const ambient = document.querySelector<HTMLElement>('#ambient-control')!
      ambient.focus()
      const a = await openAndWait(api)
      api.close(a)
      await new Promise(resolve => setTimeout(resolve, 60))
      const b = await openAndWait(api, '#header-upload')
      const bFocusAtOpen = api.state().focus
      await waitFor(() => !api.state().slots.some(item => item.id === a), 6000, 'A closed')
      const afterA = api.state()
      expect(result, hasLog(afterA, 'closed-stale-skip', a), 'A late callback treated as stale', afterA.log.filter(item => item.session === a))
      expect(result, afterA.slots.some(item => item.id === b && item.visible), 'B remains visible', afterA.slots)
      expect(result, afterA.focus.includes('live-upload-form'), 'B keeps focus inside dialog', afterA.focus)
      void bFocusAtOpen
      await closeAndWait(api, b)
      const afterB = api.state()
      expect(result, afterB.focus.includes('#header-upload'), 'B restores header opener', afterB.focus)
      expect(result, logFor(afterB, 'restore-focus', b)?.detail?.usedOpener === true, 'B restore used its own opener')
    })

    // S9: A late callback arrives while B is already closing. B's guard and focus must survive.
    await withHost('a-callback-during-b-close', async (api, result) => {
      const ambient = document.querySelector<HTMLElement>('#ambient-control')!
      ambient.focus()
      const a = await openAndWait(api)
      api.close(a)
      await new Promise(resolve => setTimeout(resolve, 80))
      const b = await openAndWait(api, '#header-upload')
      api.close(b)
      await waitFor(() => !api.state().slots.some(item => item.id === a), 6000, 'A closed')
      const afterA = api.state()
      expect(result, hasLog(afterA, 'closed-stale-skip', a), 'A stale callback during B close skipped')
      const staleA = logFor(afterA, 'closed-stale-skip', a)
      expect(result, staleA?.detail?.slots?.some((item: { id: number; visible: boolean }) => item.id === b), 'B session still present at A callback', staleA?.detail)
      expect(result, !hasLog(afterA, 'restore-focus', a), 'A callback did not restore focus')
      const aClosedAt = logFor(afterA, 'closed-event', a)?.at || 0
      const bCloseStartAt = logFor(afterA, 'close-start', b)?.at || 0
      expect(result, aClosedAt >= bCloseStartAt, 'A callback arrived after B close start (timing recorded)', { aClosedAt, bCloseStartAt })
      await closeAndWait(api, b)
      const afterB = api.state()
      expect(result, hasLog(afterB, 'restore-focus', b), 'B restores after its own closed callback')
      expect(result, afterB.focus.includes('#header-upload'), 'B final focus is header opener', afterB.focus)
      expect(result, afterB.log.filter(item => item.event === 'restore-focus').length === 1, 'only B performed a restore')
    })

    // S10: production key swap unmounts A when B opens. A's useModalFocus
    // release must not steal B's focus.
    await withHost('reopen-unmounts-old-session', async (api, result) => {
      const ambient = document.querySelector<HTMLElement>('#ambient-control')!
      ambient.focus()
      const a = await openAndWait(api)
      api.close(a)
      await new Promise(resolve => setTimeout(resolve, 60))
      const b = api.openReplacing('#header-upload')
      await waitFor(() => api.state().slots.length === 1 && api.state().slots[0]?.id === b && api.state().slots[0]?.visible, 5000, 'B only slot')
      await new Promise(resolve => setTimeout(resolve, 250))
      const state = api.state()
      expect(result, !state.slots.some(item => item.id === a), 'A slot removed on key swap', state.slots)
      expect(result, state.focus.includes('live-upload-form'), 'B keeps focus after A unmount release', state.focus)
      expect(result, hasLog(state, 'open', b), 'B session opened')
      await closeAndWait(api, b)
      const afterB = api.state()
      expect(result, afterB.focus.includes('#header-upload'), 'B restores its own opener after key swap', afterB.focus)
      expect(result, logFor(afterB, 'restore-focus', b)?.detail?.usedOpener === true, 'B restore used explicit opener after key swap')
    })
  } finally {
    window.fetch = actualFetch
    if (originalApp) originalApp.style.display = originalDisplay || ''
    root.remove()
  }

  const ok = scenarios.every(item => item.ok)
  return {
    ok, viewport: { width: innerWidth, height: innerHeight, dpr: devicePixelRatio },
    scenarios, checks, passed: checks.length,
    failed: scenarios.filter(item => !item.ok).map(item => ({ name: item.name, error: item.error })),
  }
}
