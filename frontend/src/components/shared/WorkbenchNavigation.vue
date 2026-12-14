<script setup lang="ts">
import { nextTick, onBeforeUnmount, ref, watch } from 'vue'
import { useRoute } from 'vue-router'
import WorkspaceShell from '../shared/WorkspaceShell.vue'
import WorkspaceSidebarContent from '../shared/WorkspaceSidebarContent.vue'
import ModalSurface from '../shared/ModalSurface.vue'
import AppIcon from '../shared/AppIcon.vue'
import RecentConversations from '../chat/RecentConversations.vue'
import ConversationHistoryPanel from '../chat/ConversationHistoryPanel.vue'
import { identity } from '../../api/auth'
import { useWideRef } from '../../composables/useChatLayout'

/**
 * This wrapper owns only the mobile navigation overlay;
 * business dialogs stay owned by the page and their child components. The
 * WorkspaceShell keeps the shared sidebar/drawer structure and the history slot
 * is rendered once: the desktop aside at ≥1180px or this drawer below it.
 */
const props = defineProps<{ page: string; prefix: string; businessModalActive?: boolean; ui2?: boolean }>()
const shell = ref<InstanceType<typeof WorkspaceShell>>()
const toggleId = `${props.prefix}-nav-toggle`
const drawerId = `${props.prefix}-navigation-drawer`
const emit = defineEmits<{ navigate: [page: string] }>()
const route = useRoute()
const isWide = useWideRef()
const navigationOpen = ref(false)
const historyOpen = ref(false)
const recent = ref<InstanceType<typeof RecentConversations>>()
const panel = ref<InstanceType<typeof ConversationHistoryPanel>>()
watch(navigationOpen, open => { if (!open) historyOpen.value = false })
function backToNavigation() {
  historyOpen.value = false
  void nextTick(() => recent.value?.focusTrigger())
}
let epoch = 0
let trigger: HTMLElement | null = null

function toggleNavigation() {
  if (props.businessModalActive) return
  if (navigationOpen.value) closeNavigation()
  else openNavigation()
}
function openNavigation() {
  if (props.businessModalActive || isWide.value) return
  epoch++
  trigger = document.getElementById(toggleId)
  navigationOpen.value = true
}
function closeNavigation() {
  if (!navigationOpen.value) return
  const current = ++epoch
  const back = trigger
  trigger = null
  navigationOpen.value = false
  if (!back?.isConnected) return
  // ModalSurface releases inert and the body lock on unmount; restore only
  // after that teardown and only when the trigger is still visible.
  void nextTick().then(() => requestAnimationFrame(() => {
    if (current !== epoch || isWide.value || props.businessModalActive) return
    if (back.isConnected && back.getClientRects().length) back.focus({ preventScroll: true })
  }))
}
function navigateFromDrawer(page: string) {
  const current = ++epoch
  trigger = null
  navigationOpen.value = false
  emit('navigate', page)
  const from = route.fullPath
  void nextTick().then(() => requestAnimationFrame(() => {
    // Same path or a dirty-settings guard may reject the route: keep the page
    // and return focus to the visible navigation trigger.
    if (current !== epoch || route.fullPath !== from || isWide.value || props.businessModalActive) return
    const back = document.getElementById(toggleId)
    if (back?.isConnected) back.focus({ preventScroll: true })
  }))
}
watch(isWide, wide => {
  if (wide) {
    if (!navigationOpen.value) return
    const current = ++epoch
    trigger = null
    navigationOpen.value = false
    void nextTick().then(() => requestAnimationFrame(() => {
      if (current !== epoch || !isWide.value) return
      const root: HTMLElement = shell.value?.$el
      const currentItem = root.querySelector<HTMLElement>('.main-nav button[aria-current="page"]')
      const fallback = root.querySelector<HTMLElement>('.main-nav button')
      ;(currentItem || fallback)?.focus({ preventScroll: true })
    }))
    return
  }
  // Wide → narrow: the desktop sidebar unmounts. If it owned focus, map that
  // focus to the drawer trigger instead of dropping it on body.
  const active = document.activeElement
  if (!(active instanceof HTMLElement) || !shell.value?.$el.querySelector('aside.sidebar')?.contains(active)) return
  const current = ++epoch
  void nextTick().then(() => requestAnimationFrame(() => {
    if (current !== epoch || isWide.value || props.businessModalActive) return
    const toggle = document.getElementById(toggleId)
    if (toggle?.isConnected && toggle.getClientRects().length) toggle.focus({ preventScroll: true })
  }))
})
watch(() => route.fullPath, () => {
  if (!navigationOpen.value) return
  epoch++
  trigger = null
  navigationOpen.value = false
})
watch(() => props.businessModalActive, active => {
  if (!active || !navigationOpen.value) return
  epoch++
  trigger = null
  navigationOpen.value = false
})
onBeforeUnmount(() => {
  epoch++
  navigationOpen.value = false
  trigger = null
})
</script>

<template>
  <WorkspaceShell ref="shell" :page="page" live mobile-navigation="drawer" :ui2="ui2"
    :nav-toggle-id="toggleId" :nav-drawer-id="drawerId"
    :nav-open="navigationOpen" :nav-disabled="businessModalActive"
    @navigate="emit('navigate', $event)" @nav-toggle="toggleNavigation">
    <slot />

    <ModalSurface v-if="navigationOpen" label="导航" initial-focus="[data-modal-initial-focus]"
      :overlay-class="ui2 ? 'navigation-overlay ui2-navigation-surface' : 'navigation-overlay'" @close="historyOpen ? panel?.close() : closeNavigation()">
      <ConversationHistoryPanel v-if="historyOpen && identity" ref="panel" :id="drawerId" :key="identity.account.id" mobile @close="backToNavigation" />
      <section v-show="!historyOpen" :id="historyOpen ? undefined : drawerId" class="reference-drawer navigation-drawer kb-navigation-drawer"
        role="dialog" aria-modal="true" aria-label="导航">
        <header>
          <h2 data-modal-initial-focus tabindex="-1">导航</h2>
          <button type="button" class="icon-button" aria-label="关闭导航" @click="closeNavigation"><AppIcon name="close" /></button>
        </header>
        <div class="navigation-drawer-body">
          <WorkspaceSidebarContent :page="page" live @navigate="navigateFromDrawer">
            <template #history><RecentConversations ref="recent" mobile @open="historyOpen = true" /></template>
          </WorkspaceSidebarContent>
        </div>
      </section>
    </ModalSurface>
  </WorkspaceShell>
</template>

<style scoped>
.kb-navigation-drawer { display: flex; flex-direction: column; width: min(320px, 90vw); max-width: 90vw; height: 100vh; height: 100dvh; overflow: hidden; background: #f6f8f6; }
.kb-navigation-drawer > header { display: flex; align-items: center; justify-content: space-between; gap: 8px; padding: 16px 18px 10px; background: #fff; border-bottom: 1px solid #d8ded8; flex-shrink: 0; }
.kb-navigation-drawer h2 { margin: 0; font-size: 16px; color: #1e2b25; }
.kb-navigation-drawer .navigation-drawer-body { overflow: auto; min-height: 0; flex: 1; padding: 8px 8px 16px; }
.kb-navigation-drawer :deep(.sidebar-content) { display: flex; flex-direction: column; min-height: 100%; }
.kb-navigation-drawer :deep(.sidebar-history) { margin-top: 24px; min-height: 0; overflow: auto; }
.kb-navigation-drawer :deep(.main-nav button),
.kb-navigation-drawer :deep(.sidebar-footer > button) { min-height: 40px; }
/* The ≤640px global rail rules hide labels and identity for the 62px sidebar.
   This drawer is not that rail, so restore the full navigation content here. */
@media (max-width: 640px) {
  .kb-navigation-drawer :deep(.workspace-badge) { display: flex; }
  .kb-navigation-drawer :deep(.new-chat) { display: flex; font-size: 12px; }
  .kb-navigation-drawer :deep(.sidebar-history) { display: block; }
  .kb-navigation-drawer :deep(.sidebar-footer) { display: flex; flex-direction: column; }
  .kb-navigation-drawer :deep(.main-nav button) { font-size: 12px; padding: 12px 14px; }
  .kb-navigation-drawer :deep(.main-nav button svg) { width: 18px; height: 18px; }
  .kb-navigation-drawer :deep(.sidebar-footer > button) { font-size: 11px; padding: 12px 11px; }
}
</style>
