// Real-browser RP-1 component regression with isolated HTTP fixtures.
import { createApp, defineComponent, h, nextTick } from 'vue'
import { Button, Dialog } from 'tdesign-vue-next'
import ParserReselect from '../src/components/review/ParserReselect.vue'
import type { ApiSchemas } from '../src/api/generated'

export async function runParserReselectionRegression() {
  const checks: string[] = []
  function check(value: unknown, label: string) { if (!value) throw new Error(label); checks.push(label) }
  async function until(test: () => unknown) {
    const end = Date.now() + 6000
    while (!test()) { if (Date.now() > end) throw new Error('Timed out: ' + test); await new Promise(resolve => setTimeout(resolve, 10)) }
    await nextTick()
  }
  const response = (data: unknown, status = 200) => new Response(JSON.stringify(data), { status, headers: { 'Content-Type':'application/json' } })
  const originalFetch = window.fetch
  const root = document.createElement('div'); document.body.append(root)
  const originalApp = document.querySelector<HTMLElement>('#app'), oldDisplay = originalApp?.style.display
  if (originalApp) originalApp.style.display = 'none'
  const old: ApiSchemas['ParsingResponse'] = { id:'attempt-1',document_id:'rp1-doc',sequence:1,previous_attempt_id:null,step_id:'step-1',
    is_current:true,format:'pdf',options:{mineru_mode:'vlm'},parser:'mineru_cloud',phase:'completed',config_fingerprint:'old-digest',mineru_mode:'vlm',
    remote_batch_id:'remote-1',remote_state:'done',retry_count:0,wait_started_at:null,wait_deadline:null,wait_windows:[],warnings:[],page_states:[],
    created_at:'2026-10-27T00:00:00Z',updated_at:'2026-10-27T00:00:00Z',
    artifacts:[{id:'evidence-1',name:'__raw_result.zip',kind:'zip',media_type:'application/zip',size_bytes:40,sha256:'old-sha'}] }
  let history = [old], unavailable = false, reject = true, updated = 0, requests: ApiSchemas['ReselectParser'][] = []
  window.fetch = async (input, init) => {
    const url = new URL(String(input), location.origin)
    if (url.pathname.endsWith('/parsing/attempts')) return response(history)
    if (url.pathname === '/api/v1/upload-capabilities') return response({ formats:[{format:'pdf',default_engine:'mineru_cloud',extensions:['.pdf'],engines:[
      {engine:'mineru_cloud',available:true,reason:null,options:{mineru_mode:{values:['vlm','pipeline'],default:'pipeline'}}},
      {engine:'builtin',available:!unavailable,reason:unavailable?'依赖未就绪':null,options:{}},
      {engine:'markitdown',available:false,reason:'尚未验证',options:{}},
    ]},{format:'xlsx',default_engine:'builtin',extensions:['.xlsx'],engines:[
      {engine:'builtin',available:true,reason:null,options:{}},
      {engine:'markitdown',available:true,reason:null,options:{}},
    ]}] })
    if (url.pathname.endsWith('/parsing/reselect')) {
      const payload = JSON.parse(String(init?.body)); requests.push(payload)
      if (reject) return response({code:'parsing_busy',message:'当前解析尚未结束，请等待处理结束后改选'},409)
      history = [{...old,is_current:false},{...old,id:'attempt-2',sequence:2,previous_attempt_id:old.id,step_id:'step-2',parser:payload.engine,
        mineru_mode:payload.options?.mineru_mode || null,options:payload.options,phase:'preparing',artifacts:[],config_fingerprint:'new-digest'}]
      return response({id:'task-1',status:'queued'})
    }
    throw new Error('Unexpected RP-1 fixture request: '+url.pathname)
  }
  const mount = () => createApp(defineComponent({setup:() => () => h(ParserReselect,{documentId:'rp1-doc',filename:'原文😀.pdf',onUpdated:() => updated++})})).component('t-button',Button).component('t-dialog',Dialog)
  let app = mount()
  try {
    app.mount(root)
    await until(() => !!document.querySelector('#reselect-engine'))
    const select = document.querySelector<HTMLSelectElement>('#reselect-engine')!
    check(select.options.length === 1 && select.options[0]?.value === 'builtin','Only other verified available engines listed')
    const submit = () => document.querySelector<HTMLButtonElement>('.parser-reselect button[type=submit]')!
    const form = () => document.querySelector<HTMLFormElement>('.parser-reselect form')!
    const checkbox = document.querySelector<HTMLInputElement>('.parser-reselect input[type=checkbox]')!
    checkbox.checked = true; checkbox.dispatchEvent(new Event('change',{bubbles:true})); await nextTick()
    form().dispatchEvent(new Event('submit',{bubbles:true,cancelable:true}))
    await until(() => requests.length === 1 && !submit().disabled && !!document.querySelector('.parser-reselect [role=alert]'))
    check(document.body.textContent?.includes('当前解析尚未结束'),'Busy conflict has visible reason and permits retry')
    check(requests[0]?.expected_attempt_id === old.id && requests[0]?.options?.pdf_force_scanned === true,'Request anchors current attempt and explicit options')
    reject = false; form().dispatchEvent(new Event('submit',{bubbles:true,cancelable:true}))
    await until(() => updated === 1 && !!document.body.textContent?.includes('由第 1 次改选'))
    check(document.body.textContent?.includes('第 2 次') && document.body.textContent?.includes('当前尝试'),'New attempt relationship displayed')
    check(document.querySelector<HTMLAnchorElement>('.parser-reselect a')?.getAttribute('href')?.endsWith('/artifacts/evidence-1'),'Old evidence remains accessible')
    check(!document.querySelector('.parser-reselect form'),'Accepted submission cannot double-create')
    unavailable = true; history = [old]
    app.unmount(); app = mount(); app.mount(root)
    await until(() => !!document.querySelector('#reselect-engine'))
    check(document.querySelector<HTMLSelectElement>('#reselect-engine')?.disabled && submit().disabled, 'No alternative engine disables submission')
    history = [{...old,parser:'builtin',mineru_mode:null,options:{pdf_force_scanned:false}}]
    app.unmount(); app = mount(); app.mount(root)
    await until(() => document.querySelector<HTMLSelectElement>('#reselect-engine')?.value === 'mineru_cloud')
    const mode = document.querySelectorAll<HTMLSelectElement>('.parser-reselect select')[1]!
    check(mode.value === 'pipeline', 'MinerU option defaults come from capabilities')
    mode.value = 'vlm'; mode.dispatchEvent(new Event('change',{bubbles:true})); await nextTick()
    form().dispatchEvent(new Event('submit',{bubbles:true,cancelable:true}))
    await until(() => requests.length === 3 && updated === 2)
    check(requests[2]?.engine === 'mineru_cloud' && requests[2]?.options?.mineru_mode === 'vlm', 'MinerU mode is sent explicitly')
    history = [{...old,format:'xlsx',parser:'markitdown',mineru_mode:null,options:{}}]
    app.unmount(); app = mount(); app.mount(root)
    await until(() => document.querySelector<HTMLSelectElement>('#reselect-engine')?.value === 'builtin')
    const headerOptions = document.querySelectorAll<HTMLInputElement>('.parser-reselect input[type=checkbox]')
    check(headerOptions.length === 1 && document.body.textContent?.includes('将首行作为表头'), 'XLSX header option appears exactly once')
    check(!headerOptions[0]!.checked, 'XLSX header option defaults to retaining the first row')
    headerOptions[0]!.checked = true; headerOptions[0]!.dispatchEvent(new Event('change',{bubbles:true})); await nextTick()
    form().dispatchEvent(new Event('submit',{bubbles:true,cancelable:true}))
    await until(() => requests.length === 4 && updated === 3)
    check(requests[3]?.engine === 'builtin' && requests[3]?.options?.xlsx_first_row_as_header === true && !('pdf_force_scanned' in requests[3]!.options), 'XLSX option submits without PDF options')
  } finally {
    app.unmount(); root.remove(); window.fetch = originalFetch
    if (originalApp) originalApp.style.display = oldDisplay || ''
  }
  return {passed:checks.length,checks}
}
