<script setup lang="ts">
import { computed, onMounted, onUnmounted, ref } from 'vue'
import { getDocumentIndexStatus, type DocumentIndexStatus } from '../../api/indexing'
import { taskDetail, taskLabels, type ProcessingTask } from '../../api/documents'
const props = defineProps<{ documentId: string; task: ProcessingTask; compact?: boolean }>()
const state = ref<DocumentIndexStatus>(), error = ref('')
const pendingReview = computed(() => state.value?.pending_review ?? Math.max(0, (state.value?.total ?? 0) - (state.value?.confirmed ?? 0)))
const display = computed(() => {
  if (props.task.status !== 'awaiting_review') return { label: taskLabels[props.task.status], tone: props.task.status === 'failed' ? 'danger' : 'amber', detail: taskDetail(props.task) }
  if (error.value) return { label: '状态读取失败', tone: 'amber', detail: '暂时无法确认审核与索引状态，后台会自动重试。' }
  const current = state.value
  if (!current) return { label: '读取审核状态', tone: 'neutral', detail: '正在读取当前分块的审核与索引状态。' }
  if (!current.total) return { label: '无可审核分块', tone: 'neutral', detail: '当前草稿没有可审核的子分块，请查看解析结果。' }
  if (pendingReview.value) return { label: pendingReview.value === current.total ? '草稿待审核' : '部分待审核', tone: 'amber', detail: `待审核 ${pendingReview.value}/${current.total} 个分块；已生效的旧修订仍可独立用于检索。` }
  if (current.failed) return { label: '索引存在失败', tone: 'danger', detail: `${current.failed} 个分块索引失败，请在分块详情中查看原因并重试。` }
  if (current.ready === current.total) return current.searchable
    ? { label: '可检索', tone: 'good', detail: '分块审核与索引已完成，已启用的就绪分块可用于问答。' }
    : { label: '索引已就绪', tone: 'good', detail: '分块审核与索引已完成，当前没有可检索分块，请检查启用状态。' }
  return current.ready
    ? { label: '索引中', tone: 'blue', detail: '分块已全部审核，剩余索引正在处理；已就绪的启用分块可用于问答。' }
    : { label: '已审核 · 待索引', tone: 'blue', detail: '分块已全部审核，等待索引就绪；可在分块详情中查看进度与配置要求。' }
})
let timer: ReturnType<typeof setInterval> | undefined, alive = true, pending = false
async function load() {
  if (pending) return
  pending = true
  try { const result = await getDocumentIndexStatus(props.documentId); if (alive) { state.value = result; error.value = '' } }
  catch { if (alive) error.value = '索引状态读取失败' }
  finally { pending = false }
}
onMounted(() => { void load(); timer = setInterval(() => { if (!document.hidden) void load() }, 5000) })
onUnmounted(() => { alive = false; if (timer) clearInterval(timer) })
</script>
<template>
  <div class="index-summary" :class="{ compact }">
  <span class="status-pill" :class="display.tone"><i />{{ display.label }}</span>
  <small v-if="!compact" class="table-secondary">{{ display.detail }}</small>
  <small class="table-secondary" v-if="state && !error"><template v-if="!compact">{{ state.status === 'ready' ? '索引全部就绪' : state.ready ? '索引部分完成' : state.failed ? '索引存在失败' : '索引待处理' }} · </template>就绪 {{ state.ready }}/{{ state.total }} · 可检索 {{ state.searchable }}<span v-if="pendingReview"> · 待审核 {{ pendingReview }}</span><span v-if="state.failed"> · 失败 {{ state.failed }}</span><span v-if="state.pending"> · 待索引 {{ state.pending }}</span></small>
  <details v-if="compact" class="index-explanation"><summary>状态说明</summary><p>{{ display.detail }}</p></details>
  <small v-if="error && !compact" class="table-secondary">{{ error }}</small>
  </div>
</template>

<style scoped>
.compact { display:flex; align-items:center; flex-wrap:wrap; gap:4px 12px; font-size:12px; }
.compact > .table-secondary { display:inline; margin:0; color:var(--muted); font-size:12px; }
.index-explanation { color:var(--muted); }
.index-explanation summary { cursor:pointer; }
.index-explanation p { max-width:55ch; margin:8px 0 0; line-height:1.6; }
.index-explanation[open] { flex-basis:100%; }
.index-explanation summary:focus-visible { outline:2px solid var(--green); outline-offset:3px; }
</style>
