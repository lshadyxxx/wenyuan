<script setup lang="ts">
import { computed, ref, useId } from 'vue'
import type { CapabilityEntry } from '../../api/capabilities'
import AppIcon from '../shared/AppIcon.vue'

// Second-level list inside the composer "+" menu. The chat page owns the selection.
const props = defineProps<{
  modelValue: string
  skills: CapabilityEntry[]
  loading: boolean
  error: string
  /** Reason that blocks every otherwise usable skill, e.g. draft attachments. */
  blockedReason?: string
}>()
const emit = defineEmits<{ 'update:modelValue': [id: string]; refresh: [] }>()
const panelId = useId()
const list = ref<HTMLElement>()
const ordered = computed(() => [...props.skills.filter(skill => skill.executable), ...props.skills.filter(skill => !skill.executable)])
const reason = (skill: CapabilityEntry) => !skill.executable ? skill.unavailable_reason || '当前不可用' : props.blockedReason || ''

function options() {
  return Array.from(list.value?.querySelectorAll<HTMLButtonElement>('[role="option"]') ?? [])
}

function focusFirst() {
  const entries = options()
  const target = entries.find(entry => entry.getAttribute('aria-selected') === 'true')
    || entries.find(entry => entry.getAttribute('aria-disabled') !== 'true') || entries[0]
  target?.focus({ preventScroll: true })
  return !!target
}

function choose(skill: CapabilityEntry) {
  if (reason(skill)) return
  emit('update:modelValue', skill.id)
}

function onKey(event: KeyboardEvent) {
  if (!['ArrowUp', 'ArrowDown', 'Home', 'End'].includes(event.key)) return
  const entries = options()
  if (!entries.length) return
  event.preventDefault()
  const index = entries.indexOf(document.activeElement as HTMLButtonElement)
  const next = event.key === 'Home' ? 0 : event.key === 'End' ? entries.length - 1
    : index < 0 ? 0 : (index + entries.length + (event.key === 'ArrowDown' ? 1 : -1)) % entries.length
  entries[next]?.focus()
}

defineExpose({ focusFirst })
</script>

<template>
  <div class="skill-panel" @keydown="onKey">
    <header class="add-panel-head">
      <h3 :id="`${panelId}-heading`">技能</h3>
      <small>选择后本轮按技能流程执行</small>
    </header>
    <div :id="panelId" ref="list" role="listbox" class="skill-list" :aria-labelledby="`${panelId}-heading`" :aria-busy="loading">
      <button v-for="skill in ordered" :key="skill.id" type="button" class="skill-option" role="option"
        tabindex="-1" :aria-selected="skill.id === modelValue" :aria-disabled="!!reason(skill)"
        :aria-describedby="reason(skill) ? `${panelId}-${skill.id}` : undefined" @click="choose(skill)">
        <span class="skill-glyph"><AppIcon :name="skill.executable ? 'box' : 'lock'" :size="15" /></span>
        <span class="skill-copy">
          <strong>{{ skill.display_name }}</strong>
          <small v-if="reason(skill)" :id="`${panelId}-${skill.id}`" class="skill-reason">{{ reason(skill) }}</small>
          <small v-else-if="skill.description">{{ skill.description }}</small>
        </span>
        <AppIcon v-if="skill.id === modelValue && skill.executable" name="check" :size="16" class="skill-check" />
      </button>
    </div>
    <p v-if="loading && !ordered.length" class="add-panel-note" role="status">正在读取技能…</p>
    <p v-else-if="error" class="add-panel-note" role="alert">{{ error }} <button type="button" class="add-panel-retry" @click="emit('refresh')">重试</button></p>
    <p v-else-if="!ordered.length" class="add-panel-note">暂无可用技能，可在「能力」页启用</p>
  </div>
</template>

<style scoped>
.skill-panel { display:flex; flex-direction:column; min-height:0; }
.skill-list { flex:1; min-height:0; overflow:auto; padding:0 4px 2px; }
.skill-option { display:grid; grid-template-columns:28px minmax(0,1fr) auto; width:100%; gap:9px; align-items:start; padding:7px 6px; border-radius:6px; color:#20352a; text-align:start; }
.skill-option[aria-selected=true]:not([aria-disabled=true]) { background:#e9f3ec; }
.skill-option:not([aria-disabled=true]):hover { background:#f2f7f3; }
.skill-option:focus-visible { outline:2px solid #176347; outline-offset:-2px; }
.skill-option[aria-disabled=true] { color:#5f7166; cursor:not-allowed; }
.skill-glyph { display:grid; place-items:center; width:28px; height:28px; border-radius:6px; color:#176347; background:#f0f5f1; }
.skill-option[aria-disabled=true] .skill-glyph { color:#718779; background:#f3f5f3; }
.skill-copy strong { display:block; font-size:13px; font-weight:500; line-height:1.55; overflow-wrap:anywhere; }
.skill-copy small { display:block; margin-top:1px; color:#526458; font-size:12px; line-height:1.5; overflow-wrap:anywhere; }
.skill-copy .skill-reason { color:#794e1c; }
.skill-check { color:#176347; align-self:center; }
</style>
