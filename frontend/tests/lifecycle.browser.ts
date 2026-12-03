// Real Vue components with isolated HTTP, including delayed replies and conflicts.
import { createApp, defineComponent, h, nextTick, ref } from 'vue'
import { Button, Dialog } from 'tdesign-vue-next'
import { createRouter, createMemoryHistory } from 'vue-router'
import KnowledgeBaseManagement from '../src/components/knowledge-base/KnowledgeBaseManagement.vue'
import DocumentList from '../src/components/knowledge-base/DocumentList.vue'
import type { KnowledgeBase } from '../src/api/knowledgeBases'

export async function runLifecycleRegression() {
  const checks: string[] = [], requests: string[] = []
  function check(value: unknown, label: string) { if (!value) throw new Error(label); checks.push(label) }
  async function until(test: () => unknown) {
    const end = Date.now() + 6000
    while (!test()) { if (Date.now() > end) throw new Error('Timed out waiting for management state'); await new Promise(resolve => setTimeout(resolve, 10)) }
    await nextTick()
  }
  const actualFetch = window.fetch, root = document.createElement('div'); document.body.append(root)
  const original: KnowledgeBase = { id: 'qa-management-kb', name: '初始知识库', description: '初始描述', type: 'document',
    edit_version: 1, config_version: 1, processing_defaults: {}, created_at: '2026-10-24T00:00:00Z', updated_at: '2026-10-24T00:00:00Z' }
  const kb = ref({ ...original }), edit = ref(true)
  let latest = { ...original }, patchMode = 'ok', deleteMode = 'ok', count = 2, token = 'token-1', deleted = 0, saved = 0
  let docs = Array.from({length: 51}, (_, i) => ({ id:'qa-doc-'+i, filename:'资料'+i+'.pdf', page_count:1, size_bytes:500, source_file_id:'source-'+i,
    current_draft_set_id:null, created_at:'2026-10-24T00:00:00Z', task:{id:'task-'+i, status:'queued', mineru_mode:'vlm', parsed_pages:null} }))
  let docDeleteFails = false, deferList = false, release: (() => void) | undefined, lastDeleted = ''
  const response = (data: unknown, status=200) => new Response(status===204 ? null : JSON.stringify(data), {status,headers:{'Content-Type':'application/json'}})
  window.fetch = async (input, init) => {
    const url = new URL(String(input), location.origin), method = init?.method || 'GET'
    if (!url.pathname.includes('qa-management-kb') && !url.pathname.startsWith('/api/v1/documents/qa-doc-')) return actualFetch(input, init)
    requests.push(method+' '+url.pathname+url.search)
    if (url.pathname.endsWith('/deletion-preview')) return response({knowledge_base_id:latest.id,name:latest.name,document_count:count,preview_token:token})
    if (url.pathname.endsWith('/documents')) {
      const offset=Number(url.searchParams.get('offset')), payload={items:docs.slice(offset,offset+50),total:docs.length,offset,limit:50}
      if (deferList) { deferList=false; return new Promise(resolve => { release=()=>resolve(response(payload)) }) }
      return response(payload)
    }
    if (method==='PATCH') {
      if(patchMode==='network')throw new TypeError('simulated network failure')
      if(patchMode==='conflict')return response({code:'knowledge_base_edit_conflict',message:'知识库信息已更新'},409)
      if(patchMode==='duplicate')return response({code:'knowledge_base_name_conflict',message:'已存在同名知识库'},409)
      const body=JSON.parse(String(init?.body));check(body.expected_edit_version===latest.edit_version,'save uses latest explicit edit version')
      latest={...latest,name:body.name,description:body.description,edit_version:latest.edit_version+1};return response(latest)
    }
    if (method==='DELETE') {
      if (url.pathname.includes('/documents/')) {
        if(docDeleteFails)throw new TypeError('simulated network failure')
        lastDeleted=url.pathname.split('/').pop()!;docs=docs.filter(d=>d.id!==lastDeleted);return response(null,204)
      }
      if(deleteMode==='network')throw new TypeError('simulated network failure')
      const payload=JSON.parse(String(init?.body))
      if(payload.preview_token!==token)return response({code:'deletion_scope_changed',message:'范围已变化'},409)
      return response(null,204)
    }
    return response(latest)
  }
  const app=createApp(defineComponent({setup:()=>()=> edit.value
    ? h(KnowledgeBaseManagement,{knowledgeBase:kb.value,onSaved:(value:KnowledgeBase)=>{kb.value=value;saved++},onDeleted:()=>{deleted++}})
    : h(DocumentList,{knowledgeBaseId:kb.value.id}) }))
  app.component('t-button',Button).component('t-dialog',Dialog)
  app.use(createRouter({history:createMemoryHistory(),routes:[{path:'/:pathMatch(.*)*',component:{render:()=>null}}]}))
  function button(text:string, scope:ParentNode=document) { const item=[...scope.querySelectorAll<HTMLButtonElement>('button')].find(b=>b.textContent?.trim()===text && b.getClientRects().length);if(!item)throw new Error('Missing button '+text);return item }
  function fill(selector:string,value:string) {const item=document.querySelector<HTMLInputElement>(selector)!;item.value=value;item.dispatchEvent(new Event('input',{bubbles:true}))}
  const editDialog=()=>document.querySelector('.kb-edit-dialog')!
  const deleteDialog=()=>document.querySelector('.kb-delete-dialog')!
  try {
    app.mount(root);await nextTick();button('编辑知识库',root).click();await until(()=>!!document.querySelector('#kb-edit-name'))
    fill('#kb-edit-name','😀'.repeat(101));await nextTick();check(button('保存修改',editDialog()).disabled,'name limit counts Unicode codepoints')
    fill('#kb-edit-name','我的修改');fill('#kb-edit-description','保留本地输入');await nextTick();patchMode='duplicate';button('保存修改',editDialog()).click()
    await until(()=>editDialog().textContent?.includes('已存在同名知识库'));check(document.querySelector<HTMLInputElement>('#kb-edit-name')?.value==='我的修改','name conflict preserves input')
    latest={...latest,name:'其他窗口修改',edit_version:2};patchMode='conflict';button('保存修改',editDialog()).click()
    await until(()=>editDialog().textContent?.includes('读取最新版本并保留输入'));check(button('保存修改',editDialog()).disabled,'stale edit cannot overwrite current version')
    button('读取最新版本并保留输入',editDialog()).click();await until(()=>editDialog().textContent?.includes('当前名称：其他窗口修改'))
    check(document.querySelector<HTMLInputElement>('#kb-edit-name')?.value==='我的修改','loading latest version preserves draft input')
    patchMode='network';button('保存修改',editDialog()).click();await until(()=>editDialog().textContent?.includes('无法连接后端服务'))
    check(document.querySelector<HTMLTextAreaElement>('#kb-edit-description')?.value==='保留本地输入','network failure retains unsaved description')
    patchMode='ok';button('保存修改',editDialog()).click();await until(()=>kb.value.edit_version===3)
    check(kb.value.name==='我的修改'&&saved===2,'successful save updates parent and closes dialog')
    button('删除知识库',root).click();await until(()=>deleteDialog()?.textContent?.includes('2 份文档'))
    check(button('确认删除知识库',deleteDialog()).disabled,'library delete requires explicit acknowledgement')
    const acknowledge=()=>{const item=deleteDialog().querySelector<HTMLInputElement>('input[type=checkbox]')!;item.checked=true;item.dispatchEvent(new Event('change',{bubbles:true}))}
    acknowledge();await nextTick();count=3;token='token-2';button('确认删除知识库',deleteDialog()).click();await until(()=>deleteDialog().textContent?.includes('3 份文档'))
    check(!deleteDialog().querySelector<HTMLInputElement>('input')?.checked && button('确认删除知识库',deleteDialog()).disabled,'changed deletion scope resets acknowledgement')
    acknowledge();await nextTick();deleteMode='network';button('确认删除知识库',deleteDialog()).click();await until(()=>deleteDialog().textContent?.includes('无法连接后端服务'))
    check(deleted===0,'failed delete does not navigate away')
    deleteMode='ok';button('确认删除知识库',deleteDialog()).click();await until(()=>deleted===1);check(deleted===1,'confirmed delete reports success once')
    edit.value=false;await until(()=>root.querySelectorAll('tbody tr').length===50)
    button('下一页',root).click();await until(()=>root.querySelectorAll('tbody tr').length===1)
    check(root.textContent?.includes('当前 51–51'),'partial last document page displays correctly')
    button('删除',root).click();await until(()=>!!document.querySelector('.document-delete-dialog'))
    button('取消',document.querySelector('.document-delete-dialog')!).click();await nextTick();check(docs.length===51,'cancel leaves document intact')
    button('删除',root).click();docDeleteFails=true;button('确认删除文档',document.querySelector('.document-delete-dialog')!).click()
    await until(()=>document.querySelector('.document-delete-dialog')?.textContent?.includes('无法连接后端服务'));check(docs.length===51,'failed document delete keeps row and dialog')
    docDeleteFails=false;button('确认删除文档',document.querySelector('.document-delete-dialog')!).click();await until(()=>root.querySelectorAll('tbody tr').length===50 && root.textContent?.includes('50 份文档'))
    check(!root.textContent?.includes('资料50.pdf'),'deleting the only last-page row returns to a valid page')
    deferList=true;root.querySelector<HTMLButtonElement>('button[aria-label="刷新文档列表"]')!.click();await until(()=>!!release)
    button('删除',root).click();button('确认删除文档',document.querySelector('.document-delete-dialog')!).click();await until(()=>root.textContent?.includes('49 份文档'))
    release!();await nextTick();await new Promise(resolve=>setTimeout(resolve,30))
    check(![...root.querySelectorAll('tbody tr')].some(row=>row.querySelector('button')?.getAttribute('aria-label')==='删除文档 资料0.pdf'),'late poll cannot restore a deleted document')
    check(root.querySelectorAll('tbody tr').length===49&&docs.every(d=>d.id!==lastDeleted),'authoritative refresh remains after late old reply')
    return {passed:checks.length,checks,requests}
  } finally { app.unmount();root.remove();window.fetch=actualFetch }
}
