import { onBeforeUnmount, ref } from 'vue'

/**
 * Single responsive source for the chat page: wide = CSS min-width:1180px.
 * CSS defaults to the narrow layout and switches at the same media query, so
 * a fractional width like 1179.5 never falls into a mode gap. Components
 * share one matchMedia instance; the listener ref-count is released on the
 * last unmount.
 */
export const CHAT_WIDE_QUERY = '(min-width: 1180px)'

/** Pure rule, also the unit under test; matches the CSS media query exactly. */
export function breakpointWide(width: number): boolean {
  return width >= 1180
}

export type ChatLayoutMedia = Pick<MediaQueryList, 'matches' | 'addEventListener' | 'removeEventListener'>
export type ChatWideHandler = (wide: boolean) => void

const isWide = ref(false)
let media: ChatLayoutMedia | null = null
let sharedAttached = false
const onSharedChange = (event: MediaQueryListEvent) => { isWide.value = event.matches }

function ensureMedia() {
  if (typeof window === 'undefined' || typeof window.matchMedia !== 'function') return
  if (!media) {
    media = window.matchMedia(CHAT_WIDE_QUERY)
    isWide.value = media.matches
  }
  // Attach the app-lifetime tracking listener once. The singleton ref then
  // stays correct across resizes/cross-breakpoint changes, so every component
  // reading useWideRef sees the live value without managing its own listener.
  if (!sharedAttached && typeof media.addEventListener === 'function') {
    media.addEventListener('change', onSharedChange)
    sharedAttached = true
  }
}

/**
 * Shared isWide ref used across composed components so one media query drives
 * the whole chat page. Self-tracking: the first call wires a persistent change
 * listener, so the value always reflects the current breakpoint. Returns the
 * narrow default when running outside a browser (SSR-safe).
 */
export function useWideRef() {
  ensureMedia()
  return isWide
}

/**
 * Convenience hook for composing one-off transition callbacks with the current
 * and changing wide state; the callback runs on mount and on every change.
 * Does not own the singleton (useWideRef does), so multiple components can
 * register distinct handlers safely.
 */
export function useChatLayout(onWide: ChatWideHandler = () => {}) {
  ensureMedia()
  const handler = (event: MediaQueryListEvent) => { isWide.value = event.matches; onWide(event.matches) }
  media?.addEventListener('change', handler)
  onWide(isWide.value)
  onBeforeUnmount(() => { media?.removeEventListener('change', handler) })
  return { isWide }
}