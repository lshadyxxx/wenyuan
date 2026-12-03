import { createApp, defineComponent, h, nextTick, ref } from 'vue'
import SkillTaskPanel from '../src/components/chat/SkillTaskPanel.vue'
import type { SkillTaskView } from '../src/api/qa'

export async function runSkillTaskRegression() {
  const checks: string[] = []
  const taskId='task-regression-'+crypto.randomUUID()
  const root = document.createElement('div')
  document.body.append(root)
  const task = ref<SkillTaskView>({
    id: taskId, session_id: 'session', skill_id: 'skill', name: 'profit', display_name: '新品利润核算',
    status: 'waiting', version: 1, parameters: { sku: 'LAMP-001' }, field_sources: {}, scope: [],
    result_run_id: null, last_run_id: 'run',
    input_schema: { properties: { price: { type: 'number', description: '售价' } } },
    interaction: { id: 'input-1', kind: 'inputs', task_version: 1, payload: { question: '补充售价', fields: ['price'] } },
  })
  const busy = ref(false)
  const replies: any[] = []
  let exited = 0, restarted = 0
  const app = createApp(defineComponent({ setup: () => () => h(SkillTaskPanel, {
    task: task.value, busy: busy.value, onReply: value => replies.push(value),
    onExit: () => exited++, onRestart: () => restarted++,
  }) }))
  const check = (condition: unknown, label: string) => {
    if (!condition) throw new Error(label)
    checks.push(label)
  }
  const button = (label: string) => Array.from(root.querySelectorAll('button')).find(item => item.textContent === label)!
  try {
    app.mount(root)
    await nextTick()
    root.querySelector('form')!.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }))
    await nextTick()
    check(root.textContent?.includes('请填写至少一个参数'), 'empty form explains missing input')
    const input = root.querySelector('input')!
    input.value = '19.99'
    input.dispatchEvent(new Event('input', { bubbles: true }))
    await nextTick()
    root.querySelector('form')!.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }))
    check(replies[0]?.values.price === 19.99, 'numeric v-model submits a numeric price')
    task.value = { ...task.value, interaction: { id: 'confirm-1', kind: 'confirm', task_version: 1, payload: { question: '确认条件', scope_evidence: [{field:'ad_rate',sources:[{source:'K1',quote:'广告预留为售价的 8%'}]}] } } }
    await nextTick()
    check(root.textContent?.includes('广告预留比例') && root.textContent?.includes('[K1] 广告预留为售价的 8%'), 'source confirmation renders readable field and evidence quote')
    button('确认并继续').click()
    check(replies.at(-1)?.action === 'confirm', 'confirmation emits confirm action')
    task.value = { ...task.value, interaction: { id: 'select-1', kind: 'select', task_version: 1, payload: { question: '选择记录', options: [{ id: 'record-1', label: '商品记录' }] } } }
    await nextTick()
    button('商品记录').click()
    check(replies.at(-1)?.option_id === 'record-1', 'selection retains frozen candidate identity')
    task.value = { ...task.value, interaction: { id: 'multi-1', kind: 'multi_select', task_version: 1, payload: { question: '选择记录', allow_other:true,allow_skip:true, options: [{ id: 'record-1', label: '商品记录' }] } } }
    await nextTick()
    const checkbox=root.querySelector('input[type=checkbox]') as HTMLInputElement
    checkbox.click(); await nextTick(); button('提交选择').click()
    check(replies.at(-1)?.action==='multi_select' && replies.at(-1)?.option_ids[0]==='record-1','multiple selection preserves candidate identities')
    const other=root.querySelector('textarea')!;other.value='需要其他规格';other.dispatchEvent(new Event('input',{bubbles:true}));await nextTick()
    button('提交其他说明').click();check(replies.at(-1)?.action==='text'&&replies.at(-1)?.text==='需要其他规格','declared other response submits free text')
    button('跳过可选项').click();check(replies.at(-1)?.action==='skip','optional skip uses explicit interaction action')
    busy.value = true
    await nextTick()
    check(Array.from(root.querySelectorAll('button')).every(item => item.disabled), 'busy task disables repeated actions')
    busy.value = false
    await nextTick()
    button('新建任务').click()
    button('退出任务').click()
    await nextTick()
    check(exited === 0, 'closing requires explicit confirmation')
    button('确认关闭').click()
    check(restarted === 1 && exited === 1, 'restart and exit use separate actions')
    return { passed: checks.length, checks }
  } finally {
    app.unmount(); root.remove()
    for (const key of Object.keys(sessionStorage)) if (key.startsWith('wenyuan-task-draft-'+taskId+'-')) sessionStorage.removeItem(key)
  }
}
