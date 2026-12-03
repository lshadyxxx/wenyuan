// Isolated browser fixture: HTTP responses are synthetic, components are real.
import { createApp, defineComponent, h, ref } from 'vue'
import { Button, Dialog } from 'tdesign-vue-next'
import DraftPreview from '../src/components/review/DraftPreview.vue'

export function mountFailedPageRetryFixture() {
  const originalFetch = window.fetch, root = document.createElement('div')
  document.body.replaceChildren(root)
  const scenario = ref('partial'), instance = ref(0), calls = ref<string[]>([])
  let finished = false, submitted = false
  const stamp = '2026-10-27T00:00:00Z'
  const missing = { locator: { kind: 'page', page: 2 }, status: 'failed', error_code: 'vision_timeout' }
  const chunk = () => ({ id: finished ? 'new-chunk' : 'old-chunk', kind: 'child', seq: 0, parent_id: null,
    content: finished ? '保存的第 1 页正文。重试恢复的第 2 页正文。' : '保存的第 1 页正文，必须保留人工审核。', context_header: '',
    source_start: 0, source_end: 40, source_locations: [], warnings: [], revision_id: finished ? 'new-revision' : 'old-revision',
    revision: 1, edit_version: 1, toggle_version: 1, enabled: true, confirmed_revision_id: null, active_revision_id: null, index_status: 'unconfirmed', missing_segments: finished && scenario.value !== 'still-failed' ? [] : [missing] })
  const response = (value: unknown, status = 200) => new Response(JSON.stringify(value), { status, headers: { 'Content-Type': 'application/json' } })
  window.fetch = async (input, init) => {
    const url = new URL(String(input), location.origin), path = url.pathname
    if (!path.startsWith('/api/')) return originalFetch(input, init)
    if (path.endsWith('/retry-failed-pages')) {
      calls.value.push(url.searchParams.get('expected_attempt_id') || 'MISSING')
      if (scenario.value === 'conflict') return response({ code: 'parsing_attempt_changed', message: '当前解析尝试已变化，请刷新后重试失败页' }, 409)
      submitted = true
      return response({ id: 'rt-task', status: 'queued' })
    }
    if (path === '/api/v1/tasks/rt-task') return response({ id: 'rt-task', status: finished ? 'awaiting_review' : 'running' })
    if (path.endsWith('/chunks')) {
      const historical = url.searchParams.has('draft_set_id')
      return response({ document_id: 'rt-doc', filename: '扫描混合.pdf', source_file_id: 'rt-source',
        draft_set_id: historical ? 'history-set' : finished ? 'new-set' : 'old-set', generation_id: historical ? 'history-generation' : finished ? 'new-generation' : 'old-generation',
        is_current: !historical, core_version: 'test', total: 1, items: [chunk()], parents: [], warnings: [] })
    }
    if (path.endsWith('/parsing')) return response({ id: finished ? 'new-attempt' : 'old-attempt', parser: scenario.value === 'other-engine' ? 'mineru_cloud' : 'builtin',
      format: 'pdf', phase: 'completed', artifacts: [], wait_windows: [], page_states: [], options: {} })
    if (path.endsWith('/generations')) {
      const diagnostics = { segments: [{ locator: { kind: 'page', page: 1 }, status: 'ok' },
        finished && scenario.value !== 'still-failed' ? { locator: { kind: 'page', page: 2 }, status: 'ok' } : missing],
        parse_outcome: finished && scenario.value !== 'still-failed' ? 'succeeded' : 'partially_succeeded' }
      return response([{ id: finished ? 'new-generation' : 'old-generation', attempt_id: finished ? 'new-attempt' : 'old-attempt',
        draft_set_id: finished ? 'new-set' : 'old-set', created_at: stamp, status: 'completed', resources: [], diagnostics },
      { id: 'history-generation', attempt_id: 'history-attempt', draft_set_id: 'history-set', created_at: stamp, status: 'completed', resources: [], diagnostics }])
    }
    if (path.endsWith('/indexing')) return response({ status: 'unconfirmed', enabled: true, searchable: false })
    throw new Error('Unexpected RT-1 fixture endpoint: ' + path)
  }
  const modes = ['partial', 'still-failed', 'other-engine', 'conflict']
  const app = createApp(defineComponent({ setup: () => () => h('main', [
    h('nav', { style: 'position:fixed;top:0;left:0;z-index:9999;display:flex;gap:8px;background:white;padding:8px' }, [
      ...modes.map(value => h('button', { 'data-scenario': value, onClick: () => {
        scenario.value = value; finished = false; submitted = false; calls.value = []; instance.value++
      } }, value)),
      h('button', { 'data-action': 'finish', onClick: () => { if (submitted) finished = true } }, 'finish worker'),
      h('output', { id: 'rt-submissions' }, String(calls.value.length) + ':' + calls.value.join(',')),
    ]),
    h(DraftPreview, { key: instance.value, documentId: 'rt-doc', onClose: () => {} }),
  ]) }))
  app.component('t-button', Button).component('t-dialog', Dialog).mount(root)
  return () => { app.unmount(); root.remove(); window.fetch = originalFetch }
}
