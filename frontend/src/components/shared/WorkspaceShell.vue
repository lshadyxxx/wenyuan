<script setup lang="ts">
import { computed } from 'vue'
import AppIcon from './AppIcon.vue'
import WorkspaceSidebarContent from './WorkspaceSidebarContent.vue'
import RecentConversations from '../chat/RecentConversations.vue'
import { identity } from '../../api/auth'
import { useWideRef } from '../../composables/useChatLayout'

/**
 * Shared workspace shell. Default `mobileNavigation: 'legacy'` keeps all
 * non-chat pages exactly as before (desktop sidebar, no drawer). ChatPage
 * opts into the mobile drawer so navigation is single-copy: the same
 * WorkspaceSidebarContent + one history slot renders as the desktop sidebar at
 * ≥1180px, or hides the sidebar and supplies a trigger below 1180px while
 * ChatPage renders the drawer overlay. The drawer open state is owned by the
 * parent via `navOpen`/`nav-toggle` (ChatPage's overlay) — one source of truth.
 */
const props = withDefaults(defineProps<{
  page: string
  live?: boolean
  activeId?: string
  mobileNavigation?: 'legacy' | 'drawer'
  navOpen?: boolean
  navToggleId?: string
  navDrawerId?: string
  navDisabled?: boolean
  ui2?: boolean
}>(), {
  page: '', live: false, activeId: '', mobileNavigation: 'legacy', navOpen: false,
  navToggleId: 'chat-nav-toggle', navDrawerId: 'chat-navigation-drawer', navDisabled: false,
  ui2: false,
})
const emit = defineEmits<{ navigate: [page: string]; 'nav-toggle': [] }>()
const isWide = useWideRef()
const drawer = computed(() => props.mobileNavigation === 'drawer')
const desktopSidebar = computed(() => !drawer.value || isWide.value)
function toggleNavigation() {
  if (props.navDisabled) return
  emit('nav-toggle')
}
</script>

<template>
  <div class="shell variant-a" :class="{ 'live-workspace': live, 'ws-drawer-mode': drawer, 'ws-narrow': !isWide, 'ui2-frame': props.ui2 }">
    <aside v-if="desktopSidebar" class="sidebar">
      <WorkspaceSidebarContent :page="page" :active-id="activeId" :live="live" @navigate="emit('navigate', $event)">
        <template #history>
          <slot name="history"><RecentConversations v-if="live && identity" :key="identity.account.id" /></slot>
        </template>
      </WorkspaceSidebarContent>
    </aside>

    <button v-if="drawer && !desktopSidebar" :id="navToggleId" class="ws-nav-toggle" type="button" aria-label="打开导航"
      :aria-expanded="navOpen" :aria-controls="navDrawerId" :disabled="navDisabled" @click="toggleNavigation">
      <AppIcon name="menu" />导航
    </button>

    <div class="shell-main"><slot /></div>
  </div>
</template>

<style scoped>
/* The shared sidebar content fills the legacy sidebar (its root receives this
   component's scope id) so the old brand→history→footer flow is preserved. */
.sidebar-content { display: flex; flex-direction: column; width: 100%; min-width: 0; flex: 1; min-height: 0; }
.sidebar-content :deep(.sidebar-history) { min-height: 0; overflow: auto; flex: 1; }
.sidebar-content:has(.recent-conversations) { overflow-y: auto; }
.sidebar-content:has(.recent-conversations) > :deep(*) { flex-shrink: 0; }
.sidebar-content :deep(.sidebar-history:has(.recent-conversations)) { margin-top: 20px; min-height: 60px; }

/* Drawer mode (<1180px): a slim trigger row above the chat main; wide reuses
   the desktop sidebar as usual. These rules are scoped to ws-drawer-mode only,
   so legacy pages keep the default row layout. */
.ws-nav-toggle { display: none; }
.shell.ws-drawer-mode { flex-direction: row; }
.shell.ws-drawer-mode.ws-narrow { flex-direction: column; height: 100dvh; }
.shell.ws-drawer-mode.ws-narrow .shell-main { width: 100%; flex: 1 1 0; height: calc(100dvh - 64px); }
.shell.ws-drawer-mode.ws-narrow .ws-nav-toggle { display: flex; align-items: center; gap: 7px; align-self: flex-start; margin: 10px 14px 0; padding: 9px 14px; border: 1px solid #dbe7de; border-radius: 8px; background: #fff; color: #3d6b4f; font: inherit; font-size: 13px; font-weight: 500; cursor: pointer; height: 44px; flex-shrink: 0; }
.shell.ws-drawer-mode.ws-narrow .ws-nav-toggle:disabled { cursor: not-allowed; opacity: 0.48; }
.ws-nav-toggle:focus-visible { outline: 2px solid #1c7a4b; outline-offset: 2px; }
</style>
