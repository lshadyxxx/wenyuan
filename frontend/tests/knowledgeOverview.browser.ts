// Mounted homepage, HTTP boundary only; no data written to the running instance.
import { createApp, nextTick } from 'vue'
import { createMemoryHistory, createRouter } from 'vue-router'
import { Button, Dialog } from 'tdesign-vue-next'
import KnowledgeBaseListPage from '../src/pages/knowledge-base/KnowledgeBaseListPage.vue'

export async function runKnowledgeOverviewRegression() {
  const checks: string[] = []
  const check = (value: unknown, label: string) => { if (!value) throw new Error(label); checks.push(label) }
  async function until(test: () => unknown) {
    const end = Date.now() + 5000
    while (!test()) { if (Date.now() > end) throw new Error('Timed out waiting for overview'); await new Promise(resolve => setTimeout(resolve, 10)) }
    await nextTick()
  }
  const actualFetch = window.fetch
  const root = document.createElement('div'); document.body.append(root)
  let totals = { document_count: 12, searchable_chunk_count: 1234, pending_review_count: 7 }
  let fail = false, release: (() => void) | undefined
  let gate: Promise<void> | undefined = new Promise(resolve => { release = resolve })
  let reads = 0
  const response = (data: unknown, status = 200) => new Response(JSON.stringify(data), {status, headers: {'Content-Type':'application/json'}})
  window.fetch = async (input) => {
    const url = new URL(String(input), location.origin)
    if (url.pathname === '/api/v1/knowledge-bases/overview') {
      reads++; if (gate) await gate
      return fail ? response({message:'统计服务暂不可用'}, 503) : response(totals)
    }
    if (url.pathname === '/api/v1/knowledge-bases') return response([{id:'overview-kb',name:'测试知识库',description:'',created_at:'2026-10-27T00:00:00Z'}])
    if (url.pathname === '/api/v1/health/ready') return response({status:'ready',components:{}})
    throw new Error('Unexpected HTTP request: '+url.pathname)
  }
  const router = createRouter({history:createMemoryHistory(),routes:[{path:'/',component:KnowledgeBaseListPage}]})
  await router.push('/'); await router.isReady()
  const app = createApp(KnowledgeBaseListPage).use(router).component('t-button', Button).component('t-dialog', Dialog)
  const values = () => [...root.querySelectorAll('section[aria-label="知识库概览"] strong')].map(e=>e.firstChild?.textContent?.trim())
  try {
    app.mount(root)
    await until(()=>reads===1)
    check(values().slice(1).every(v=>v==='…'), 'loading uses explicit loading values')
    gate = undefined; release!()
    await nextTick()
    await until(()=>!values().includes('…'))
    check(JSON.stringify(values())===JSON.stringify(['1','12','1,234','7']), 'homepage displays actual totals and formats large counts')
    const search=root.querySelector<HTMLInputElement>('[aria-label="搜索知识库"]')!
    search.value='没有匹配';search.dispatchEvent(new Event('input',{bubbles:true}));await nextTick()
    check(values()[1]==='12', 'search does not change workspace totals')
    totals={document_count:0,searchable_chunk_count:0,pending_review_count:0}
    root.querySelector<HTMLButtonElement>('[aria-label="刷新知识库"]')!.click()
    await nextTick()
    await until(()=>!values().includes('…'))
    check(values().slice(1).every(v=>v==='0'), 'empty workspace displays zero instead of placeholders')
    fail=true;root.querySelector<HTMLButtonElement>('[aria-label="刷新知识库"]')!.click()
    await until(()=>!!root.textContent?.includes('概览统计读取失败'))
    check(values().slice(1).every(v=>v==='读取失败'), 'failed request clears stale counts and does not pretend zero')
    check(!!root.querySelector('[aria-label="搜索知识库"]'), 'overview failure leaves knowledge list controls available')
    fail=false;totals={document_count:8,searchable_chunk_count:4,pending_review_count:2}
    ;[...root.querySelectorAll('button')].find(b=>b.textContent==='重试统计')!.click()
    await nextTick()
    await until(()=>!values().includes('…'))
    check(values()[1]==='8' && !root.textContent?.includes('概览统计读取失败'), 'retry restores current counts and clears error')
    check(!root.querySelector('section[aria-label="知识库概览"]')?.textContent?.includes('尚未接入'), 'no unconnected statistics placeholders remain')
    return {passed:checks.length,checks}
  } finally { app.unmount();root.remove();window.fetch=actualFetch }
}
