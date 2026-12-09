<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import type { SkillTaskView } from '../../api/qa'
import type { ApiSchemas } from '../../api/generated'
const props = defineProps<{ task: SkillTaskView; busy: boolean; error?: string; questionShown?: boolean }>()
const emit = defineEmits<{ reply: [value: Omit<ApiSchemas['InteractionReply'], 'request_id' | 'expected_version' | 'interaction_id'>]; exit: []; restart: []; plain: [] }>()
const values = ref<Record<string, string | number>>({})
const validation = ref(''), textReply = ref(''), choices = ref<string[]>([])
const confirmExit = ref(false)
const draftKey = computed(() => 'wenyuan-task-draft-'+props.task.id+'-'+(props.task.interaction?.kind === 'inputs' ? 'inputs' : props.task.interaction?.id || 'none'))
const labels: Record<string, string> = { running: '执行中', waiting: '等待补充或确认', ready: '准备继续', ended: '已结束', closed: '已关闭', expired: '已过期' }
const sourceLabels: Record<string, string> = { site_currency: '站点币种', referral_rate: '平台佣金比例', referral_min_fee: '最低佣金', ad_rate: '广告预留比例', return_rate: '退货预留比例', target_margin: '目标毛利率', freight_route: '头程渠道与目的地' }
const properties = computed(() => props.task.input_schema.properties || {})
const fields = computed(() => props.task.interaction?.payload.fields || [])
const waitingLabels: Record<string, string> = { inputs: '待补充参数', select: '等待选择', multi_select: '等待选择', confirm: '等待确认', text: '等待补充说明' }
const statusLabel = computed(() => props.task.status === 'waiting' && props.task.interaction ? waitingLabels[props.task.interaction.kind] || labels.waiting : labels[props.task.status] || props.task.status)
const statusTone = computed(() => props.task.status === 'waiting' ? 'waiting' : ['running', 'ready'].includes(props.task.status) ? 'active' : 'idle')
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
      <div class="skill-task-title"><strong>{{ task.display_name }}</strong><span class="skill-task-status" :data-tone="statusTone">{{ statusLabel }}</span></div>
      <div class="skill-task-links"><button type="button" class="skill-task-link" :disabled="busy" @click="emit('plain')">切回普通咨询</button><button type="button" class="skill-task-link" :disabled="busy" @click="emit('restart')">新建任务</button><button type="button" class="skill-task-link skill-task-link-exit" :disabled="busy" @click="confirmExit = true">退出任务</button></div>
    </header>
    <div v-if="confirmExit" class="skill-task-confirm" role="group" aria-label="确认关闭业务任务"><p>关闭后不能直接续接，已有消息和结果保留。</p><div class="skill-task-actions"><button type="button" class="skill-task-danger" :disabled="busy" @click="emit('exit'); confirmExit = false">确认关闭</button><button type="button" class="skill-task-secondary" @click="confirmExit = false">保留任务</button></div></div>
    <dl v-if="Object.keys(task.parameters).length" class="skill-task-parameters"><div v-for="(value, key) in task.parameters" :key="key"><dt>{{ properties[key]?.description || key }}</dt><dd>{{ value }}</dd></div></dl>
    <template v-if="task.interaction">
      <p v-if="task.interaction.kind !== 'inputs' && !questionShown" class="skill-task-question">{{ task.interaction.payload.question }}</p>
      <ul v-if="task.interaction.payload.scope_evidence?.length" class="skill-task-evidence"><li v-for="evidence in task.interaction.payload.scope_evidence" :key="evidence.field">{{ sourceLabels[evidence.field] || evidence.field }}<blockquote v-for="source in evidence.sources" :key="source.source+source.quote">[{{ source.source }}] {{ source.quote }}</blockquote></li></ul>
      <details v-for="(difference, index) in task.interaction.payload.differences || []" :key="index" open><summary>{{ difference.tool }} 数据变化</summary><p>上次</p><pre>{{ JSON.stringify(difference.before, null, 2) }}</pre><p>本次</p><pre>{{ JSON.stringify(difference.after, null, 2) }}</pre></details>
      <form v-if="task.interaction.kind === 'inputs'" class="skill-task-form" @submit.prevent="submit">
        <div class="skill-task-fields">
          <label v-for="field in fields" :key="field" :for="`skill-field-${task.id}-${field}`">{{ properties[field]?.description || field }}
            <input :id="`skill-field-${task.id}-${field}`" v-model="values[field]" :type="['integer', 'number'].includes(properties[field]?.type || '') ? 'number' : 'text'" :step="properties[field]?.type === 'integer' ? 1 : 'any'" :disabled="busy" />
          </label>
        </div>
        <button type="submit" class="skill-task-primary" :disabled="busy">提交参数并继续</button>
      </form>
      <div v-else-if="task.interaction.kind === 'select'" class="skill-task-options" role="group" aria-label="候选项"><button v-for="option in task.interaction.payload.options" :key="option.id" type="button" class="skill-task-option" :disabled="busy" @click="emit('reply', { action: 'select', option_id: option.id })"><strong>{{ option.label }}</strong><span v-if="option.description">{{ option.description }}</span></button></div>
      <div v-else-if="task.interaction.kind === 'multi_select'" class="skill-task-multi">
        <div class="skill-task-options" role="group" aria-label="候选项"><label v-for="option in task.interaction.payload.options" :key="option.id" class="skill-task-option" :data-checked="choices.includes(option.id) || undefined"><input v-model="choices" type="checkbox" :value="option.id" :disabled="busy" /><span class="skill-task-option-text"><strong>{{ option.label }}</strong><span v-if="option.description">{{ option.description }}</span></span></label></div>
        <button type="button" class="skill-task-primary" :disabled="busy || !choices.length" @click="emit('reply',{action:'multi_select',option_ids:choices})">提交选择</button>
      </div>
      <form v-else-if="task.interaction.kind === 'text'" class="skill-task-form" @submit.prevent="emit('reply',{action:'text',text:textReply})">
        <label class="skill-task-textarea">补充说明<textarea v-model="textReply" maxlength="4000" :disabled="busy" /></label>
        <button type="submit" class="skill-task-primary" :disabled="busy || !textReply.trim()">提交说明</button>
      </form>
      <div v-else class="skill-task-actions"><button type="button" class="skill-task-primary" :disabled="busy" @click="emit('reply', { action: 'confirm' })">确认并继续</button><span class="skill-task-hint">需要调整时可在聊天中输入修改内容。</span></div>
      <form v-if="['select','multi_select'].includes(task.interaction.kind) && task.interaction.payload.allow_other" class="skill-task-form" @submit.prevent="emit('reply',{action:'text',text:textReply})"><label class="skill-task-textarea">其他说明<textarea v-model="textReply" :disabled="busy" maxlength="4000" /></label><button type="submit" class="skill-task-secondary" :disabled="busy || !textReply.trim()">提交其他说明</button></form>
      <button v-if="task.interaction.payload.allow_skip" class="skill-task-secondary skill-task-skip" :disabled="busy" type="button" @click="emit('reply',{action:'skip'})">跳过可选项</button>
    </template>
    <p v-if="error || validation" class="skill-task-error" role="alert">{{ error || validation }}</p>
    <p class="skill-task-footnote">在下方输入框回复，会接着这个任务处理。</p>
  </section>
</template>

<style scoped>
.skill-task-panel { margin-top: 12px; padding: 14px 16px 16px; border: 1px solid #cfe5d8; border-radius: 12px; background: #fff; box-shadow: 0 1px 2px rgba(23, 107, 74, .06); font-size: 13px; line-height: 1.6; color: #344d3e; }
.skill-task-header { display: flex; gap: 8px 16px; align-items: center; justify-content: space-between; flex-wrap: wrap; }
.skill-task-title { display: flex; gap: 8px; align-items: center; flex-wrap: wrap; min-width: 0; overflow-wrap: anywhere; }
.skill-task-title strong { font-size: 14px; font-weight: 600; color: #1e2b25; }
.skill-task-status { padding: 1px 8px; border-radius: 999px; font-size: 12px; background: #eef2ef; color: #536159; }
.skill-task-status[data-tone="waiting"] { background: #fbf0dd; color: #7a4d12; }
.skill-task-status[data-tone="active"] { background: #e5efe8; color: #0f6b3f; }
.skill-task-links { display: flex; gap: 4px; }
.skill-task-link { padding: 4px 8px; border-radius: 6px; font-size: 12px; color: #536159; }
.skill-task-link:hover:not(:disabled) { background: #f1f5f2; color: #176b4a; }
.skill-task-link-exit:hover:not(:disabled) { background: #f8e8e5; color: #9d3b30; }
.skill-task-confirm { margin-top: 10px; padding: 10px 12px; border-radius: 8px; background: #f8e8e5; color: #6e2b22; }
.skill-task-confirm p { margin: 0 0 8px; }
.skill-task-actions { display: flex; gap: 8px 12px; align-items: center; flex-wrap: wrap; }
.skill-task-hint { color: #536159; font-size: 12px; }
.skill-task-parameters { display: flex; flex-wrap: wrap; gap: 6px 8px; margin: 10px 0 0; }
.skill-task-parameters > div { display: flex; gap: 6px; align-items: baseline; padding: 3px 10px; border-radius: 6px; background: #f4f8f5; }
.skill-task-parameters dt { color: #536159; font-size: 12px; }
.skill-task-parameters dt::after { content: '：'; }
.skill-task-parameters dd { margin: 0; font-weight: 500; overflow-wrap: anywhere; font-variant-numeric: tabular-nums; }
.skill-task-question { margin: 12px 0 10px; color: #1e2b25; overflow-wrap: anywhere; }
.skill-task-options { display: grid; grid-template-columns: repeat(auto-fill, minmax(min(320px, 100%), 1fr)); gap: 8px; }
.skill-task-option { display: flex; flex-direction: column; align-items: flex-start; gap: 2px; padding: 10px 12px; border: 1px solid #d8ded8; border-radius: 8px; background: #fff; color: inherit; font: inherit; text-align: left; cursor: pointer; transition: border-color .15s, background .15s; }
label.skill-task-option { flex-direction: row; gap: 10px; }
label.skill-task-option input { margin-top: 4px; accent-color: #176b4a; }
.skill-task-option-text { display: flex; flex-direction: column; gap: 2px; }
.skill-task-option strong { font-weight: 600; color: #176b4a; font-variant-numeric: tabular-nums; }
.skill-task-option span span, .skill-task-option > span:not(.skill-task-option-text) { color: #536159; font-size: 12px; overflow-wrap: anywhere; }
.skill-task-option:hover:not(:disabled), .skill-task-option[data-checked] { border-color: #176b4a; background: #f5fbf7; }
.skill-task-multi { display: grid; gap: 10px; }
.skill-task-multi > button { justify-self: start; }
.skill-task-form { display: grid; gap: 12px; margin: 12px 0 0; }
.skill-task-form > button { justify-self: start; }
.skill-task-fields { display: grid; grid-template-columns: repeat(auto-fit, minmax(min(180px, 100%), 1fr)); gap: 12px; }
.skill-task-fields label, .skill-task-textarea { display: grid; align-content: end; gap: 6px; min-width: 0; color: #536159; font-size: 12px; }
.skill-task-fields input, .skill-task-textarea textarea { width: 100%; min-width: 0; padding: 8px 10px; border: 1px solid #c5d5cb; border-radius: 6px; font: inherit; font-size: 13px; background: #fff; color: #344d3e; }
.skill-task-textarea textarea { min-height: 72px; resize: vertical; }
.skill-task-primary, .skill-task-secondary, .skill-task-danger { padding: 6px 14px; border-radius: 8px; font: inherit; font-size: 13px; cursor: pointer; }
.skill-task-primary { border: 1px solid #176b4a; background: #176b4a; color: #fff; }
.skill-task-primary:hover:not(:disabled) { background: #0f563a; }
.skill-task-secondary { border: 1px solid #c5d5cb; background: #fff; color: #344d3e; }
.skill-task-secondary:hover:not(:disabled) { border-color: #176b4a; color: #176b4a; }
.skill-task-danger { border: 1px solid #9d3b30; background: #9d3b30; color: #fff; }
.skill-task-skip { margin-top: 10px; }
.skill-task-panel button { min-height: 32px; }
.skill-task-panel button:disabled, .skill-task-option:has(input:disabled) { opacity: .5; cursor: default; }
.skill-task-panel :is(input, button, textarea):focus-visible { outline: 2px solid #176b4a; outline-offset: 2px; }
.skill-task-evidence { margin: 0 0 10px; padding-left: 18px; }
.skill-task-evidence blockquote { margin: 4px 0; padding-left: 10px; border-left: 2px solid #cfe5d8; color: #536159; }
.skill-task-panel details { margin: 0 0 10px; }
.skill-task-panel details p { margin: 6px 0 4px; }
.skill-task-panel pre { white-space:pre-wrap; overflow-wrap:anywhere; max-height:240px; overflow:auto; font-size:12px; background:#f4f8f4; padding:10px; border-radius: 6px; }
.skill-task-error { margin: 10px 0 0; color: #a33d2d; }
.skill-task-parameters + .skill-task-options, .skill-task-parameters + .skill-task-multi { margin-top: 12px; }
.skill-task-panel .skill-task-footnote { margin: 12px 0 0; color: #6f7f75; font-size: 12px; }
</style>
