import { nextTick, onBeforeUnmount, watch, type Ref } from 'vue'

// Query on each keypress: the upload form adds/removes and disables controls
// while configuration, file checks and upload requests are in progress.
const candidates = 'a[href], button, input, select, textarea, summary, [tabindex], [contenteditable="true"]'

export function useModalFocus(container: Ref<HTMLElement | undefined>, visible: () => boolean, close: () => void) {
  let opener: HTMLElement | undefined
  let generation = 0
  let listening = false

  function focusable() {
    return Array.from(container.value?.querySelectorAll<HTMLElement>(candidates) || []).filter(element =>
      element.tabIndex >= 0 && !element.matches(':disabled') &&
      !element.closest('[hidden], [inert], [aria-hidden="true"]') &&
      element.getClientRects().length > 0 && getComputedStyle(element).visibility !== 'hidden')
  }
  function focusFirst() {
    (focusable()[0] || container.value)?.focus({ preventScroll: true })
  }
  function onFocus(event: FocusEvent) {
    if (visible() && container.value && !container.value.contains(event.target as Node)) focusFirst()
  }
  function onKey(event: KeyboardEvent) {
    if (!visible() || !container.value) return
    if (event.key === 'Escape') {
      event.preventDefault()
      event.stopImmediatePropagation()
      close()
    } else if (event.key === 'Tab') {
      const controls = focusable()
      const index = controls.indexOf(document.activeElement as HTMLElement)
      if (!controls.length || index < 0 || (event.shiftKey ? index === 0 : index === controls.length - 1)) {
        event.preventDefault()
        const target = controls.length ? controls[event.shiftKey ? controls.length - 1 : 0] : container.value
        target?.focus()
      }
    }
  }
  function release() {
    generation++
    if (!listening) return
    listening = false
    document.removeEventListener('keydown', onKey, true)
    document.removeEventListener('focusin', onFocus, true)
    if (opener?.isConnected) opener.focus({ preventScroll: true })
    opener = undefined
  }

  watch(visible, async open => {
    if (!open) { release(); return }
    const run = ++generation
    opener = document.activeElement instanceof HTMLElement ? document.activeElement : undefined
    await nextTick()
    if (run !== generation || !visible() || !container.value) return
    listening = true
    document.addEventListener('keydown', onKey, true)
    document.addEventListener('focusin', onFocus, true)
    // Focus the named dialog even when all controls are temporarily disabled.
    container.value.focus({ preventScroll: true })
  }, { immediate: true })
  onBeforeUnmount(release)
}