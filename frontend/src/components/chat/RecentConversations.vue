<script lang="ts">
import { shallowRef, watch } from 'vue'
import { identity } from '../../api/auth'
import type { ChatSession } from '../../api/qa'

const sessions = shallowRef<Pick<ChatSession, 'id' | 'title'>[]>([])
watch(() => identity.value?.account.id, () => { sessions.value = [] }, { flush: 'sync' })
</script>

<script setup lang="ts">
import { nextTick, onBeforeUnmount, onMounted, ref } from 'vue'
import { listSessions } from '../../api/qa'
import AppIcon from '../shared/AppIcon.vue'
import ModalSurface from '../shared/ModalSurface.vue'
import ConversationHistoryPanel from './ConversationHistoryPanel.vue'

const props = defineProps<{ mobile?: boolean }>()
const emit = defineEmits<{ open: [] }>()
const root = ref<HTMLElement>()
const trigger = ref<HTMLButtonElement>()
const panel = ref<InstanceType<typeof ConversationHistoryPanel>>()
const expanded = ref(false)
const drawerOpen = ref(false)
let observer: ResizeObserver | undefined
let request: AbortController | undefined

function focusTrigger() {
  trigger.value?.focus({ preventScroll: true })
}
defineExpose({ focusTrigger })

function openHistory() {
  if (props.mobile) emit('open')
  else drawerOpen.value = true
}
function closeHistory() {
  drawerOpen.value = false
  void nextTick(focusTrigger)
}

async function refresh() {
  if (!expanded.value || document.hidden || drawerOpen.value || request) return
  const controller = new AbortController()
  const owner = identity.value?.account.id
  request = controller
  try {
    const page = await listSessions(undefined, { limit: 3, signal: controller.signal })
    if (controller.signal.aborted || owner !== identity.value?.account.id) return
    const focused = root.value?.contains(document.activeElement) ? document.activeElement : null
    sessions.value = page.items.slice(0, 3).map(({ id, title }) => ({ id, title }))
    await nextTick()
    if (focused && !focused.isConnected) focusTrigger()
  } catch {
    if (!controller.signal.aborted && owner === identity.value?.account.id) sessions.value = []
  } finally {
    request = undefined
  }
}

onMounted(() => {
  const region = root.value?.parentElement
  if (props.mobile || !region) return
  function measure() {
    const fits = region!.clientHeight >= 164 && region!.clientWidth >= 140
    if (expanded.value === fits) return
    const focused = root.value?.contains(document.activeElement)
    expanded.value = fits
    if (fits) void refresh()
    if (focused) void nextTick(focusTrigger)
  }
  measure()
  observer = new ResizeObserver(measure)
  observer.observe(region)
  window.addEventListener('focus', refresh)
  document.addEventListener('visibilitychange', refresh)
})
onBeforeUnmount(() => {
  observer?.disconnect()
  request?.abort()
  window.removeEventListener('focus', refresh)
  document.removeEventListener('visibilitychange', refresh)
})
</script>

<template>
  <section ref="root" class="recent-conversations" aria-label="对话记录">
    <template v-if="expanded && sessions.length">
      <div class="recent-header">
        <span>最近对话</span>
        <button ref="trigger" type="button" aria-label="查看全部历史对话" aria-haspopup="dialog" @click="openHistory">
          全部<AppIcon name="chevron" :size="14" />
        </button>
      </div>
      <TransitionGroup name="recent">
        <RouterLink v-for="session in sessions" :key="session.id" class="recent-link"
          :to="{ name: 'chat', params: { id: session.id } }" :title="session.title">
          <AppIcon name="chat" :size="17" /><span>{{ session.title }}</span>
        </RouterLink>
      </TransitionGroup>
    </template>
    <button v-else ref="trigger" class="history-trigger" type="button" aria-haspopup="dialog" @click="openHistory">
      <AppIcon name="clock" />历史对话<AppIcon name="chevron" :size="15" />
    </button>
    <ModalSurface v-if="drawerOpen" initial-focus="input" overlay-class="conversation-overlay" @close="panel?.close()">
      <ConversationHistoryPanel ref="panel" @close="closeHistory" />
    </ModalSurface>
  </section>
</template>

<style scoped>
.recent-conversations { border-top: 1px solid #dce6df; padding-top: 8px; color: #526b5b; }
.recent-header, .recent-header button, .recent-link, .history-trigger { display: flex; align-items: center; }
.recent-header { justify-content: space-between; padding: 0 8px 4px 14px; font-size: 12px; color: #5f7566; }
.recent-header button { gap: 2px; min-height: 32px; padding: 0 6px; border-radius: 6px; font-size: inherit; color: inherit; }
.recent-link, .history-trigger { width: 100%; padding: 0 14px; border-radius: 7px; color: inherit; text-decoration: none; }
.recent-link { min-height: 38px; gap: 14px; font-size: 13px; }
.recent-link span { overflow: hidden; white-space: nowrap; text-overflow: ellipsis; }
.recent-link svg { flex-shrink: 0; }
.history-trigger { min-height: 44px; gap: 11px; font-size: 13px; }
.history-trigger svg:last-child { margin-left: auto; }
.recent-conversations :is(a,button):hover { background: #e5efe8; color: #0f563a; }
.recent-conversations :is(a,button):focus-visible { outline: 2px solid #176b4a; outline-offset: -2px; }
@media (prefers-reduced-motion: no-preference) {
  .recent-conversations :is(a,button) { transition: background-color 120ms, color 120ms; }
  .recent-conversations .recent-move, .recent-conversations .recent-enter-active { transition: transform 150ms ease-out, opacity 150ms; }
  .recent-enter-from { opacity: 0; transform: translateY(-4px); }
}
</style>
