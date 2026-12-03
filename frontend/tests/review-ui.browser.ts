// Real components, synthetic HTTP boundary. Never writes to a live backend.
import { createApp, defineComponent, h, nextTick, ref } from 'vue'
import { createMemoryHistory, createRouter } from 'vue-router'
import { Button, Dialog } from 'tdesign-vue-next'
import DocumentDetailPage from '../src/pages/knowledge-base/DocumentDetailPage.vue'
import LiveCitationDrawer from '../src/components/chat/LiveCitationDrawer.vue'
import { citationFields } from '../src/components/chat/citationPresentation'
import type { Evidence } from '../src/api/qa'

export async function mountReviewUiFixture() {
  const root = document.createElement('div'); document.body.replaceChildren(root)
  const actualFetch = window.fetch, scenario = ref('normal'), instance = ref(0), citation = ref<Evidence>(), sourceStatus = ref('200')
  const calls: string[] = [], errors: string[] = []
  const stamp = '2026-10-28T00:00:00Z', hash = 'a'.repeat(64)
  const filename = () => scenario.value === 'long-name' ? '采购验收与设备维护记录😀'.repeat(14) + '.md' : '01-equipment-record.md'
  const missing = { locator: { kind:'page', page:2 }, status:'failed', error_code:'recognition_failed' }
  const chunk = (seq = 0) => ({ id:'ui-chunk-' + seq, seq, kind:'child', parent_id:null, content:'## 设备维护与采购记录\n\n星河实验室计划于2026年11月完成设备维护。请核对采购清单、验收规则和异常处理。\n\n本轮记录中的全部业务数据均为虚构，仅用于测试。', context_header:'', source_start:0, source_end:100, source_locations:[], warnings:[], enabled:true, revision_id:'ui-revision-' + seq, revision:1, edit_version:1, toggle_version:1, confirmed_revision_id:scenario.value === 'partial' ? null : 'ui-revision-' + seq, index_status:scenario.value === 'partial' ? 'unconfirmed' : 'ready', missing_segments:scenario.value === 'partial' ? [missing] : [] })
  const task = () => ({ id:'ui-task', document_id:'ui-doc', knowledge_base_id:'ui-kb', filename:filename(), status:scenario.value === 'no-text' ? 'failed' : 'awaiting_review', error_code:scenario.value === 'no-text' ? 'no_text_content' : null, format:scenario.value === 'partial' ? 'pdf' : 'md', parser:'lightweight', stage:'save_drafts', created_at:stamp, updated_at:stamp, received_files:1, parsed_pages:1 })
  const diagnostics = (history = false) => ({ parse_outcome:scenario.value === 'partial' ? 'partially_succeeded' : 'succeeded', segments:[{ locator:{ kind:'line', line_start:1, line_end:10 }, status:'ok', ...(scenario.value === 'unverified' ? { provider_status:'unverified' } : {}) }, ...(scenario.value === 'partial' ? [missing] : [])], parse_diagnostics:[{ code:'encoding_selected', severity:'info', message:history ? '历史编码记录' : '采用文本编码：utf-8', details:{ encoding:'utf-8', source:'default' } }, ...(scenario.value === 'missing' ? [{ code:'resource_missing', severity:'warning', message:'同批未找到可用图片原件，保留原引用', details:{ binding:'same_upload_batch', matches:0, filename:'01-equipment-inspection.png', reference:'../png/01-equipment-inspection.png' } }] : [])] })
  const generations = () => [false,true].map(history => ({ id:history ? 'history-generation' : 'ui-generation', draft_set_id:history ? 'history-draft' : 'ui-draft', attempt_id:'ui-attempt', is_current:!history, created_at:stamp, status:'completed', resources:[], diagnostics:diagnostics(history) }))
  const response = (data:unknown,status=200) => new Response(JSON.stringify(data),{status,headers:{'Content-Type':'application/json'}})
  window.fetch = async (input,init) => {
    const url = new URL(String(input),location.origin), path = url.pathname, method = init?.method || 'GET'
    if (!path.startsWith('/api/')) return actualFetch(input,init)
    calls.push(method + ' ' + path + url.search)
    if (method !== 'GET' && method !== 'HEAD' && !(method === 'POST' && (path.endsWith('/check') || path.endsWith('/review')))) throw new Error('Unexpected fixture mutation: ' + path)
    if (path === '/api/v1/health/ready') return response({status:'ready',components:{}})
    if (path === '/api/v1/knowledge-bases/ui-kb') return response({id:'ui-kb',name:'界面验收知识库'})
    if (path === '/api/v1/documents/ui-doc') return response({id:'ui-doc',filename:filename(),knowledge_base_id:'ui-kb',source_file_id:'ui-source',sha256:hash,size_bytes:2048,format:scenario.value === 'partial' ? 'pdf' : 'md',created_at:stamp,current_draft_set_id:scenario.value === 'no-text' ? null : 'ui-draft',task:task()})
    if (path.endsWith('/chunks')) { const historical=url.searchParams.get('draft_set_id') === 'history-draft'; return response({document_id:'ui-doc',filename:filename(),source_file_id:'ui-source',draft_set_id:historical ? 'history-draft' : 'ui-draft',generation_id:historical ? 'history-generation' : 'ui-generation',is_current:!historical,core_version:'fixture-core',total:4,items:[0,1,2,3].map(chunk),parents:[],warnings:[]}) }
    if (path.endsWith('/parsing')) return response({id:'ui-attempt',parser:'builtin',format:scenario.value === 'partial' ? 'pdf' : 'md',phase:'completed',artifacts:[],wait_windows:[],page_states:[],options:{}})
    if (path.endsWith('/generations')) return response(generations())
    if (path === '/api/v1/documents/ui-doc/indexing') return scenario.value === 'index-error' ? response({message:'暂时不可读取状态'},503) : response({document_id:'ui-doc',total:4,confirmed:scenario.value === 'partial' ? 0 : 4,pending_review:scenario.value === 'partial' ? 4 : 0,ready:scenario.value === 'partial' ? 0 : 4,searchable:scenario.value === 'partial' ? 0 : 4,failed:0,pending:0,status:scenario.value === 'partial' ? 'pending' : 'ready'})
    if (path.endsWith('/indexing')) return response({status:scenario.value === 'partial' ? 'unconfirmed' : 'ready',enabled:true,searchable:scenario.value !== 'partial',active_revision_id:scenario.value === 'partial' ? null : 'ui-revision-0',retry_count:0})
    if (/^\/api\/v1\/chunks\/ui-chunk-\d+$/.test(path)) return response(chunk(Number(path.split('-').at(-1))))
    if (path.endsWith('/check')) return response({chunk:chunk(),check:{id:'ui-check',body_hash:hash,rules_version:'fixture',blocker_count:0,warning_count:scenario.value === 'partial' ? 1 : 0,checks:scenario.value === 'partial' ? [{severity:'warning',code:'partial_parse_missing_content',message:'第2页正文缺失'}] : []}})
    if (path.endsWith('/timeline')) return response({task:task(),document:{id:'ui-doc',filename:filename()},active_generation_id:'ui-generation',executions:[],total:0,limit:10,offset:0})
    if (path.endsWith('/parsing/attempts')) return response([])
    if (path.endsWith('/parsing/config')) return response({message:'验收夹具：已进入重新解析配置读取'},503)
    if (path === '/api/v1/upload-capabilities') return response({formats:[]})
    if (path === '/api/v1/files/ui-source') return method === 'HEAD' ? new Response(null,{status:Number(sourceStatus.value)}) : new Response('# 设备维护与采购记录\n\n原始内容。',{headers:{'Content-Type':'text/markdown'}})
    errors.push(path); throw new Error('Unexpected fixture endpoint: ' + path)
  }
  const router = createRouter({history:createMemoryHistory(),routes:[{path:'/knowledge-bases/:id/documents/:documentId',component:DocumentDetailPage}]})
  await router.push('/knowledge-bases/ui-kb/documents/ui-doc')
  function openCitation(kind:string) {
    const body = kind === 'json' ? '$.test_id: "WK-BASIC-001"\n$.synthetic: true\n$.title: "星河设备维护与采购记录"\n$.date: "2026-10-25"\n$.overview: "星河实验室计划于2026年11月完成设备维护。全部业务数据均为虚构。"\n$.items[0].amount: 9007199254740993123456789\n$["陌生字段😀"]: "保留原名与值"\n$.__proto__: "源资料字段，不解释为系统标识"\n' + Array.from({length:30},(_,i) => `$.items[${i}].note: "完整引用正文 ${i}，请核对设备采购记录。"`).join('\n') + '\n$.tail: "完整引用尾部，不得丢失"' : kind === 'pdf' ? '旧版正文七天。\n\n需要购买凭证。' : '$.title: "未闭合字符串\n$.amount: 1'
    citation.value = {ref_no:1,actual_text:body,knowledge_base_name:'当轮冻结知识库',document_name:kind === 'pdf' ? '旧规则.pdf' : '01-equipment-record.json',source_format:kind === 'pdf' ? 'pdf' : 'json',source_object_id:'ui-source',source_version:hash,revision_id:'frozen-revision',content_hash:hash,location_status:kind === 'pdf' ? 'partial' : 'located',page_ranges:kind === 'pdf' ? [{start:2,end:2}] : [],source_page_count:kind === 'pdf' ? 3 : undefined}
  }
  const app = createApp(defineComponent({setup:() => () => h('div',[h('nav',{id:'ui-fixture-controls',style:'display:flex;flex-wrap:wrap;gap:8px;padding:8px;background:#fff;border-bottom:1px solid #ccdace'},[h('strong','模拟数据验收'),h('label',['场景 ',h('select',{'aria-label':'验收场景',value:scenario.value,onChange:async (event:Event)=>{scenario.value=(event.target as HTMLSelectElement).value;await router.replace({query:{}});instance.value++}},['normal','missing','partial','unverified','no-text','index-error','long-name'].map(value=>h('option',{value},value)))]),...['json','pdf','malformed'].map(kind=>h('button',{'data-citation':kind,onClick:()=>openCitation(kind)},'引用 '+kind)),h('label',['原件状态 ',h('select',{'aria-label':'原件状态',value:sourceStatus.value,onChange:(event:Event)=>{sourceStatus.value=(event.target as HTMLSelectElement).value}},['200','404','409','503'].map(value=>h('option',{value},value)))])]),h(DocumentDetailPage,{key:instance.value}),citation.value ? h(LiveCitationDrawer,{evidence:citation.value,onClose:()=>{citation.value=undefined}}) : null])})).use(router)
  app.component('t-button',Button).component('t-dialog',Dialog).mount(root)
  await nextTick()
  return {calls,errors,cleanup:()=>{app.unmount();root.remove();window.fetch=actualFetch}}
}

export function checkCitationPresentation() {
  const checks:string[]=[]
  function check(value:unknown,label:string) {if(!value) throw new Error(label);checks.push(label)}
  const rows=citationFields('$.title: "标题"\n$.a[0]["x.y"]: 9007199254740993123456789\n$.__proto__: "原始字段"\n$.empty: ""\n$.newline: "甲\\n乙"','json')!
  check(rows?.length===5,'all fields retained in order')
  check(rows[1]?.value==='9007199254740993123456789','large numeric value kept verbatim')
  check(rows[1]?.parents.join('/')==='a/[0]' && rows[1]?.label==='x.y','nested and quoted keys retain hierarchy')
  check(rows[2]?.label==='__proto__','prototype-like key remains a data field')
  check(rows[3]?.value==='','empty string retained')
  check(!citationFields('$.x: "unterminated','json'),'partial string falls back without dropping text')
  check(!citationFields('$.x: 1\nordinary prose','json'),'mixed evidence falls back as a whole')
  check(!citationFields('$.x: 1','md'),'other source formats are not reinterpreted')
  return {passed:checks.length,checks}
}
// Read-only integration regression: exercises real controls against this fixture only.
export async function runReviewUiRegression() {
  const fixture = await mountReviewUiFixture(), checks: string[] = []
  const until = async (test: () => unknown) => {
    const end = Date.now() + 8000
    while (!test()) { if (Date.now() > end) throw new Error('Review UI timed out'); await new Promise(resolve => setTimeout(resolve, 10)) }
    await nextTick()
  }
  const check = (value: unknown, label: string) => { if (!value) throw new Error(label); checks.push(label) }
  function click(selector: string) { const target = document.querySelector<HTMLElement>(selector); if (!target) throw new Error('Missing control: ' + selector); target.click() }
  function select(selector: string, value: string) { const target = document.querySelector<HTMLSelectElement>(selector); if (!target) throw new Error('Missing select: ' + selector); target.value = value; target.dispatchEvent(new Event('change', { bubbles: true })) }
  const scenario = async (value: string) => { const previous = document.querySelector('.document-detail-page'); select('[aria-label="验收场景"]', value); await until(() => !previous?.isConnected); await until(() => document.querySelector('.embedded-draft-workspace .rich-markdown') || document.querySelector('.empty-state h3')) }
  const button = (label: string) => [...document.querySelectorAll<HTMLButtonElement>('.embedded-draft-workspace button')].find(node => node.textContent?.trim() === label)
  const citationButton = (label: string) => [...document.querySelectorAll<HTMLButtonElement>('.citation-panel button')].find(node => node.textContent?.trim() === label)
  try {
    await until(() => document.querySelector('.embedded-draft-workspace .rich-markdown'))
    check(!document.querySelector('.draft-problem-summary') && !document.querySelector('.draft-parse-report'), 'normal review has no diagnostic card')
    check(!!document.querySelector('.document-detail-actions .t-button'), 'original source action stays in compact header')
    click('.document-more summary'); await nextTick()
    check(document.querySelector<HTMLAnchorElement>('.document-more a')?.href.includes('version=') && document.querySelector<HTMLAnchorElement>('.document-more a')?.href.includes('download=true'), 'download retains original source version')
    document.querySelector('.document-more summary')!.dispatchEvent(new KeyboardEvent('keydown', { key:'Escape', bubbles:true }))
    await nextTick(); check(!document.querySelector<HTMLDetailsElement>('.document-more')!.open, 'Escape closes More menu')
    select('[aria-label="草稿版本"]','history-draft')
    await until(() => document.querySelector('.preview-notice')?.textContent?.includes('历史草稿'))
    click('#document-processing-tab')
    await until(() => document.querySelector<HTMLSelectElement>('[aria-label="解析详情版本"]')?.value === 'history-generation')
    check(document.querySelector('.document-parse-details')?.textContent?.includes('历史解析记录'), 'direct processing tab preserves historical draft context')
    click('.parse-report-details details:last-child summary'); await nextTick()
    check(document.querySelector('.document-parse-details')?.textContent?.includes('历史编码记录'), 'history diagnostics use original generation')
    await scenario('missing')
    check(document.querySelector('.draft-problem-heading')?.textContent?.includes('引用图片缺失'), 'missing resources have compact impact summary')
    button('查看问题')!.click(); await nextTick()
    check(document.querySelector('.draft-problem-list')?.textContent?.includes('01-equipment-inspection.png') && !document.querySelector('.draft-problem-list')?.textContent?.includes('matches'), 'missing resource details expose filenames rather than binding internals')
    await scenario('partial')
    check(document.querySelector<HTMLButtonElement>('[aria-label="快捷确认分块 1"]')?.disabled, 'partial content blocks quick confirmation before acceptance')
    click('.missing-content-gate.compact input'); await nextTick()
    check(!document.querySelector<HTMLButtonElement>('[aria-label="快捷确认分块 1"]')?.disabled, 'explicit missing-content acceptance unlocks eligible quick confirmation')
    click('.missing-content-gate.compact input'); await nextTick()
    check(document.querySelector<HTMLButtonElement>('[aria-label="快捷确认分块 1"]')?.disabled, 'withdrawing missing-content acceptance restores gate')
    check(!!button('重试失败页'), 'failed PDF page retry remains available')
    await scenario('unverified')
    check(document.querySelector('.draft-problem-heading')?.textContent?.includes('尚未核验') && !document.querySelector('.draft-problem-heading')?.textContent?.includes('识别失败'), 'unverified coverage remains distinct from recognition failure')
    await scenario('no-text'); click('#document-processing-tab'); await nextTick()
    check(document.querySelector('#document-processing-panel')?.textContent?.includes('已完成识别，未发现可提取文字') && ![...document.querySelectorAll('#document-processing-panel button')].some(node => node.textContent?.trim() === '重试解析'), 'no-text result has accurate message without meaningless retry')
    await scenario('index-error'); await until(() => document.querySelector('.document-index-summary')?.textContent?.includes('状态读取失败'))
    check(!document.querySelector('.document-index-summary')?.textContent?.includes('可检索 4'), 'index read failure cannot claim successful indexing')
    click('[data-citation=json]'); await until(() => document.querySelector('.citation-source-preview'))
    const text = document.querySelector('.citation-fields')!.textContent!
    check(text.includes('标题') && text.includes('日期') && text.includes('概述'), 'known citation fields have readable labels')
    check(text.includes('9007199254740993123456789') && text.includes('__proto__') && text.includes('陌生字段😀'), 'large integers and unfamiliar citation fields stay intact')
    check(text.endsWith('完整引用尾部，不得丢失'), 'long citation is not truncated')
    check(!document.querySelector<HTMLDetailsElement>('.citation-identifiers')!.open, 'technical citation details are collapsed by default')
    click('.citation-identifiers summary'); await nextTick()
    check(document.querySelector('.citation-raw')?.textContent?.includes('$.tail:'), 'raw frozen citation remains accessible')
    click('[aria-label="关闭引用"]'); await nextTick(); click('[data-citation=malformed]'); await nextTick()
    check(document.querySelector('.citation-unstructured')?.textContent?.includes('$.amount: 1') && !document.querySelector('.citation-fields'), 'malformed JSON citation falls back without partial conversion')
    click('[aria-label="关闭引用"]'); await nextTick()
    for (const status of ['404','409','503']) {
      const fileClass = status === '404' ? 'inaccessible' : status === '409' ? 'version_mismatch' : 'http_error'
      select('[aria-label="原件状态"]',status); click('[data-citation=pdf]'); await until(() => document.querySelector('.citation-file-state.' + fileClass))
      check(document.querySelector('.citation-panel-body')?.textContent?.includes('旧版正文七天。') && !document.querySelector('.citation-source-link'), `source ${status} preserves frozen evidence and hides unusable link`)
      if (status === '503') {
        select('[aria-label="原件状态"]','200')
        const retry = citationButton('重新检查原件')
        check(!!retry, 'retry source check remains available')
        retry!.click(); await until(() => document.querySelector('.citation-source-link'))
        const links = [...document.querySelectorAll<HTMLAnchorElement>('.citation-source-link')]
        check(links.some(link => !link.hash) && document.querySelector<HTMLAnchorElement>('[aria-label="打开原文第 2 页"]')?.hash === '#page=2', 'partial PDF uses whole frozen original plus verified page link')
      }
      click('[aria-label="关闭引用"]'); await nextTick()
    }
    check(!fixture.errors.length, 'fixture makes no unhandled API requests')
    return { passed:checks.length, checks }
  } finally { fixture.cleanup() }
}