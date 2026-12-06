<script setup lang="ts">
import { computed, nextTick, ref, useId, watch } from 'vue'
import type { CapabilityEntry, McpServer } from '../../api/capabilities'
import AppIcon from '../../components/shared/AppIcon.vue'
import CapabilitySwitch from './CapabilitySwitch.vue'

const props = defineProps<{ entries: CapabilityEntry[]; servers: McpServer[]; busy: boolean; pendingId: string; feedback: { id: string; text: string; error?: boolean } | null }>()
const emit = defineEmits<{ detail: [id: string]; toggle: [entry: CapabilityEntry]; scan: [] }>()
const selection = ref('')
const serviceSearch = ref('')
const search = ref('')
const scope = ref<'current' | 'all'>('current')
const statusOptions = { all: '全部状态', enabled: '已启用', disabled: '已禁用', unavailable: '来源不可用' }
type Status = keyof typeof statusOptions
const status = ref<Status>('all')
const statusMenuId = useId()
const statusOpen = ref(false)
const statusButton = ref<HTMLButtonElement>()
const statusMenu = ref<HTMLElement>()
const toolSearch = ref<HTMLInputElement>()

const groups = computed(() => {
  const services = new Map(props.servers.map(server => [server.id, { ...server, tools: [] as CapabilityEntry[] }]))
  for (const entry of props.entries) {
    const id = entry.server_id || entry.origin_path || '未知来源'
    if (!services.has(id)) services.set(id, { id, label: id, url: entry.origin_path || '', tools: [] })
    services.get(id)?.tools.push(entry)
  }
  return [...services.values()]
})
watch(groups, value => {
  if (!value.some(group => group.id === selection.value)) selection.value = value[0]?.id || ''
}, { immediate: true })

const visibleServices = computed(() => groups.value.filter(group => matches(serviceSearch.value, group.id, group.label)))
const currentService = computed(() => groups.value.find(group => group.id === selection.value))
const results = computed(() => groups.value
  .filter(group => scope.value === 'all' || group.id === selection.value)
  .map(group => ({ ...group, matches: group.tools.filter(entry => {
    const states = [entry.enabled ? 'enabled' : 'disabled']
    if (entry.status !== 'registered') states.push('unavailable')
    return (status.value === 'all' || states.includes(status.value)) && matches(search.value, entry.name, entry.display_name, entry.description)
  }) }))
  .filter(group => scope.value === 'current' || group.matches.length))
const matchedCount = computed(() => results.value.reduce((total, group) => total + group.matches.length, 0))
const hasFilters = computed(() => !!search.value.trim() || status.value !== 'all')
const hiddenFeedback = computed(() => {
  const feedback = props.feedback
  if (!feedback || !props.entries.some(entry => entry.id === feedback.id)) return null
  return results.value.some(group => group.matches.some(entry => entry.id === feedback.id)) ? null : feedback
})

function matches(query: string, ...fields: string[]) {
  return fields.some(field => field.toLowerCase().includes(query.trim().toLowerCase()))
}
function selectServer(id: string) {
  selection.value = id
  scope.value = 'current'
}

function sourceLabel(entry: CapabilityEntry) {
  if (entry.status === 'missing') return '来源缺失'
  if (entry.status === 'invalid') return '来源配置无效'
  return entry.status === 'registered' ? '来源正常' : '来源不可用'
}

function clearFilters() {
  search.value = ''
  status.value = 'all'
  toolSearch.value?.focus()
}

function closeStatus(restoreFocus = false) {
  statusOpen.value = false
  if (restoreFocus) statusButton.value?.focus()
}

async function openStatus(last = false) {
  statusOpen.value = true
  await nextTick()
  const items = statusMenu.value?.querySelectorAll<HTMLButtonElement>('button')
  if (last && items?.length) items[items.length - 1]?.focus()
  else statusMenu.value?.querySelector<HTMLButtonElement>('[aria-checked="true"]')?.focus()
}

function pickStatus(value: Status) {
  status.value = value
  closeStatus(true)
}

function onStatusKey(event: KeyboardEvent) {
  if (event.key === 'Escape') {
    event.preventDefault()
    event.stopPropagation()
    closeStatus(true)
    return
  }
  if (!['ArrowUp', 'ArrowDown', 'Home', 'End'].includes(event.key)) return
  const choices = Array.from(statusMenu.value?.querySelectorAll('button') ?? [])
  if (!choices.length) return
  event.preventDefault()
  const index = choices.indexOf(document.activeElement as HTMLButtonElement)
  const next = event.key === 'Home' ? 0 : event.key === 'End' ? choices.length - 1
    : (index + choices.length + (event.key === 'ArrowDown' ? 1 : -1)) % choices.length
  choices[next]?.focus()
}

function statusBlur(event: FocusEvent) {
  if (!(event.relatedTarget instanceof Node) || !(event.currentTarget as HTMLElement).contains(event.relatedTarget)) closeStatus()
}
</script>

<template>
  <section class="mcp-directory" aria-labelledby="mcp-directory-heading">
    <div class="sc-list-head">
      <h2 id="mcp-directory-heading">MCP 工具</h2>
      <p>{{ groups.length }} 个服务 · {{ entries.length }} 项工具</p>
    </div>
    <div v-if="groups.length" class="mcp-layout">
      <nav class="mcp-sidebar" aria-label="MCP 服务">
        <label class="mcp-search"><AppIcon name="search" :size="15" /><input v-model="serviceSearch" type="search" aria-label="搜索 MCP 服务" placeholder="搜索服务名或 ID"></label>
        <button v-for="group in visibleServices" :key="group.id" type="button"
          :aria-pressed="group.id === selection && scope === 'current'" @click="selectServer(group.id)">
          <span><strong>{{ group.label }}</strong><small v-if="group.label !== group.id">{{ group.id }}</small>
            <small v-if="group.tools.length && group.tools.every(tool => tool.status !== 'registered')" class="mcp-sidebar-warning">来源不可用</small></span>
          <small>{{ group.tools.length }}</small>
        </button>
        <p v-if="!visibleServices.length">没有匹配的服务</p>
      </nav>
      <div class="mcp-content">
        <div class="mcp-filters">
          <div class="mcp-scope" role="group" aria-label="搜索范围">
            <button type="button" :aria-pressed="scope === 'current'" @click="scope = 'current'">当前服务</button>
            <button type="button" :aria-pressed="scope === 'all'" @click="scope = 'all'">全部服务</button>
          </div>
          <label class="mcp-search"><AppIcon name="search" :size="15" /><input ref="toolSearch" v-model="search" type="search" aria-label="搜索 MCP 工具"
            :placeholder="scope === 'current' ? `搜索 ${currentService?.label || '当前服务'} 的工具` : '搜索全部服务的工具'"></label>
          <div class="mcp-status-filter" @focusout="statusBlur">
            <button ref="statusButton" type="button" class="mcp-status-button" :aria-expanded="statusOpen" aria-haspopup="menu"
              :aria-controls="statusOpen ? statusMenuId : undefined" :aria-label="`工具状态：${statusOptions[status]}`"
              @click="statusOpen ? closeStatus() : openStatus()" @keydown.down.prevent="openStatus()"
              @keydown.up.prevent="openStatus(true)" @keydown.esc="closeStatus()">
              {{ statusOptions[status] }} <AppIcon name="down" :size="13" />
            </button>
            <div v-if="statusOpen" :id="statusMenuId" ref="statusMenu" class="mcp-status-menu" role="menu" aria-label="工具状态" @keydown="onStatusKey">
              <button v-for="(label, value) in statusOptions" :key="value" type="button" role="menuitemradio" tabindex="-1"
                :aria-checked="status === value" @click="pickStatus(value)">{{ label }}<AppIcon v-if="status === value" name="check" :size="16" /></button>
            </div>
          </div>
        </div>
        <p v-if="hiddenFeedback" :class="['mcp-row-feedback', 'mcp-filter-feedback', { 'is-error': hiddenFeedback.error }]"
          :role="hiddenFeedback.error ? 'alert' : 'status'">{{ hiddenFeedback.text }}</p>
        <div v-if="!matchedCount && (hasFilters || scope === 'all') && (currentService?.tools.length || scope === 'all' && entries.length)" class="mcp-empty" role="status">
          没有匹配的工具 <button type="button" class="sc-inline-action" @click="clearFilters">清除筛选</button>
        </div>
        <div v-else-if="!matchedCount" class="mcp-empty" role="status">未发现工具。<button type="button" class="sc-inline-action" :disabled="busy" @click="emit('scan')">重新扫描来源</button></div>
        <section v-for="group in results.filter(result => result.matches.length)" :key="group.id" class="mcp-group">
          <header><h3>{{ group.label }}</h3><small>{{ group.url }} · {{ group.matches.length }} 项工具</small></header>
          <ul>
            <li v-for="entry in group.matches" :key="entry.id" class="mcp-tool">
              <div class="mcp-identity">
                <strong>{{ entry.display_name }}</strong><code v-if="entry.display_name !== entry.name">{{ entry.name }}</code>
                <p v-if="entry.description">{{ entry.description }}</p>
              </div>
              <div class="mcp-states">
                <span :class="['sc-pill', 'sc-pill-small', entry.enabled ? 'good' : 'neutral']">{{ entry.enabled ? '已启用' : '已禁用' }}</span>
                <span :class="['sc-pill', 'sc-pill-small', entry.status === 'registered' ? 'neutral' : 'warning']">{{ sourceLabel(entry) }}</span>
                <small v-if="entry.access === 'write'">写入工具</small>
              </div>
              <div class="mcp-actions">
                <button type="button" class="mcp-detail" :disabled="busy" :aria-label="`查看详情：${entry.display_name}`" @click="emit('detail', entry.id)">详情</button>
                <CapabilitySwitch :label="entry.display_name" :enabled="entry.enabled" :busy="busy" :pending="pendingId === entry.id" @toggle="emit('toggle', entry)" />
              </div>
              <p v-if="feedback?.id === entry.id" :class="['mcp-row-feedback', { 'is-error': feedback.error }]" :role="feedback.error ? 'alert' : 'status'">{{ feedback.text }}</p>
            </li>
          </ul>
        </section>
      </div>
    </div>
    <p v-else>暂无 MCP 服务。配置服务后可重新扫描来源。</p>
  </section>
</template>

<style scoped>
.mcp-directory { margin-bottom: 25px; }
.mcp-layout { display:grid; grid-template-columns:minmax(160px, 22%) minmax(0, 1fr); border:1px solid #dbe5de; border-radius:10px; }
.mcp-sidebar { padding:10px; background:#f5f8f5; border-right:1px solid #dbe5de; border-radius:10px 0 0 10px; min-width:0; }
.mcp-search { display:flex; align-items:center; gap:7px; min-width:0; min-height:36px; padding:0 9px; border:1px solid #c8d8ce; border-radius:6px; background:#fff; color:#526458; }
.mcp-search svg { flex:none; }
.mcp-search input { width:100%; min-width:0; padding:5px 0; border:0; outline:0; background:transparent; color:#20332a; font:inherit; box-shadow:none; }
.mcp-search input::placeholder { color:#53665b; opacity:1; }
.mcp-search:focus-within { outline:2px solid #176347; outline-offset:1px; }
.mcp-sidebar button { display:flex; justify-content:space-between; align-items:center; gap:5px; width:100%; padding:7px; margin-top:6px; border:1px solid transparent; border-radius:6px; background:transparent; color:#20332a; text-align:left; overflow-wrap:anywhere; }
.mcp-sidebar button[aria-pressed=true] { background:#e3efe5; border-color:#b3ccb9; color:#155739; }
.mcp-sidebar button span small { display:block; }
.mcp-sidebar button:hover { background:#edf4ef; }
.mcp-sidebar .mcp-sidebar-warning { color:#81551c; }
.mcp-content { min-width:0; padding:12px; background:#fff; border-radius:0 10px 10px 0; }
.mcp-filters { display:flex; gap:8px; align-items:center; flex-wrap:wrap; }
.mcp-filters .mcp-search { flex:1 1 175px; }
.mcp-scope { display:flex; gap:2px; padding:2px; border:1px solid #dbe5de; border-radius:7px; background:#f3f6f3; }
.mcp-scope button { padding:5px 8px; border-radius:5px; white-space:nowrap; }
.mcp-scope button[aria-pressed=true] { color:#176347; background:#fff; box-shadow:0 1px 2px #12332321; }
.mcp-status-filter { position:relative; }
.mcp-status-button { display:inline-flex; align-items:center; justify-content:space-between; gap:8px; min-width:96px; min-height:36px; padding:5px 9px; border:1px solid #c8d8ce; border-radius:6px; white-space:nowrap; }
.mcp-status-button:hover,.mcp-status-button[aria-expanded=true] { background:#e9f3ec; color:#176347; }
.mcp-status-menu { position:absolute; z-index:4; inset:calc(100% + 5px) 0 auto auto; min-width:172px; padding:5px; border:1px solid #dbe5de; border-radius:9px; background:#fff; box-shadow:0 9px 22px #112c2024; }
.mcp-status-menu button { display:flex; justify-content:space-between; align-items:center; gap:8px; width:100%; padding:6px 9px; border-radius:5px; text-align:start; white-space:nowrap; }
.mcp-status-menu button:is(:hover,:focus-visible,[aria-checked=true]) { color:#176347; background:#e9f3ec; }
.mcp-status-menu button:focus-visible { outline-offset:-2px; }
.mcp-group header { margin:14px 0 4px; display:flex; align-items:baseline; flex-wrap:wrap; gap:8px; }
.mcp-group h3 { margin:0; font-size:16px; }
.mcp-group ul { margin:0; padding:0; list-style:none; }
.mcp-tool { display:grid; grid-template-columns:minmax(0, 1fr) 100px 84px; gap:4px 10px; align-items:center; padding:9px 0; border-bottom:1px solid #dbe5de; }
.mcp-tool:last-child { border-bottom:0; }
.mcp-identity { overflow-wrap:anywhere; }
.mcp-identity code { display:block; font-size:12px; }
.mcp-identity p { margin:2px 0 0; }
.mcp-directory small,.mcp-identity :is(code,p) { color:#526b5c; overflow-wrap:anywhere; }
.mcp-actions { display:flex; align-items:center; justify-content:flex-end; gap:4px; }
.mcp-detail { color:#176347; padding:5px; border-radius:5px; white-space:nowrap; }
.mcp-detail:hover:enabled { background:#e9f3ec; }
.mcp-states { display:grid; justify-items:start; gap:3px; }
.mcp-empty { padding:18px 0 3px; color:#526458; }
.mcp-empty button { margin-inline-start:8px; }
.mcp-row-feedback { grid-column:1/-1; margin:0; color:#176347; }
.mcp-filter-feedback { margin-top:8px; }
.mcp-row-feedback.is-error { color:#9d3b30; }
.mcp-directory :focus-visible { outline:2px solid #176347; outline-offset:2px; }
@media (max-width:700px) {
  .mcp-layout { grid-template-columns:1fr; }
  .mcp-sidebar { border-right:0; border-bottom:1px solid #dbe5de; border-radius:10px 10px 0 0; }
  .mcp-content { border-radius:0 0 10px 10px; }
  .mcp-tool { grid-template-columns:minmax(0,1fr) auto; }
  .mcp-identity { grid-column:1/-1; }
  .mcp-states { display:flex; align-items:center; flex-wrap:wrap; }
}
@media (max-width:490px) {
  .mcp-filters .mcp-search { flex-basis:100%; order:3; }
  .mcp-status-filter { margin-inline-start:auto; }
}
</style>
