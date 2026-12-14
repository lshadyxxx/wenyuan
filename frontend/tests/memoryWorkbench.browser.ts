const now = '2026-12-12T06:00:00Z'
const accounts = ['demo_admin', 'lin', 'chen'].map((username, index) => ({ id: `00000000-0000-4000-8000-00000000000${index+1}`, username, role: index ? 'member' : 'admin', enabled: index !== 2, status: index === 2 ? 'disabled' : 'active', created_at: now, must_change_password: false }))
const books = ['供应链管理', '产品与研发', '财务制度'].map((name, index) => ({ id: `kb${index}`, name, description: ['采购流程、供应商准入与报价规范', '产品手册与版本记录', '费用报销及预算管理办法'][index], document_count: 8, created_at: now, updated_at: now }))
const skills = ['新品利润核算', '询报价比价'].map((name, index) => ({ id: `skill${index}`, name, display_name: name, description: ['核算商品成本与销售利润', '汇总供应商报价并比较采购成本'][index], source: 'skill', status: 'available', enabled: true, executable: true, access: 'read', grant_count: 1, bound_kb_ids: ['kb0'], required_tools: [], missing_tools: [], inputs: {}, manifest: {} }))
const revision = { id: 'rev1', revision_no: 1, text: '先给结论，再展开原因。', conditions: [], sources: [], recorded_at: now, status: 'active' }
const item = { id: 'item1', attribute_name: '回答偏好', attribute_key: 'style', enabled: true, status: 'active', version: 1, current_revision: revision, revisions: [revision], created_at: now, updated_at: now }
const requests: { path: string; method: string; start: number; end?: number }[] = []
const state = { role: location.search.includes('member') ? 1 : 0, requests, missed: [] as string[], errors: [] as string[], override: null as null | ((path: string, method: string, body: any, url: URL) => unknown) }
function fixture(path: string) {
  switch (path) {
    case 'auth/me': return { account: accounts[state.role], csrf_token: crypto.randomUUID(), expires_at: '2099-01-01T00:00:00Z' }
    case 'health/ready': return { status: 'ready', components: {} }
    case 'sessions': return { items: [], next_cursor: null }
    case 'telemetry/alerts/summary': return { unread: 0 }
    case 'accounts': return { items: accounts }
    case 'knowledge-bases': return books
    case 'knowledge-bases/overview': return { document_count: 24, searchable_chunk_count: 326, pending_review_count: 2 }
    case 'capabilities': return { items: skills, servers: [] }
    case 'memory/settings': return { enabled: true, consent_generation: 1 }
    case 'memory/overview': return { total_items: 1, active_items: 1, disabled_items: 0, total_topics: 0, active_topics: 0, pending_conflicts: 0 }
    case 'memory/topics': case 'memory/conflicts': return []
    case 'memory/items': return { items: [item], next_offset: null }
    case 'memory/items/item1': return item
    default: return skills.find(skill => path === `capabilities/${skill.id}`)
  }
}
const original = window.fetch.bind(window)
window.fetch = async (input, init) => {
  const url = new URL(input instanceof Request ? input.url : input, location.href)
  if (!url.pathname.startsWith('/api/')) return original(input, init)
  const path = url.pathname.slice('/api/v1/'.length), method = init?.method || 'GET'
  const entry = { path: path + url.search, method, start: performance.now(), end: 0 }
  requests.push(entry)
  const result = await state.override?.(path, method, init?.body ? JSON.parse(String(init.body)) : null, url) ?? (method === 'GET' ? fixture(path) : undefined)
  entry.end = performance.now()
  if (result instanceof Response) return result
  if (result !== undefined) return Response.json(result)
  state.missed.push(path)
  return Response.json({ message: '未匹配测试请求' }, { status: 500 })
}
window.addEventListener('error', event => state.errors.push(event.message))
window.addEventListener('unhandledrejection', event => state.errors.push(String(event.reason)))
history.replaceState({}, '', '/')
await import('../src/main')
const { router } = await import('../src/router')
await router.isReady()
Object.assign(window, { wb: { state, router, item, revision, skills, accounts, books } })
export {}
