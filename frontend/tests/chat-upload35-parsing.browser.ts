/** F6 live-source browser checks. No fetch interception, canned responses or model stubs.
 * Import through the coordinator's Vite5185 after actual HTTP acceptance.
 * DOM container widths are recorded separately from the real browser viewport.
 */
import { createApp, h, nextTick, reactive } from 'vue'
import SourcePreview from '../src/components/source/SourcePreview.vue'

interface LiveCase {
  id: string
  extension: string
  documentId: string
  sourceFileId: string
  sourceVersion: string
  generationId: string
  attemptId: string
  filename: string
  format: string
  requiredText: string[]
  forbiddenText?: string[]
  numericPunctuationInsensitive?: boolean
}
interface Draft { document_id: string; generation_id: string; items: { content: string; source_locations: { locator: Record<string, unknown>; mapping: string }[] }[] }
const wait = async (predicate: () => unknown) => {
  const end = Date.now() + 60000
  while (!predicate()) {
    if (Date.now() > end) throw new Error('F6 real preview deadline exceeded')
    await new Promise(resolve => setTimeout(resolve, 50))
    await nextTick()
  }
}
const get = async <T>(url: string): Promise<T> => {
  const target = new URL(url, location.origin)
  if (target.origin !== location.origin || !target.pathname.startsWith('/api/v1/')) throw new Error('F6 API boundary mismatch')
  const response = await fetch(target, { cache: 'no-store' })
  if (!response.ok) throw new Error(`F6 HTTP ${response.status}: ${target.pathname}`)
  return response.json() as Promise<T>
}

/** Live data must come from state.json and frozen expected.json, never fabricated IDs. */
export async function runChatUpload35ParsingBrowser(cases: LiveCase[], widths = [375, 1280]) {
  if (location.origin !== 'http://127.0.0.1:5185') throw new Error('Use only coordinator isolated Vite5185')
  const checks: string[] = [], deferred: string[] = []
  const check = (value: unknown, label: string) => { if (!value) throw new Error(label); checks.push(label) }
  const observedViewport = { width: window.innerWidth, height: window.innerHeight, devicePixelRatio: window.devicePixelRatio }
  for (const item of cases) {
    if (item.format === 'pdf') { deferred.push(`${item.id}: PDF reader and page navigation require app route check`); continue }
    const draft = await get<Draft>(`/api/v1/documents/${item.documentId}/chunks?limit=100`)
    check(draft.document_id === item.documentId && draft.generation_id === item.generationId, item.id + ': real current draft identity')
    const first = draft.items.flatMap(chunk => chunk.source_locations).find(loc => loc.locator.kind)
    check(!!first, item.id + ': real draft locator exists')
    const url = `/api/v1/files/${item.sourceFileId}?version=${item.sourceVersion}`
    const view = await get<{ source_version: string; attempt_id: string; generation_id: string; units: { text: string }[]; manifest?: { entries: { target: { kind: string; label?: string } }[] } }>(`/api/v1/files/${item.sourceFileId}/view?version=${item.sourceVersion}&generation_id=${item.generationId}&attempt_id=${item.attemptId}`)
    check(view.source_version === item.sourceVersion && view.attempt_id === item.attemptId && view.generation_id === item.generationId, item.id + ': hash-verified live view pinned')
    const normalize = (text: string) => {
      const value = text.replace(/\s+/g, '').toLocaleLowerCase()
      return item.numericPunctuationInsensitive ? value.replace(/[,，]/g, '') : value
    }
    const viewText = normalize(view.units.map(unit => unit.text).join(' '))
    for (const token of item.requiredText) check(viewText.includes(normalize(token)), item.id + ': live source fact ' + token)
    for (const token of item.forbiddenText || []) check(!viewText.includes(normalize(token)), item.id + ': excluded source fact ' + token)
    const derivedLabels = [...new Set(view.manifest?.entries.filter(entry => entry.target.kind === 'derived_position').map(entry => entry.target.label).filter((label): label is string => !!label) || [])]
    for (const width of widths) {
      const root = document.createElement('div')
      root.style.cssText = `position:relative;width:${width}px;max-width:100%;margin:16px auto;background:white;color:#24352a;padding:8px;box-sizing:border-box`
      root.dataset.f6LiveCase = item.id
      document.body.append(root)
      const props = reactive({ url, filename: item.filename, format: item.format, location: first, precise: true, generationId: item.generationId, attemptId: item.attemptId })
      const app = createApp({ render: () => h(SourcePreview, props) })
      try {
        app.mount(root)
        await wait(() => root.querySelector('.source-preview[aria-busy="false"]'))
        check(!root.querySelector('[role="alert"]'), `${item.id}@${width}: real original preview succeeds`)
        check(!!root.querySelector('.source-unit'), `${item.id}@${width}: actual source content rendered`)
        // Q30: HTML original preview is inert source code; parsed blocks remain in the draft.
        const htmlSourceOnly = item.format === 'html'
        if (htmlSourceOnly) {
          check(root.textContent?.includes('HTML 仅显示源码'), `${item.id}@${width}: Q30 inert HTML source notice`)
          check(root.textContent?.includes('定位不可用：原件中未找到此结构'), `${item.id}@${width}: block locator limitation explicit`)
          check(!root.querySelector('[data-source-target="true"],mark'), `${item.id}@${width}: no invented HTML block target or exact highlight`)
        } else {
          check(!!root.querySelector('[data-source-target="true"]'), `${item.id}@${width}: verified real locator target`)
          check(root.contains(document.activeElement) && document.activeElement?.getAttribute('data-source-target') === 'true', `${item.id}@${width}: locator keyboard focus`)
        }
        check(root.scrollWidth <= root.clientWidth + 1, `${item.id}@${width}: no container horizontal overflow`)
        for (const label of derivedLabels) check(root.textContent?.includes(label), `${item.id}@${width}: displayed derived precision ${label}`)
        if (derivedLabels.length) check(!root.querySelector('mark'), `${item.id}@${width}: derived structure never claims exact original highlight`)
        const download = root.querySelector<HTMLAnchorElement>('a[download]')
        check(download?.href.includes(item.sourceVersion), `${item.id}@${width}: original download version pinned`)
        check(!root.querySelector('iframe,script'), `${item.id}@${width}: uploaded source remains inert`)
        // Verify a real server version rejection and recovery; this is not a simulated outage.
        props.url = `/api/v1/files/${item.sourceFileId}?version=${'0'.repeat(64)}`
        await nextTick(); await wait(() => root.querySelector('.source-preview[aria-busy="false"] [role="alert"]'))
        check(!!root.querySelector('[role="alert"]'), `${item.id}@${width}: real wrong-version failure visible`)
        props.url = url
        await nextTick(); await wait(() => root.querySelector('.source-preview[aria-busy="false"]') && !root.querySelector('[role="alert"]'))
        check(htmlSourceOnly ? root.textContent?.includes('HTML 仅显示源码') && root.textContent?.includes('定位不可用：原件中未找到此结构') : !!root.querySelector('[data-source-target="true"]'), `${item.id}@${width}: correct frozen source recovers`)
      } finally { app.unmount(); root.remove() }
    }
  }
  return { evidenceKind: 'real HTTP source component browser checks', observedViewport, containerWidths: widths, passed: checks.length, checks, deferred, productRouteUxVerified: false, uploadParsingPerformedHere: false }
}
