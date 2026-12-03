<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import type { SkillTaskView } from '../../api/qa'
import type { ApiSchemas } from '../../api/generated'
const props = defineProps<{ task: SkillTaskView; busy: boolean; error?: string }>()
const emit = defineEmits<{ reply: [value: Omit<ApiSchemas['InteractionReply'], 'request_id' | 'expected_version' | 'interaction_id'>]; exit: []; restart: [] }>()
const values = ref<Record<string, string | number>>({})
const validation = ref(''), textReply = ref(''), choices = ref<string[]>([])
const confirmExit = ref(false)
const draftKey = computed(() => 'wenyuan-task-draft-'+props.task.id+'-'+(props.task.interaction?.kind === 'inputs' ? 'inputs' : props.task.interaction?.id || 'none'))
const labels: Record<string, string> = { running: '执行中', waiting: '等待补充或确认', ready: '准备继续', ended: '已结束', closed: '已关闭', expired: '已过期' }
const sourceLabels: Record<string, string> = { site_currency: '站点币种', referral_rate: '平台佣金比例', referral_min_fee: '最低佣金', ad_rate: '广告预留比例', return_rate: '退货预留比例', target_margin: '目标毛利率', freight_route: '头程渠道与目的地' }
const properties = computed(() => props.task.input_schema.properties || {})
const fields = computed(() => props.task.interaction?.payload.fields || [])
watch(draftKey, () => {
  validation.value = ''; choices.value = []; textReply.value = ''
  try { values.value = JSON.parse(sessionStorage.getItem(draftKey.value) || '{}') } catch { values.value = {} }
  try { const draft=JSON.parse(sessionStorage.getItem(draftKey.value+'-reply') || '{}');choices.value=draft.choices || [];textReply.value=draft.text || '' } catch {}
}, { immediate: true })
watch(values, value => { try { sessionStorage.setItem(draftKey.value,JSON.stringify(value)) } catch {} }, { deep:true })
watch([choices,textReply],()=>{try{sessionStorage.setItem(draftKey.value+'-reply',JSON.stringify({choices:choices.value,text:textReply.value}))}catch{}},{deep:true})
function submit() {
  const data: Record<string, unknown> = {}
  for (const field of fields.value) {
    const value = String(values.value[field] ?? '').trim()
    if (!value) continue
    const schema = properties.value[field]
    if (schema?.type === 'number' || schema?.type === 'integer') {
      const parsed = Number(value)
      if (!Number.isFinite(parsed) || schema.type === 'integer' && !Number.isInteger(parsed)) {
        validation.value = '请填写有效的数字。'; return
      }
      data[field] = parsed
    } else data[field] = value
  }
  if (!Object.keys(data).length) { validation.value = '请填写至少一个参数，也可以在聊天中补充。'; return }
  emit('reply', { action: 'submit', values: data })
}
</script>

<template>
  <section class="skill-task-panel" aria-label="当前业务任务" aria-live="polite">
    <header class="skill-task-header">
      <div class="skill-task-title"><strong>{{ task.display_name }}</strong><span>{{ labels[task.status] || task.status }}</span></div>
      <div class="skill-task-actions"><button type="button" class="text-button" :disabled="busy" @click="emit('restart')">新建任务</button><button type="button" class="text-button" :disabled="busy" @click="confirmExit = true">退出任务</button></div>
    </header>
    <div v-if="confirmExit" role="group" aria-label="确认关闭业务任务"><p>关闭后不能直接续接，已有消息和结果保留。</p><button :disabled="busy" @click="emit('exit'); confirmExit = false">确认关闭</button><button @click="confirmExit = false">保留任务</button></div>
    <dl v-if="Object.keys(task.parameters).length" class="skill-task-parameters"><div v-for="(value, key) in task.parameters" :key="key"><dt>{{ properties[key]?.description || key }}</dt><dd>{{ value }}</dd></div></dl>
    <template v-if="task.interaction">
      <p v-if="task.interaction.kind !== 'inputs'">{{ task.interaction.payload.question }}</p>
      <ul v-if="task.interaction.payload.scope_evidence?.length"><li v-for="evidence in task.interaction.payload.scope_evidence" :key="evidence.field">{{ sourceLabels[evidence.field] || evidence.field }}<blockquote v-for="source in evidence.sources" :key="source.source+source.quote">[{{ source.source }}] {{ source.quote }}</blockquote></li></ul>
      <details v-for="(difference, index) in task.interaction.payload.differences || []" :key="index" open><summary>{{ difference.tool }} 数据变化</summary><p>上次</p><pre>{{ JSON.stringify(difference.before, null, 2) }}</pre><p>本次</p><pre>{{ JSON.stringify(difference.after, null, 2) }}</pre></details>
      <form v-if="task.interaction.kind === 'inputs'" class="skill-task-form" @submit.prevent="submit">
        <div class="skill-task-fields">
          <label v-for="field in fields" :key="field" :for="`skill-field-${task.id}-${field}`">{{ properties[field]?.description || field }}
            <input :id="`skill-field-${task.id}-${field}`" v-model="values[field]" :type="['integer', 'number'].includes(properties[field]?.type || '') ? 'number' : 'text'" :step="properties[field]?.type === 'integer' ? 1 : 'any'" :disabled="busy" />
          </label>
        </div>
        <button type="submit" class="text-button" :disabled="busy">提交参数并继续</button>
      </form>
      <div v-else-if="task.interaction.kind === 'select'" class="skill-task-actions"><button v-for="option in task.interaction.payload.options" :key="option.id" type="button" class="text-button" :disabled="busy" @click="emit('reply', { action: 'select', option_id: option.id })">{{ option.label }}</button></div>
      <div v-else-if="task.interaction.kind === 'multi_select'" class="skill-task-actions">
        <label v-for="option in task.interaction.payload.options" :key="option.id"><input v-model="choices" type="checkbox" :value="option.id" :disabled="busy" />{{ option.label }}</label>
        <button type="button" :disabled="busy || !choices.length" @click="emit('reply',{action:'multi_select',option_ids:choices})">提交选择</button>
      </div>
      <form v-else-if="task.interaction.kind === 'text'" @submit.prevent="emit('reply',{action:'text',text:textReply})">
        <label>补充说明<textarea v-model="textReply" maxlength="4000" :disabled="busy" /></label>
        <button type="submit" :disabled="busy || !textReply.trim()">提交说明</button>
      </form>
      <div v-else class="skill-task-actions"><button type="button" class="text-button" :disabled="busy" @click="emit('reply', { action: 'confirm' })">确认并继续</button><span>需要调整时可在聊天中输入修改内容。</span></div>
      <form v-if="['select','multi_select'].includes(task.interaction.kind) && task.interaction.payload.allow_other" @submit.prevent="emit('reply',{action:'text',text:textReply})"><label>其他说明<textarea v-model="textReply" :disabled="busy" maxlength="4000" /></label><button type="submit" :disabled="busy || !textReply.trim()">提交其他说明</button></form>
      <button v-if="task.interaction.payload.allow_skip" :disabled="busy" type="button" @click="emit('reply',{action:'skip'})">跳过可选项</button>
    </template>
    <p v-if="error || validation" role="alert">{{ error || validation }}</p>
  </section>
</template>

<style scoped>
.skill-task-panel { border-top: 1px solid var(--line); padding: 16px 0 4px; font-size: 13px; line-height: 1.6; color: #344d3e; }
.skill-task-header, .skill-task-actions { display: flex; gap: 8px 16px; align-items: center; flex-wrap: wrap; }
.skill-task-header { justify-content: space-between; }
.skill-task-title { display: grid; gap: 2px; min-width: 0; overflow-wrap: anywhere; }
.skill-task-title strong { font-weight: 600; }
.skill-task-title span, .skill-task-actions span { color: #536159; font-size: 12px; }
.skill-task-parameters { display: grid; grid-template-columns: repeat(auto-fit, minmax(min(140px, 100%), 1fr)); gap: 8px 20px; margin: 12px 0; }
.skill-task-parameters dt { color: #536159; font-size: 12px; }
.skill-task-parameters dd { margin: 2px 0 0; font-weight: 500; overflow-wrap: anywhere; font-variant-numeric: tabular-nums; }
.skill-task-form { display: grid; gap: 12px; margin: 12px 0 0; }
.skill-task-fields { display: grid; grid-template-columns: repeat(auto-fit, minmax(min(180px, 100%), 1fr)); gap: 12px; }
.skill-task-fields label { display: grid; align-content: end; gap: 6px; min-width: 0; }
.skill-task-fields input { width: 100%; min-width: 0; padding: 8px 10px; border: 1px solid #c5d5cb; border-radius: 6px; font: inherit; background: #fff; color: inherit; }
.skill-task-form > button { justify-self: start; padding: 8px 14px; border-radius: 6px; background: #176b4a; color: #fff; }
.skill-task-panel button { min-height: 32px; }
.skill-task-panel button:disabled { opacity: .5; cursor: default; }
.skill-task-panel :is(input, button):focus-visible { outline: 2px solid #176b4a; outline-offset: 3px; }
.skill-task-panel p { margin: 10px 0; overflow-wrap: anywhere; }
.skill-task-panel pre { white-space:pre-wrap; overflow-wrap:anywhere; max-height:240px; overflow:auto; font-size:12px; background:#f4f8f4; padding:10px; }
.skill-task-panel [role="alert"] { color: #a33d2d; }
</style>
