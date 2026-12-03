// RV-1 manual browser harness: mount on a disposable Vite page, click real controls.
// import('/tests/partial-parse-review.browser.ts').then(m => m.mountPartialParseReviewFixture())
// The returned cleanup restores fetch and unmounts all components. No live API writes.
import { createApp, defineComponent, h, ref } from 'vue'
import { Button, Dialog } from 'tdesign-vue-next'
import { createRouter, createMemoryHistory } from 'vue-router'
import DraftPreview from '../src/components/review/DraftPreview.vue'
import DocumentList from '../src/components/knowledge-base/DocumentList.vue'
import ProcessingTasks from '../src/components/tasks/ProcessingTasks.vue'

export function mountPartialParseReviewFixture() {
  const originalFetch = window.fetch, root = document.createElement('div')
  document.body.replaceChildren(root)
  const mode = ref('partial'), calls = ref<string[]>([]), warning = ref(false), blocker = ref(false)
  const missing = [{ locator: { kind: 'sheet_row', sheet: '损坏工作表😀', row: 1 }, status: 'failed', error_code: 'parser_local_failed' }]
  let confirmed = false
  const stamp = '2026-10-27T00:00:00Z'
  const task = (empty: boolean) => ({ id: 'rv-task', document_id: 'rv-doc', knowledge_base_id: 'rv-kb', filename: empty ? '无文字.png' : '失败.png',
    status: 'failed', error_code: empty ? 'no_text_content' : 'recognition_failed', error_message: '识别服务失败',
    stage: 'structure', format: 'png', received_files: 1, created_at: stamp, updated_at: stamp })
  const chunk = () => ({ id: 'rv-chunk', kind: 'child', seq: 0, parent_id: null, content: '已成功提取的正文内容，需要人工确认并保留来源信息。',
    context_header: '', source_start: 0, source_end: 31, source_locations: [], warnings: [], revision_id: 'rv-revision', revision: 1,
    edit_version: 1, toggle_version: 1, enabled: true, confirmed_revision_id: confirmed ? 'rv-revision' : null,
    index_status: confirmed ? 'queued' : 'unconfirmed', missing_segments: mode.value === 'partial' ? missing : [] })
  const report = () => ({ chunk: chunk(), check: { id: 'rv-check', body_hash: '1234567890123456', rules_version: 'test',
    blocker_count: blocker.value ? 1 : 0, warning_count: (warning.value ? 1 : 0) + (mode.value === 'partial' ? 1 : 0),
    status: blocker.value ? 'blocked' : 'warnings', checks: [
      ...(mode.value === 'partial' ? [{ code: 'partial_parse_missing_content', severity: 'warning', message: '缺失工作表正文' }] : []),
      ...(warning.value ? [{ code: 'short_content', severity: 'warning', message: '正文偏短，仍须独立接受' }] : []),
      ...(blocker.value ? [{ code: 'empty_content', severity: 'blocker', message: '正文为空，不能入库' }] : []),
    ] } })
  const response = (value: unknown, status = 200) => new Response(JSON.stringify(value), { status, headers: { 'Content-Type': 'application/json' } })
  window.fetch = async (input, init) => {
    const url = new URL(String(input), location.origin), path = url.pathname
    if (!path.startsWith('/api/')) return originalFetch(input, init)
    if (path.endsWith('/confirm')) {
      const body = JSON.parse(String(init?.body)), items = body.items || [body]
      calls.value.push(JSON.stringify(items))
      const accepted = items.every((item: { accept_missing_content?: boolean }) => mode.value !== 'partial' || item.accept_missing_content === true)
      if (!accepted) return response({ code: 'missing_content_not_accepted', message: '请接受缺失工作表内容', details: {} }, 422)
      confirmed = true
      if (body.items) return response({ results: [{ chunk_id: 'rv-chunk', revision_id: 'rv-revision', status: 'confirmed', confirmation: { chunk: chunk() } }] })
      return response({ chunk: chunk() })
    }
    if (path.endsWith('/check')) return response(report())
    if (path.endsWith('/review')) return response({ total: 1, items: [report()], limit: 100, offset: 0 })
    if (path.endsWith('/indexing')) return response({ status: 'unconfirmed', phase: '', retry_count: 0, enabled: true, searchable: false })
    if (path.endsWith('/chunks')) return response({ document_id: 'rv-doc', filename: mode.value === 'partial' ? '部分解析.xlsx' : '完整成功.pdf', source_file_id: 'rv-source',
      draft_set_id: 'rv-set', generation_id: 'rv-generation', core_version: 'test', is_current: true, total: 1, items: [{ ...chunk(), missing_segments: [] }], parents: [], warnings: [] })
    if (path.endsWith('/generations')) return response([{ id: 'rv-generation', draft_set_id: 'rv-set', created_at: stamp, status: 'completed', resources: [], diagnostics: {
      segments: [{ locator: { kind: 'sheet_row', sheet: '成功表', row: 1 }, status: 'ok' }, ...(mode.value === 'partial' ? missing : [])],
      parse_outcome: mode.value === 'partial' ? 'partially_succeeded' : 'succeeded' } }])
    if (path.endsWith('/parsing')) return response({ id: 'rv-attempt', parser: 'builtin', artifacts: [], wait_windows: [] })
    if (path === '/api/v1/tasks') return response({ total: 2, items: [task(true), { ...task(false), id: 'rv-failed-task', document_id: 'rv-failed' }] })
    if (path.endsWith('/documents')) return response({ total: 2, items: [true, false].map(empty => ({ id: empty ? 'rv-doc' : 'rv-failed', filename: empty ? '无文字.png' : '失败.png',
      task: task(empty), format: 'png', parser: { engine: 'builtin', options: {} }, source_file_id: 'rv-source', size_bytes: 500, created_at: stamp })) })
    if (path === '/api/v1/knowledge-bases') return response([{ id: 'rv-kb', name: '回归知识库' }])
    if (path === '/api/v1/chunks/rv-chunk') return response(chunk())
    throw new Error('Unexpected fixture endpoint: ' + path)
  }
  const modes = ['partial', 'complete', 'documents', 'tasks']
  const app = createApp(defineComponent({ setup: () => () => h('main', [
    h('nav', { 'aria-label': '回归场景', style: 'padding:20px;display:flex;gap:16px' }, modes.map(value => h('button', {
      onClick: () => { mode.value = ''; confirmed = false; calls.value = []; setTimeout(() => { mode.value = value }, 0) },
      'data-scenario': value }, value))),
    h('label', [h('input', { type: 'checkbox', 'aria-label': '模拟普通警告', checked: warning.value, onChange: () => { warning.value = !warning.value } }), '模拟普通警告']),
    h('label', [h('input', { type: 'checkbox', 'aria-label': '模拟硬阻断', checked: blocker.value, onChange: () => { blocker.value = !blocker.value } }), '模拟硬阻断']),
    h('output', { id: 'rv-submissions', style: 'display:block;white-space:pre-wrap;overflow-wrap:anywhere' }, '确认请求数：' + calls.value.length + String.fromCharCode(10) + calls.value.join(String.fromCharCode(10))),
    mode.value === 'partial' || mode.value === 'complete' ? h(DraftPreview, { key: mode.value, documentId: 'rv-doc', onClose: () => { mode.value = '' } }) :
      mode.value === 'documents' ? h(DocumentList, { knowledgeBaseId: 'rv-kb' }) : mode.value === 'tasks' ? h(ProcessingTasks, { knowledgeBaseId: 'rv-kb' }) : null,
  ]) }))
  const router = createRouter({ history: createMemoryHistory(), routes: [{ path: '/', component: { render: () => null } }] })
  app.use(router).component('t-button', Button).component('t-dialog', Dialog)
  app.mount(root)
  return () => { app.unmount(); root.remove(); window.fetch = originalFetch }
}
