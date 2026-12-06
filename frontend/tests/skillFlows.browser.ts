import { createApp, defineComponent, h, nextTick, ref } from 'vue'
import SkillSources from '../src/components/chat/SkillSources.vue'
import ChatComposer from '../src/components/chat/ChatComposer.vue'
import AnswerMarkdown from '../src/components/chat/AnswerMarkdown.vue'
import { planAnswerMarkdown } from '../src/utils/answerMarkdown'

export async function runSkillFlowsRegression() {
  const checks: string[] = []
  const root = document.createElement('div')
  document.body.append(root)
  const steps = ref<Record<string, any>[]>([{ step_id: 'E1', label: 'ERP 查询', status: 'running', elapsed_ms: 0 }])
  const active = ref(true)
  const sources = [
    { ref: 'E1', kind: 'erp', tool: 'demo.query', record_id: 'one', data_label: 'demo' },
    { ref: 'E1', kind: 'erp', tool: 'demo.query', record_id: 'two', data_label: 'demo' },
    { ref: 'C1', kind: 'calc', tool: 'calc.profit', formula_version: 'profit-v1' },
  ]
  let selected = ''
  const revision = ref(0)
  const answerPlan = planAnswerMarkdown('利润为 7.09 USD [E1] [C1]。', [])
  const app = createApp(defineComponent({ setup: () => () => h('div', [
    h(SkillSources, { messageId: 'test-run', active: active.value, steps: steps.value, sources }),
    h(AnswerMarkdown, { plan: answerPlan,
      references: [], messageId: 'test-run', selectedRefNo: null, syncEntries: () => {},
      externalSources: sources.map(source => ({ ...source })),
      onExternal: (key: string) => { selected = key; revision.value++ },
      'data-revision': revision.value }),
    h(ChatComposer, { skillId: 'demo-skill', modelValue: '', kbIds: [], knowledgeBases: [],
      attachments: [], now: Date.now(), canSend: false, busy: false, active: false, stopping: false, notice: '' }),
  ]) }))
  function check(value: unknown, label: string) { if (!value) throw new Error(label); checks.push(label) }
  try {
    app.mount(root)
    await nextTick()
    root.querySelector<HTMLButtonElement>('.composer-add-trigger')!.click(); await nextTick()
    check(root.querySelector('[role=menuitem]')?.getAttribute('aria-disabled') === 'true' && root.querySelector<HTMLInputElement>('input[type=file]')?.disabled, 'selected Skill disables attachments')
    root.querySelector<HTMLButtonElement>('.composer-add-trigger')!.click(); await nextTick()
    check(root.innerText.includes('执行中'), 'running agent step appears')
    steps.value = [{ step_id: 'E1', label: 'ERP 查询', status: 'ran', elapsed_ms: 42 }]
    await nextTick()
    check(root.innerText.includes('已完成 · 42 ms'), 'same step updates to terminal state')
    check(root.querySelectorAll('article').length === 3, 'ERP and calculator records appear')
    const ids = Array.from(root.querySelectorAll('article')).map(item => item.id)
    check(new Set(ids).size === ids.length, 'multiple ERP records have unique anchors')
    check(root.innerText.includes('演示数据'), 'synthetic records carry demo label')
    const button = root.querySelector<HTMLButtonElement>('[aria-label="查看来源 C1"]')
    check(button, 'calculator citation renders as button')
    button!.click()
    check(selected === 'C1', 'calculator citation emits selected source')
    await nextTick(); await nextTick()
    check(root.querySelector('[aria-label="查看来源 C1"]') === button, 'same source identities preserve the clicked citation node')
    active.value = false
    await nextTick()
    const disclosure = root.querySelector<HTMLDetailsElement>('.skill-source-details')!
    check(!disclosure.open, 'completed source records are collapsed')
    disclosure.querySelector('summary')!.click()
    check(disclosure.open, 'source records expand through their summary')
    steps.value = [{ step_id: 'E1', label: 'ERP 查询', tool: 'demo.query', kind: 'mcp',
      status: 'failed', elapsed_ms: 80, attempts: 3, max_attempts: 3,
      error: { code: 'connector_unavailable', message: '远程服务连接失败。',
        detail: '无法建立或维持工具服务连接。', suggestion: '请检查服务运行状态和网络。' } }]
    active.value = true
    await nextTick()
    check(root.innerText.includes('已尝试 3 次，最多 3 次'), 'retry count is visible')
    check(root.innerText.includes('远程服务连接失败。'), 'friendly tool error is visible')
    const detail = Array.from(root.querySelectorAll('summary')).find(item => item.textContent === '查看错误详情')!
    detail.click()
    check(root.innerText.includes('connector_unavailable') && root.innerText.includes('请检查服务运行状态和网络。'), 'error details include code and next action')
    return { passed: checks.length, checks, kind: 'actual Vue components with controlled local props' }
  } finally { app.unmount(); root.remove() }
}
