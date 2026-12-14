import { onBeforeUnmount, onMounted, type ObjectDirective } from 'vue'
import { onBeforeRouteLeave } from 'vue-router'

const pages = new Set(['/', '/memory', '/capabilities', '/accounts'])
let previous: { destination: string; index: number; focused: boolean } | undefined
const reduced = () => matchMedia('(prefers-reduced-motion: reduce)').matches

export const vTabMotion: ObjectDirective<HTMLElement, string | number> = {
  beforeUpdate(element, binding) {
    if (binding.oldValue === binding.value || reduced()) return
    const current = element.querySelector<HTMLElement>('[aria-selected=true]')
    if (current) element.style.setProperty('--wb-start', `${current.offsetLeft}px`)
  },
  updated(element, binding) {
    if (binding.oldValue === binding.value || reduced()) return
    const selected = element.querySelector<HTMLElement>('[aria-selected=true]')
    if (!selected) return
    const start = parseFloat(element.style.getPropertyValue('--wb-start'))
    selected.style.setProperty('--wb-distance', `${start - selected.offsetLeft}px`)
    selected.classList.add('wb-selected')
  },
}

export function useWorkbenchMotion(root: () => HTMLElement | undefined) {
  const active = () => root()?.querySelector<HTMLElement>('.main-nav button.active')
  const index = () => [...(root()?.querySelectorAll('.main-nav button') || [])].findIndex(button => button.matches('.active'))
  let animation: Animation | undefined
  const media = matchMedia('(prefers-reduced-motion: reduce)')
  const cancel = () => animation?.cancel()
  onBeforeUnmount(() => { cancel(); media.removeEventListener('change', cancel) })
  onBeforeRouteLeave(to => {
    previous = pages.has(to.path) ? {
      destination: to.path, index: index(),
      focused: !!document.activeElement?.closest('.main-nav, .navigation-drawer'),
    } : undefined
  })
  onMounted(() => {
    const from = previous
    previous = undefined
    if (!from || from.destination !== location.pathname) return
    const target = active()
    if (from.focused) (target || root()?.querySelector<HTMLElement>('.ws-nav-toggle'))?.focus({ preventScroll: true })
    if (media.matches) return
    media.addEventListener('change', cancel)
    animation = root()?.querySelector('main')?.animate?.([{ opacity: .8 }, { opacity: 1 }], { duration: 160, easing: 'ease-out' })
    if (target && from.index >= 0) {
      target.style.setProperty('--wb-nav-offset', `calc(${from.index - index()} * (100% + 6px))`)
      target.classList.add('wb-arrive')
    }
  })
}
