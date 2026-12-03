// Real component with isolated HTTP responses; no business writes.
import { createApp, defineComponent, h, nextTick, ref } from 'vue'
import TaskTimeline from '../src/components/tasks/TaskTimeline.vue'

export async function runTaskTimelineRegression() {
  const checks: string[] = [], requests: string[] = []
  function check(value: unknown, label: string) { if (!value) throw new Error(label); checks.push(label) }
  async function until(test: () => unknown) {
    const end = Date.now() + 5000
    while (!test()) { if (Date.now() > end) throw new Error('Timed out waiting for timeline'); await new Promise(resolve => setTimeout(resolve, 10)) }
    await nextTick()
  }
  const root = document.createElement('div'), id = ref('qa-stage-a'), actualFetch = window.fetch
  document.body.append(root)
  let fail = false, delay = false, empty = false, missingHistory = false, finish: (() => void) | undefined
  const response = (payload: unknown) => new Response(JSON.stringify(payload), {status:200,headers:{'Content-Type':'application/json'}})
  window.fetch = async (input, init) => {
    const url = new URL(String(input), location.origin)
    if (!url.pathname.includes('/qa-stage-')) return actualFetch(input, init)
    requests.push(url.pathname + url.search)
    const key = url.pathname.split('/')[4]!
    if (url.pathname.endsWith('/generations')) return response([{id:key+'-generation',is_current:true,pipeline_version:'test'}])
    if (fail) throw new TypeError('network failure')
    const offset = Number(url.searchParams.get('offset')), filtered = url.searchParams.has('generation_id')
    const stage = {id:key+'-stage',parent_id:key+'-root',retry_of_id:null,name:'save_drafts',status:'completed',reason_code:null,error_code:null,error_message:null,
      counts:{saved_children:300,stored_images:89},started_at:'2026-10-23T10:00:00Z',finished_at:'2026-10-23T10:00:01Z',duration_ms:1000}
    const execution = {...stage,id:key+'-root',parent_id:null,name:'execution',kind:'reprocess_saved',lease_epoch:2,generation_id:key+'-generation',children:[stage],attempt_id:key+'-attempt'}
    const payload = {task:{id:key,document_id:key,filename:key+'.pdf',status:'awaiting_review'},current_draft_set_id:key+'-draft',active_generation_id:key+'-generation',
      history_incomplete:missingHistory,executions:empty ? [] : [execution],total:empty ? 0 : filtered ? 1 : 11,limit:10,offset,observed_at:'2026-10-23T10:00:02Z'}
    if (delay && key === 'qa-stage-a') {delay=false;return new Promise(resolve=>{finish=()=>resolve(response(payload))})}
    return response(payload)
  }
  let opened = '', closed = 0
  const app = createApp(defineComponent({setup:()=>()=>h(TaskTimeline,{taskId:id.value,onOpenDraft:(value:string)=>opened=value,onClose:()=>closed++})}))
  const panel = () => root.querySelector('.task-timeline')!
  function button(label:string) {const b=[...root.querySelectorAll<HTMLButtonElement>('button')].find(b=>b.textContent?.trim()===label);if(!b)throw new Error('Missing '+label);return b}
  function filter(value:string) {const select=root.querySelector('select')!;select.value=value;select.dispatchEvent(new Event('change',{bubbles:true}))}
  try {
    app.mount(root)
    await until(()=>panel()?.textContent?.includes('qa-stage-a.pdf'))
    check(panel().textContent?.includes('实际保存可显示图片89') && panel().textContent?.includes('保存子块300'), 'actual counters render from persisted response')
    check(panel().textContent?.includes('问答、图片增强、摘要和问题生成尚未接入') && panel().textContent?.includes('可在草稿预览中编辑、检查并人工确认') && !panel().querySelector('[role="progressbar"]'), 'unimplemented downstream never appears completed or as fake percentage')
    button('较早记录').click();await until(()=>requests.some(p=>p.includes('offset=10')))
    check(button('较早记录').disabled,'last execution page stops at real total')
    filter('qa-stage-a-generation');await until(()=>panel().querySelectorAll('.timeline-execution').length===1 && !panel().querySelector('[aria-label="处理执行记录分页"]'))
    check(requests.at(-1)?.endsWith('/generations') && requests.some(p=>p.includes('generation_id=qa-stage-a-generation')&&p.includes('offset=0')),'generation filter uses scoped API and resets pagination')
    fail=true;button('刷新详情').click();await until(()=>panel().querySelector('[role="alert"]'))
    check(!panel().querySelector('.timeline-execution'),'request failure hides stale stage body')
    fail=false;missingHistory=true;button('重试详情').click();await until(()=>panel().querySelector('.timeline-notice'))
    check(panel().textContent?.includes('没有可靠的细分耗时与计数'),'legacy gaps are explained without invented stages')
    delay=true;button('刷新详情').click();await until(()=>!!finish)
    id.value='qa-stage-b';await until(()=>panel().textContent?.includes('qa-stage-b.pdf'))
    finish!();await new Promise(resolve=>setTimeout(resolve,20));await nextTick()
    check(panel().textContent?.includes('qa-stage-b.pdf')&&!panel().textContent?.includes('qa-stage-a.pdf'),'late response cannot overwrite another task even if abort ignored')
    button('查看保留的分块草稿').click();check(opened==='qa-stage-b','preview opens the task document')
    empty=true;button('刷新详情').click();await until(()=>!panel().querySelector('.timeline-execution'))
    check(panel().textContent?.includes('尚无执行记录'),'zero execution state keeps history honest')
    button('收起详情').click();check(closed===1,'details can be closed')
    return {passed:checks.length,checks}
  } finally {app.unmount();root.remove();window.fetch=actualFetch}
}
