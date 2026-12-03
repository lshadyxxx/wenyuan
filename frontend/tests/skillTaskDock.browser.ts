import { createApp,defineComponent,h,nextTick,ref } from 'vue'
import SkillTaskDock from '../src/components/chat/SkillTaskDock.vue'
import type {SkillTaskView} from '../src/api/qa'

export async function runTaskDockRegression(){
 const checks:string[]=[],events:string[]=[]
 const root=document.createElement('div');document.body.append(root)
 const task:SkillTaskView={id:'dock-fixture',session_id:'s',skill_id:'k',name:'profit',display_name:'测试业务任务',status:'paused',version:1,parameters:{sku:'FIXTURE'},field_sources:{},scope:[],result_run_id:null,last_run_id:null,input_schema:{properties:{}},interaction:null,permitted_actions:['pause','resume','close','transfer_to_new_session']}
 const tasks=ref([task]);const app=createApp(defineComponent({setup:()=>()=>h(SkillTaskDock,{tasks:tasks.value,onCommand:(_task:SkillTaskView,action:string)=>events.push(action)})}))
 const check=(ok:unknown,label:string)=>{if(!ok)throw Error(label);checks.push(label)}
 const button=(text:string)=>[...root.querySelectorAll('button')].find(b=>b.textContent?.trim()===text)!
 try{
  app.mount(root);await nextTick()
  if(innerWidth<700) {
   check(!root.querySelector('.dock-body'),'narrow task dock starts collapsed')
   check(!button('重置位置'),'narrow task dock omits unavailable drag reset')
   button('展开').click();await nextTick()
  }
  check(!root.querySelector('details.dock-note')?.hasAttribute('open'),'retention rules stay collapsed until requested')
  ;(root.querySelector('.task-heading') as HTMLButtonElement).click();await nextTick()
  button('关闭任务').click();await nextTick();check(!!root.querySelector('.close-confirm')&&events.length===0,'close waits for explicit confirmation')
  button('保留任务').click();await nextTick();check(!root.querySelector('.close-confirm'),'cancel close retains task')
  button('关闭任务').click();await nextTick();button('确认关闭').click();check(events.at(-1)==='close','confirmed close emits once')
  button('在新会话继续').click();check(events.at(-1)==='transfer_to_new_session','transfer uses explicit command')
  root.querySelector('aside')!.dispatchEvent(new KeyboardEvent('keydown',{key:'Escape',bubbles:true}));await nextTick()
  check(!root.querySelector('.dock-body')&&tasks.value.length===1,'Escape collapses without closing task')
  button('展开').click();await nextTick();check(!!root.querySelector('.dock-body'),'keyboard accessible expand restores body')
  const rect=root.querySelector('aside')!.getBoundingClientRect();check(rect.left>=0&&rect.right<=innerWidth+1,'panel remains within horizontal viewport')
  for(const outcome of ['complete','partial','blocked']) {
   tasks.value=[{...task,status:'ended',outcome,permitted_actions:['resume','close','transfer_to_new_session']}];await nextTick()
   check(root.querySelector('.task-heading')!.textContent!.includes('已结束'),'ended label for '+outcome)
   check(!root.querySelector('.task-heading')!.textContent!.includes('可继续'),'ended never appears running or ready '+outcome)
   check(!button('暂停'),'ended task cannot be paused '+outcome)
  }
  check(root.querySelector('.task-heading')!.textContent!.includes('未完成'),'blocked outcome is not called successful')
  tasks.value=Array.from({length:5},(_,i)=>({...task,id:'card-'+i,status:'ended',outcome:'complete'}));await nextTick()
  check(root.querySelectorAll('li').length===5&&root.querySelector('header')!.textContent!.includes('5/5'),'five ended cards retained')
  tasks.value=[...tasks.value.slice(1),{...task,id:'new-task',status:'waiting'}];await nextTick()
  check(root.querySelectorAll('li').length===5&&root.textContent!.includes('等待补充或确认'),'replacement keeps dock at five cards')
  return {passed:checks.length,checks}
 }finally{app.unmount();root.remove()}
}
