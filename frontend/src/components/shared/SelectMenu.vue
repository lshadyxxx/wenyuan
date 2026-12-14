<script setup lang="ts">
import { computed, nextTick, ref, useId, watch } from 'vue'
import AppIcon from './AppIcon.vue'

const props = defineProps<{ label: string; options: { value: string; label: string }[] }>()
const model = defineModel<string>({ required: true })
const id = useId()
const button = ref<HTMLButtonElement>()
const list = ref<HTMLElement>()
const expanded = ref(false)
const selected = computed(() => props.options.findIndex(option => option.value === model.value))
const active = ref(0)
const placement = ref({})

function position() {
  if (!button.value) return
  const rect = button.value.getBoundingClientRect()
  const viewport = document.documentElement
  const width = Math.min(rect.width, viewport.clientWidth - 16)
  const left = Math.max(8, Math.min(rect.left, viewport.clientWidth - width - 8))
  const below = viewport.clientHeight - rect.bottom - 12
  const above = rect.top - 12
  const flip = below < Math.min(260, props.options.length * 34 + 10) && above > below
  placement.value = {
    width: `${width}px`, left: `${left}px`, maxHeight: `${Math.min(260, flip ? above : below)}px`,
    ...(flip ? { bottom: `${viewport.clientHeight - rect.top + 4}px` } : { top: `${rect.bottom + 4}px` }),
  }
}

function move(index: number) {
  active.value = Math.max(0, Math.min(index, props.options.length - 1))
  void nextTick(() => list.value?.children[active.value]?.scrollIntoView({ block: 'nearest' }))
}

function open() {
  position()
  expanded.value = true
  move(selected.value)
}
function close() { expanded.value = false }
function focus() { button.value?.focus({ preventScroll: true }) }
defineExpose({ focus })

function choose(index: number) {
  model.value = props.options[index].value
  close()
  focus()
}

function onKey(event: KeyboardEvent) {
  const key = event.key
  if (key === 'Tab') { close(); return }
  if (key === 'Escape' && expanded.value) {
    event.preventDefault()
    event.stopPropagation()
    close()
    focus()
    return
  }
  if (!['Enter', ' ', 'ArrowDown', 'ArrowUp', 'Home', 'End'].includes(key)) return
  event.preventDefault()
  if (key === 'Enter' || key === ' ') {
    if (!event.repeat) expanded.value ? choose(active.value) : open()
    return
  }
  if (!expanded.value) {
    open()
    if (key === 'ArrowDown' || key === 'ArrowUp') return
  }
  if (key === 'Home') move(0)
  else if (key === 'End') move(props.options.length - 1)
  else if (!event.altKey) move(active.value + (key === 'ArrowDown' ? 1 : -1))
}

function outside(event: PointerEvent) {
  const target = event.target as Node
  if (!button.value?.contains(target) && !list.value?.contains(target)) close()
}

watch(expanded, (visible, _, cleanup) => {
  if (!visible) return
  document.addEventListener('pointerdown', outside, true)
  window.addEventListener('resize', position)
  window.addEventListener('scroll', position, true)
  cleanup(() => {
    document.removeEventListener('pointerdown', outside, true)
    window.removeEventListener('resize', position)
    window.removeEventListener('scroll', position, true)
  })
})
watch(() => props.options, () => {
  if (!props.options.length) close()
  else if (expanded.value) open()
})
</script>

<template>
  <div class="select-menu">
    <label :id="`${id}-label`" :for="id">{{ label }}</label>
    <button :id="id" ref="button" type="button" role="combobox" :disabled="!options.length"
      :aria-labelledby="`${id}-label`" :aria-expanded="expanded" :aria-controls="`${id}-list`"
      :aria-activedescendant="expanded ? `${id}-${active}` : undefined"
      @click="expanded ? close() : open()" @keydown="onKey" @blur="close">
      <span>{{ options[selected]?.label }}</span><AppIcon name="down" :size="16" />
    </button>
    <Teleport to="body">
      <Transition name="wb-menu">
      <div v-show="expanded" :inert="!expanded" :id="`${id}-list`" ref="list" role="listbox" :aria-labelledby="`${id}-label`"
        class="select-menu-list" :style="placement" @mousedown.prevent>
        <div v-for="(option, index) in options" :id="`${id}-${index}`" :key="option.value" role="option"
          :aria-selected="index === selected" :class="{ active: index === active }" @click="choose(index)">
          <span>{{ option.label }}</span><AppIcon v-if="index === selected" name="check" :size="16" />
        </div>
      </div>
      </Transition>
    </Teleport>
  </div>
</template>

<style scoped>
.select-menu { display:grid; gap:5px; min-width:0; font-size:12px; font-weight:600; }
.select-menu button, .select-menu-list { box-sizing:border-box; border:1px solid #dfe7e2; background:#fff; color:#1e2b25; font-size:12px; }
.select-menu button, [role=option] { display:flex; align-items:center; justify-content:space-between; gap:8px; text-align:left; cursor:pointer; }
.select-menu button { height:38px; min-width:0; padding:0 11px; border-radius:8px; }
.select-menu button span { overflow:hidden; white-space:nowrap; text-overflow:ellipsis; }
.select-menu button svg, [role=option] svg { flex:none; }
.select-menu button:hover, .select-menu button[aria-expanded=true] { border-color:#176b4a; }
.select-menu button[aria-expanded=true] svg { transform:rotate(180deg); }
.select-menu button:focus-visible { outline:2px solid #176b4a; outline-offset:2px; }
.select-menu-list { position:fixed; z-index:1100; overflow-y:auto; overscroll-behavior:contain; padding:4px; border-radius:10px; box-shadow:0 8px 24px #122d211f; }
[role=option] { min-height:34px; padding:6px 7px; border-radius:6px; overflow-wrap:anywhere; }
[role=option][aria-selected=true] { color:#176b4a; font-weight:600; }
[role=option]:hover { background:#f1f4f2; }
[role=option].active { background:#e5efe8; outline:1px solid #85b29c; outline-offset:-1px; }
</style>
