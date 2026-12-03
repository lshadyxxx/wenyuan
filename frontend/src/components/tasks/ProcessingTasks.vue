<script setup lang="ts">
import { computed, nextTick, onMounted, onUnmounted, ref, watch } from 'vue'
import AppIcon from '../shared/AppIcon.vue'
import TaskTimeline from './TaskTimeline.vue'
import DraftPreview from '../review/DraftPreview.vue'
import { useRoute, useRouter } from 'vue-router'
import { listKnowledgeBases, type KnowledgeBase } from '../../api/knowledgeBases'
import { canContinue, canRecoverUpload, recoverUpload, canRetry, resumeParsing, formatTime, listTasks, taskDetail, taskLabels, taskTiming, taskDocumentParsers, formatLabel, parserLabel, type DocumentItem, type ProcessingTask } from '../../api/documents'

const props = withDefaults(defineProps<{ knowledgeBaseId?: string; knowledgeBaseName?: string }>(), { knowledgeBaseId: '', knowledgeBaseName: '' })
defineEmits<{ upload: []; openKnowledgeBase: [id: string] }>()
const items = ref<ProcessingTask[]>([]), kbs = ref<KnowledgeBase[]>([]), filter = ref(''), listError = ref(''), actionError = ref(''), loading = ref(true), initialized = ref(false)
const scope = computed(() => props.knowledgeBaseId || filter.value)
const actionId = ref(''), parserError = ref('')
const parsers = ref<Record<string, DocumentItem['parser']>>({})
const parserFingerprints = new Map<string, string | null>()
const route = useRoute(), router = useRouter()
const detailId = ref(typeof route.query.task === 'string' ? route.query.task : ''), previewId = ref('')
const detailPanel = ref<HTMLElement>()
let detailOpener: HTMLElement | null = null
let draftOpener: HTMLElement | null = null
let draftContext: { taskId: string; documentId: string } | null = null

function showDetails(id: string) {
  detailId.value = id
  void router.replace({ query: { ...route.query, task: id || undefined } })
}
watch(() => route.query.task, value => { const next = typeof value === 'string' ? value : ''; if (next !== detailId.value) detailId.value = next })
const total = ref(0), offset = ref(0)
let timer: ReturnType<typeof setInterval> | undefined, generation = 0, loadingCount = 0
function kbName(id: string) { return kbs.value.find(kb => kb.id === id)?.name || '打开知识库' }
function noText(task: ProcessingTask) { return task.error_code === 'no_text_content' }
function statusTone(status: ProcessingTask['status']) {
  if (status === 'failed') return 'danger'
  if (status === 'awaiting_review') return 'good'
  if (status === 'running' || status === 'waiting_parser') return 'blue'
  if (status === 'queued') return 'neutral'
  return 'amber'
}
function displayFormat(task: ProcessingTask) { return !task.format || task.format === 'pdf' ? 'PDF' : formatLabel(task.format) }
function displayParser(task: ProcessingTask) {
  if (!task.format || task.format === 'pdf') return ''
  if (task.document_id in parsers.value) return parserLabel(parsers.value[task.document_id]!)
  return parserError.value ? '引擎读取失败' : '正在读取实际引擎…'
}
function pageSummary(task: ProcessingTask) {
  if (task.format && task.format !== 'pdf') return '—'
  return `原文 ${task.source_page_count ?? '—'} 页 · 已解析 ${task.parsed_pages ?? '—'} 页`
}
function focusable(element: HTMLElement | null | undefined): element is HTMLElement {
  return !!element && element.isConnected && element.getClientRects().length > 0
    && getComputedStyle(element).visibility !== 'hidden' && !element.matches(':disabled')
    && !element.closest('[inert], [aria-hidden="true"]')
}
function focusLost() {
  const active = document.activeElement
  return !active || active === document.body || active === document.documentElement || !active.isConnected
}
function takeFocus(target: HTMLElement | null | undefined) {
  if (!focusable(target)) return
  const rect = target.getBoundingClientRect()
  const viewport = window.visualViewport
  const left = viewport?.offsetLeft ?? 0
  const top = viewport?.offsetTop ?? 0
  const inView = rect.left >= left && rect.top >= top
    && rect.right <= left + (viewport?.width ?? document.documentElement.clientWidth)
    && rect.bottom <= top + (viewport?.height ?? document.documentElement.clientHeight)
  target.focus({ preventScroll: inView })
}
function focusListFallback() {
  if (focusLost() && !props.knowledgeBaseId) takeFocus(document.querySelector<HTMLElement>('#task-kb'))
  if (focusLost()) takeFocus(document.querySelector<HTMLElement>('[aria-label="刷新文档处理记录"]'))
  if (focusLost()) takeFocus(document.querySelector<HTMLElement>('.import-primary-action'))
  if (focusLost()) takeFocus(document.querySelector<HTMLElement>('.processing-wayfinding .back-link'))
}
function taskOpenerFor(taskId: string) {
  return detailOpener?.getAttribute('data-task-detail-toggle') === taskId ? detailOpener : null
}
function draftOpenerFor(context: { taskId: string; documentId: string }, detailAtClose: string) {
  if (!draftOpener) return null
  const draftId = draftOpener.getAttribute('data-draft-open')
  if (draftId) return draftId === context.documentId ? draftOpener : null
  const row = draftOpener.closest('[data-task-id]')
  if (row) return row.getAttribute('data-task-id') === context.taskId ? draftOpener : null
  if (draftOpener.closest('#import-task-detail-panel')) return detailAtClose === context.taskId ? draftOpener : null
  return null
}
function toggleDetails(task: ProcessingTask, event?: MouseEvent) {
  if (detailId.value === task.id) {
    detailOpener = null
    showDetails('')
    return
  }
  detailOpener = event?.currentTarget instanceof HTMLElement ? event.currentTarget : null
  showDetails(task.id)
}
function closeDetails(restoreFocus = false) {
  const taskId = detailId.value
  if (!taskId) return
  const path = route.path
  const focusWasInside = !!detailPanel.value?.contains(document.activeElement) || document.activeElement === document.body
  const opener = taskOpenerFor(taskId)
  detailOpener = null
  showDetails('')
  if (!restoreFocus || !focusWasInside) return
  void nextTick().then(() => {
    if (route.path !== path || detailId.value || previewId.value || !focusLost()) return
    takeFocus(opener)
    if (!focusLost()) return
    takeFocus(document.querySelector<HTMLElement>(`[data-task-detail-toggle="${CSS.escape(taskId)}"]`))
    if (!focusLost()) return
    focusListFallback()
  })
}
function openDraft(documentId: string, task?: ProcessingTask, event?: MouseEvent) {
  draftOpener = event?.currentTarget instanceof HTMLElement ? event.currentTarget
    : document.activeElement instanceof HTMLElement ? document.activeElement : null
  draftContext = { taskId: task?.id || detailId.value, documentId }
  previewId.value = documentId
}
function openTimelineDraft(documentId: string) { openDraft(documentId) }
function closeDraft() {
  const context = draftContext
  const detailAtClose = detailId.value
  const path = route.path
  const opener = context ? draftOpenerFor(context, detailAtClose) : null
  const dialog = document.querySelector('.draft-preview-dialog')
  const focusWasInside = !!dialog?.contains(document.activeElement) || document.activeElement === document.body
  previewId.value = ''
  draftContext = null
  draftOpener = null
  if (!context || !focusWasInside) return
  void nextTick().then(() => {
    if (route.path !== path || detailId.value !== detailAtClose || previewId.value || !focusLost()) return
    takeFocus(opener)
    if (!focusLost()) return
    takeFocus(document.querySelector<HTMLElement>(`[data-draft-open="${CSS.escape(context.documentId)}"]`))
    if (!focusLost()) return
    takeFocus(document.querySelector<HTMLElement>(`[data-task-detail-toggle="${CSS.escape(context.taskId)}"]`))
    if (!focusLost()) return
    focusListFallback()
  })
}
function clearTransient() {
  previewId.value = ''
  detailOpener = null
  draftOpener = null
  draftContext = null
  showDetails('')
}
async function load(quiet = false) {
  const run = ++generation; loadingCount++
  if (!quiet) loading.value = true
  try { const response = await listTasks(scope.value, offset.value); if (run === generation) {
    if (offset.value > 0 && response.total <= offset.value) { offset.value = Math.max(0, Math.floor((response.total - 1) / 50) * 50); await load(); return }
    items.value = response.items; total.value = response.total; initialized.value = true; listError.value = ''
    const retained: Record<string, DocumentItem['parser']> = {}
    for (const task of response.items) {
      if (quiet && task.document_id in parsers.value && parserFingerprints.get(task.document_id) === task.config_fingerprint) retained[task.document_id] = parsers.value[task.document_id]!
    }
    parsers.value = retained; parserError.value = ''
    const missing = response.items.filter(task => !(task.document_id in retained))
    try {
      const result = await taskDocumentParsers(missing)
      if (run === generation) {
        parsers.value = { ...retained, ...result }
        parserFingerprints.clear()
        for (const task of response.items) if (task.document_id in parsers.value) parserFingerprints.set(task.document_id, task.config_fingerprint)
      }
    } catch { if (run === generation) parserError.value = '实际引擎读取失败，请刷新重试。' }
  } }
  catch (cause) { if (run === generation) listError.value = cause instanceof Error ? cause.message : '文档处理记录读取失败，请重试。' }
  finally { loadingCount--; if (run === generation) loading.value = false }
}
async function resume(task: ProcessingTask, continuing: boolean) {
  actionId.value = task.id; actionError.value = ''
  try { await resumeParsing(task.document_id, continuing); await load(true) }
  catch (cause) { actionError.value = cause instanceof Error ? cause.message : '操作失败，请重试。' }
  finally { actionId.value = '' }
}
async function recover(task: ProcessingTask) {
  actionId.value = task.id; actionError.value = ''
  try { await recoverUpload(task.document_id); await load(true) }
  catch (cause) { actionError.value = cause instanceof Error ? cause.message : '核对补传失败，请重试。' }
  finally { actionId.value = '' }
}
async function page(delta: number) { offset.value += delta; await load() }
watch(scope, () => {
  offset.value = 0; items.value = []; total.value = 0; initialized.value = false
  listError.value = ''; actionError.value = ''; parserError.value = ''
  parsers.value = {}; parserFingerprints.clear()
  clearTransient()
  void load()
})
onMounted(() => { void load(); void listKnowledgeBases().then(result => { kbs.value = result }).catch(() => {}); timer = setInterval(() => { if (!document.hidden && !loadingCount) void load(true) }, 5000) })
onUnmounted(() => { generation++; if (timer) clearInterval(timer) })
defineExpose({ refresh: () => { offset.value = 0; void load() } })
</script>

<template>
  <header class="import-workbench-header">
    <div class="import-workbench-heading">
      <p class="import-eyebrow">{{ knowledgeBaseId ? '知识库 · DOCUMENT PROCESSING' : '全部知识库 · DOCUMENT PROCESSING' }}</p>
      <h1>文档处理</h1>
      <p class="import-workbench-lede">{{ knowledgeBaseId ? '查看本知识库的解析记录、异常与下一步动作。' : '集中查看各知识库的解析记录、异常与下一步动作。' }}离开页面不会停止后台处理。</p>
      <p class="import-scope-note"><AppIcon name="layers" :size="15" /><span v-if="knowledgeBaseId">本页记录与上传目标固定为「{{ knowledgeBaseName || '当前知识库' }}」。</span><span v-else>列表筛选只影响下方记录；上传目标需在弹窗中单独选择。</span></p>
    </div>
    <t-button size="large" class="import-primary-action" @click="$emit('upload')"><template #icon><AppIcon name="upload" :size="18" /></template>上传文件</t-button>
  </header>

  <div class="import-workbench-grid">
    <section class="import-workbench-main" aria-label="文档处理记录">
      <div class="import-workbench-toolbar">
        <div class="import-scope-control">
          <span v-if="knowledgeBaseId" class="processing-scope"><AppIcon name="book" :size="17" />{{ knowledgeBaseName || '当前知识库' }}</span>
          <label v-else class="task-filter" for="task-kb"><span class="import-filter-label">筛选处理记录<small>仅改变下方列表，不预选上传目标</small></span><select id="task-kb" v-model="filter"><option value="">全部知识库</option><option v-for="kb in kbs" :key="kb.id" :value="kb.id">{{ kb.name }}</option></select></label>
        </div>
        <span v-if="initialized" class="processing-count">{{ total }} 条处理记录</span>
        <span class="task-refresh-hint">每 5 秒更新<button class="icon-button" aria-label="刷新文档处理记录" :disabled="loading" @click="load()"><AppIcon name="refresh" :size="17" /></button></span>
      </div>

      <div v-if="detailId" id="import-task-detail-panel" ref="detailPanel" class="import-detail-region">
        <TaskTimeline :key="detailId" :task-id="detailId" @close="closeDetails(true)" @open-draft="openTimelineDraft" />
      </div>
      <DraftPreview v-if="previewId" :document-id="previewId" @close="closeDraft" />

      <div v-if="listError && initialized" class="import-stale-notice" role="status"><AppIcon name="warning" :size="18" /><span><strong>刷新失败。</strong>{{ listError }} 当前保留上次读取的记录，状态可能不是最新。</span><button class="text-button" @click="load()">重试刷新</button></div>
      <div v-else-if="listError" class="live-error" role="alert"><span>{{ listError }}</span><button class="text-button" @click="load()">重试</button></div>
      <div v-if="actionError" class="live-error import-action-error" role="alert"><span>{{ actionError }}</span><button class="text-button" @click="actionError = ''">关闭提示</button></div>
      <p v-if="parserError" role="alert" class="inline-note import-parser-error">{{ parserError }}<button class="text-button" @click="load()">刷新重试</button></p>

      <div v-if="loading && !initialized" class="empty-state" role="status">正在读取文档处理记录…</div>
      <div v-else-if="initialized && !total" class="empty-state import-empty-state"><AppIcon name="file" :size="34" /><h3>{{ scope ? '此知识库还没有处理记录' : '还没有文档处理记录' }}</h3><p>上传文件后，服务端会登记处理记录；解析进度和需要处理的问题会保存在这里。</p><button class="text-button" @click="$emit('upload')">上传文件</button></div>
      <template v-else-if="initialized">
        <ol v-if="items.length" class="import-record-list">
          <li v-for="task in items" :key="task.id" :data-task-id="task.id">
            <article class="live-task-row processing-record">
              <div class="import-record-head">
                <span class="import-record-icon"><AppIcon name="file" :size="22" /></span>
                <div class="import-record-title">
                  <h3 :title="task.filename">{{ task.filename }}</h3>
                  <p class="import-record-owner">所属知识库<button class="text-button" @click="$emit('openKnowledgeBase', task.knowledge_base_id)">{{ knowledgeBaseId ? (knowledgeBaseName || '当前知识库') : kbName(task.knowledge_base_id) }}</button></p>
                </div>
                <span class="status-pill" :class="noText(task) ? 'neutral' : statusTone(task.status)"><i />{{ noText(task) ? '已识别、无文字' : taskLabels[task.status] }}</span>
              </div>
              <p class="import-record-summary">{{ noText(task) ? '已完成识别，未发现可提取文字' : taskDetail(task) }}</p>
              <dl class="import-record-facts">
                <div><dt>格式</dt><dd>{{ displayFormat(task) }}</dd></div>
                <div v-if="displayParser(task)"><dt>实际引擎</dt><dd :class="{ 'import-unknown-engine': parserError && !(task.document_id in parsers) }">{{ displayParser(task) }}</dd></div>
                <div><dt>页数</dt><dd>{{ pageSummary(task) }}</dd></div>
                <div><dt>时间</dt><dd>{{ taskTiming(task) }}</dd></div>
                <div><dt>更新于</dt><dd>{{ formatTime(task.updated_at) }}</dd></div>
              </dl>
              <div class="processing-record-footer import-record-footer"><div class="task-facts"><span>服务端状态：{{ noText(task) ? '已识别、无文字' : taskLabels[task.status] }}</span><span v-if="task.error_code">原因标识：{{ task.error_code }}</span></div><div class="task-recovery-actions import-record-actions">
                <button class="text-button" :data-task-detail-toggle="task.id" :aria-expanded="detailId === task.id" aria-controls="import-task-detail-panel" @click="toggleDetails(task, $event)">{{ detailId === task.id ? '收起处理详情' : '处理详情' }}</button>
                <button v-if="!noText(task) && canRetry(task)" class="text-button" :disabled="!!actionId" @click="resume(task, false)">重试解析</button>
                <button v-if="canRecoverUpload(task)" class="text-button" :disabled="!!actionId" title="先核对原任务，仅远端仍等待文件且链接有效时补传，不新建任务" @click="recover(task)">核对并补传原文</button>
                <button v-if="canContinue(task)" class="text-button" :disabled="!!actionId" @click="resume(task, true)">继续原任务（不重新上传）</button>
                <button v-if="task.status === 'awaiting_review'" class="text-button processing-review-action" :data-draft-open="task.document_id" @click="openDraft(task.document_id, task, $event)">审核分块草稿<AppIcon name="arrow" :size="14" /></button>
              </div></div>
              <details class="task-identifiers import-record-diagnostics"><summary>诊断与任务标识</summary><div class="task-facts"><span>原文已接收 {{ task.received_files }} 份</span><template v-if="!task.format || task.format === 'pdf'"><span>原文 {{ task.source_page_count ?? '—' }} 页</span><span>已解析 {{ task.parsed_pages ?? '—' }} 页</span></template><template v-else><span>{{ formatLabel(task.format) }}</span><span>{{ task.document_id in parsers ? parserLabel(parsers[task.document_id]!) : '引擎未读取' }}</span></template><span>投递尝试 {{ task.dispatch_attempts }} 次</span><span>创建于 {{ formatTime(task.created_at) }}</span></div><dl><div><dt>任务 ID</dt><dd>{{ task.id }}</dd></div><div><dt>文档 ID</dt><dd>{{ task.document_id }}</dd></div><div><dt>实际阶段</dt><dd>{{ task.stage || '未记录' }}</dd></div><div><dt>输入配置指纹</dt><dd>{{ task.config_fingerprint || '等待 Worker 固定输入' }}</dd></div><div><dt>错误码</dt><dd>{{ task.error_code || '—' }}</dd></div><div><dt>投递错误</dt><dd>{{ task.dispatch_error_code || '—' }}</dd></div></dl></details>
            </article>
          </li>
        </ol>
        <div v-if="total > 50" class="live-pagination import-pagination"><span>共 {{ total }} 项 · 当前 {{ offset + 1 }}–{{ Math.min(offset + items.length, total) }}</span><button class="text-button" :disabled="!offset || loading" @click="page(-50)">上一页</button><button class="text-button" :disabled="offset + 50 >= total || loading" @click="page(50)">下一页</button></div>
      </template>
      <p class="inline-note processing-explanation import-mobile-note"><AppIcon name="book" :size="16" />解析完成后仍需审核分块并确认；索引就绪的已启用内容才会用于回答。解析进度与索引状态分别展示。</p>
    </section>

    <aside class="import-process-guide" aria-label="资料进入问答的流程">
      <h2>资料怎样进入问答</h2>
      <ol class="import-process-steps">
        <li><span>01</span><div><strong>解析成可核对草稿</strong><p>保留页码、来源位置与正文；解析完成不等于审核完成。</p></div></li>
        <li><span>02</span><div><strong>人工确认业务含义</strong><p>逐块检查完整性，并接受仍存在的覆盖限制。</p></div></li>
        <li><span>03</span><div><strong>索引核验后进入问答</strong><p>只有人工确认且索引就绪的已启用内容才用于回答。</p></div></li>
      </ol>
      <p class="import-guide-note">“草稿待审核”“已确认”“索引就绪”是不同阶段，不能互相代替；重新处理也不会自动推断旧版失效。</p>
      <p v-if="knowledgeBaseId" class="import-guide-scope">本页记录与上传目标都固定为「{{ knowledgeBaseName || '当前知识库' }}」。</p>
      <p v-else class="import-guide-scope">列表筛选不改变上传目标；上传时需在弹窗中明确选择知识库。</p>
    </aside>
  </div>
</template>

<style scoped>
.processing-record, .task-row-title > div, .task-identifiers dd { min-width: 0; overflow-wrap: anywhere; }
</style>
