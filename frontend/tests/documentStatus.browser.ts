// Exercise the real document list and its polling summary through the HTTP boundary.
import { createApp, nextTick } from 'vue'
import { Button, Dialog } from 'tdesign-vue-next'
import DocumentList from '../src/components/knowledge-base/DocumentList.vue'

export async function runDocumentStatusRegression() {
  const checks: string[] = []
  function check(value: unknown, label: string) { if (!value) throw new Error(label); checks.push(label) }
  async function until(test: () => unknown) {
    const end = Date.now() + 6000
    while (!test()) { if (Date.now() > end) throw new Error('Timed out waiting for document status'); await new Promise(resolve => setTimeout(resolve, 10)) }
    await nextTick()
  }
  const actualFetch = window.fetch, actualInterval = window.setInterval, actualClear = window.clearInterval
  const polls = new Map<number, () => void>()
  let intervalId = 0
  window.setInterval = ((callback: () => void) => { polls.set(++intervalId, callback); return intervalId }) as typeof window.setInterval
  window.clearInterval = ((id?: number) => { if (id !== undefined) polls.delete(id) }) as typeof window.clearInterval
  let taskStatus = 'awaiting_review', draftSet = 'draft-1', failIndex = false, deferIndex = false
  let release: (() => void) | undefined, indexRequests = 0
  let index = { document_id: 'qa-status-doc', total: 25, confirmed: 25, pending_review: 0, ready: 25, searchable: 25, failed: 0, pending: 0, status: 'ready' }
  const response = (data: unknown) => new Response(JSON.stringify(data), { headers: { 'Content-Type': 'application/json' } })
  window.fetch = async (input, init) => {
    const url = new URL(String(input), location.origin)
    if (url.pathname === '/api/v1/knowledge-bases/qa-status-kb/documents') return response({ total: 1, items: [{
      id: 'qa-status-doc', filename: '审核完成.pdf', size_bytes: 500, page_count: 1, source_file_id: 'source-status',
      current_draft_set_id: draftSet, created_at: '2026-10-26T00:00:00Z',
      task: { id: 'task-status', status: taskStatus, mineru_mode: 'vlm', parsed_pages: 1 },
    }] })
    if (url.pathname === '/api/v1/documents/qa-status-doc/indexing') {
      indexRequests++
      if (failIndex) throw new TypeError('simulated index failure')
      const payload = { ...index }
      if (deferIndex) { deferIndex = false; return new Promise(resolve => { release = () => resolve(response(payload)) }) }
      return response(payload)
    }
    return actualFetch(input, init)
  }
  const root = document.createElement('div'); document.body.append(root)
  const app = createApp(DocumentList, { knowledgeBaseId: 'qa-status-kb' })
  app.component('t-button', Button).component('t-dialog', Dialog)
  const pill = () => root.querySelector('.status-pill')
  async function poll() {
    const before = indexRequests
    for (const callback of [...polls.values()]) callback()
    await until(() => indexRequests > before)
    await new Promise(resolve => setTimeout(resolve, 20))
    await nextTick()
  }
  try {
    app.mount(root)
    await until(() => root.textContent?.includes('索引全部就绪'))
    check(pill()?.textContent?.trim() === '可检索' && pill()?.classList.contains('good'), 'reviewed and indexed document shows green searchable status')
    check(!root.querySelector('tbody')?.textContent?.includes('草稿待审核'), 'completed document no longer claims pending review')
    check(polls.size === 2 && indexRequests === 1, 'summary shares its existing polling result without duplicate indexing requests')
    index = { ...index, ready: 0, searchable: 0, pending: 25, status: 'pending' }; await poll()
    check(pill()?.textContent?.trim() === '已审核 · 待索引', 'fully reviewed document waiting on indexing is not pending review')
    index = { ...index, ready: 20, searchable: 20, pending: 5, status: 'partial' }; await poll()
    check(pill()?.textContent?.trim() === '索引中' && root.textContent?.includes('20/25'), 'partial indexing reports progress')
    index = { ...index, failed: 5, pending: 0 }; await poll()
    check(pill()?.textContent?.trim() === '索引存在失败' && pill()?.classList.contains('danger'), 'partial indexing failure remains visible alongside searchable results')
    index = { ...index, confirmed: 20, pending_review: 5, failed: 0, ready: 20 }; await poll()
    check(pill()?.textContent?.trim() === '部分待审核' && root.textContent?.includes('待审核 5'), 'unconfirmed chunks keep the pending review state visible')
    index = { ...index, confirmed: 25, pending_review: 1, ready: 25, searchable: 25, status: 'ready' }; await poll()
    check(pill()?.textContent?.trim() === '部分待审核', 'new unconfirmed edit takes precedence over its searchable old revision')
    index = { ...index, confirmed: 0, pending_review: 25, ready: 0, searchable: 0, status: 'pending' }; await poll()
    check(pill()?.textContent?.trim() === '草稿待审核', 'entirely unreviewed draft still displays pending review')
    index = { ...index, total: 0, pending_review: 0 }; await poll()
    check(pill()?.textContent?.trim() === '无可审核分块', 'empty draft cannot be mistaken for review or indexing completion')
    index = { ...index, total: 25, confirmed: 25, ready: 25, searchable: 0, status: 'ready' }; await poll()
    check(pill()?.textContent?.trim() === '索引已就绪' && !pill()?.textContent?.includes('可检索'), 'disabled chunks do not imply searchability')
    failIndex = true; await poll()
    check(pill()?.textContent?.trim() === '状态读取失败' && !pill()?.classList.contains('good'), 'failed polling clears the completed badge instead of displaying stale success')
    failIndex = false; await poll()
    check(pill()?.textContent?.trim() === '索引已就绪', 'successful retry recovers the live status')
    taskStatus = 'running'; await poll()
    check(pill()?.textContent?.trim() === '处理中', 'active parser task retains priority over old index data')
    taskStatus = 'awaiting_review'; await poll()
    deferIndex = true; await poll(); check(!!release, 'old generation indexing request is held in flight')
    draftSet = 'draft-2'; index = { ...index, confirmed: 0, pending_review: 25, ready: 0, status: 'pending' }
    root.querySelector<HTMLButtonElement>('[aria-label="刷新文档列表"]')!.click()
    await until(() => pill()?.textContent?.trim() === '草稿待审核')
    release!(); await new Promise(resolve => setTimeout(resolve, 30)); await nextTick()
    check(pill()?.textContent?.trim() === '草稿待审核', 'late old-generation response cannot mark rebuilt drafts complete')
    return { passed: checks.length, checks }
  } finally {
    app.unmount(); root.remove(); window.fetch = actualFetch; window.setInterval = actualInterval; window.clearInterval = actualClear
  }
}
