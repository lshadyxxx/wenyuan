<script setup lang="ts">
import { isAdmin } from '../../api/auth'
import { nextTick, onMounted, onUnmounted, ref, watch } from 'vue'
import AppIcon from '../shared/AppIcon.vue'
import DocumentIndexSummary from './DocumentIndexSummary.vue'
import { useRouter } from 'vue-router'
import ParserReselect from '../review/ParserReselect.vue'
import { sourceUrl, deleteDocument, formatBytes, formatTime, formatLabel, listDocuments, parserLabel, taskDetail, taskLabels, type DocumentItem } from '../../api/documents'

const props = defineProps<{ knowledgeBaseId: string }>()
const emit = defineEmits<{ upload: [opener?: HTMLElement]; 'modal-active': [active: boolean] }>()
function requestUpload(event?: MouseEvent) {
  const target = event?.currentTarget
  emit('upload', target instanceof HTMLElement ? target : undefined)
}
const router = useRouter()
const root = ref<HTMLElement>()
const openDetailsId = ref('')
const reselectTarget = ref<DocumentItem>()
const reselectClosing = ref(false)
const deleteTarget = ref<DocumentItem>(), deleting = ref(false), deleteError = ref(''), deleteClosing = ref(false)
let reportedActive = false, reselectEpoch = 0
function reportModalActivity() {
  const active = !!deleteTarget.value || deleteClosing.value || !!reselectTarget.value || reselectClosing.value
  if (active === reportedActive) return
  reportedActive = active
  emit('modal-active', active)
}
watch([deleteTarget, reselectTarget, deleteClosing, reselectClosing], reportModalActivity)
const items = ref<DocumentItem[]>([]), total = ref(0), offset = ref(0), loading = ref(true), error = ref(''), initialized = ref(false)
let timer: ReturnType<typeof setInterval> | undefined, request = 0, inFlight = false

function rowFor(documentId: string) {
  return [...(root.value?.querySelectorAll<HTMLTableRowElement>('tbody tr[data-doc-id]') || [])].find(row => row.dataset.docId === documentId)
}
function focusRow(documentId: string, selector: string) {
  const target = rowFor(documentId)?.querySelector<HTMLElement>(selector)
  if (target) target.focus()
  return !!target
}
function focusFallback(index = 0) {
  const rows = [...(root.value?.querySelectorAll<HTMLTableRowElement>('tbody tr[data-doc-id]') || [])]
  if (rows.length) {
    const row = rows[Math.min(Math.max(index, 0), rows.length - 1)]
    const target = row.querySelector<HTMLElement>('.kb-doc-primary, .kb-doc-more summary, .kb-source-link')
    if (target) { target.focus(); return }
  }
  const emptyAction = root.value?.querySelector<HTMLElement>('.kb-doc-empty button')
  const refresh = root.value?.querySelector<HTMLElement>('button[aria-label="刷新文档列表"]')
  ;(emptyAction || refresh)?.focus()
}
function focusSummary(documentId: string) {
  if (!focusRow(documentId, '.kb-doc-more summary')) focusFallback()
}
function isUsableFocusTarget(element: HTMLElement | null): element is HTMLElement {
  return !!element
    && element !== document.body
    && element !== document.documentElement
    && element.isConnected
    && element.getClientRects().length > 0
    && !element.matches(':disabled')
}
function restoreFocus(origin: HTMLElement) {
  if (!root.value) return
  const active = document.activeElement as HTMLElement | null
  if (active && root.value.contains(active)) return
  // A user may have moved focus to a dialog or another valid control while
  // the request was in flight; never pull it back into the list.
  if (isUsableFocusTarget(active)) return
  // Refresh disables its own button while loading; put focus back on it when
  // it is still available, otherwise fall back to a surviving row or entry.
  if (isUsableFocusTarget(origin)) { origin.focus(); return }
  focusFallback()
}

function closeOtherDetails(current?: HTMLDetailsElement) {
  const details = root.value?.querySelectorAll<HTMLDetailsElement>('.kb-doc-more[open]') || []
  for (const item of details) {
    if (item !== current) item.open = false
  }
}
function onDetailsToggle(item: DocumentItem, event: Event) {
  const element = event.currentTarget as HTMLDetailsElement
  if (element.open) {
    openDetailsId.value = item.id
    closeOtherDetails(element)
  } else if (openDetailsId.value === item.id) {
    openDetailsId.value = ''
  }
}
function closeDetails(event: KeyboardEvent) {
  if (event.key !== 'Escape') return
  event.preventDefault()
  event.stopPropagation()
  const element = event.currentTarget as HTMLDetailsElement
  element.open = false
  openDetailsId.value = ''
  element.querySelector<HTMLElement>('summary')?.focus()
}

function openDocument(item: DocumentItem, draft = '') { void router.push({ name: 'document-detail', params: { id: props.knowledgeBaseId, documentId: item.id }, query: draft ? { draft } : {} }) }
function beginReselect(item: DocumentItem) { reselectEpoch++; reselectClosing.value = false; reselectTarget.value = item }
function cancelReselect() {
  const id = reselectTarget.value?.id
  const current = ++reselectEpoch
  if (reselectTarget.value) reselectClosing.value = true
  reselectTarget.value = undefined
  if (!id) { reselectClosing.value = false; return }
  // The drawer unmounts synchronously via v-if; report inactive only after the
  // DOM and its focus/scroll locks are gone, then return focus to the summary.
  void nextTick(() => {
    if (current === reselectEpoch) reselectClosing.value = false
    focusSummary(id)
  })
}
function beginDelete(item: DocumentItem) { deleteClosing.value = false; deleteTarget.value = item; deleteError.value = '' }
let deleteFocusId = ''
function cancelDelete() {
  if (deleting.value) return
  deleteFocusId = deleteTarget.value?.id || ''
  if (deleteTarget.value) deleteClosing.value = true
  deleteTarget.value = undefined
  deleteError.value = ''
}
function onDeleteClosed() {
  deleteClosing.value = false
  const id = deleteFocusId
  deleteFocusId = ''
  if (id) void nextTick(() => focusSummary(id))
}
async function remove() {
  if (!deleteTarget.value || deleting.value) return
  deleting.value = true; deleteError.value = ''
  const id = deleteTarget.value.id
  const index = items.value.findIndex(item => item.id === id)
  try {
    await deleteDocument(id)
    deleteClosing.value = true
    deleteTarget.value = undefined
    // Invalidate a poll that started before deletion, then obtain an authoritative page.
    request++; items.value = items.value.filter(item => item.id !== id)
    await load()
    await nextTick()
    focusFallback(index)
  } catch (cause) { deleteError.value = cause instanceof Error ? cause.message : '删除失败，请重试。' }
  finally { deleting.value = false }
}

async function load(quiet = false, inheritedOrigin?: HTMLElement | null) {
  if (quiet && inFlight) return
  inFlight = true
  const run = ++request
  // Keep the origin across the page-clamp reload; otherwise the inner request
  // starts after the trigger was disabled or removed and loses the fallback.
  const focusOrigin = inheritedOrigin ?? (root.value?.contains(document.activeElement)
    ? (document.activeElement as HTMLElement | null)
    : null)
  const wasInitialized = initialized.value
  if (!quiet) loading.value = true
  try {
    const result = await listDocuments(props.knowledgeBaseId, offset.value)
    if (run === request) {
      if (offset.value > 0 && result.total <= offset.value) { offset.value = Math.max(0, Math.floor((result.total - 1) / 50) * 50); await load(quiet, focusOrigin); return }
      items.value = result.items; total.value = result.total; initialized.value = true; error.value = ''
      if (wasInitialized && focusOrigin) void nextTick(() => {
        if (run !== request || !root.value) return
        restoreFocus(focusOrigin)
      })
    }
  }
  catch (cause) { if (run === request) error.value = cause instanceof Error ? cause.message : '文档读取失败，请重试。' }
  finally { if (run === request) { inFlight = false; loading.value = false } }
}
async function page(delta: number) { if (inFlight) return; offset.value += delta; await load() }
onMounted(() => { void load(); timer = setInterval(() => { if (!document.hidden) void load(true) }, 5000) })
onUnmounted(() => {
  request++; if (timer) clearInterval(timer)
  reselectEpoch++
  if (reportedActive) { reportedActive = false; emit('modal-active', false) }
})
defineExpose({ refresh: () => { offset.value = 0; void load() } })
</script>

<template>
  <section ref="root" class="kb-doc-list" aria-label="文档列表">
    <div class="kb-doc-toolbar">
      <span><strong>{{ initialized ? total + ' 份文档' : '文档' }}</strong><small>原文保留在私有存储 · 状态每 5 秒更新</small></span>
      <button type="button" class="kb-icon-button" aria-label="刷新文档列表" title="刷新文档列表" :disabled="loading" @click="load()"><AppIcon name="refresh" :size="17" /></button>
    </div>
    <div v-if="error" class="kb-alert" role="alert"><AppIcon name="warning" :size="18" /><span>{{ error }}</span><button type="button" class="kb-text-button" @click="load()">重试</button></div>
    <p v-if="loading && !initialized" class="kb-inline-note" role="status">正在读取文档…</p>
    <div v-else-if="initialized && !total" class="kb-state kb-doc-empty">
      <span class="kb-state-mark"><AppIcon name="folder" :size="40" /></span>
      <h3>{{ isAdmin ? '把第一份资料放进知识库' : '知识库暂无资料' }}</h3>
      <p v-if="isAdmin">上传文件后，在文档旁查看解析进度并审核分块。</p>
      <p v-else>管理员发布资料后可在这里查看和用于问答。</p>
      <t-button v-if="isAdmin" @click="requestUpload($event)">上传文件</t-button>
    </div>
    <div v-else-if="items.length" class="kb-doc-table-wrap">
      <table class="kb-doc-table" role="table">
        <caption class="kb-visually-hidden">知识库文档列表</caption>
        <thead role="rowgroup"><tr role="row"><th id="kb-doc-col-document" scope="col" role="columnheader">文档</th><th id="kb-doc-col-status" scope="col" role="columnheader">处理与可用性</th><th id="kb-doc-col-file" scope="col" role="columnheader">文件信息</th><th id="kb-doc-col-actions" scope="col" role="columnheader">操作</th></tr></thead>
        <tbody role="rowgroup">
          <template v-for="item in items" :key="item.id">
            <tr :data-doc-id="item.id" role="row">
              <td data-label="文档" role="cell" headers="kb-doc-col-document">
                <div class="kb-doc-name">
                  <span class="kb-doc-file-icon"><AppIcon name="file" :size="22" /></span>
                  <span class="kb-doc-name-copy"><strong>{{ item.filename }}</strong><small>{{ formatBytes(item.size_bytes) }} · 上传于 {{ formatTime(item.created_at) }}</small></span>
                </div>
              </td>
              <td data-label="处理与可用性" role="cell" headers="kb-doc-col-status">
                <DocumentIndexSummary v-if="isAdmin && item.current_draft_set_id && item.task.error_code !== 'no_text_content'" :key="`${item.id}:${item.current_draft_set_id}`" :document-id="item.id" :task="item.task" />
                <template v-else>
                  <span class="status-pill" :class="item.task.error_code === 'no_text_content' ? 'neutral' : item.task.status === 'failed' ? 'danger' : 'amber'"><i />{{ item.task.error_code === 'no_text_content' ? '已识别、无文字' : taskLabels[item.task.status] }}</span>
                  <small class="kb-doc-note">{{ item.task.error_code === 'no_text_content' ? '已完成识别，未发现可提取文字' : isAdmin ? taskDetail(item.task) : '可查看原文；仅已发布且索引就绪的内容用于问答。' }}</small>
                </template>
              </td>
              <td data-label="文件信息" role="cell" headers="kb-doc-col-file">
                <div class="kb-doc-file">
                  <span class="kb-doc-format">{{ formatLabel(item.format || 'pdf') }}</span>
                  <small v-if="!item.format || item.format === 'pdf'">{{ item.page_count ?? '—' }} 页原文 · 解析 {{ item.task.parsed_pages ?? '—' }} 页</small>
                  <small v-else>{{ parserLabel(item.parser) }}</small>
                  <small v-if="item.parser?.engine === 'mineru_cloud' && item.parser.options.mineru_mode">MinerU · {{ item.parser.options.mineru_mode }}</small>
                </div>
              </td>
              <td data-label="操作" role="cell" headers="kb-doc-col-actions">
                <div v-if="isAdmin" class="kb-doc-actions">
                  <button type="button" class="kb-doc-primary" @click="openDocument(item)">{{ item.current_draft_set_id && item.task.status === 'awaiting_review' ? '审核分块' : '查看分块' }}</button>
                  <details class="kb-doc-more" :open="openDetailsId === item.id" @toggle="onDetailsToggle(item, $event)" @keydown.esc="closeDetails">
                    <summary>更多操作：{{ item.filename }}</summary>
                    <div class="kb-doc-more-menu">
                      <button type="button" @click="beginReselect(item)">重新解析</button>
                      <button type="button" class="danger" :aria-label="'删除文档 ' + item.filename" @click="beginDelete(item)">删除</button>
                    </div>
                  </details>
                </div>
                <a v-else class="kb-source-link" :href="sourceUrl(item.source_file_id)" target="_blank" rel="noopener">查看原文</a>
              </td>
            </tr>
          </template>
        </tbody>
      </table>
    </div>
    <div v-if="initialized && total > 50" class="kb-pagination">
      <span>共 {{ total }} 份 · 当前 {{ offset + 1 }}–{{ Math.min(offset + items.length, total) }}</span>
      <div><button type="button" :disabled="offset === 0 || loading" @click="page(-50)">上一页</button><button type="button" :disabled="offset + 50 >= total || loading" @click="page(50)">下一页</button></div>
    </div>
    <p v-if="isAdmin" class="kb-inline-note kb-doc-note"><AppIcon name="clock" :size="16" />解析完成后可预览和编辑分块、检查并人工确认。确认后自动建立索引，可逐块查看状态和重试；索引就绪的已启用分块可用于问答。</p>
    <t-dialog v-if="isAdmin" :visible="!!deleteTarget" header="删除文档" dialog-class-name="document-delete-dialog" width="560px" :footer="false" :close-on-overlay-click="false" :close-on-esc-keydown="!deleting" :close-btn="!deleting" @close="cancelDelete" @closed="onDeleteClosed">
      <div class="management-delete-body"><p>确认删除文档 <strong>{{ deleteTarget?.filename }}</strong>？</p><p>删除影响所有使用者。文档、分块草稿、图片与任务详情将不可访问，未完成的本地处理任务停止继续执行。</p><p class="inline-note">原文件及解析产物保留在私有存储，当前没有恢复入口。已提交的远端解析任务可能继续运行。</p><p v-if="deleteError" class="form-validation" role="alert">{{ deleteError }}</p></div>
      <div class="modal-footer"><t-button variant="outline" :disabled="deleting" @click="cancelDelete">取消</t-button><t-button theme="danger" :loading="deleting" @click="remove">确认删除文档</t-button></div>
    </t-dialog>
    <ParserReselect v-if="reselectTarget" :key="reselectTarget.id" :document-id="reselectTarget.id" :filename="reselectTarget.filename" @close="cancelReselect" @updated="load(true)" @view-draft="openDocument(reselectTarget!, $event)" />
  </section>
</template>
