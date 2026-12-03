// Browser rendering fixtures only; F6 separately exercises actual HTTP/storage/parser.
import { createApp, h, nextTick, reactive } from 'vue'
import SourcePreview from '../src/components/source/SourcePreview.vue'
import { locatorIdentity, originalImageModel, extractedModel } from '../src/components/source/extractedModel'
import { matchingUnits, unit } from '../src/components/source/previewModel'
export async function runChat35SourceRegression() {
  const checks: string[] = [], requests: string[] = [], oldFetch = window.fetch
  const check = (value: unknown, label: string) => { if (!value) throw new Error(label); checks.push(label) }
  const version = 'a'.repeat(64), attempt = 'attempt-fixed', generation = 'generation-fixed'
  const locator = { kind: 'json_path', path: '$[0].rootTopic.title' } as const
  check(locatorIdentity({ path: locator.path, kind: locator.kind, hidden: null }) === locatorIdentity(locator), 'Locator identity ignores field order and absent optional values')
  check(matchingUnits({ units: [unit(locator, '', 'root'), unit({kind:'json_path',path:'$[1].rootTopic.title'}, '', 'other')], notices: [] }, locator, 'xmind').length === 1, 'XMind targets the exact stored field path')
  const root = document.createElement('div'); document.body.append(root)
  const props = reactive({url:'/api/v1/files/source?version='+version,filename:'source.xmind',format:'xmind',location:{locator,mapping:'exact'},quote:'<script>must be text</script>',attemptId:attempt,generationId:generation})
  const view = {source_version:version,attempt_id:attempt,generation_id:generation,current:false,units:[{locator,text:props.quote}],diagnostics:[{message:'仅处理首帧'}],warnings:[],manifest:{entries:[{locator:{path:locator.path,kind:'json_path'},target:{kind:'archive_member',member:{filename:'content.json'}}}]},resources:[]}
  window.fetch = async (input) => { requests.push(String(input)); return new Response(JSON.stringify(view),{headers:{'Content-Type':'application/json'}}) }
  const app = createApp({render:()=>h(SourcePreview,props)})
  async function ready() { const end=Date.now()+10000; while (!root.querySelector('[aria-busy="false"]')) { if(Date.now()>end) throw new Error('preview timeout'); await new Promise(r=>setTimeout(r,20)) }; await nextTick() }
  try {
    app.mount(root); await ready()
    check(!root.querySelector('[role="alert"]'), 'Frozen extracted view loads')
    check(requests.length===1 && requests[0]!.includes('generation_id='+generation) && requests[0]!.includes('attempt_id='+attempt), 'Preview pins identities and avoids downloading original archive')
    check(root.textContent?.includes('原件成员：content.json') && root.textContent.includes('仅处理首帧'), 'Member identity and coverage limitations appear')
    check(root.textContent?.includes(props.quote) && !root.querySelector('script,iframe,mark'), 'Extracted text remains inert without fabricated original exact highlight')
    check(root.querySelector('[data-source-target="true"]')===document.activeElement, 'Exact stored field receives keyboard focus')
    view.attempt_id='different'; props.attemptId='new-request'; await nextTick(); await ready()
    check(root.textContent?.includes('冻结来源不一致'), 'Mismatched attempt fails visibly')
    props.generationId='';props.attemptId=''; await nextTick(); await ready()
    check(root.textContent?.includes('缺少解析尝试身份'), 'Historical reference cannot borrow current output')
    const bytes = new Uint8Array([137,80,78,71,13,10,26,10]).buffer
    const digest = await crypto.subtle.digest('SHA-256', bytes)
    const imageHash = Array.from(new Uint8Array(digest)).map(v => v.toString(16).padStart(2,'0')).join('')
    const imageView = {source_version:imageHash,attempt_id:attempt,generation_id:generation,current:false,units:[{locator:{kind:'image',resource:'images/original.png'},text:'saved OCR'}],diagnostics:[],warnings:[],manifest:null,resources:[{reference:'images/original.png',sha256:imageHash,media_type:'image/png',url:'/api/v1/documents/doc/artifacts/image'}]}
    window.fetch = async () => new Response(JSON.stringify(imageView))
    const imageUrl = '/api/v1/files/image?version='+imageHash
    const image = await originalImageModel(imageUrl,bytes,new AbortController().signal,generation,attempt)
    check(matchingUnits(image,{kind:'image',resource:'images/original.png'},'png').length===1, 'Original image matches hash-verified parser resource rather than upload filename')
    check(matchingUnits(image,{kind:'image',resource:'different.png'},'png').length===0, 'Unrelated resource never matches the original image')
    imageView.resources[0]!.sha256='b'.repeat(64)
    check((await originalImageModel(imageUrl,bytes,new AbortController().signal,generation,attempt)).units.length===0, 'Resource whose bytes differ from original cannot be a target')
    let rejected=false
    try { await originalImageModel(imageUrl,bytes,new AbortController().signal) } catch { rejected=true }
    check(rejected, 'Historical original image cannot borrow a current attempt')
    return {passed:checks.length,checks,scope:'frontend fixture only'}
  } finally { app.unmount();root.remove();window.fetch=oldFetch }
}


export async function runChat35AttachmentSourceRegression() {
  const checks: string[] = [], oldFetch = window.fetch
  const check = (value: unknown, label: string) => { if (!value) throw new Error(label); checks.push(label) }
  const root = '/api/v1/sessions/session-fixed/attachments/attachment-fixed', version = 'c'.repeat(64)
  const data = new Uint8Array([137,80,78,71,13,10,26,10])
  const digest = await crypto.subtle.digest('SHA-256',data)
  const hash = Array.from(new Uint8Array(digest)).map(v=>v.toString(16).padStart(2,'0')).join('')
  const resourceUrl = root + '/resources/images/page.png?version=' + version + '&attempt_id=attempt-fixed&generation_id=generation-fixed'
  const view = {attachment_id:'attachment-fixed',session_id:'session-fixed',source_hash:version,attempt_id:'attempt-fixed',generation_id:'generation-fixed',units:[{text:'保存的文字',locator:{kind:'image',resource:'images/page.png'}}],diagnostics:[],manifest:null,resources:[{reference:'images/page.png',url:resourceUrl,sha256:hash,media_type:'image/png'}]}
  const requests: string[] = []
  window.fetch = async input => { const url=String(input);requests.push(url); return url.includes('/resources/') ? new Response(data) : new Response(JSON.stringify(view)) }
  const load = () => extractedModel(root+'/original?version='+version,new AbortController().signal,'generation-fixed','attempt-fixed')
  try {
    const result=await load()
    check(requests[0]!.startsWith(root+'/source?') && requests[0]!.includes('generation_id=generation-fixed'), 'Attachment preview requests its exact source endpoint')
    check(requests[1]===resourceUrl,'Attachment resource query preserves frozen hash attempt and generation')
    check(result.model.units[0]!.text==='保存的文字' && !!result.images['images/page.png'],'Attachment source text and hash-verified resource render')
    result.release()
    view.resources[0]!.url=resourceUrl.replace('attachment-fixed','other-attachment')
    let denied=false;try{await load()}catch{denied=true}
    check(denied,'Another attachment cannot supply preview resources')
    view.resources[0]!.url=resourceUrl.replace('attempt_id=attempt-fixed','attempt_id=other')
    denied=false;try{await load()}catch{denied=true}
    check(denied,'Another attempt cannot supply preview resources')
    view.resources[0]!.url=resourceUrl;view.resources[0]!.sha256='d'.repeat(64)
    denied=false;try{await load()}catch{denied=true}
    check(denied,'Attachment resource bytes must match frozen hash')
    view.attachment_id='other-attachment'
    denied=false;try{await load()}catch{denied=true}
    check(denied,'Attachment source response identity is checked')
    return {passed:checks.length,checks,scope:'frontend attachment fixture only'}
  } finally {window.fetch=oldFetch}
}
