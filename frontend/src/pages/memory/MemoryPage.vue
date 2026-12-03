<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import WorkspaceShell from '../../components/shared/WorkspaceShell.vue'
import AppIcon from '../../components/shared/AppIcon.vue'
import { ApiError } from '../../api/client'
import {
  createMemoryTopic, deleteMemoryItem, deleteMemoryTopic, getMemoryDeletion, getMemoryItem,
  getMemorySettings, listMemoryConflicts, listMemoryItems, listMemoryTopics, patchMemorySettings,
  patchMemoryTopic, resolveMemoryConflict, toggleMemoryItem,
  type MemoryConflict, type MemoryDeletion, type MemoryItem, type MemorySettings, type MemoryTopic,
} from '../../api/memory'

const router = useRouter()
const settings = ref<MemorySettings | null>(null)
const topics = ref<MemoryTopic[]>([])
const items = ref<MemoryItem[]>([])
const conflicts = ref<MemoryConflict[]>([])
const details = ref(new Map<string, MemoryItem>())
const deletions = ref(new Map<string, MemoryDeletion>())
const deletedItems = ref(new Map<string, MemoryItem>())
const expanded = ref(new Set<string>())
const loading = ref(true), busy = ref(''), error = ref(''), notice = ref('')
const topicFilter = ref(''), statusFilter = ref('')
const creating = ref(false), newTopicName = ref(''), createError = ref('')
const editingTopic = ref(''), editingName = ref(''), topicError = ref('')
const deletingTopic = ref(''), deletingItem = ref('')
const resolving = ref(''), resolution = ref<Record<string, string>>({})
let disposed = false, seq = 0, pollTimer: ReturnType<typeof setTimeout> | undefined

const statusLabels: Record<string, string> = {
  active: '生效中', disabled: '已停用', conflict: '待确认冲突', deleted: '已删除',
  expired: '已过期', invalidated: '来源已撤销',
}
const attrName = (item: MemoryItem) => item.attribute_name || item.attribute_key
const valueText = (item: MemoryItem) => {
  const value = item.current_revision?.text
  if (value) return value
  const body = item.current_revision?.value
  if (!body) return '正文已删除或不可用'
  if (Array.isArray(body.values)) return (body.values as unknown[]).map(String).join('、')
  for (const key of ['text', 'summary', 'method', 'rule']) {
    if (typeof body[key] === 'string' && body[key]) return String(body[key])
  }
  return Object.values(body).map(value => typeof value === 'string' ? value : '').filter(Boolean).join('；') || '—'
}
const topicName = (item: MemoryItem) => item.topic?.name || '个人事实（全局）'
const canDeleteTopic = (topic: MemoryTopic) => topic.item_count === 0 && topic.status !== 'deleted'
const activeCount = computed(() => items.value.filter(item => item.status === 'active').length)
const cleanupRows = computed(() => [...deletions.value.entries()]
  .filter(([itemId]) => !items.value.some(item => item.id === itemId))
  .map(([itemId, deletion]) => ({ itemId, deletion, item: deletedItems.value.get(itemId) || null })))

function messageOf(cause: unknown, fallback: string) {
  return cause instanceof ApiError ? cause.message : cause instanceof Error ? cause.message : fallback
}
async function hydrateDeletions(rows: MemoryItem[]) {
  const deleted = rows.filter(item => item.status === 'deleted' && item.deletion_id)
  const values = await Promise.all(deleted.map(async item => ({
    item, deletion: await getMemoryDeletion(item.deletion_id!),
  })).map(promise => promise.catch(() => null)))
  for (const entry of values) {
    if (!entry) continue
    deletedItems.value.set(entry.item.id, entry.item)
    deletions.value.set(entry.item.id, entry.deletion)
  }
}
async function loadAll() {
  const version = ++seq
  loading.value = true; error.value = ''
  try {
    const [setting, topicRows, conflictRows] = await Promise.all([
      getMemorySettings(), listMemoryTopics(), listMemoryConflicts('pending'),
    ])
    if (version !== seq || disposed) return
    settings.value = setting; topics.value = topicRows; conflicts.value = conflictRows
    const page = await listMemoryItems({ topicId: topicFilter.value || undefined, status: statusFilter.value || undefined })
    if (version !== seq || disposed) return
    items.value = page.items
    await hydrateDeletions(page.items)
  } catch (cause) {
    if (version === seq && !disposed) error.value = messageOf(cause, '读取个人记忆失败，请重试。')
  } finally {
    if (version === seq) loading.value = false
  }
}
async function loadItems() {
  const version = ++seq
  busy.value = 'items'; error.value = ''
  try {
    const page = await listMemoryItems({ topicId: topicFilter.value || undefined, status: statusFilter.value || undefined })
    if (version !== seq) return
    items.value = page.items
    await hydrateDeletions(page.items)
  } catch (cause) {
    if (version === seq) error.value = messageOf(cause, '读取记忆条目失败。')
  } finally { if (version === seq) busy.value = '' }
}
async function toggleMemory() {
  if (!settings.value || busy.value) return
  const target = !settings.value.enabled
  busy.value = 'settings'; error.value = ''
  try {
    settings.value = await patchMemorySettings(target, settings.value.consent_generation)
    notice.value = target ? '个人长期记忆已开启。新的明确陈述会在后台整理。' : '个人长期记忆已关闭；后台整理会被取消，后续回答不再使用记忆。'
    await loadAll()
  } catch (cause) {
    error.value = messageOf(cause, '更新记忆开关失败。')
    await loadAll()
  } finally { busy.value = '' }
}
async function addTopic() {
  const name = newTopicName.value.trim()
  if (!name || creating.value) return
  creating.value = true; createError.value = ''
  try {
    await createMemoryTopic(name)
    newTopicName.value = ''; notice.value = '记忆主题已创建。'
    await loadAll()
  } catch (cause) { createError.value = messageOf(cause, '创建主题失败。') }
  finally { creating.value = false }
}
function beginRename(topic: MemoryTopic) { editingTopic.value = topic.id; editingName.value = topic.name; topicError.value = '' }
async function saveRename(topic: MemoryTopic) {
  const name = editingName.value.trim()
  if (!name || busy.value) return
  busy.value = 'topic-' + topic.id; topicError.value = ''
  try {
    await patchMemoryTopic(topic.id, { name, expected_version: topic.version })
    editingTopic.value = ''; notice.value = '主题名称已更新；稳定 ID 和已有记忆未被移动。'
    await loadAll()
  } catch (cause) { topicError.value = messageOf(cause, '重命名失败，请刷新后重试。') }
  finally { busy.value = '' }
}
async function setTopicStatus(topic: MemoryTopic, status: 'active' | 'archived') {
  if (busy.value) return
  busy.value = 'topic-' + topic.id; topicError.value = ''
  try {
    await patchMemoryTopic(topic.id, { status, expected_version: topic.version })
    notice.value = status === 'archived' ? '主题已归档：日常回答不再召回，明确查阅历史时仍可读取。' : '主题已恢复，重新参与日常召回。'
    await loadAll()
  } catch (cause) { topicError.value = messageOf(cause, '更新主题状态失败。') }
  finally { busy.value = '' }
}
async function removeTopic(topic: MemoryTopic) {
  if (busy.value || !canDeleteTopic(topic)) return
  busy.value = 'delete-topic-' + topic.id; topicError.value = ''
  try {
    await deleteMemoryTopic(topic.id, topic.version)
    deletingTopic.value = ''; notice.value = '空主题已删除。'
    await loadAll()
  } catch (cause) { topicError.value = messageOf(cause, '删除主题失败。') }
  finally { busy.value = '' }
}
async function toggleItem(item: MemoryItem) {
  if (busy.value) return
  busy.value = 'item-' + item.id; error.value = ''
  try {
    const updated = await toggleMemoryItem(item.id, !item.enabled, item.version)
    replaceItem(updated); notice.value = updated.enabled ? '记忆已重新启用。' : '记忆已停用，后续回答不再召回；正文仍保留在管理页。'
  } catch (cause) { error.value = messageOf(cause, '更新记忆失败，请刷新后重试。') }
  finally { busy.value = '' }
}
async function removeItem(item: MemoryItem) {
  if (busy.value) return
  busy.value = 'delete-item-' + item.id; error.value = ''
  try {
    const deletion = await deleteMemoryItem(item.id, item.version)
    deletedItems.value.set(item.id, item)
    deletions.value.set(item.id, deletion); deletingItem.value = ''
    notice.value = '记忆已停止读取；正文清理正在执行，完成后会在此显示各组件状态。'
    await loadItems(); pollDeletion(item.id, deletion.id, 0)
  } catch (cause) { error.value = messageOf(cause, '删除记忆失败，请刷新后重试。') }
  finally { busy.value = '' }
}
function replaceItem(updated: MemoryItem) {
  const index = items.value.findIndex(item => item.id === updated.id)
  if (index >= 0) items.value[index] = updated
  if (details.value.has(updated.id)) details.value.set(updated.id, updated)
}
async function pollDeletion(itemId: string, deletionId: string, attempt: number) {
  if (disposed || attempt > 30) return
  try {
    const value = await getMemoryDeletion(deletionId)
    if (disposed) return
    deletions.value.set(itemId, value)
    if (value.status === 'pending') pollTimer = setTimeout(() => void pollDeletion(itemId, deletionId, attempt + 1), 1000)
  } catch { /* Management stays usable; the deletion can be refreshed on reload. */ }
}
async function expand(item: MemoryItem) {
  if (expanded.value.has(item.id)) { expanded.value.delete(item.id); return }
  expanded.value.add(item.id)
  if (details.value.has(item.id)) return
  try {
    const detail = await getMemoryItem(item.id)
    if (!disposed) details.value.set(item.id, detail)
  } catch (cause) { if (!disposed) error.value = messageOf(cause, '读取记忆历史失败。') }
}
async function resolve(conflict: MemoryConflict) {
  const revisionId = resolution.value[conflict.id]
  if (!revisionId || resolving.value) return
  resolving.value = conflict.id; error.value = ''
  try {
    await resolveMemoryConflict(conflict.id, revisionId, conflict.version)
    notice.value = '冲突已处理；所选版本成为当前事实。'
    await loadAll()
  } catch (cause) { error.value = messageOf(cause, '处理冲突失败，请刷新后重试。') }
  finally { resolving.value = '' }
}
function navigate(page: string) {
  void router.push(page === 'new-chat' ? '/chat' : page === 'models' ? '/services' : page === 'tasks' ? '/tasks' : '/')
}
onMounted(() => void loadAll())
onBeforeUnmount(() => {
  disposed = true; seq++
  if (pollTimer) clearTimeout(pollTimer)
})
</script>

<template>
  <WorkspaceShell page="memory" live ui2 @navigate="navigate">
    <main class="page memory-page">
      <header class="sc-page-head">
        <div class="sc-page-head-copy">
          <p class="sc-eyebrow">PERSONAL MEMORY</p>
          <h1>个人记忆</h1>
          <p class="sc-lead">按你的账号私有保存、可在跨会话中使用；只在你明确开启后整理。记忆是上下文，不是知识库证据，也不会扩大资料范围。</p>
        </div>
        <button v-if="settings" type="button" class="sc-action sc-primary memory-switch" :disabled="busy === 'settings' || loading" :aria-pressed="settings.enabled" @click="toggleMemory">
          {{ busy === 'settings' ? '正在更新…' : settings.enabled ? '关闭长期记忆' : '开启长期记忆' }}
        </button>
      </header>

      <div v-if="error" class="sc-alert" role="alert"><AppIcon name="warning" :size="18"/><div><p>{{ error }}</p><button type="button" class="sc-inline-action" @click="loadAll">重新读取</button></div></div>
      <p v-if="notice" class="sc-notice" role="status">{{ notice }}</p>
      <p v-if="loading" class="sc-loading" role="status">正在读取个人记忆…</p>

      <template v-if="!loading && settings">
        <section class="memory-status-card" aria-labelledby="memory-status-title">
          <div>
            <h2 id="memory-status-title">{{ settings.enabled ? '长期记忆已开启' : '长期记忆未开启' }}</h2>
            <p v-if="settings.enabled">记忆按对话内容自动整理。可在此管理记忆条目和主题，自动整理失败不会影响聊天。</p>
            <p v-else>未开启时不会保存新的个人记忆，也不会在回答中使用历史记忆。你可以随时重新开启。</p>
          </div>
          <dl class="memory-stats"><div><dt>生效条目</dt><dd>{{ activeCount }}</dd></div><div><dt>主题</dt><dd>{{ topics.filter(t => t.status === 'active').length }}</dd></div><div><dt>待处理冲突</dt><dd>{{ conflicts.length }}</dd></div></dl>
        </section>

        <section class="memory-section" aria-labelledby="memory-topics-title">
          <div class="sc-list-head"><div><h2 id="memory-topics-title">记忆主题</h2><p>主题是长期项目的可选范围，不会把整段对话强行归入；归档与删除不同。</p></div></div>
          <form class="memory-inline-form" @submit.prevent="addTopic">
            <label for="new-memory-topic">新建主题</label>
            <input id="new-memory-topic" v-model="newTopicName" maxlength="80" placeholder="例如：秋季新品项目" :disabled="creating"/>
            <button type="submit" class="sc-action sc-primary" :disabled="creating || !newTopicName.trim()">{{ creating ? '创建中…' : '创建' }}</button>
          </form>
          <p v-if="createError" class="sc-alert" role="alert">{{ createError }}</p>
          <div v-if="!topics.length" class="sc-empty"><AppIcon name="spark" :size="28"/><h3>还没有记忆主题</h3><p>可以先留空；只有明确要长期跟踪的项目才需要建立主题。</p></div>
          <ul v-else class="memory-topic-list">
            <li v-for="topic in topics" :key="topic.id" class="memory-topic-row">
              <div class="memory-topic-main">
                <template v-if="editingTopic === topic.id">
                  <label :for="`rename-${topic.id}`" class="visually-hidden">主题名称</label>
                  <input :id="`rename-${topic.id}`" v-model="editingName" maxlength="80" @keyup.enter="saveRename(topic)"/>
                  <button type="button" class="text-button" :disabled="!!busy" @click="saveRename(topic)">保存</button>
                  <button type="button" class="text-button" @click="editingTopic = ''">取消</button>
                </template>
                <template v-else>
                  <strong>{{ topic.name }}</strong><span class="sc-pill sc-pill-small" :class="topic.status === 'active' ? 'good' : 'neutral'">{{ topic.status === 'active' ? '进行中' : '已归档' }}</span>
                  <small>{{ topic.item_count }} 条记忆</small>
                </template>
              </div>
              <p v-if="topic.summary" class="memory-topic-summary">{{ topic.summary }}</p>
              <div class="memory-row-actions">
                <button type="button" class="text-button" @click="beginRename(topic)">重命名</button>
                <button v-if="topic.status === 'active'" type="button" class="text-button" :disabled="!!busy" @click="setTopicStatus(topic, 'archived')">归档</button>
                <button v-else type="button" class="text-button" :disabled="!!busy" @click="setTopicStatus(topic, 'active')">恢复</button>
                <template v-if="deletingTopic === topic.id">
                  <span role="alert">删除空主题后不可恢复。确认？</span>
                  <button type="button" class="text-button danger" :disabled="!!busy" @click="removeTopic(topic)">确认删除</button>
                  <button type="button" class="text-button" @click="deletingTopic = ''">取消</button>
                </template>
                <button v-else type="button" class="text-button danger" :disabled="!canDeleteTopic(topic)" :title="canDeleteTopic(topic) ? '删除空主题' : '主题仍有记忆；请先逐条删除或改为归档'" @click="deletingTopic = topic.id">删除</button>
              </div>
            </li>
          </ul>
          <p v-if="topicError" class="sc-alert" role="alert">{{ topicError }}</p>
        </section>

        <section class="memory-section" aria-labelledby="memory-items-title">
          <div class="sc-list-head"><div><h2 id="memory-items-title">记忆条目</h2><p>当前值来自权威记忆库；历史版本、来源和删除清理状态可逐条查看。</p></div></div>
          <div class="memory-filters">
            <label>主题<select v-model="topicFilter" @change="loadItems"><option value="">全部</option><option v-for="topic in topics" :key="topic.id" :value="topic.id">{{ topic.name }}</option></select></label>
            <label>状态<select v-model="statusFilter" @change="loadItems"><option value="">全部</option><option value="active">生效中</option><option value="disabled">已停用</option><option value="conflict">待确认冲突</option><option value="deleted">已删除</option></select></label>
          </div>
          <div v-if="busy === 'items'" class="sc-loading" role="status">正在读取记忆条目…</div>
          <div v-else-if="!items.length" class="sc-empty"><AppIcon name="list" :size="28"/><h3>没有符合条件的记忆</h3><p>开启后，在对话中明确说“请记住……”会生成一条独立保存回执。</p></div>
          <ul v-else class="memory-item-list">
            <li v-for="item in items" :key="item.id" class="memory-item-row">
              <div class="memory-item-head">
                <div><strong>{{ attrName(item) }}</strong><span class="sc-pill sc-pill-small" :class="item.status === 'active' ? 'good' : item.status === 'conflict' ? 'warning' : 'neutral'">{{ statusLabels[item.status] || item.status }}</span><small>{{ topicName(item) }}</small></div>
                <div class="memory-row-actions">
                  <button type="button" class="text-button" :aria-expanded="expanded.has(item.id)" @click="expand(item)">{{ expanded.has(item.id) ? '收起历史' : '历史与来源' }}</button>
                  <button v-if="item.status !== 'deleted'" type="button" class="text-button" :disabled="!!busy" @click="toggleItem(item)">{{ item.enabled ? '停用' : '启用' }}</button>
                  <template v-if="deletingItem === item.id">
                    <span role="alert">删除后正文将清理且不可恢复；同一旧消息不会让它复活。确认？</span>
                    <button type="button" class="text-button danger" :disabled="!!busy" @click="removeItem(item)">确认删除</button>
                    <button type="button" class="text-button" @click="deletingItem = ''">取消</button>
                  </template>
                  <button v-else-if="item.status !== 'deleted'" type="button" class="text-button danger" @click="deletingItem = item.id">删除</button>
                </div>
              </div>
              <p class="memory-value">{{ valueText(item) }}</p>
              <p v-if="item.status === 'conflict'" class="memory-warning">该条目存在未决冲突，当前事实暂不参与回答；请到下方冲突区处理。</p>
              <div v-if="expanded.has(item.id)" class="memory-history">
                <template v-if="details.get(item.id)">
                  <div v-for="revision in details.get(item.id)!.revisions" :key="revision.id" class="memory-revision">
                    <strong>第 {{ revision.revision_no }} 版 · {{ revision.status === 'current' ? '当前' : revision.status === 'superseded' ? '已被取代' : revision.status }}</strong>
                    <p>{{ revision.redacted || !revision.text ? '正文已删除或不可用。' : revision.text }}</p>
                    <small>记录于 {{ new Date(revision.recorded_at).toLocaleString('zh-CN') }}</small>
                    <ul v-if="revision.sources.length" class="memory-sources"><li v-for="source in revision.sources" :key="source.source_id">{{ source.quote || '来源正文已撤销或已删除，仅保留非正文记录。' }}</li></ul>
                  </div>
                </template>
                <p v-else class="sc-loading">正在读取历史…</p>
              </div>
              <div v-if="deletions.get(item.id)" class="memory-cleanup" role="status">
                <strong>删除清理：{{ deletions.get(item.id)!.status === 'completed' ? '已完成' : deletions.get(item.id)!.status === 'failed' ? '未完成' : '执行中' }}</strong>
                <span>截止 {{ new Date(deletions.get(item.id)!.deadline_at).toLocaleString('zh-CN') }}</span>
                <span v-if="deletions.get(item.id)!.overdue" class="memory-overdue" role="alert">已超过截止时间，清理尚未完成，可稍后刷新或重试。</span>
                <ul><li v-for="component in deletions.get(item.id)!.components" :key="component.component">{{ component.component }} · {{ component.status }}{{ component.error_code ? ' · ' + component.error_code : '' }}</li></ul>
              </div>
            </li>
          </ul>
        </section>

        <section v-if="cleanupRows.length" class="memory-section" aria-labelledby="memory-cleanup-title">
          <div class="sc-list-head"><div><h2 id="memory-cleanup-title">最近删除的清理状态</h2><p>正文已停止读取；每个组件完成清理后才计为完成，截止时间不会被重置。</p></div></div>
          <ul class="memory-item-list">
            <li v-for="row in cleanupRows" :key="row.itemId" class="memory-item-row">
              <div class="memory-item-head">
                <div><strong>{{ row.item ? attrName(row.item) : '已删除条目' }}</strong><span class="sc-pill sc-pill-small neutral">已删除</span><small>{{ row.item ? topicName(row.item) : '个人记忆' }}</small></div>
              </div>
              <div class="memory-cleanup" role="status">
                <strong>删除清理：{{ row.deletion.status === 'completed' ? '已完成' : row.deletion.status === 'failed' ? '未完成' : '执行中' }}</strong>
                <span>截止 {{ new Date(row.deletion.deadline_at).toLocaleString('zh-CN') }}</span>
                <span v-if="row.deletion.overdue" class="memory-overdue" role="alert">已超过截止时间，清理尚未完成，可稍后刷新或重试。</span>
                <ul><li v-for="component in row.deletion.components" :key="component.component">{{ component.component }} · {{ component.status }}{{ component.error_code ? ' · ' + component.error_code : '' }}</li></ul>
              </div>
            </li>
          </ul>
        </section>

        <section class="memory-section" aria-labelledby="memory-conflicts-title">
          <div class="sc-list-head"><div><h2 id="memory-conflicts-title">待确认冲突</h2><p>服务端不会静默覆盖；选择一个版本后它才成为当前事实。</p></div></div>
          <div v-if="!conflicts.length" class="sc-empty"><AppIcon name="check" :size="26"/><h3>没有待处理冲突</h3><p>新的矛盾陈述会出现在这里，而不是自动改写当前值。</p></div>
          <ul v-else class="memory-conflict-list">
            <li v-for="conflict in conflicts" :key="conflict.id" class="memory-conflict-row">
              <div class="memory-item-head"><strong>{{ conflict.attribute_name }}</strong><small>{{ topicName(conflict.item) }}</small></div>
              <fieldset><legend>选择要保留的版本</legend>
                <label v-for="revision in conflict.revisions" :key="revision.id" class="memory-revision-choice">
                  <input type="radio" :name="`conflict-${conflict.id}`" :value="revision.id" v-model="resolution[conflict.id]"/>
                  <span>第 {{ revision.revision_no }} 版：{{ revision.text || '正文不可用' }}</span>
                </label>
              </fieldset>
              <button type="button" class="sc-action sc-primary" :disabled="!resolution[conflict.id] || resolving === conflict.id" @click="resolve(conflict)">{{ resolving === conflict.id ? '处理中…' : '确认所选版本' }}</button>
            </li>
          </ul>
        </section>
      </template>
    </main>
  </WorkspaceShell>
</template>

<style scoped>
.memory-page{max-width:1120px;margin:0 auto;padding:28px 28px 72px}.memory-switch{min-width:132px}.memory-status-card{display:flex;gap:24px;align-items:flex-start;justify-content:space-between;margin:18px 0;padding:20px 22px;border:1px solid #dbeadf;border-radius:12px;background:linear-gradient(135deg,#f7fcf7,#eef7f0)}.memory-status-card h2{margin:0 0 6px;font-size:18px;color:#234d36}.memory-status-card p{margin:0;color:#526e5b;line-height:1.7}.memory-stats{display:flex;gap:22px;margin:0}.memory-stats div{text-align:right}.memory-stats dt{font-size:12px;color:#6b8374}.memory-stats dd{margin:2px 0 0;font-size:22px;font-weight:700;color:#24543a}.memory-section{margin-top:30px}.memory-inline-form{display:flex;gap:10px;align-items:center;flex-wrap:wrap;margin:12px 0}.memory-inline-form input,.memory-topic-row input,.memory-filters select{padding:8px 10px;border:1px solid #d5e4da;border-radius:7px;background:#fff;font:inherit;color:#335844}.memory-inline-form input{min-width:260px;flex:1;max-width:420px}.memory-topic-list,.memory-item-list,.memory-conflict-list{list-style:none;margin:0;padding:0;display:grid;gap:10px}.memory-topic-row,.memory-item-row,.memory-conflict-row{padding:14px 16px;border:1px solid #e0ece4;border-radius:10px;background:#fff}.memory-topic-main,.memory-item-head{display:flex;gap:10px;align-items:center;flex-wrap:wrap;justify-content:space-between}.memory-topic-main>div,.memory-item-head>div{display:flex;gap:8px;align-items:center;flex-wrap:wrap}.memory-topic-main strong,.memory-item-head strong{color:#234d36}.memory-topic-main small,.memory-item-head small{color:#6b8374}.memory-row-actions{display:flex;gap:10px;align-items:center;flex-wrap:wrap}.memory-row-actions .danger{color:#a33d2d}.memory-topic-summary{margin:8px 0 0;color:#526e5b;font-size:13px;line-height:1.65}.memory-filters{display:flex;gap:18px;flex-wrap:wrap;margin:10px 0 14px;font-size:13px;color:#526e5b}.memory-filters label{display:flex;gap:6px;align-items:center}.memory-item-row .memory-value{margin:8px 0 0;color:#355845;line-height:1.7;white-space:pre-wrap;overflow-wrap:anywhere}.memory-warning{margin:8px 0 0;padding:7px 10px;border-radius:6px;background:#fff7e8;color:#7a5a1c;font-size:13px}.memory-history{margin-top:10px;padding-top:10px;border-top:1px dashed #dbe8df}.memory-revision{padding:8px 0;border-bottom:1px dashed #eef3ef}.memory-revision:last-child{border-bottom:0}.memory-revision p{margin:4px 0;color:#456b52;white-space:pre-wrap;overflow-wrap:anywhere}.memory-revision small,.memory-cleanup span{color:#6b8374}.memory-sources{margin:6px 0 0;padding-left:18px;color:#526e5b;font-size:12px}.memory-cleanup{margin-top:10px;padding:8px 10px;border-radius:6px;background:#f6f9f6;font-size:12px;color:#526e5b}.memory-cleanup ul{margin:5px 0 0;padding-left:18px}.memory-cleanup .memory-overdue{color:#a33d2d;font-weight:600}.memory-conflict-row fieldset{border:0;margin:8px 0;padding:0;display:grid;gap:7px}.memory-conflict-row legend{font-size:13px;color:#526e5b;margin-bottom:5px}.memory-revision-choice{display:flex;gap:8px;align-items:flex-start;color:#355845;line-height:1.6}.memory-conflict-row .sc-action{margin-top:6px}.memory-section .sc-empty{padding:26px 20px}@media(max-width:720px){.memory-page{padding:18px 16px 56px}.memory-status-card{flex-direction:column}.memory-stats{width:100%;justify-content:space-between}.memory-stats div{text-align:left}.memory-topic-main,.memory-item-head{align-items:flex-start;flex-direction:column}.memory-row-actions{width:100%}.memory-inline-form input{min-width:0;width:100%}}@media(min-resolution:2dppx){.memory-page{font-size:14px}}
</style>
