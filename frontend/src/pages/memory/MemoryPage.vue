<script setup lang="ts">
import { computed, nextTick, ref, watch } from 'vue'
import WorkbenchFrame from '../../components/shared/WorkbenchFrame.vue'
import ModalSurface from '../../components/shared/ModalSurface.vue'
import SelectMenu from '../../components/shared/SelectMenu.vue'
import AppIcon from '../../components/shared/AppIcon.vue'
import MemoryHistoryDrawer from '../../components/memory/MemoryHistoryDrawer.vue'
import { useMemoryWorkbench } from '../../composables/useMemoryWorkbench'
import { vTabMotion } from '../../composables/useWorkbenchMotion'
import { visibleText } from '../../utils/memoryWorkbench'
import { formatDate } from '../../utils/datetime'
import * as api from '../../api/memory'
import './memory.css'

const { alive, settings, counts, topics, items, rows, conflicts, detail, historyId, openDetail, closeDetail,
  jobs, failedJobs, poll, next, topic, status, filtered, exact, notice, problem, busy, refresh, readCounts,
  readItems, readConflicts, write, remove } = useMemoryWorkbench()
const stats = [['active_items', '生效记忆', '条', 'check'], ['active_topics', '进行中主题', '个', 'book'],
  ['pending_conflicts', '待确认冲突', '项', 'warning'], ['disabled_items', '已停用', '条', 'clock']] as const
const tabs = [['记忆条目', 'total_items'], ['记忆主题', 'total_topics'], ['待确认冲突', 'pending_conflicts']] as const
const labels: Record<string, string> = { active: '生效中', disabled: '已停用', conflict: '待确认冲突', deleted: '已删除', expired: '已过期', invalidated: '来源已撤销' }
const filters = computed(() => [{ label: '全部主题', value: '' }, ...(topics.data || []).map(row => ({ label: row.name, value: row.id }))])
const states = computed(() => [{ label: '全部状态', value: '' }, ...(exact.value ? ['active','disabled','conflict','deleted'].map(value => ({ label: labels[value], value })) : [])])
const tab = ref(0), more = ref('')
const cleanupLabels: Record<string, string> = { pending: '清理中', completed: '已完成', failed: '清理失败', running: '处理中', skipped: '已跳过', revision_text: '版本正文', support_quotes: '来源摘录', derived_projections: '衍生摘要', manifests: '使用记录', source_cache: '来源缓存', item_identity: '条目标识', tombstone_metadata: '删除标记' }
const panel = ref<HTMLElement>()
const scroll = [0, 0, 0]
async function select(index: number) {
  if (tab.value === index) return
  const shell = panel.value?.closest('.shell-main')
  const container = shell && /auto|scroll/.test(getComputedStyle(shell).overflowY) ? shell : document.scrollingElement
  scroll[tab.value] = container?.scrollTop || 0
  tab.value = index; more.value = ''
  if (index === 2 && !conflicts.data && !conflicts.loading) void readConflicts()
  await nextTick()
  if (container) container.scrollTop = scroll[index]
}
function tabKey(event: KeyboardEvent, index: number) {
  const positions: Record<string, number> = { ArrowRight: (index + 1) % 3, ArrowLeft: (index + 2) % 3, Home: 0, End: 2 }
  if (positions[event.key] === undefined) return
  event.preventDefault(); document.getElementById(`memory-tab-${positions[event.key]}`)?.focus()
}
const confirm = ref<{ title: string; text: string; execute: () => Promise<unknown> }>()
const modal = computed(() => !!(historyId.value || confirm.value))
let opener: HTMLElement | null = null
function remember(target = document.activeElement) { opener = target instanceof HTMLElement ? target : null }
watch(modal, async open => {
  if (open) return
  await nextTick()
  if (!alive.value) return
  const target = opener?.isConnected && !opener.matches(':disabled') ? opener : panel.value
  target?.focus({ preventScroll: true }); opener = null
})
function close() { if (!busy.value) { confirm.value = undefined; closeDetail() } }
async function accept() {
  if (busy.value || !confirm.value) return
  await confirm.value.execute(); confirm.value = undefined
}
function switchMemory() {
  const current = settings.data
  if (!current || busy.value) return
  const execute = () => write('settings', () => api.patchMemorySettings(!current.enabled, current.consent_generation),
    result => { settings.data = result }, current.enabled ? '长期记忆已关闭。' : '长期记忆已开启。')
  if (!current.enabled) { void execute(); return }
  remember(document.querySelector('.mem-switch [role=switch], .mem-switch button'))
  confirm.value = { title: '关闭长期记忆', text: '关闭后将取消后台整理，后续回答不再使用记忆。已保存的条目仍可在这里管理。', execute }
}
function clearFilters() { topic.value = ''; status.value = '' }
const editing = ref<api.MemoryTopic>(), name = ref(''), choices = ref<Record<string, string>>({})
const valid = computed(() => name.value.trim().length > 0 && Array.from(name.value.trim()).length <= 80)
function edit(row?: api.MemoryTopic) {
  editing.value = row; name.value = row?.name || ''
  document.getElementById('memory-topic')?.focus()
}
function updateTopic(row: api.MemoryTopic) {
  topics.data = mergeTopic(row)
  edit()
}
function mergeTopic(row: api.MemoryTopic) {
  return [row, ...(topics.data || []).filter(entry => entry.id !== row.id)]
}
function saveTopic() {
  if (!valid.value) return
  const row = editing.value, value = name.value.trim()
  void write(row?.id || 'new', () => row ? api.patchMemoryTopic(row.id, { name: value, expected_version: row.version }) : api.createMemoryTopic(value), updateTopic, '主题已保存。')
}
function archive(row: api.MemoryTopic) {
  const archived = row.status === 'archived'
  void write(row.id, () => api.patchMemoryTopic(row.id, { status: archived ? 'active' : 'archived', expected_version: row.version }),
    result => { topics.data = mergeTopic(result) }, archived ? '主题已恢复。' : '主题已归档，条目保留，不再参与日常召回。')
}
function deleteTopic(row: api.MemoryTopic, target: HTMLElement) {
  if (row.item_count) return
  remember(target)
  confirm.value = { title: '删除空主题', text: `确认删除主题“${row.name}”？`, execute: () => write(row.id,
    () => api.deleteMemoryTopic(row.id, row.version), () => {
      topics.data = topics.data?.filter(entry => entry.id !== row.id)
      if (topic.value === row.id) topic.value = ''
      if (editing.value?.id === row.id) edit()
    }, '主题已删除。') }
}
async function resolve(row: api.MemoryConflict) {
  const revision = choices.value[row.id]
  if (!revision || busy.value) return
  await write(row.id, () => api.resolveMemoryConflict(row.id, revision, row.version), () => {
    conflicts.data = conflicts.data?.filter(entry => entry.id !== row.id)
    panel.value?.focus({ preventScroll: true })
  }, '已确认所选版本。')
  delete choices.value[row.id]
}
function act(row: api.MemoryItem, deleting: boolean) {
  const trigger = document.getElementById(`more-${row.id}`)
  more.value = ''; remember(trigger)
  if (deleting) {
    confirm.value = { title: '删除记忆', text: '删除后立即停止读取，正文将清理且不可恢复。确认删除这条记忆？', execute: () => remove(row) }
  } else {
    trigger?.focus()
    void write(row.id, () => api.toggleMemoryItem(row.id, !row.enabled, row.version), updated => {
      items.data = { items: rows.value.map(item => item.id === updated.id ? updated : item).filter(item => !status.value || item.status === status.value), next_offset: next.value }
      if (status.value && status.value !== updated.status) panel.value?.focus({ preventScroll: true })
    }, '条目状态已保存。')
  }
}
</script>

<template>
  <WorkbenchFrame page="memory" :business-modal-active="modal">
    <main v-if="alive" class="page memory-page">
      <header class="wb-head">
        <div><p class="wb-eyebrow">PERSONAL MEMORY</p><h1>个人记忆</h1><p class="wb-lead">查看和管理问源记住的个人偏好、事实与项目背景。</p></div>
        <div class="mem-switch mem-line">
          <strong>长期记忆</strong>
          <template v-if="settings.error"><span role="alert">{{ settings.error }}</span><button @click="settings.load()">重试</button></template>
          <template v-else-if="settings.data"><span>{{ busy === 'settings' ? '更新中…' : settings.data.enabled ? '已开启' : '已关闭' }}</span>
            <t-switch role="switch" tabindex="0" aria-label="长期记忆" :aria-checked="settings.data.enabled" :aria-disabled="!!busy"
              :value="settings.data.enabled" :disabled="!!busy" @keydown.space.prevent="switchMemory" @keydown.enter.prevent="switchMemory" @change="switchMemory" /></template>
          <span v-else role="status">正在读取…</span>
        </div>
      </header>
      <p v-if="settings.data && !settings.data.enabled" class="mem-hint">以下为已保存条目的状态，当前不会用于回答。</p>
      <section class="mem-stats" aria-label="记忆概览" :aria-busy="counts.loading">
        <div v-for="[key,label,unit,icon] in stats" :key="key"><AppIcon :name="icon" :size="20"/><span>{{ label }}<strong>{{ counts.data?.[key] ?? '—' }} <small>{{ unit }}</small></strong></span></div>
      </section>
      <p v-if="counts.error" role="alert">{{ counts.error }} <button @click="readCounts">重试统计</button></p>
      <div v-tab-motion="tab" class="wb-tabs" role="tablist" aria-label="个人记忆">
        <button v-for="([label,key],index) in tabs" :id="`memory-tab-${index}`" :key="key" role="tab" :aria-selected="tab === index" :tabindex="tab === index ? 0 : -1" :aria-controls="`memory-panel-${index}`" @keydown="tabKey($event,index)" @click="select(index)">{{ label }} <small>{{ counts.data?.[key] ?? '—' }}</small></button>
      </div>
      <p v-if="problem" role="alert">{{ problem }}</p><p v-if="notice" role="status" class="mem-hint">{{ notice }}</p>
      <section ref="panel" :id="`memory-panel-${tab}`" role="tabpanel" tabindex="-1" :aria-labelledby="`memory-tab-${tab}`">
        <p v-if="topics.error" role="alert">{{ topics.error }} <button @click="topics.load()">重试主题</button></p>
        <div v-show="tab === 0">
          <div class="mem-line mem-toolbar"><h2>{{ filtered ? '筛选结果' : '全部记忆' }}</h2>
            <SelectMenu v-model="topic" label="主题" :options="filters"/><SelectMenu v-model="status" label="状态" :options="states"/>
            <button v-if="filtered" @click="clearFilters">清除筛选</button>
            <button class="mem-action" :disabled="items.loading" @click="refresh"><AppIcon name="refresh" :size="16"/>{{ items.loading ? '刷新中' : '刷新' }}</button>
          </div>
          <p v-if="items.error" role="alert">{{ notice ? '已保存，列表更新失败' : items.error }} <button @click="readItems()">重试列表</button></p>
          <div v-if="!items.data && items.loading" class="wb-skeleton" role="status">正在读取记忆…</div>
          <div v-else-if="items.data && !rows.length" class="mem-row">
            <template v-if="filtered">没有符合条件的记忆。<button @click="clearFilters">清除筛选</button></template>
            <template v-else>暂无记忆。<router-link v-if="settings.data?.enabled" to="/chat">发起新对话</router-link><button v-else-if="settings.data" :disabled="!!busy" @click="switchMemory">开启长期记忆</button></template>
          </div>
          <TransitionGroup name="wb-row" :css="!items.loading && !busy" @leave="(_, done) => done()">
          <article v-for="row in rows" :key="row.id" class="mem-row">
            <div class="mem-line"><strong>{{ row.attribute_name || row.attribute_key }}</strong><span class="mem-pill" :class="row.status">{{ labels[row.status] }}</span><small>{{ row.topic?.name || '个人事实 · 全局' }}</small>
              <div v-if="row.status !== 'deleted'" class="mem-actions mem-line">
                <button @click="remember($event.currentTarget as HTMLElement); openDetail(row.id)">历史与来源</button>
                <div class="mem-more" @keydown.esc="more = ''; ($event.currentTarget as HTMLElement).querySelector('button')?.focus()" @focusout="!($event.currentTarget as HTMLElement).contains($event.relatedTarget as Node) && (more = '')">
                  <button :id="`more-${row.id}`" :aria-expanded="more === row.id" @click="more = more === row.id ? '' : row.id">更多 <AppIcon name="down" :size="14"/></button>
                  <div v-if="more === row.id"><button :disabled="!!busy" @click="act(row,false)">{{ row.enabled ? '停用' : '恢复' }}</button><button class="mem-danger" :disabled="!!busy" @click="act(row,true)">删除</button></div>
                </div>
              </div>
            </div>
            <p v-if="row.status !== 'deleted'" class="mem-value">{{ visibleText(row) }}</p>
          </article>
          </TransitionGroup>
          <button v-if="next !== null" class="mem-action" :disabled="items.loading" @click="readItems(true)">加载更多</button>
          <section v-if="jobs.size || failedJobs.size" class="mem-cleanup">
            <h2>最近删除的清理状态</h2>
            <p v-for="id in failedJobs" :key="id" role="alert">清理进度读取失败 <button @click="poll(id)">重新读取</button></p>
            <details v-for="[id,job] in jobs" :key="id" class="mem-row">
              <summary>{{ formatDate(job.created_at) }} · {{ cleanupLabels[job.status] || job.status }} <strong v-if="job.overdue">已超期</strong></summary>
              <p>清理截止：{{ formatDate(job.deadline_at) }}</p>
              <p v-for="step in job.components" :key="step.component">{{ cleanupLabels[step.component] || step.component }} · {{ cleanupLabels[step.status] || step.status }}</p>
              <button @click="poll(id)">刷新进度</button>
            </details>
          </section>
          <p class="mem-hint">仅本人可见。记忆用于补充对话上下文，不作为知识库引用证据。</p>
        </div>
        <div v-if="tab === 1">
          <form class="mem-line mem-toolbar" @submit.prevent="saveTopic">
            <label for="memory-topic">{{ editing ? '重命名' : '新建主题' }}</label>
            <input id="memory-topic" v-model="name" placeholder="主题名称，最多 80 个字符" :disabled="!!busy" required />
            <t-button type="submit" :disabled="!valid || !!busy">{{ editing ? '保存' : '新建主题' }}</t-button>
            <button v-if="editing" type="button" @click="edit()">取消</button>
          </form>
          <div v-if="!topics.data && topics.loading" role="status" class="wb-skeleton">正在读取主题…</div>
          <p v-else-if="topics.data && !topics.data.length">长期跟踪某个项目时，可以创建主题。</p>
          <article v-for="row in topics.data" :key="row.id" class="mem-row">
            <div class="mem-line"><strong>{{ row.name }}</strong><span class="mem-pill" :class="row.status">{{ row.status === 'active' ? '进行中' : '已归档' }}</span><small>{{ row.item_count }} 条记忆</small>
              <div class="mem-actions mem-line"><button :disabled="!!busy" @click="edit(row)">重命名</button><button :disabled="!!busy" @click="archive(row)">{{ row.status === 'active' ? '归档' : '恢复' }}</button>
                <button v-if="row.item_count === 0" class="mem-danger" :disabled="!!busy" @click="deleteTopic(row,$event.currentTarget as HTMLElement)">删除空主题</button></div>
            </div><p v-if="row.summary">{{ row.summary }}</p>
          </article>
        </div>
        <div v-if="tab === 2">
          <div class="mem-line mem-toolbar"><h2>待确认冲突</h2><button class="mem-action" :disabled="conflicts.loading" @click="readConflicts">刷新冲突</button></div>
          <p v-if="conflicts.error" role="alert">{{ conflicts.error }} <button @click="readConflicts">重试</button></p>
          <div v-if="!conflicts.data && conflicts.loading" role="status" class="wb-skeleton">正在读取冲突…</div>
          <p v-else-if="!conflicts.data?.length && !conflicts.error">没有待确认的冲突。</p>
          <p v-else-if="!counts.data && conflicts.data">已加载 {{ conflicts.data.length }} 项</p>
          <p v-else-if="counts.data && counts.data.pending_conflicts > 200">共 {{ counts.data.pending_conflicts }} 项，当前展示最近 200 项，处理后刷新可查看后续记录。</p>
          <article v-for="row in conflicts.data" :key="row.id" class="mem-row">
            <fieldset><legend>{{ row.attribute_name }} · {{ row.item.topic?.name || '个人事实 · 全局' }}</legend>
              <label v-for="version in row.revisions" :key="version.id" class="mem-line"><input v-model="choices[row.id]" :name="row.id" :value="version.id" type="radio" :disabled="!!busy || !version.text" />{{ version.text || '正文已脱敏' }} <small>{{ formatDate(version.recorded_at) }}</small></label>
            </fieldset>
            <t-button :disabled="!choices[row.id] || !!busy" @click="resolve(row)">确认所选版本</t-button>
          </article>
        </div>
      </section>
      <MemoryHistoryDrawer v-if="historyId" :row="detail.data" :error="detail.error" @retry="openDetail(historyId)" @close="closeDetail" />
      <ModalSurface v-if="confirm" overlay-class="wb-overlay mem-confirm" initial-focus=".mem-cancel" @close="close">
        <section role="dialog" aria-modal="true" :aria-label="confirm.title"><h2>{{ confirm.title }}</h2><p>{{ confirm.text }}</p>
          <div class="mem-line"><button class="mem-action mem-cancel" :disabled="!!busy" @click="close">取消</button><button class="mem-action mem-danger" :disabled="!!busy" @click="accept">{{ busy ? '处理中…' : confirm.title }}</button></div>
        </section>
      </ModalSurface>
    </main>
  </WorkbenchFrame>
</template>
