// PROTOTYPE — memory-only simulation; no backend, model or vector service is called.
import { defineStore } from 'pinia'
import { computed, ref } from 'vue'
import {resolveParser,type ParserSelection,type ParsePlan} from './prototypeParsing'
export type Config = { strategy: string; parentChild: boolean; size: number; overlap: number; parentSize: number; childSize: number; language: string; separators: string; tokenLimit: number }
export type KnowledgeBase = { id: string; name: string; description: string; color: string; icon: string; tags: string[]; config: Config }
export type Chunk = { id: string; title: string; text: string; page: number; enabled: boolean; active?: string; revision: number; state: 'draft'|'indexing'|'ready'|'failed'; issue?: 'warning'|'blocked'; error?: string }
export type Doc = { id: string; kbId: string; name: string; size: string; date: string; parser: string; parsePlan?: ParsePlan; folder: string; tags: string[]; state: 'parsing'|'review'|'ready'; progress: number; chunks: Chunk[]; config: Config; original?: string; demo: boolean }
export type Reference = { id: string; title: string; docName: string; kbName: string; text: string; page: number; revision: number; original?: string; demo: boolean }
export type RunState = 'queued'|'running'|'stopping'|'succeeded'|'failed'|'cancelled'|'interrupted'
export type Attempt = { id: string; state: RunState; stage: string; text: string; references: Reference[]; time: string; evidence: boolean; scope: string[] }
export type Turn = { id: string; question: string; scope: string[]; attempts: Attempt[] }
export type Session = { id: string; title: string; turns: Turn[] }
export const defaultConfig = (): Config => ({ strategy: 'auto', parentChild: true, size: 512, overlap: 80, parentSize: 4096, childSize: 384, language: 'auto', separators: '\\n\\n, \\n, 。, ；', tokenLimit: 512 })
const uid = () => crypto.randomUUID()
const delay = (ms: number) => new Promise(resolve => setTimeout(resolve, ms))
const now = () => new Date().toLocaleTimeString('zh-CN', { hour: '2-digit', minute: '2-digit' })
export const useDemo = defineStore('prototype', () => {
  const kbs = ref<KnowledgeBase[]>([
    { id:'kb-ops', name:'跨境电商运营手册', description:'让运营经验成为团队的共同资产。沉淀平台规则、上架流程与日常运营方法。', color:'green', icon:'book', tags:['运营 SOP','Amazon'], config:defaultConfig() },
    { id:'kb-service', name:'客户服务与售后', description:'售后政策、退款流程与客户沟通规范，帮助团队给出一致、准确的答复。', color:'blue', icon:'chat', tags:['客户服务','政策'], config:defaultConfig() },
    { id:'kb-logistics', name:'仓储与物流指南', description:'从海外仓入库到尾程配送，集中管理物流时效、库存与异常处理。', color:'orange', icon:'box', tags:['物流','海外仓'], config:defaultConfig() }
  ])
  function makeChunk(title:string,text:string,page:number,ready=true):Chunk {return {id:uid(),title,text,page,enabled:true,active:ready?text:undefined,revision:ready?1:0,state:ready?'ready':'draft'}}
  const opsChunks = [
    makeChunk('01 · 上架前的必查项','创建商品 Listing 前，请核对目标站点的类目准入要求、品牌授权和商品合规资料。标题与详情页必须与实物一致；主图使用清晰的白底商品图，不包含促销文字。提交前由运营复核变体关系、SKU、商品尺寸与包装重量。',2),
    makeChunk('02 · 大促前的运营准备','大促开始前 14 天，运营应确认主推商品库存、促销价格和广告预算。提前 7 天完成页面及图片检查，和仓储团队核对可售库存；活动期间每天检查订单转化与缺货风险。异常价格、库存不足应及时上报负责人。',4),
    makeChunk('03 · 周度复盘记录','每周汇总销售额、订单量、广告花费、转化率与退款原因。分析时区分站点、币种与时间范围，不能直接把不同口径的数据相加。复盘结论应附数据来源和后续负责人。',7)
  ]
  const serviceChunks = [
    makeChunk('01 · 退款申请处理','收到退款申请后，客服先核对订单状态、购买站点、收货时间和具体原因。商品质量问题应收集照片及问题描述，再按对应站点政策处理。涉及平台政策时，以当前站点正式规则为准；本演示不提供实际平台时限承诺。',2),
    makeChunk('02 · 客诉沟通规范','客户反馈后，应先确认问题与诉求，再给出可执行的下一步。不得承诺未经批准的赔偿、退款时限或特殊折扣。退款方案需要记录订单号、处理原因与审批结果，涉及重复投诉时交由主管跟进。',3)
  ]
  const draftChunks = [makeChunk('01 · 旺季入库检查','发货前核对箱唛、SKU 和预约信息。入库后跟踪差异与破损，保留签收凭证；对未入库货件由物流负责人持续跟进。',1,false),makeChunk('02 · 特殊情况说明','特殊情况请先联系负责人。',2,false),makeChunk('03 · 空白页待清理','',3,false)]
  draftChunks[1]!.issue='warning'; draftChunks[2]!.issue='blocked'
  const docs = ref<Doc[]>([
    { id:'doc-ops',kbId:'kb-ops',name:'Amazon 运营标准手册.pdf',size:'2.4 MB',date:'2026-10-18',parser:'MinerU · VLM',folder:'运营 SOP',tags:['入门必读'],state:'ready',progress:100,chunks:opsChunks,config:defaultConfig(),demo:true },
    { id:'doc-service',kbId:'kb-service',name:'客户服务与退款流程.pdf',size:'1.6 MB',date:'2026-10-18',parser:'MinerU · VLM',folder:'售后流程',tags:['客服规范'],state:'ready',progress:100,chunks:serviceChunks,config:defaultConfig(),demo:true },
    { id:'doc-logistics',kbId:'kb-logistics',name:'海外仓旺季入库说明.pdf',size:'860 KB',date:'2026-10-19',parser:'MinerU · Pipeline',folder:'入库管理',tags:['待审核'],state:'review',progress:100,chunks:draftChunks,config:defaultConfig(),demo:true }
  ])
  const sessions = ref<Session[]>([{id:'session-demo',title:'大促前需要准备什么？',turns:[]}])
  const currentSessionId = ref('session-demo')
  const selectedKbIds = ref(['kb-ops'])
  const notice = ref('')
  const tasks = ref<{id:string;docId:string;name:string;stage:string;progress:number;state:string}[]>([])
  const currentSession = computed(() => sessions.value.find(s=>s.id===currentSessionId.value)!)
  const allChunks = computed(()=>docs.value.flatMap(d=>d.chunks))
  const searchable = (c:Chunk)=>c.enabled && !!c.active
  const readyCount = computed(()=>allChunks.value.filter(searchable).length)
  const pendingCount = computed(()=>allChunks.value.filter(c=>c.state==='draft'||c.state==='failed').length)
  const activeRun = computed(()=>currentSession.value?.turns.flatMap(t=>t.attempts).find(a=>['queued','running','stopping'].includes(a.state)))
  function flash(text:string){ notice.value=text; setTimeout(()=>{if(notice.value===text)notice.value=''},3800) }
  function kbDocs(id:string){ return docs.value.filter(d=>d.kbId===id) }
  function addKb(name:string,description:string,config:Config,tags:string[]) { const kb:KnowledgeBase={id:uid(),name:name.trim(),description:description.trim()||'团队共享的知识与经验，在这里持续积累。',color:'green',icon:'book',tags,config:{...config}};kbs.value.unshift(kb);return kb }
  function check(c:Chunk){c.issue=!c.text.trim()?'blocked':Array.from(c.text).length<35?'warning':undefined}
  function editChunk(c:Chunk,text:string){ c.text=text;c.state='draft';c.error=undefined;check(c) }
  async function importFiles(kbId:string,files:File[],selection:ParserSelection,config:Config,folder:string,tags:string[]) {
    const created:Doc[]=[]
    for(const file of files){
      const plan=resolveParser(file.name,selection)
      const isText=plan.execution==='local_text'
      let text=''
      if(isText) text=await file.text()
      const d:Doc={id:uid(),kbId,name:file.name,size:file.size>1048576?(file.size/1048576).toFixed(1)+' MB':Math.max(1,Math.round(file.size/1024))+' KB',date:new Date().toLocaleDateString('sv-SE'),parser:plan.label,parsePlan:{...plan},folder:folder||'全部文档',tags,state:'parsing',progress:0,chunks:[],config:{...config},original:isText?text:undefined,demo:!isText}
      docs.value.unshift(d);created.push(d)
      tasks.value.unshift({id:uid(),docId:d.id,name:d.name,stage:isText?'读取本地文本':'模拟 '+plan.label+' 解析',progress:0,state:'running'}); const task=tasks.value[0]!
      void (async()=>{for(const [percent,stage] of [[25,'读取资料'],[65,'构建分块草稿'],[100,'等待人工确认']] as const){await delay(650);const live=docs.value.find(x=>x.id===d.id)!;live.progress=percent;task.progress=percent;task.stage=stage}
        const live=docs.value.find(x=>x.id===d.id)!
        const raw=isText?text:'大促前，应核对商品库存、促销价格、页面信息与广告预算，和物流负责人确认到货计划。所有执行动作均需记录负责人及完成时间。\n\n本段为二进制文件的演示替代正文，不是从上传文档中解析得到。本次模拟选择的解析器是 '+plan.label+'，尚未接入真实解析服务。\n\n请补充这一条操作说明。'
        const size=Math.max(64,config.parentChild?config.childSize:config.size)
        const parts=raw.split(/\n\s*\n/).flatMap(t=>{const chars=Array.from(t);return Array.from({length:Math.max(1,Math.ceil(chars.length/size))},(_,i)=>chars.slice(i*size,(i+1)*size).join(''))}).filter(t=>t.trim())
        live.chunks=(parts.length?parts:['']).map((text,i)=>{const c=makeChunk(String(i+1).padStart(2,'0')+' · '+(isText?'文本分块':'演示分块'),text,i+1,false);check(c);return c})
        live.state='review';task.state='succeeded';flash(d.name+' 已生成待确认分块')
      })()
    }
    return created
  }
  async function confirmChunks(doc:Doc,ids:string[],acceptWarnings:boolean){
    const eligible=doc.chunks.filter(c=>ids.includes(c.id)&&['draft','failed'].includes(c.state)&&c.issue!=='blocked'&&(!c.issue||acceptWarnings))
    if(!eligible.length){flash('没有符合确认条件的分块，请先修复阻断项或接受警告。');return}
    tasks.value.unshift({id:uid(),docId:doc.id,name:doc.name,stage:'模拟 Embedding / 写入索引',progress:0,state:'running'});const task=tasks.value[0]!
    eligible.forEach(c=>{c.state='indexing';c.error=undefined})
    for(let i=0;i<eligible.length;i++) {await delay(850);const c=eligible[i]!;c.active=c.text;c.revision++;c.state='ready';task.progress=Math.round((i+1)/eligible.length*100)}
    task.state='succeeded';task.stage='索引就绪';doc.state=doc.chunks.every(c=>c.state==='ready')?'ready':'review';flash(eligible.length+' 个分块索引就绪，停用状态保持不变')
  }
  function newSession(){const s={id:uid(),title:'新的知识问答',turns:[]};sessions.value.unshift(s);currentSessionId.value=s.id}
  function evidence(scope:string[],question:string){
    const terms=question.toLowerCase().match(/[a-z0-9]+|[\u4e00-\u9fff]{2}/g)||[]
    return docs.value.filter(d=>scope.includes(d.kbId)).flatMap(d=>d.chunks.filter(searchable).map(c=>({d,c,score:terms.reduce((n,t)=>n+(c.active!.toLowerCase().includes(t)?1:0),0)}))).filter(x=>x.score>0).sort((a,b)=>b.score-a.score).slice(0,3).map(({d,c},i)=>({id:String(i+1),title:c.title,docName:d.name,kbName:kbs.value.find(k=>k.id===d.kbId)!.name,text:c.active!,page:c.page,revision:c.revision,original:d.original,demo:d.demo}))
  }
  async function execute(turn:Turn,fail:boolean){
    const attempt:Attempt={id:uid(),state:'queued',stage:'准备执行',text:'',references:[],time:now(),evidence:false,scope:[...turn.scope]};turn.attempts.push(attempt)
    const a=turn.attempts[turn.attempts.length-1]!
    await delay(300);if(a.state!=='queued')return;a.state='running';a.stage='检索选定知识库'
    await delay(750);if(a.state!=='running')return
    if(fail){a.state='failed';a.stage='演示故障';a.text='本次模拟模型请求失败。可以重试，原问题和知识库范围将保留。';return}
    a.references=evidence(turn.scope,turn.question);a.evidence=a.references.length>0;a.stage='融合与重排（模拟）'
    await delay(550);if(a.state!=='running')return;a.stage='生成回答（模拟）'
    const answer=a.references.length?'根据本次所选知识库中已确认、索引就绪且启用的分块，可以参考以下内容：\n\n'+a.references.map((r,i)=>(i+1)+'. '+r.text+' ['+r.id+']').join('\n\n')+'\n\n以上为演示检索结果的模板化组织，便于体验回答与引用流程；没有调用真实大模型。':'当前所选知识库中，没有找到足够匹配且可检索的依据。请确认文档已经人工确认、索引就绪并启用，或换一种提问方式。\n\n这是演示匹配结果，没有调用真实模型或 Milvus。'
    for(let i=0;i<answer.length;i+=6){await delay(28);if(a.state!=='running')return;a.text+=answer.slice(i,i+6)}
    a.state='succeeded';a.stage='回答完成'
  }
  async function send(question:string,fail=false){ if(activeRun.value||!selectedKbIds.value.length||!question.trim())return;const turn:Turn={id:uid(),question:question.trim(),scope:[...selectedKbIds.value],attempts:[]};currentSession.value.turns.push(turn);const live=currentSession.value.turns.at(-1)!;if(currentSession.value.turns.length===1)currentSession.value.title=question.trim().slice(0,22);await execute(live,fail) }
  async function stop(){const a=activeRun.value;if(!a)return;a.state='stopping';a.stage='正在停止';await delay(350);if(a.state==='stopping'){a.state='cancelled';a.stage='已停止'}}
  async function retry(turn:Turn){if(activeRun.value)return;await execute(turn,false)}
  return {kbs,docs,sessions,currentSessionId,selectedKbIds,currentSession,notice,tasks,readyCount,pendingCount,activeRun,kbDocs,addKb,flash,importFiles,confirmChunks,editChunk,check,newSession,send,stop,retry,searchable}
})
