<script setup lang="ts">
import { nextTick, onBeforeUnmount, onMounted, ref } from 'vue'

/**
 * One modal surface for evidence, context, chat history and the optional mobile
 * navigation. It owns the teleport host, background inertness, scroll lock and
 * keyboard containment; the parent owns the close reason and the return target.
 */
const props = withDefaults(defineProps<{
  label?: string
  initialFocus?: string
  beforeClose?: () => boolean | void
  overlayClass?: string
}>(), {
  label: '',
  initialFocus: '',
  overlayClass: '',
})

const emit = defineEmits<{ close: [] }>()
const host = ref<HTMLElement>()
const candidates = 'a[href], button, input, select, textarea, summary, [tabindex], [contenteditable="true"]'
let app: HTMLElement | null = null
let appWasInert = false
let previousOverflow = ''
let previousPaddingRight = ''
let listening = false

function focusable() {
  return Array.from(host.value?.querySelectorAll<HTMLElement>(candidates) || []).filter(element =>
    element.tabIndex >= 0 && !element.matches(':disabled') &&
    !element.closest('[hidden], [inert], [aria-hidden="true"]') &&
    element.getClientRects().length > 0 && getComputedStyle(element).visibility !== 'hidden')
}

function focusInitial() {
  const named = props.initialFocus && host.value?.querySelector<HTMLElement>(props.initialFocus)
  ;(named || focusable()[0] || host.value)?.focus({ preventScroll: true })
}

function requestClose() {
  if (props.beforeClose?.()) return
  emit('close')
}

function onKey(event: KeyboardEvent) {
  if (event.key === 'Escape') {
    event.preventDefault()
    event.stopPropagation()
    requestClose()
    return
  }
  if (event.key !== 'Tab' || !host.value) return
  const controls = focusable()
  const index = controls.indexOf(document.activeElement as HTMLElement)
  if (!controls.length || index < 0 || (event.shiftKey ? index === 0 : index === controls.length - 1)) {
    event.preventDefault()
    const target = controls.length ? controls[event.shiftKey ? controls.length - 1 : 0] : host.value
    target?.focus({ preventScroll: true })
  }
}

function onFocusIn(event: FocusEvent) {
  if (host.value && !host.value.contains(event.target as Node)) focusInitial()
}

function release() {
  if (!listening) return
  listening = false
  document.removeEventListener('keydown', onKey, true)
  document.removeEventListener('focusin', onFocusIn, true)
  if (app && !appWasInert) app.removeAttribute('inert')
  app = null
  document.body.style.overflow = previousOverflow
  document.body.style.paddingRight = previousPaddingRight
}

onMounted(async () => {
  app = document.getElementById('app')
  if (app) {
    appWasInert = app.hasAttribute('inert')
    if (!appWasInert) app.setAttribute('inert', '')
  }
  previousOverflow = document.body.style.overflow
  previousPaddingRight = document.body.style.paddingRight
  const scrollbar = window.innerWidth - document.documentElement.clientWidth
  document.body.style.overflow = 'hidden'
  if (scrollbar > 0) document.body.style.paddingRight = scrollbar + 'px'
  document.addEventListener('keydown', onKey, true)
  document.addEventListener('focusin', onFocusIn, true)
  listening = true
  await nextTick()
  focusInitial()
})

onBeforeUnmount(release)
</script>

<template>
  <Teleport to="body">
    <div class="reference-overlay modal-overlay" :class="overlayClass" @click.self="requestClose">
      <div ref="host" class="modal-surface-host"><slot/></div>
    </div>
  </Teleport>
</template>

<style scoped>
.modal-surface-host { display: contents; }
</style>
