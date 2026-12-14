<script setup lang="ts">
import { computed, nextTick, ref, watch } from 'vue'
import type { CapabilityEntry } from '../../api/capabilities'
import AppIcon from '../shared/AppIcon.vue'

const props = defineProps<{
  skills: CapabilityEntry[]
  skillId: string
  unavailable: boolean
  loading: boolean
  hasFiles: boolean
  hasKnowledge: boolean
  draft: string
  busy: boolean
}>()
const emit = defineEmits<{ choose: [text: string, skill: string] }>()

type Starter = { label: string; icon: string; text: string; skill?: string }
const skillPrompts = new Map<string, { icon: string; examples: string[] }>([
  ['supplier-quote-compare', { icon:'compare', examples:[
    '采购 2000 件折叠台灯，哪家报价更划算？',
    '对比折叠台灯采购 2000 件的阶梯报价、合同价和交期。',
    '采购 2000 件折叠台灯，按总成本列出各家报价和推荐理由。',
  ] }],
  ['new-product-profit', { icon:'trend', examples:[
    'LAMP-001 美国站卖 19.99 美元，利润多少？',
    '帮我拆解 LAMP-001 在美国站售价 19.99 美元时的各项成本。',
    'LAMP-001 在美国站的目标利润率是 20%，售价应该定多少？',
  ] }],
  ['reorder-final-review', { icon:'review', examples:[
    '评估翻单 RO-2601，列出结论和主要风险。',
    '结合库存周转和最新报价，判断 RO-2601 能否通过终审。',
    '复核 RO-2601 的翻单数量，并说明有哪些条件需要人工确认。',
  ] }],
])
const general: Starter[] = [
  { label:'采购准备', icon:'list', text:'帮我列一份首次向供应商询价时需要确认的事项。' },
  { label:'成本分析', icon:'grid', text:'如何区分毛利率和加价率？请用一个商品定价案例说明。' },
  { label:'邮件起草', icon:'edit', text:'帮我写一封英文邮件，向供应商确认最近一批订单的交期。' },
  { label:'条款对比', icon:'layers', text:'框架合同和单次采购合同有哪些区别？请用表格对比。' },
  { label:'制定计划', icon:'clock', text:'把新品上架前的准备工作拆成一份两周行动计划。' },
  { label:'售后沟通', icon:'chat', text:'客户反馈商品破损，帮我写一段询问情况并提供解决方案的回复。' },
]
const materials: Starter[] = [
  { label:'提炼要点', icon:'file', text:'总结所选资料的主要内容，列出三个关键结论和对应依据。' },
  { label:'梳理流程', icon:'list', text:'从资料中整理操作流程，标出每一步的前提和注意事项。' },
  { label:'核对风险', icon:'search', text:'检查资料中容易遗漏的限制条件和例外情况，标明出处。' },
  { label:'提取数据', icon:'grid', text:'把资料里的关键数字整理成表格，包含单位、时间和来源。' },
  { label:'生成问答', icon:'chat', text:'根据资料整理五个新同事最常问的问题，并给出简短回答。' },
  { label:'交叉核对', icon:'layers', text:'查找资料中表述不一致的地方，逐项列出原文依据。' },
]
const choices = computed(() => {
  if (props.hasFiles) return materials
  const available = props.unavailable ? [] : props.skills.filter(skill => skill.executable)
  const starters: Starter[] = []
  for (const skill of available) {
    if (props.skillId && skill.id !== props.skillId) continue
    const prompts = skillPrompts.get(skill.name)
    if (!prompts) continue
    for (const text of props.skillId ? prompts.examples : prompts.examples.slice(0, 1)) {
      starters.push({ label:skill.display_name, icon:prompts.icon, text, skill:skill.id })
    }
  }
  if (props.skillId) return starters
  return props.hasKnowledge ? materials : [...starters, ...general]
})
const offset = ref(0)
const waiting = computed(() => props.loading && !props.skills.length && !props.hasFiles && !props.hasKnowledge)
const pending = ref<Starter>()
const cancelButton = ref<HTMLButtonElement>()
const rotateButton = ref<HTMLButtonElement>()
let previous: HTMLElement | null = null
const visible = computed(() => {
  const start = offset.value % (choices.value.length || 1)
  return [...choices.value.slice(start), ...choices.value.slice(0, start)].slice(0, 3)
})
watch([() => props.skillId, () => props.hasFiles, () => props.hasKnowledge, () => props.unavailable], () => {
  offset.value = 0
  pending.value = undefined
})
watch([() => props.draft, () => props.skills], () => { pending.value = undefined })
function choose(item: Starter, event: MouseEvent) {
  if (props.draft.trim() && props.draft !== item.text) {
    previous = event.currentTarget as HTMLElement
    pending.value = item
    void nextTick(() => cancelButton.value?.focus())
  } else emit('choose', item.text, item.skill || '')
}
function cancel() {
  pending.value = undefined
  if (previous?.isConnected) previous.focus({ preventScroll:true })
  previous = null
}
function replace() {
  const item = pending.value
  if (item) emit('choose', item.text, item.skill || '')
  pending.value = undefined
}
function rotate() {
  offset.value = (offset.value + 3) % choices.value.length
  pending.value = undefined
  const icon = rotateButton.value?.querySelector('svg')
  if (icon && !matchMedia('(prefers-reduced-motion: reduce)').matches && !icon.getAnimations().length) {
    icon.animate({ transform:['rotate(0turn)', 'rotate(1turn)'] }, { duration:300, easing:'cubic-bezier(.22,.7,.28,1)' })
  }
}
</script>

<template>
  <section v-if="waiting" class="chat-starters starter-loading" aria-label="正在加载提问示例" aria-busy="true">
    <span v-for="line in 3" :key="line" />
  </section>
  <section v-else-if="choices.length" class="chat-starters" aria-label="提问示例" @keydown.esc="pending && cancel()">
    <header>
      <h2>{{ hasFiles ? '围绕文件提问' : skillId ? '试试这个技能' : hasKnowledge ? '向知识库提问' : '试试这样问' }}</h2>
      <button v-if="choices.length > 3" ref="rotateButton" type="button" class="rotate" @click="rotate">
        <AppIcon name="refresh" :size="15" />换一换
      </button>
    </header>
    <div aria-live="polite">
      <button v-for="item in visible" :key="item.text" class="starter" type="button" :disabled="busy" @click="choose(item, $event)">
        <span class="starter-label" :class="`starter-${item.icon}`"><AppIcon :name="item.icon" :size="18" />{{ item.label }}</span>
        <span class="starter-text">{{ item.text }}</span>
        <AppIcon class="starter-arrow" name="arrow" :size="17" />
      </button>
    </div>
    <div v-if="pending" class="draft-confirm" role="group" aria-label="确认替换草稿">
      <span>用「{{ pending.text }}」替换当前草稿？</span>
      <button ref="cancelButton" type="button" @click="cancel">保留草稿</button>
      <button type="button" :disabled="busy" @click="replace">替换草稿</button>
    </div>
  </section>
</template>

<style scoped>
.chat-starters { width:var(--start-width); margin:28px auto auto; flex:none; min-height:210px; color:#496255; }
.starter-loading { padding:38px 10px 0; }
.starter-loading span { display:block; width:65%; height:12px; border-radius:5px; margin:22px 0 44px; background:#e5ece4; }
.starter-loading span:nth-child(2) { width:51%; }
.starter-loading span:last-child { margin-bottom:0; }
header, .rotate, .starter-label, .draft-confirm { display:flex; align-items:center; }
header { min-height:38px; justify-content:space-between; padding:0 8px; }
h2 { font-size:14px; font-weight:600; margin:0; color:#3e574a; }
button { color:inherit; border-radius:8px; }
button:focus-visible { outline:2px solid #176b4a; outline-offset:1px; }
.rotate, .draft-confirm button { gap:6px; min-height:36px; padding:0 9px; font-size:13px; }
.starter { display:grid; width:100%; grid-template-columns:154px minmax(0,1fr) auto; gap:14px; align-items:center; padding:14px 16px 14px 10px; min-height:56px; text-align:left; }
.starter + .starter { position:relative; }
.starter + .starter::before { content:''; position:absolute; inset:0 12px auto; height:1px; background:#dfe7de; }
.starter-label { gap:10px; font-size:13px; color:#216747; overflow-wrap:anywhere; }
.starter-label svg { flex:none; }
.starter-compare { color:#346381; }
.starter-review { color:#805826; }
.starter-text { color:#273f33; font-size:15px; line-height:1.6; }
.starter-arrow { color:#62796a; transform:rotate(-45deg); }
button:hover:enabled { background:#e7efe7; color:#125f40; }
.draft-confirm { flex-wrap:wrap; gap:8px; background:#e5efe8; padding:8px 12px; border-radius:8px; color:#1c4f38; font-size:14px; }
.draft-confirm span { margin-right:auto; }
.draft-confirm button:last-child { background:#176b4a; color:white; }
@media (max-width:640px) {
  .chat-starters { margin-top:18px; min-height:312px; }
  header { padding:0 2px; }
  .starter { grid-template-columns:1fr auto; gap:4px 10px; padding:10px 5px; min-height:90px; align-content:center; }
  .starter-label { gap:6px; font-size:12px; }
  .starter-text { grid-column:1; font-size:14px; }
  .starter-arrow { grid-column:2; grid-row:1 / 3; }
  .starter + .starter::before { inset-inline:4px; }
  .rotate { min-height:42px; }
}
@media (prefers-reduced-motion:no-preference) {
  button { transition:background-color .15s; }
  .starter { animation:question-in 180ms cubic-bezier(.2,.7,.24,1) backwards; }
  .starter:nth-child(2) { animation-delay:35ms; }
  .starter:nth-child(3) { animation-delay:70ms; }
  @keyframes question-in { from { transform:translateX(-7px); opacity:.4; } }
  .starter-loading span { animation:question-loading 1.3s ease-in-out 3; }
  @keyframes question-loading { 50% { opacity:.4; } }
  .draft-confirm { animation:confirm-draft 150ms ease-out; }
  @keyframes confirm-draft { from { opacity:.55; transform:translateY(-4px); } }
  .starter-arrow { transition:transform .15s; }
  .starter:is(:hover,:focus-visible) .starter-arrow { transform:translate(2px,-2px) rotate(-45deg); }
  .starter:active .starter-arrow { transform:translate(0,0) rotate(-45deg) scale(.88); }
}
</style>
