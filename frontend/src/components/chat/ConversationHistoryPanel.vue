<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { listSessions, type ChatSession } from '../../api/qa'
import AppIcon from '../shared/AppIcon.vue'

const props = defineProps<{ mobile?: boolean }>()
const emit = defineEmits<{ close: [] }>()
const panel = ref<HTMLElement>()
const search = ref<HTMLInputElement>()
const query = ref('')
const title = computed(() => query.value.trim())
const items = ref<ChatSession[]>([])
const cursor = ref<string | null>(null)
const busy = ref(false)
const failed = ref(false)
const list = ref<HTMLElement>()
let timer: number | undefined
let request: AbortController | undefined
let closing = false

async function close() {
  if (closing) return
  closing = true
  if (panel.value && !matchMedia('(prefers-reduced-motion: reduce)').matches) {
    const exit = panel.value.animate({ opacity: 0, transform: 'translateX(16px)' }, { duration: 120, easing: 'ease-in', fill: 'forwards' })
    await exit.finished.catch(() => {})
  }
  if (panel.value) emit('close')
}
defineExpose({ close })

async function load() {
  if (request) return
  const trigger = list.value?.querySelector('button:focus')
  const start = items.value.length
  const controller = new AbortController()
  request = controller
  busy.value = true
  failed.value = false
  try {
    const page = await listSessions(cursor.value ?? undefined, { title: title.value, signal: controller.signal })
    if (controller.signal.aborted) return
    const byId = new Map(items.value.map(item => [item.id, item]))
    for (const item of page.items) byId.set(item.id, item)
    items.value = [...byId.values()]
    cursor.value = page.next_cursor
  } catch {
    if (!controller.signal.aborted) failed.value = true
  } finally {
    if (request === controller) {
      request = undefined
      busy.value = false
      await nextTick()
      if (trigger && document.activeElement === document.body) {
        const next = list.value?.querySelectorAll('a')[start] ?? list.value?.querySelector('button') ?? search.value
        next?.focus()
      }
    }
  }
}
function cancel() {
  window.clearTimeout(timer)
  request?.abort()
  request = undefined
}
watch(title, () => {
  cancel()
  items.value = []
  cursor.value = null
  busy.value = true
  failed.value = false
  if (list.value) list.value.scrollTop = 0
  timer = window.setTimeout(load, title.value ? 220 : 0)
})
onMounted(() => {
  if (props.mobile) search.value?.focus({ preventScroll: true })
  void load()
})
onBeforeUnmount(cancel)
</script>

<template>
  <section ref="panel" class="conversation-panel" role="dialog" aria-modal="true" aria-label="历史对话">
    <header>
      <h2>历史对话</h2>
      <button type="button" :aria-label="mobile ? '返回导航' : '关闭历史对话'" @click="close">
        <AppIcon v-if="!mobile" name="close" /><span v-else>返回导航</span>
      </button>
    </header>
    <label class="conversation-search">
      <AppIcon name="search" :size="18" />
      <input ref="search" v-model="query" type="search" maxlength="100" aria-label="搜索对话标题" placeholder="搜索对话标题" />
    </label>
    <div ref="list" class="conversation-results" :aria-busy="busy">
      <RouterLink v-for="item in items" :key="item.id" :to="{ name: 'chat', params: { id: item.id } }" :title="item.title">
        <AppIcon name="chat" :size="18" /><span>{{ item.title }}</span>
      </RouterLink>
      <p v-if="failed" role="alert">读取历史对话失败<button type="button" @click="load">重试</button></p>
      <p v-else-if="busy" role="status">正在加载…</p>
      <p v-else-if="!items.length" role="status">{{ title ? '没有匹配的对话' : '暂无历史对话' }}</p>
      <button v-else-if="cursor" class="load-more" type="button" @click="load">加载更多对话</button>
    </div>
  </section>
</template>

<style scoped>
.conversation-panel {
  display: flex; flex-direction: column; width: min(400px, 100vw); height: 100dvh;
  background: #fffdf7; box-shadow: -8px 0 32px #173c2314; color: #1e2b25; padding: 18px 20px 0;
}
header, .conversation-search, .conversation-results a { display: flex; align-items: center; gap: 10px; }
header { justify-content: space-between; margin-bottom: 16px; }
h2 { margin: 0; font-size: 19px; font-weight: 600; }
button { display: inline-flex; align-items: center; justify-content: center; color: #176b4a; font-size: 14px; min-height: 40px; min-width: 40px; padding: 0 8px; border-radius: 8px; }
.conversation-search { border: 1px solid #b9c9be; border-radius: 8px; padding: 0 12px; background: white; color: #526b5b; }
.conversation-search:focus-within { border-color: #176b4a; box-shadow: 0 0 0 3px #176b4a15; }
.conversation-search input { border: 0; outline: none; box-shadow: none; padding: 0; flex: 1; min-width: 0; height: 42px; font-size: 14px; color: #1e2b25; }
.conversation-results { overflow-y: auto; overscroll-behavior: contain; margin: 16px -8px 0; padding-bottom: 24px; }
.conversation-results a { min-height: 46px; padding: 9px 10px; border-radius: 8px; color: #304c3b; font-size: 14px; text-decoration: none; }
.conversation-results a span { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.conversation-results svg { flex-shrink: 0; color: #607769; }
.conversation-results a:hover, button:hover { background: #e5efe8; color: #0f563a; }
:is(a,button):focus-visible { outline: 2px solid #176b4a; outline-offset: -2px; }
p { margin: 24px 0; text-align: center; color: #536159; font-size: 14px; }
.load-more { width: 100%; }
@media (prefers-reduced-motion: no-preference) {
  .conversation-panel { animation: history-in 170ms ease-out; }
  @keyframes history-in { from { opacity: .65; transform: translateX(18px); } }
}
</style>
