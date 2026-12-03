<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, onUnmounted, ref, watch, resolveComponent } from 'vue'
import { artifactUrl, formatTime, getDrafts, getGenerations, getParsing, sourceUrl } from '../../api/documents'
import { request } from '../../api/client'
import type { ApiSchemas } from '../../api/generated'
import RichDraftContent from './RichDraftContent.vue'
import { parseStatus, parsingNotice, readLocator, sourceFileLabel, sourceLocationView } from '../../utils/sourceLocator'
import ParserReselect from './ParserReselect.vue'
import SourceReader from '../source/SourceReader.vue'
import ChunkReview from './ChunkReview.vue'
import MissingContentAcceptance from './MissingContentAcceptance.vue'
import ParseReportDetails from './ParseReportDetails.vue'
import { checkChunk, chunkStatus, confirmChunk, confirmDocument, confirmationInput, reviewDocument, type DraftChunk, type Review } from '../../api/review'

const props = defineProps<{ documentId: string; embedded?: boolean; sourceVersion?: string; initialDraftSet?: string }>()
const emit = defineEmits<{ close: []; locked: [value: boolean]; processing: [draftSetId: string] }>()
const dialog = resolveComponent('t-dialog')
const source = ref<{ location?: unknown; quote?: string; precise?: boolean }>()
const originalUrl = computed(() => result.value ? sourceUrl(result.value.source_file_id) + (props.sourceVersion ? '?version=' + props.sourceVersion : '') : '')
const result = ref<ApiSchemas['DraftPage']>(), parsing = ref<ApiSchemas['ParsingResponse']>()
const generations = ref<ApiSchemas['GenerationResponse'][]>([]), error = ref(''), loading = ref(true), loadNote = ref('')
const selectedId = ref(''), showParent = ref(false), draftSet = ref(''), rebuilding = ref(false)
const notice = ref(''), quickBusyId = ref(''), showProblems = ref(false)
const batchBusy = ref(false), batchFailures = ref<{ id: string; seq: number; message: string }[]>([])
const filter = ref<'all' | 'pending' | 'confirmed' | 'disabled'>('all')
const contentElement = ref<HTMLElement>()
const editing = ref(false), mutationBusy = ref(false), acceptedMissing = ref(false)
const missingSegments = computed<NonNullable<ApiSchemas['DraftChunkResponse']['missing_segments']>>(() => {
  const segments = generation.value?.diagnostics.segments
  if (!Array.isArray(segments)) return items.value[0]?.missing_segments || []
  return segments.flatMap(segment => {
    if (!segment || typeof segment !== 'object' || segment.status !== 'failed') return []
    const locator = readLocator(segment.locator)
    return locator ? [{ locator, status: 'failed' as const, error_code: typeof segment.error_code === 'string' ? segment.error_code : null }] : []
  })
})
const pageRetry = ref<ApiSchemas['TaskResponse']>(), pageRetryBusy = ref(false), pageRetryError = ref('')
let pageRetryTimer: ReturnType<typeof setTimeout> | undefined, pageRetryEpoch = 0
const pageRetryPending = computed(() => !!pageRetry.value && ['queued', 'running', 'waiting_parser'].includes(pageRetry.value.status))
const canRetryFailedPages = computed(() => result.value?.is_current && generation.value?.attempt_id === parsing.value?.id
  && parsing.value?.parser === 'builtin' && parsing.value.format === 'pdf' && parsing.value.phase === 'completed'
  && missingSegments.value.some(segment => segment.locator.kind === 'page'))
const missingContentBlocked = computed(() => missingSegments.value.length > 0 && !acceptedMissing.value)
const navigationLocked = computed(() => pageRetryBusy.value || pageRetryPending.value || editing.value || mutationBusy.value || batchBusy.value || !!quickBusyId.value)
watch(navigationLocked, value => emit('locked', value))

// The non-embedded dialog is mounted with visible=false and opened on mount.
// TDesign 1.19.2 registers its Escape listener in a non-immediate watcher on
// visible, so a constant visible=true never wires Escape. The extra focus/tab
// handling below supplies the initial focus and focus trap that TDesign's
// Dialog does not provide in this version.
const dialogVisible = ref(false)
const dialogBind = computed(() => props.embedded
  ? { class: 'embedded-draft-workspace' }
  : {
      visible: dialogVisible.value,
      header: '分块草稿预览',
      width: '96vw',
      dialogClassName: 'draft-preview-dialog',
      closeBtn: !navigationLocked.value,
      closeOnOverlayClick: false,
      closeOnEscKeydown: !navigationLocked.value,
    })
const DIALOG_FOCUSABLE = 'a[href], button, input, select, textarea, summary, [tabindex], [contenteditable="true"]'
let dialogElement: HTMLElement | undefined
let dialogKeydownHandler: ((event: KeyboardEvent) => void) | undefined
let dialogFocusinHandler: ((event: FocusEvent) => void) | undefined
let dialogModalityDisposed = false

function dialogFocusable(target: HTMLElement) {
  return Array.from(target.querySelectorAll<HTMLElement>(DIALOG_FOCUSABLE)).filter(element =>
    element.tabIndex >= 0 && !element.matches(':disabled') &&
    !element.closest('[hidden], [inert], [aria-hidden="true"]') &&
    element.getClientRects().length > 0 && getComputedStyle(element).visibility !== 'hidden')
}
function nestedDialogOpen(target: HTMLElement) {
  return Array.from(document.querySelectorAll<HTMLElement>('.t-dialog, .t-drawer')).some(element =>
    element !== target && element.getClientRects().length > 0 && getComputedStyle(element).visibility !== 'hidden')
}
function focusDialogStart() {
  if (!dialogElement) return
  const controls = dialogFocusable(dialogElement)
  ;(controls[0] || dialogElement).focus({ preventScroll: true })
}
function onDialogKeydown(event: KeyboardEvent) {
  if (!dialogElement || event.key !== 'Tab' || nestedDialogOpen(dialogElement)) return
  const controls = dialogFocusable(dialogElement)
  if (!controls.length) {
    event.preventDefault()
    dialogElement.focus({ preventScroll: true })
    return
  }
  const index = controls.indexOf(document.activeElement as HTMLElement)
  // Chrome also makes scroll containers (for example a <pre>) keyboard
  // focusable without them matching a selector. Leave those native steps
  // alone; only wrap at the known first/last controls. The focusin guard
  // still catches a native step that lands outside the dialog.
  if (index < 0) return
  if (!event.shiftKey && index === controls.length - 1) {
    event.preventDefault()
    controls[0].focus({ preventScroll: true })
  } else if (event.shiftKey && index === 0) {
    event.preventDefault()
    controls[controls.length - 1].focus({ preventScroll: true })
  }
}
function onDialogFocusin(event: FocusEvent) {
  if (!dialogElement || !dialogElement.isConnected || nestedDialogOpen(dialogElement)) return
  if (!dialogElement.contains(event.target as Node)) focusDialogStart()
}
function setupDialogModality() {
  if (dialogModalityDisposed || props.embedded || dialogElement) return
  const target = document.querySelector<HTMLElement>('.draft-preview-dialog')
  if (!target) return
  dialogElement = target
  target.setAttribute('role', 'dialog')
  target.setAttribute('aria-modal', 'true')
  target.setAttribute('aria-label', '分块草稿预览')
  if (!target.hasAttribute('tabindex')) target.setAttribute('tabindex', '-1')
  target.focus({ preventScroll: true })
  dialogKeydownHandler = onDialogKeydown
  dialogFocusinHandler = onDialogFocusin
  document.addEventListener('keydown', dialogKeydownHandler, true)
  document.addEventListener('focusin', dialogFocusinHandler, true)
}
function teardownDialogModality() {
  dialogModalityDisposed = true
  if (dialogKeydownHandler) document.removeEventListener('keydown', dialogKeydownHandler, true)
  if (dialogFocusinHandler) document.removeEventListener('focusin', dialogFocusinHandler, true)
  dialogKeydownHandler = undefined
  dialogFocusinHandler = undefined
  if (dialogElement?.isConnected) {
    dialogElement.removeAttribute('role')
    dialogElement.removeAttribute('aria-modal')
    dialogElement.removeAttribute('aria-label')
    dialogElement.removeAttribute('tabindex')
  }
  dialogElement = undefined
}
async function openDialogModality() {
  if (dialogModalityDisposed || props.embedded) return
  dialogVisible.value = true
  await nextTick()
  await nextTick()
  if (dialogModalityDisposed) return
  setupDialogModality()
  if (!dialogElement) {
    // Teleported dialog can mount one frame later in some TDesign builds.
    setTimeout(setupDialogModality, 50)
  }
}
function updateChunks(chunks: DraftChunk[]) { if (result.value) result.value.items = result.value.items.map(c => chunks.find(fresh => fresh.id === c.id) || c) }
function preventUnsavedLeave(event: BeforeUnloadEvent) { if (editing.value || mutationBusy.value || batchBusy.value) { event.preventDefault(); event.returnValue = '' } }
let requestEpoch = 0, controller: AbortController | undefined
const items = computed(() => result.value?.items || [])
const current = computed(() => items.value.find(item => item.id === selectedId.value) || items.value[0])
const parent = computed(() => result.value?.parents.find(item => item.id === current.value?.parent_id))
const display = computed(() => showParent.value && parent.value ? parent.value : current.value)
const generation = computed(() => generations.value.find(item => item.id === result.value?.generation_id))
const scope = computed(() => ({ documentId: props.documentId, generationId: result.value?.generation_id || null,
  resourceUrls: (generation.value?.resources || []).filter(item => item.state === 'stored' && item.url).map(item => item.url!),
  resourceBindings: (generation.value?.resources || []).filter(item => item.state === 'stored' && item.url && item.reference)
    .map(item => ({ reference: item.reference!, url: item.url! })) }))
const parseReport = computed(() => parseStatus(generation.value?.diagnostics, generation.value?.status))
const parseWarningCodes = computed(() => new Set(parseReport.value.diagnostics.map(item => item.code)))
const diagnosticIssues = computed(() => parseReport.value.diagnostics.filter(item => item.severity !== '提示' || item.code !== 'encoding_selected'))
const extraWarnings = computed(() => (result.value?.warnings || []).filter(code => !parseWarningCodes.value.has(code)))
const failedSegments = computed(() => parseReport.value.segments.filter(item => item.status === 'failed'))
const uncertainSegments = computed(() => parseReport.value.segments.filter(item => item.unverified || !['ok','empty','failed'].includes(String(item.status))))
const problemSummary = computed(() => {
  const notes: string[] = []
  if (failedSegments.value.length) notes.push(`${failedSegments.value.length} 个解析分段失败，部分正文缺失`)
  else if (['部分解析成功','解析失败'].includes(parseReport.value.text)) notes.push(parseReport.value.text)
  if (uncertainSegments.value.length) notes.push(`${uncertainSegments.value.length} 个分段覆盖尚未核验`)
  const missing = diagnosticIssues.value.filter(item => item.code === 'resource_missing').length
  const ambiguous = diagnosticIssues.value.filter(item => item.code === 'resource_ambiguous').length
  if (missing) notes.push(`有 ${missing} 处引用图片缺失，相应位置无法显示图片`)
  if (ambiguous) notes.push(`有 ${ambiguous} 处引用图片重名，尚未绑定`)
  const other = diagnosticIssues.value.filter(item => !['resource_missing','resource_ambiguous'].includes(item.code)).length + extraWarnings.value.length
  if (other) notes.push(`另有 ${other} 项提示需核对`)
  if (!generation.value || !parseReport.value.segments.length || parseReport.value.text === '解析结果状态未知') notes.push('解析覆盖信息不完整，请核对原文')
  return notes.join('；')
})
function issueContext(code: string) {
  const records = generation.value?.diagnostics.parse_diagnostics
  if (!Array.isArray(records)) return ''
  return records.filter(item => item && typeof item === 'object' && item.code === code).flatMap(item => {
    const details = item.details
    if (!details || typeof details !== 'object' || Array.isArray(details)) return []
    return ['filename','reference'].flatMap(key => typeof details[key] === 'string' ? [details[key] as string] : [])
  }).filter((value,index,all) => all.indexOf(value) === index).join(' · ')
}
function openProcessingDetails() { emit('processing', result.value?.is_current ? '' : result.value?.draft_set_id || '') }
const sourceTrigger = ref<HTMLElement>()
function openSource(location: unknown, quote: string | undefined, precise: boolean, event: MouseEvent) {
  sourceTrigger.value = event.currentTarget instanceof HTMLElement ? event.currentTarget : undefined
  source.value = { location, quote, precise }
}
async function closeSource() {
  source.value = undefined
  const opener = sourceTrigger.value
  if (!opener) return
  await nextTick()
  await new Promise<void>(resolve => setTimeout(resolve, 0))
  if (!opener.isConnected || !opener.getClientRects().length) return
  const current = document.activeElement
  if (current && current !== document.body && current !== opener) return
  opener.focus({ preventScroll: true })
}
function closeSourceReader() {
  if (props.embedded) void closeSource()
  else source.value = undefined
}

function warningText(code: string) { return warnings[code] || parsingNotice(code) }
const sourceViews = computed(() => (display.value?.source_locations || []).map(location => sourceLocationView(location, sourceUrl(result.value!.source_file_id), display.value?.precise_location !== false)))
const completedGenerations = computed(() => generations.value.filter(item => item.status === 'completed' && item.draft_set_id))
const warnings: Record<string, string> = {
  source_page_not_reliably_mapped: '无法可靠定位到具体来源，仍可打开原文件核对。', page_coverage_not_verified: '解析产物未证明覆盖全部原文页，请核对是否有缺页。',
  unreadable_images: '部分解析图片无法读取。', missing_or_unreadable_image: '正文关联的部分图片缺失或无法读取。', external_image_not_imported: '存在外部图片链接，未自动获取。',
  image_filtered_icon: '小图标已按源规则过滤，不作为正文图片显示。', image_unreadable: '部分图片损坏或无法读取。', image_missing: '解析正文引用了产物中缺失的图片。',
  image_unsafe_path: '部分图片路径未通过校验，已拒绝读取。', image_external_not_imported: '外部图片未自动下载，不能在预览中显示。', image_unsupported_image_type: '部分图片格式不支持安全内联显示，请核对原文件。',
  unsupported_layout_schema: '无法可靠识别此结构文件的格式，未猜测来源位置。', parser_text_cleaned_or_normalized: '解析正文经过版本化清理或换行规范化，原始产物仍保留。',
  model_token_limits_not_checked: '生成草稿时未校验模型 token 上限；确认前会按当前配置重新进行精确检查。', user_token_budget_is_estimate: '用户 Token 预算按估算分块，不代表模型实测用量。',
  replacement_disabled_requires_review: '旧草稿中有已停用分块，替代内容保持停用，需人工核对后再启用。',
  target_exceeded_to_preserve_structure: '部分分块为保留正文结构超过目标大小，请核对。', protected_region_split_at_safety_limit: '超长结构已按安全上限拆分，请核对。',
}
function statusOf(chunk: DraftChunk): 'pending' | 'confirmed' | 'disabled' {
  if (chunk.enabled === false) return 'disabled'
  return isConfirmed(chunk) ? 'confirmed' : 'pending'
}
function isConfirmed(chunk: DraftChunk) { return !!chunk.confirmed_revision_id && chunk.confirmed_revision_id === chunk.revision_id && chunk.index_status !== 'configuration_changed' }
function statusPill(chunk: DraftChunk) {
  const state = statusOf(chunk)
  if (state === 'disabled') return { text: '已停用', cls: 'neutral' }
  if (state === 'pending') return { text: '待人工确认', cls: 'amber' }
  const idx = chunk.index_status || ''
  const cls = idx === 'failed' ? 'danger' : ['running', 'queued', 'retry_wait'].includes(idx) ? 'blue' : 'good'
  return { text: chunkStatus(chunk), cls }
}
function previewText(chunk: DraftChunk) { return chunk.content.replace(/^## /, '').replace(/\s+/g, ' ').slice(0, 60) }
function codePoints(chunk: DraftChunk) { return Array.from(chunk.content).length }
const filtered = computed(() => filter.value === 'all' ? items.value : items.value.filter(c => statusOf(c) === filter.value))
const confirmedCount = computed(() => items.value.filter(isConfirmed).length)
const todoCount = computed(() => items.value.filter(c => !isConfirmed(c)).length)
const donePercent = computed(() => items.value.length ? Math.round(confirmedCount.value / items.value.length * 100) : 0)
const FILTERS = [{ key: 'all', label: '全部' }, { key: 'pending', label: '待人工确认' }, { key: 'confirmed', label: '已确认' }, { key: 'disabled', label: '已停用' }] as const
const groups = computed(() => {
  const independent = filtered.value.filter(c => !c.parent_id)
  const byParent = new Map<string, DraftChunk[]>()
  for (const c of filtered.value) if (c.parent_id) { const arr = byParent.get(c.parent_id) || []; arr.push(c); byParent.set(c.parent_id, arr) }
  const out: { key: string; title: string; items: DraftChunk[] }[] = []
  if (independent.length) out.push({ key: 'root', title: `独立分块（${independent.length}）`, items: independent })
  for (const [pid, groupItems] of byParent) {
    const p = result.value?.parents.find(x => x.id === pid)
    out.push({ key: pid, title: `父块 · ${p ? previewText(p).slice(0, 24) : '上下文'}（${groupItems.length} 个子块）`, items: groupItems })
  }
  return out
})
function step(dir: number) {
  const list = filtered.value, at = list.findIndex(c => c.id === current.value?.id)
  if (at < 0) return
  const next = list[(at + dir + list.length) % list.length]
  selectedId.value = next.id; showParent.value = false
}
watch(() => display.value?.id, () => contentElement.value?.scrollTo({ top: 0, left: 0 }), { flush: 'post' })
async function loadAll() {
  controller?.abort(); controller = new AbortController()
  const signal = controller.signal, epoch = ++requestEpoch, documentId = props.documentId, setId = draftSet.value, LIMIT = 100
  acceptedMissing.value = false
  loading.value = true; error.value = ''; result.value = undefined; parsing.value = undefined; generations.value = []; loadNote.value = ''; batchFailures.value = []; showProblems.value = false
  try {
    let page = await getDrafts(documentId, 0, LIMIT, setId, signal)
    if (epoch !== requestEpoch) return
    const collected = [...page.items]
    loadNote.value = `已加载 ${collected.length}/${page.total}`
    let offset = LIMIT
    while (collected.length < page.total && epoch === requestEpoch) {
      const next = await getDrafts(documentId, offset, LIMIT, setId, signal)
      if (epoch !== requestEpoch) return
      page.total = next.total
      if (!next.items.length && collected.length < page.total) throw new Error('当前分页数据已变化，请刷新草稿重试。')
      collected.push(...next.items); offset += LIMIT
      loadNote.value = `已加载 ${collected.length}/${page.total}`
    }
    if (epoch !== requestEpoch) return
    if (collected.length > page.total) collected.length = page.total
    result.value = { ...page, items: collected }
    parsing.value = undefined; generations.value = []
    const [detail, versions] = await Promise.all([getParsing(documentId, signal), getGenerations(documentId, signal)])
    if (epoch !== requestEpoch) return
    parsing.value = detail; generations.value = versions
    selectedId.value = collected[0]?.id || ''; showParent.value = false; notice.value = ''
    loadNote.value = ''
  } catch (cause) { if (epoch === requestEpoch && !signal.aborted) error.value = cause instanceof Error ? cause.message : '无法读取分块草稿，请重试。' }
  finally { if (epoch === requestEpoch) loading.value = false }
}
function changeGeneration(event: Event) { draftSet.value = (event.target as HTMLSelectElement).value; void loadAll() }
async function refreshVersions() { const id = props.documentId, epoch = requestEpoch; try { const list = await getGenerations(id); if (epoch === requestEpoch && id === props.documentId) generations.value = list } catch { /* Main refresh has an explicit error/retry state. */ } }
function viewDraft(setId: string) { rebuilding.value = false; draftSet.value = setId; void loadAll() }
function stopPageRetry() { ++pageRetryEpoch; clearTimeout(pageRetryTimer); pageRetry.value = undefined; pageRetryBusy.value = false; pageRetryError.value = '' }
async function pollPageRetry(epoch: number, documentId: string) {
  const submitted = pageRetry.value
  if (!submitted || epoch !== pageRetryEpoch) return
  try {
    const task = await request<ApiSchemas['TaskResponse']>(`/api/v1/tasks/${encodeURIComponent(submitted.id)}`)
    if (epoch !== pageRetryEpoch) return
    pageRetry.value = task; pageRetryError.value = ''
    if (task.status === 'awaiting_review') {
      draftSet.value = ''; acceptedMissing.value = false
      await loadAll()
      if (epoch === pageRetryEpoch) notice.value = '失败页重试已完成。新草稿须重新检查并人工确认；仍失败的页面请在下方核对。'
      return
    }
    if (!pageRetryPending.value) { pageRetryError.value = task.error_message || '失败页重试已暂停，请在任务列表查看并恢复处理。'; return }
  } catch (cause) {
    if (epoch !== pageRetryEpoch) return
    pageRetryError.value = cause instanceof Error ? cause.message : '暂无法读取重试状态，正在重新查询。'
  }
  if (epoch === pageRetryEpoch && documentId === props.documentId) pageRetryTimer = setTimeout(() => void pollPageRetry(epoch, documentId), 2000)
}
async function retryFailedPages() {
  if (!canRetryFailedPages.value || navigationLocked.value || !parsing.value) return
  const documentId = props.documentId, expected = parsing.value.id, epoch = ++pageRetryEpoch
  pageRetryBusy.value = true; pageRetryError.value = ''; acceptedMissing.value = false
  try {
    const task = await request<ApiSchemas['TaskResponse']>(`/api/v1/documents/${encodeURIComponent(documentId)}/parsing/retry-failed-pages?expected_attempt_id=${encodeURIComponent(expected)}`, { method: 'POST' })
    if (epoch !== pageRetryEpoch) return
    pageRetry.value = task
    notice.value = '已提交失败页重试：成功页复用保存结果，新草稿仍需人工确认。'
    void pollPageRetry(epoch, documentId)
  } catch (cause) {
    if (epoch === pageRetryEpoch) pageRetryError.value = cause instanceof Error ? cause.message : '提交失败，请刷新当前解析状态后重试。'
  } finally { if (epoch === pageRetryEpoch) pageRetryBusy.value = false }
}
async function confirmAll() {
  if (navigationLocked.value || missingContentBlocked.value || !todoCount.value || !result.value?.is_current || !result.value.draft_set_id) return
  const documentId = props.documentId, setId = result.value.draft_set_id, epoch = requestEpoch
  const signal = controller?.signal, rows: Review[] = []
  batchBusy.value = true; batchFailures.value = []; notice.value = '正在检查全部分片…'
  let confirmed = 0, awaitingConfiguration = 0
  try {
    let offset = 0, total = 1
    while (offset < total) {
      const page = await reviewDocument(documentId, setId, undefined, offset, signal)
      if (epoch !== requestEpoch) return
      if (!page.items.length && offset < page.total) throw new Error('草稿范围已变化，请刷新草稿后重试')
      total = page.total; rows.push(...page.items); offset += page.items.length
      notice.value = `正在检查全部分片… ${offset}/${total}`
    }
    updateChunks(rows.map(row => row.chunk))
    const pending = rows.filter(row => !isConfirmed(row.chunk))
    for (let at = 0; at < pending.length; at += 100) {
      notice.value = `正在接受全部告警并提交向量化… ${at}/${pending.length}`
      const response = await confirmDocument(documentId, setId, pending.slice(at, at + 100).map(row => ({ ...confirmationInput(row, true), accept_missing_content: acceptedMissing.value })))
      if (epoch !== requestEpoch) return
      updateChunks(response.results.flatMap(item => item.confirmation ? [item.confirmation.chunk] : []))
      for (const item of response.results) {
        if (item.status === 'confirmed') {
          confirmed++
          if (item.confirmation?.chunk.index_status === 'awaiting_configuration') awaitingConfiguration++
        } else {
          const row = pending.find(row => row.chunk.id === item.chunk_id)!
          batchFailures.value.push({ id: item.chunk_id, seq: row.chunk.seq, message: item.message })
        }
      }
    }
    notice.value = `一键审核完成：已确认 ${confirmed} 块，全部告警已自动接受。`
      + (confirmed > awaitingConfiguration ? `已提交 ${confirmed - awaitingConfiguration} 块进行向量化，索引完成后自动生效。` : '')
      + (awaitingConfiguration ? `${awaitingConfiguration} 块待索引配置就绪后处理。` : '')
      + (batchFailures.value.length ? `${batchFailures.value.length} 块未能提交，原因见下方。` : '')
  } catch (cause) {
    if (epoch === requestEpoch) notice.value = (cause instanceof Error ? cause.message : '一键审核失败')
      + `。本轮已确认 ${confirmed} 块，成功结果已保留；未返回结果的提交状态可能不确定，请刷新草稿后重试。`
  } finally { if (epoch === requestEpoch) batchBusy.value = false }
}
async function quickConfirm(chunk: DraftChunk) {
  if (navigationLocked.value || quickBusyId.value || missingContentBlocked.value) return
  quickBusyId.value = chunk.id
  try {
    const report = await checkChunk(chunk)
    if (!report.check.blocker_count && report.check.checks.every(issue => issue.severity !== 'warning' || issue.code === 'partial_parse_missing_content')) {
      const { chunk_id: _drop, ...payload } = confirmationInput(report, true)
      const res = await confirmChunk(chunk.id, { ...payload, accept_missing_content: acceptedMissing.value })
      updateChunks([res.chunk]); notice.value = `分块 ${chunk.seq + 1} 已确认，已登记索引任务`
    } else {
      selectedId.value = chunk.id; showParent.value = false
      notice.value = `分块 ${chunk.seq + 1} 存在需处理的警告或阻断项，已在右侧打开`
    }
  } catch (cause) {
    selectedId.value = chunk.id; showParent.value = false
    notice.value = cause instanceof Error ? cause.message : '检查失败，请在右侧重试'
  } finally { quickBusyId.value = '' }
}
watch(() => props.documentId, () => { stopPageRetry(); draftSet.value = props.initialDraftSet || ''; rebuilding.value = false; batchBusy.value = false; selectedId.value = ''; showParent.value = false; filter.value = 'all'; void loadAll() }, { immediate: true })
defineExpose({ refresh: () => loadAll(), viewDraft, processingDraftSet: () => result.value?.is_current ? '' : result.value?.draft_set_id || '', locked: navigationLocked })
onMounted(() => {
  window.addEventListener('beforeunload', preventUnsavedLeave)
  void openDialogModality()
})
onBeforeUnmount(teardownDialogModality)
onUnmounted(() => { stopPageRetry(); ++requestEpoch; controller?.abort(); window.removeEventListener('beforeunload', preventUnsavedLeave) })
</script>
<template>
  <component :is="embedded ? 'section' : dialog" v-bind="dialogBind" @close="!navigationLocked && $emit('close')">
    <p v-if="loading" role="status">正在读取持久化草稿…<span v-if="loadNote">（{{ loadNote }}）</span></p>
    <div v-if="error" class="live-error" role="alert">{{ error }}<button class="text-button" @click="loadAll()">重试读取草稿</button></div>
    <template v-if="result && !loading && !error">
      <div class="draft-head-row">
        <div><h3 v-if="!embedded">{{ result.filename }}</h3><p>{{ result.total }} 个子分块<span v-if="!embedded"><template v-if="parsing?.parser"> · {{ parsing.parser }}<template v-if="parsing.parser === 'mineru_cloud' && parsing.mineru_mode"> / {{ parsing.mineru_mode }}</template></template> · {{ result.core_version }}</span></p></div>
        <span class="draft-spacer" />
        <div class="draft-toolbar">
          <label>草稿版本<select aria-label="草稿版本" :value="draftSet" :disabled="rebuilding || navigationLocked" @change="changeGeneration"><option value="">当前分块</option><option v-for="item in completedGenerations" :key="item.id" :value="item.draft_set_id!">{{ item.is_current ? '当前' : '历史' }} · {{ formatTime(item.created_at) }} · {{ item.id.slice(0, 8) }}</option></select></label>
          <button class="text-button" :disabled="rebuilding || navigationLocked" @click="loadAll()">刷新草稿</button>
          <button v-if="!embedded" class="text-button" :disabled="navigationLocked" @click="rebuilding = true">重新解析</button>
          <button v-if="!embedded" class="text-button" @click="source = {}">查看原文</button>
        </div>
      </div>
      <p v-if="!result.is_current" class="preview-notice" role="status">正在查看历史草稿；图片与来源均使用该历史代次，不影响当前待审核集合。</p>
      <p v-if="result.generation_id && !generation" class="preview-notice" role="status">本代次资源信息暂未取得，图片不会借用其他版本；请刷新草稿。</p>
      <div class="draft-notice-strip">
        <p v-if="notice" class="review-notice" role="status">{{ notice }}</p>
        <details v-if="batchFailures.length" class="draft-warning-details" open><summary>{{ batchFailures.length }} 块向量化提交失败</summary><ul><li v-for="failure in batchFailures" :key="failure.id">分块 {{ failure.seq + 1 }}：{{ failure.message }}</li></ul></details>
      </div>
      <section v-if="problemSummary" class="draft-problem-summary" aria-label="需要核对的问题">
        <div class="draft-problem-heading"><p role="status">{{ problemSummary }}</p><button class="text-button" :aria-expanded="showProblems" @click="showProblems = !showProblems">{{ showProblems ? '收起问题' : '查看问题' }}</button><button v-if="canRetryFailedPages" type="button" class="text-button" :disabled="rebuilding || navigationLocked" @click="retryFailedPages">{{ pageRetryPending ? '正在重试失败页…' : '重试失败页' }}</button></div>
        <div v-if="showProblems" class="draft-problem-list">
          <ul><li v-for="(issue,index) in diagnosticIssues" :key="'diagnostic-' + index"><strong>{{ issue.title }}</strong><span v-if="issue.location"> · {{ issue.location }}</span><p v-if="issue.message">{{ issue.message }}</p><p v-if="issueContext(issue.code)">{{ issueContext(issue.code) }}</p><p v-if="['resource_missing','resource_ambiguous'].includes(issue.code)">请将文档和名称、相对路径匹配的图片同批重新上传，再核对新草稿；图片不会自动绑定到本次上传。</p></li><li v-for="(item,index) in failedSegments" :key="'failed-' + index">{{ item.label }} · {{ item.error || item.text }}</li><li v-for="(item,index) in uncertainSegments" :key="'uncertain-' + index">{{ item.label }} · {{ item.text }}，请打开原文核对覆盖范围。</li><li v-for="code in extraWarnings" :key="code">{{ warningText(code) }}</li></ul>
          <button v-if="embedded" class="text-button" :disabled="navigationLocked" @click="openProcessingDetails">查看处理详情</button><span v-else>完整记录见下方“处理详情”。</span>
        </div>
      </section>
      <p v-if="pageRetryError" class="live-error" role="alert">{{ pageRetryError }}</p>
      <MissingContentAcceptance v-if="result.is_current" v-model="acceptedMissing" compact :segments="missingSegments" :disabled="navigationLocked" />
      <details v-if="!embedded" class="draft-local-diagnostics"><summary>处理详情</summary><ParseReportDetails :diagnostics="generation?.diagnostics" :status="generation?.status" /></details>
      <div v-if="current" class="draft-split">
        <aside class="draft-nav" aria-label="分块导航">
          <div class="draft-nav-progress">
            <svg width="44" height="44" viewBox="0 0 44 44" role="img" :aria-label="'审核进度 ' + confirmedCount + '/' + items.length">
              <circle cx="22" cy="22" r="18" fill="none" stroke="#e4efe7" stroke-width="5" />
              <circle cx="22" cy="22" r="18" fill="none" stroke="#0bb962" stroke-width="5" stroke-linecap="round" :stroke-dasharray="(donePercent * 1.13) + ' 113'" transform="rotate(-90 22 22)" />
              <text x="22" y="26" text-anchor="middle" font-size="11" fill="#0b7a44" font-weight="600">{{ confirmedCount }}</text>
            </svg>
            <div><b>审核进度</b><p>已确认 {{ confirmedCount }} / {{ items.length }} 块<template v-if="donePercent === 100 && items.length"> · 全部完成</template></p></div>
          </div>
          <div v-if="result.is_current" class="draft-confirmall">
            <t-button block :loading="batchBusy" :disabled="navigationLocked || missingContentBlocked || !todoCount" @click="confirmAll">{{ missingSegments.length ? '确认成功部分' : '一键审核所有' }}（{{ todoCount }} 块）</t-button>
            <small>自动接受全部告警，直接确认并提交向量化</small>
          </div>
          <div class="draft-chips" role="group" aria-label="状态筛选">
            <button v-for="f in FILTERS" :key="f.key" type="button" class="draft-chip" :class="{ active: filter === f.key }" :data-filter="f.key" :aria-pressed="filter === f.key" @click="filter = f.key"><i aria-hidden="true" />{{ f.label }} <b>{{ f.key === 'all' ? items.length : items.filter(c => statusOf(c) === f.key).length }}</b></button>
          </div>
          <nav class="draft-nav-list" aria-label="分块列表">
            <template v-for="group in groups" :key="group.key">
              <p class="draft-nav-group">{{ group.title }}</p>
              <div v-for="chunk in group.items" :key="chunk.id" class="draft-nav-row">
                <button type="button" class="draft-nav-item" :class="{ active: current.id === chunk.id }" :aria-current="current.id === chunk.id ? 'true' : undefined" :disabled="navigationLocked" @click="selectedId = chunk.id; showParent = false">
                  <i class="draft-dot" :class="'st-' + statusOf(chunk)" aria-hidden="true" />
                  <span class="draft-np">分块 {{ chunk.seq + 1 }} · {{ previewText(chunk) }}</span>
                </button>
                <button v-if="result.is_current && !isConfirmed(chunk)" type="button" class="draft-mini" :disabled="navigationLocked || missingContentBlocked || quickBusyId === chunk.id" :aria-label="'快捷确认分块 ' + (chunk.seq + 1)" @click="quickConfirm(chunk)">确认</button>
              </div>
            </template>
            <p v-if="!filtered.length" class="empty-state" style="padding:18px 10px">该筛选下没有分块</p>
          </nav>
          <details v-if="parsing && !embedded" class="draft-artifacts"><summary>解析尝试与原始产物</summary><p>尝试 {{ parsing.id }} · 远端任务 {{ parsing.remote_batch_id || '尚未取得' }}</p><p>重试 {{ parsing.retry_count }} 次 · 等待窗口 {{ parsing.wait_windows.length }} 次</p><a v-for="artifact in parsing.artifacts" :key="artifact.id" :href="artifactUrl(documentId, artifact.id)">{{ artifact.name }} · {{ artifact.size_bytes }} 字节</a></details>
        </aside>
        <section ref="contentElement" class="draft-reading" aria-label="分块正文与来源" tabindex="0">
          <div class="draft-reading-head"><span class="draft-spacer" /><div class="draft-pager"><button type="button" class="text-button" :disabled="navigationLocked" @click="step(-1)">← 上一块</button><button type="button" class="text-button" :disabled="navigationLocked" @click="step(1)">下一块 →</button></div></div>
          <div class="draft-detail-head">
            <span class="draft-seq">分块 {{ current.seq + 1 }}</span>
            <span class="status-pill" :class="statusPill(current).cls"><i />{{ statusPill(current).text }}</span>
            <span class="draft-meta">{{ codePoints(current) }} 码点 · {{ current.parent_id ? '有父级上下文' : '独立分块' }}</span>
          </div>
          <div class="section-tabs" role="group" aria-label="分块内容范围"><button :class="{ active: !showParent }" :aria-pressed="!showParent" :disabled="navigationLocked" @click="showParent = false">子块正文</button><button :disabled="!parent || navigationLocked" :class="{ active: showParent }" :aria-pressed="showParent" @click="showParent = true">父级上下文 · 只读</button></div>
          <template v-if="display && !editing">
            <p v-if="display.context_header" class="draft-context">{{ display.context_header }}</p>
            <div class="draft-content-card"><RichDraftContent :key="result.draft_set_id || documentId" :content="display.content" :context-header="display.context_header" :scope="scope" :source-locations="display.source_locations" :source-start="display.source_start" :precise-location="display.precise_location" /></div>
          </template>
          <div v-if="embedded && display && !editing" class="draft-source">
            <strong>来源定位</strong>
            <span v-if="display.precise_location === false">来源位置供原文核对，当前修订不保证逐字定位。</span>
            <span v-if="!display.source_locations.length">无法定位到具体来源，请打开原文件核对。</span>
            <div v-for="(location, index) in sourceViews" :key="index" class="draft-source-location"><span>{{ location.label }} · {{ location.mapping }}</span><button class="text-button" @click="openSource(display.source_locations[index], display.content, display.precise_location !== false, $event)">{{ location.action }}</button><small v-if="location.bbox && display.precise_location !== false">来源区域归一化位置：{{ location.bbox.map(value => value.toFixed(3)).join(', ') }}</small></div>
            <span v-for="warning in display.warnings" :key="warning">{{ warningText(warning) }}</span>
          </div>
          <h4 v-if="embedded" class="draft-section-title">规则与索引</h4>
          <ChunkReview v-if="result.is_current && !showParent" :key="current.id" :embedded="embedded" :inert="batchBusy || !!quickBusyId" :chunk="current" :scope="scope" @updated="updateChunks([$event])" @editing="editing = $event" @busy="mutationBusy = $event" />
          <div v-if="!embedded && display && !editing" class="draft-source">
            <strong>来源定位</strong>
            <span v-if="display.precise_location === false">来源位置供原文核对，当前修订不保证逐字定位。</span>
            <span v-if="!display.source_locations.length">无法定位到具体来源，请打开原文件核对。</span>
            <div v-for="(location, index) in sourceViews" :key="index" class="draft-source-location"><span>{{ location.label }} · {{ location.mapping }}</span><button class="text-button" @click="source = { location: display.source_locations[index], quote: display.content, precise: display.precise_location !== false }">{{ location.action }}</button><small v-if="location.bbox">来源区域归一化位置：{{ location.bbox.map(value => value.toFixed(3)).join(', ') }}</small></div>
            <span v-for="warning in display.warnings" :key="warning">{{ warningText(warning) }}</span>
          </div>
        </section>
      </div>
      <p v-else class="empty-state">本草稿集合暂无分块，请查看处理任务或选择其他草稿版本。</p>
    </template>
    <template #footer>
      <footer class="modal-footer"><span>{{ editing ? '请保存或取消编辑后离开' : '草稿审核与确认' }}</span><t-button theme="default" variant="outline" :disabled="navigationLocked" @click="$emit('close')">关闭草稿预览</t-button></footer>
    </template>
  </component>
  <ParserReselect v-if="rebuilding && result" :document-id="documentId" :filename="result.filename" @close="rebuilding = false" @updated="refreshVersions" @view-draft="viewDraft" />
  <SourceReader v-if="source && result" :url="originalUrl" :generation-id="result.generation_id || undefined" :filename="result.filename" :location="source.location" :quote="source.quote" :precise="source.precise" @close="closeSourceReader" />
</template>
<style scoped>
.embedded-draft-workspace { display:flex; flex-direction:column; min-height:560px; height:calc(100dvh - 260px); }
@media(max-width:700px) { .embedded-draft-workspace { height:auto; min-height:0; } }
.draft-problem-summary { flex-shrink:0; margin:8px 0 0; padding:8px 12px; background:#fffaf0; border:1px solid #e2c994; border-radius:7px; color:#795218; font-size:12px; line-height:1.6; overflow-wrap:anywhere; }
.draft-problem-heading { display:flex; align-items:center; flex-wrap:wrap; gap:4px 12px; }
.draft-problem-heading p { flex:1; min-width:180px; margin:0; }
.draft-problem-list { max-height:30vh; overflow:auto; padding-top:8px; }
.draft-problem-list ul { padding-left:20px; margin:0 0 8px; }
.draft-problem-list li + li { margin-top:8px; }
.draft-problem-list p { margin:3px 0; }
.draft-local-diagnostics { flex-shrink:0; margin-top:8px; font-size:12px; max-height:30vh; overflow:auto; }
.draft-local-diagnostics > summary { cursor:pointer; }
.embedded-draft-workspace .draft-head-row { padding-bottom:8px; gap:6px 12px; }
.embedded-draft-workspace .draft-toolbar { gap:8px; }
.embedded-draft-workspace .draft-reading :deep(.section-tabs) { margin-bottom:12px; }
.draft-section-title { margin:18px 0 2px; padding-top:14px; border-top:1px solid var(--line); font-size:13px; color:#47634f; }
@media(max-width:1080px) {
  .embedded-draft-workspace { height:auto; min-height:560px; }
  .embedded-draft-workspace .draft-split { grid-template-columns:minmax(0,1fr); grid-template-rows:auto minmax(0,1fr); }
  .embedded-draft-workspace .draft-nav { max-height:none; border-right:0; border-bottom:1px solid var(--line); }
  .embedded-draft-workspace .draft-nav-list { max-height:clamp(140px,28dvh,240px); }
}
.draft-source-location { display:flex; flex-wrap:wrap; gap:4px 12px; overflow-wrap:anywhere; }
.draft-source-location small { flex-basis:100%; }
@media (max-width:700px) {
  :global(.draft-preview-dialog .t-dialog__body) { overflow:auto; }
  .embedded-draft-workspace { height:auto; min-height:0; }
  .embedded-draft-workspace .draft-split { flex:none; grid-template-columns:minmax(0,1fr); grid-template-rows:auto auto; overflow:visible; }
  .embedded-draft-workspace .draft-nav { max-height:none; }
  .embedded-draft-workspace .draft-nav-list { flex:none; max-height:clamp(160px, 32dvh, 300px); }
  .embedded-draft-workspace .draft-reading { overflow:visible; }
  .embedded-draft-workspace .draft-nav-progress { padding:10px 12px 8px; }
  .embedded-draft-workspace .draft-confirmall small { font-size:11px; line-height:1.45; }
  .embedded-draft-workspace .draft-chip { min-height:32px; padding:4px 9px; font-size:11px; }
  .embedded-draft-workspace .draft-nav-row .draft-mini,
  .embedded-draft-workspace .draft-pager button,
  .embedded-draft-workspace .draft-toolbar button,
  .embedded-draft-workspace .draft-source-location button { min-height:32px; }
  .embedded-draft-workspace .live-error { overflow-wrap:anywhere; }
  .embedded-draft-workspace .draft-problem-list { max-height:40dvh; }
}
@media (max-width:390px) {
  .embedded-draft-workspace .draft-reading { padding:10px 10px 18px; }
  .embedded-draft-workspace .draft-content-card { padding:12px 12px 16px; }
  .embedded-draft-workspace .draft-head-row { gap:4px 8px; }
}

/* UI1 embedded review reading surface. Non-embedded dialogs never match this root. */
.embedded-draft-workspace .draft-content-card {
  max-width:860px;
  margin-left:auto;
  margin-right:auto;
  line-height:1.8;
  color:#263f30;
}
.embedded-draft-workspace .draft-content-card :deep(.rich-markdown) {
  font-size:15px;
  line-height:1.8;
  color:#263f30;
}
.embedded-draft-workspace .draft-meta,
.embedded-draft-workspace .draft-head-row p,
.embedded-draft-workspace .draft-confirmall small,
.embedded-draft-workspace .draft-nav-progress p,
.embedded-draft-workspace .draft-nav-group {
  font-size:12px;
  color:#526e5b;
}
.embedded-draft-workspace .draft-context {
  font-size:12px;
  line-height:1.6;
  color:#526e5b;
}
/* UI3-A: 02 quick-confirm target size and focus, desktop only. */
@media (min-width:901px) {
  .embedded-draft-workspace .draft-nav-row { gap:6px; }
  .embedded-draft-workspace .draft-nav-item { min-height:36px; padding:9px 10px; }
  .embedded-draft-workspace .draft-mini {
    min-width:46px;
    min-height:30px;
    padding:5px 10px;
    font-size:12px;
    border-radius:7px;
  }
  .embedded-draft-workspace .draft-mini:focus-visible,
  .embedded-draft-workspace .draft-chip:focus-visible {
    outline:2px solid #0f563a;
    outline-offset:2px;
  }
}
.embedded-draft-workspace .section-tabs button:focus-visible,
.embedded-draft-workspace .draft-nav-item:focus-visible,
.embedded-draft-workspace .draft-reading:focus-visible,
.embedded-draft-workspace .draft-pager button:focus-visible,
.embedded-draft-workspace .draft-toolbar button:focus-visible,
.embedded-draft-workspace .draft-toolbar select:focus-visible {
  outline:2px solid #0f563a;
  outline-offset:2px;
}
</style>
