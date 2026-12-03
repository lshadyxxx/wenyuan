<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { isNavigationFailure, NavigationFailureType, onBeforeRouteLeave, onBeforeRouteUpdate, useRoute, useRouter } from 'vue-router'
import WorkspaceShell from '../../components/shared/WorkspaceShell.vue'
import WorkspaceTopbar from '../../components/shared/WorkspaceTopbar.vue'
import AppIcon from '../../components/shared/AppIcon.vue'
import DocumentIndexSummary from '../../components/knowledge-base/DocumentIndexSummary.vue'
import DraftPreview from '../../components/review/DraftPreview.vue'
import DocumentParsingDetails from '../../components/review/DocumentParsingDetails.vue'
import ParserReselect from '../../components/review/ParserReselect.vue'
import TaskTimeline from '../../components/tasks/TaskTimeline.vue'
import SourceReader from '../../components/source/SourceReader.vue'
import { ApiError, request } from '../../api/client'
import type { ApiSchemas } from '../../api/generated'
import { artifactUrl, canContinue, canRecoverUpload, canRetry, engineLabels, formatBytes, formatTime, getDocument, recoverUpload, resumeParsing, sourceUrl, taskDetail, taskLabels, type DocumentItem } from '../../api/documents'
import { getKnowledgeBase, type KnowledgeBase } from '../../api/knowledgeBases'
import { useServiceReadiness } from '../../composables/useServiceReadiness'
const route = useRoute(), router = useRouter()
const { status, refreshStatus } = useServiceReadiness()
type DetailTab = 'chunks' | 'processing'
const TABS: DetailTab[] = ['chunks', 'processing']
const doc = ref<DocumentItem>(), kb = ref<KnowledgeBase>(), attempts = ref<ApiSchemas['ParsingResponse'][]>([])
const loading = ref(true), error = ref(''), actionError = ref(''), actionBusy = ref(false), locked = ref(false), leaveNote = ref('')
const tab = ref<DetailTab>(route.query.tab === 'processing' ? 'processing' : 'chunks')
const tabFocus = ref<DetailTab>(tab.value)
const moreActions = ref<HTMLDetailsElement>()
const reader = ref(false), reparse = ref(false), editor = ref<InstanceType<typeof DraftPreview>>()
const readerOpener = ref<HTMLElement>(), reparseOpener = ref<HTMLElement>()
const pageRoot = ref<HTMLElement>()
const canSkipToBody = ref(false)
let skipObserver: MutationObserver | undefined
let skipSyncFrame = 0
const kbPath = computed(() => `/knowledge-bases/${encodeURIComponent(String(route.params.id))}`)
const original = computed(() => doc.value ? sourceUrl(doc.value.source_file_id) + '?version=' + doc.value.sha256 : '')
const draftQuery = computed(() => typeof route.query.draft === 'string' ? route.query.draft : '')
const noChunksDetail = computed(() => doc.value?.task.error_code === 'no_text_content'
  ? '已完成识别，但没有可提取的文字；可查看处理详情，或重新选择解析配置后再试。'
  : '当前没有可审核的分块草稿；请查看处理详情了解处理状态。')
let epoch = 0, focusEpoch = 0, inFlight = false, controller: AbortController | undefined, timer: ReturnType<typeof setInterval> | undefined
function navigate(page: string) { void router.push(page === 'models' ? '/services' : ['chat','new-chat'].includes(page) ? '/chat' : '/') }
function guard() { if (locked.value || actionBusy.value) { leaveNote.value = '请先保存或取消当前编辑，等待提交完成后离开。'; return false }; return true }
function activeElement() { return document.activeElement instanceof HTMLElement ? document.activeElement : null }
function visibleDraftReading() {
  const target = pageRoot.value?.querySelector<HTMLElement>('.draft-reading')
  return target && target.getClientRects().length > 0 ? target : null
}
function syncSkipAvailability() {
  canSkipToBody.value = Boolean(
    doc.value?.current_draft_set_id &&
    tab.value === 'chunks' &&
    !loading.value && !locked.value && !actionBusy.value &&
    visibleDraftReading()
  )
}
function scheduleSkipSync() {
  cancelAnimationFrame(skipSyncFrame)
  skipSyncFrame = requestAnimationFrame(syncSkipAvailability)
}
function skipToBody() {
  const target = visibleDraftReading()
  if (!target) { syncSkipAvailability(); return }
  target.scrollTo({ top: 0, left: 0 })
  target.scrollIntoView({ block: 'start' })
  target.focus({ preventScroll: true })
}
function tabElement(value: DetailTab) { return document.getElementById(`document-${value}-tab`) }
function fullyVisible(element: HTMLElement) {
  const rect = element.getBoundingClientRect()
  const view = window.visualViewport
  const left = view?.offsetLeft ?? 0, top = view?.offsetTop ?? 0
  const right = left + (view?.width ?? document.documentElement.clientWidth)
  const bottom = top + (view?.height ?? window.innerHeight)
  return rect.top >= top && rect.bottom <= bottom && rect.left >= left && rect.right <= right
}
async function takeTabFocus(value: DetailTab, source: HTMLElement | null, identity: string, run: number) {
  await nextTick()
  await new Promise<void>(resolve => {
    let settled = false
    const finish = () => { if (settled) return; settled = true; resolve() }
    const timer = setTimeout(finish, 50)
    requestAnimationFrame(() => { clearTimeout(timer); finish() })
  })
  if (run !== focusEpoch || tab.value !== value || document.hidden) return
  if (identity !== `${route.params.id}:${route.params.documentId}`) return
  const target = tabElement(value)
  const panel = document.getElementById(`document-${value}-panel`)
  if (!target || !panel || !target.getClientRects().length || !panel.getClientRects().length) return
  const current = activeElement()
  if (current && current !== document.body && current !== target && current !== source && !source?.contains(current)) return
  tabFocus.value = value
  target.focus({ preventScroll: true })
  if (!fullyVisible(target)) target.scrollIntoView({ block: 'center', inline: 'nearest' })
}
function changeTab(value: DetailTab, focusSource: HTMLElement | null = null, draftOverride?: string) {
  const run = ++focusEpoch
  if (!guard()) return false
  const identity = `${route.params.id}:${route.params.documentId}`
  const draft = value === 'processing'
    ? draftOverride !== undefined ? draftOverride : editor.value?.processingDraftSet() ?? draftQuery.value
    : draftQuery.value
  const previous = tab.value
  tab.value = value
  const navigation = router.replace({ query: { ...route.query, tab: value === 'processing' ? 'processing' : undefined, draft: draft || undefined } })
  void navigation.then(failure => {
    if (failure && !isNavigationFailure(failure, NavigationFailureType.duplicated)) {
      if (tab.value === value) tab.value = previous
      return
    }
    if (focusSource && run === focusEpoch && tab.value === value) void takeTabFocus(value, focusSource, identity, run)
  }).catch(() => { if (tab.value === value) tab.value = previous })
  return true
}
function switchFromTimeline(value: DetailTab) { changeTab(value, activeElement()) }
function switchFromEmptyState() { changeTab('processing', activeElement()) }
function onTabKeydown(event: KeyboardEvent, current: DetailTab) {
  if (locked.value || actionBusy.value || event.altKey || event.ctrlKey || event.metaKey) return
  let next: DetailTab | null = null
  if (event.key === 'ArrowRight' || event.key === 'ArrowDown') next = TABS[(TABS.indexOf(current) + 1) % TABS.length]
  else if (event.key === 'ArrowLeft' || event.key === 'ArrowUp') next = TABS[(TABS.indexOf(current) - 1 + TABS.length) % TABS.length]
  else if (event.key === 'Home') next = TABS[0]
  else if (event.key === 'End') next = TABS[TABS.length - 1]
  if (!next) return
  event.preventDefault()
  tabFocus.value = next
  tabElement(next)?.focus()
}
onBeforeRouteLeave(guard)
onBeforeRouteUpdate((to, from) => to.params.id !== from.params.id || to.params.documentId !== from.params.documentId || to.query.tab !== from.query.tab || to.query.draft !== from.query.draft ? guard() : true)
async function load(quiet = false) {
  if (quiet && inFlight) return
  const mine = ++epoch; inFlight = true; controller?.abort(); controller = new AbortController()
  const signal = controller.signal
  if (!quiet) loading.value = true
  try {
    const [item, knowledge] = await Promise.all([getDocument(String(route.params.documentId), String(route.params.id), signal), getKnowledgeBase(String(route.params.id))])
    if (mine !== epoch) return
    doc.value = item; kb.value = knowledge; error.value = ''
    if (!quiet) {
      try { const history = await request<ApiSchemas['ParsingResponse'][]>(`/api/v1/documents/${encodeURIComponent(item.id)}/parsing/attempts`, { signal }); if (mine === epoch) attempts.value = history }
      catch { if (mine === epoch) attempts.value = [] }
    }
  } catch (cause) { if (mine === epoch && !signal.aborted) { error.value = cause instanceof Error ? cause.message : '读取文档失败，请重试。'; if (cause instanceof ApiError && cause.status === 404) doc.value = undefined } }
  finally { if (mine === epoch) { loading.value = false; inFlight = false } }
}
function closeMore() { if (moreActions.value) moreActions.value.open = false }
async function restoreFocus(element?: HTMLElement | null) {
  if (!element) return
  await nextTick()
  await new Promise<void>(resolve => setTimeout(resolve, 0))
  if (document.hidden || !element.isConnected || !element.getClientRects().length) return
  const current = activeElement()
  if (current && current !== document.body && current !== element && current.isConnected && current.getClientRects().length) return
  element.focus({ preventScroll: true })
}
function openReader() { readerOpener.value = activeElement() || undefined; reader.value = true }
function closeReader() { reader.value = false; void restoreFocus(readerOpener.value) }
function showReparse() { closeMore(); reparse.value = true }
function openReparse() { reparseOpener.value = moreActions.value?.querySelector<HTMLElement>('summary') || activeElement() || undefined; showReparse() }
function closeReparse() { reparse.value = false; void restoreFocus(reparseOpener.value) }
function closeMoreOutside(event: PointerEvent) { if (moreActions.value && !moreActions.value.contains(event.target as Node)) closeMore() }
function showProcessing(setId: string) { changeTab('processing', activeElement(), setId) }
document.addEventListener('pointerdown', closeMoreOutside)
async function recover(kind: 'retry' | 'continue' | 'upload') {
  if (!doc.value || actionBusy.value) return
  actionBusy.value = true; actionError.value = ''
  try { if (kind === 'upload') await recoverUpload(doc.value.id); else await resumeParsing(doc.value.id, kind === 'continue'); await load() }
  catch (cause) { actionError.value = cause instanceof Error ? cause.message : '操作失败，请刷新核验。' }
  finally { actionBusy.value = false }
}
async function viewDraft(id: string) {
  if (!guard()) return
  const source = activeElement()
  reparse.value = false
  if (!changeTab('chunks', source)) return
  await nextTick()
  editor.value?.viewDraft(id)
}
watch(() => `${route.params.id}:${route.params.documentId}`, () => {
  focusEpoch++
  doc.value = undefined; kb.value = undefined; attempts.value = []; reader.value = false; reparse.value = false; locked.value = false
  tab.value = route.query.tab === 'processing' ? 'processing' : 'chunks'; tabFocus.value = tab.value
  void load()
}, { immediate:true })
watch(() => route.query.tab, value => {
  const next = value === 'processing' ? 'processing' : 'chunks'
  if (next === tab.value) return
  focusEpoch++
  tab.value = next
})
watch(tab, value => { tabFocus.value = value })
watch(() => doc.value?.current_draft_set_id, (value, previous) => { if (value && previous && value !== previous && !locked.value) void editor.value?.refresh() })
void refreshStatus()
timer = setInterval(() => { if (!document.hidden && !locked.value) void load(true) }, 5000)
onMounted(async () => {
  await nextTick()
  syncSkipAvailability()
  if (pageRoot.value) {
    skipObserver = new MutationObserver(scheduleSkipSync)
    skipObserver.observe(pageRoot.value, { childList: true, subtree: true, attributes: true, attributeFilter: ['style', 'class', 'hidden'] })
  }
})
watch([doc, tab, loading, locked, actionBusy], scheduleSkipSync)
onBeforeUnmount(() => { skipObserver?.disconnect(); cancelAnimationFrame(skipSyncFrame) })
onBeforeUnmount(() => { document.removeEventListener('pointerdown', closeMoreOutside); epoch++; focusEpoch++; controller?.abort(); clearInterval(timer) })
</script>
<template>
  <WorkspaceShell page="knowledge" live ui2 @navigate="navigate">
    <template #history><div class="history-heading">最近对话</div><button class="history-unavailable" @click="router.push('/chat')">查看已保存的对话</button></template>
    <WorkspaceTopbar crumb="知识库" home-to="/" :status="status" :detail-name="kb?.name || '当前知识库'" :detail-to="kbPath" current-name="文档详情" />
    <main ref="pageRoot" class="page document-detail-page">
      <router-link class="back-link" :to="kbPath">返回当前知识库</router-link>
      <p v-if="leaveNote" class="live-error" role="alert">{{ leaveNote }}</p>
      <div v-if="error" class="live-error" role="alert"><span>{{ error }}</span><button class="text-button" @click="load()">重试</button></div>
      <p v-if="loading && !doc" class="empty-state" role="status">正在读取文档…</p>
      <template v-if="doc">
        <div class="page-heading document-heading">
          <div class="document-detail-title"><AppIcon name="file" :size="24" /><div class="document-title-text"><h1>{{ doc.filename }}</h1><p>{{ formatBytes(doc.size_bytes) }} · {{ formatTime(doc.created_at) }}<template v-if="!doc.current_draft_set_id || doc.task.error_code === 'no_text_content'"> · {{ doc.task.error_code === 'no_text_content' ? '已完成识别，未发现可提取文字' : taskLabels[doc.task.status] }}</template></p></div></div>
          <div class="document-detail-actions"><button v-if="doc.current_draft_set_id && tab === 'chunks'" type="button" class="ui2-draft-skip" :disabled="!canSkipToBody" @click="skipToBody">跳到正文</button><t-button variant="outline" @click="openReader">查看原文</t-button><details ref="moreActions" class="document-more" @keydown.esc.stop="closeMore(); moreActions?.querySelector('summary')?.focus()"><summary aria-label="更多文档操作">更多</summary><div class="document-more-actions"><a :href="original + '&download=true'" @click="closeMore">下载原文</a><button type="button" :disabled="locked" @click="openReparse">重新解析</button></div></details></div>
          <DocumentIndexSummary v-if="doc.current_draft_set_id && doc.task.error_code !== 'no_text_content'" :key="`${doc.id}:${doc.current_draft_set_id}`" class="document-index-summary" compact :document-id="doc.id" :task="doc.task" />
        </div>
        <div class="section-tabs" role="tablist" aria-label="文档详情" aria-orientation="horizontal">
          <button id="document-chunks-tab" role="tab" :aria-selected="tab === 'chunks'" aria-controls="document-chunks-panel" :class="{active: tab === 'chunks'}" :tabindex="tabFocus === 'chunks' ? 0 : -1" :disabled="locked" @focus="tabFocus = 'chunks'" @keydown="onTabKeydown($event, 'chunks')" @click="changeTab('chunks')">分块内容</button>
          <button id="document-processing-tab" role="tab" :aria-selected="tab === 'processing'" aria-controls="document-processing-panel" :class="{active: tab === 'processing'}" :tabindex="tabFocus === 'processing' ? 0 : -1" :disabled="locked" @focus="tabFocus = 'processing'" @keydown="onTabKeydown($event, 'processing')" @click="changeTab('processing')">处理详情</button>
        </div>
        <section v-show="tab === 'chunks'" id="document-chunks-panel" role="tabpanel" aria-labelledby="document-chunks-tab">
          <DraftPreview v-if="doc.current_draft_set_id" :key="doc.id" ref="editor" :document-id="doc.id" :source-version="doc.sha256" :initial-draft-set="draftQuery" embedded @locked="locked = $event" @processing="showProcessing" />
          <div v-else class="empty-state"><h3>{{ doc.task.error_code === 'no_text_content' ? '已完成识别，未发现可提取文字' : '尚无可审核分块' }}</h3><p>{{ noChunksDetail }}</p><button class="text-button" @click="switchFromEmptyState">查看处理详情</button></div>
        </section>
        <section v-if="tab === 'processing'" id="document-processing-panel" role="tabpanel" aria-labelledby="document-processing-tab">
          <div class="document-processing-summary"><div><strong>{{ taskLabels[doc.task.status] }}</strong><p>{{ doc.task.error_code === 'no_text_content' ? '已完成识别，未发现可提取文字' : taskDetail(doc.task) }}</p></div><div class="document-recovery-actions"><button v-if="doc.task.error_code !== 'no_text_content' && canRetry(doc.task)" class="text-button" :disabled="actionBusy" @click="recover('retry')">重试解析</button><button v-if="canRecoverUpload(doc.task)" class="text-button" :disabled="actionBusy" title="先核对原任务，仅远端仍等待文件且链接有效时补传" @click="recover('upload')">核对并补传原文</button><button v-if="canContinue(doc.task)" class="text-button" :disabled="actionBusy" @click="recover('continue')">继续原任务</button><button class="text-button" :disabled="actionBusy" @click="load()">刷新处理记录</button></div></div>
          <p v-if="actionError" class="live-error" role="alert">{{ actionError }}</p>
          <DocumentParsingDetails :document-id="doc.id" :draft-set-id="draftQuery" />
          <TaskTimeline :task-id="doc.task.id" @close="switchFromTimeline('chunks')" @open-draft="switchFromTimeline('chunks')" />
          <details class="document-attempt-history"><summary>解析尝试与保留产物（{{ attempts.length }} 次）</summary><ol><li v-for="attempt in attempts" :key="attempt.id"><strong>第 {{ attempt.sequence }} 次 · {{ engineLabels[attempt.parser as keyof typeof engineLabels] || attempt.parser }}</strong><span v-if="attempt.is_current"> · 当前尝试</span><p>{{ formatTime(attempt.created_at) }}<template v-if="attempt.mineru_mode"> · {{ attempt.mineru_mode }}</template></p><ul><li v-for="artifact in attempt.artifacts" :key="artifact.id"><a :href="artifactUrl(doc.id, artifact.id)">{{ artifact.name }}</a></li></ul></li></ol></details>
        </section>
        <SourceReader v-if="reader" :url="original" :filename="doc.filename" :format="doc.format" @close="closeReader" />
        <ParserReselect v-if="reparse" :document-id="doc.id" :filename="doc.filename" @close="closeReparse" @updated="load()" @view-draft="viewDraft" />
      </template>
    </main>
  </WorkspaceShell>
</template>
<style scoped>
.document-detail-page { padding-top:16px; }
.document-heading { gap:10px 20px; flex-wrap:wrap; margin:12px 0 16px; align-items:center; }
.document-detail-title { display:flex; flex:1; gap:10px; min-width:0; align-items:flex-start; }
.document-title-text { min-width:0; }
.document-detail-title h1 { font-size:21px; line-height:1.4; overflow-wrap:anywhere; }
.document-detail-title p { font-size:12px; color:var(--muted); margin-top:3px; }
.document-index-summary { flex-basis:100%; }
.document-detail-actions { display:flex; gap:12px; align-items:center; flex-shrink:0; }
.document-more { position:relative; font-size:13px; }
.document-more summary { cursor:pointer; padding:9px 12px; border-radius:6px; color:var(--text); }
.document-more-actions { position:absolute; right:0; top:100%; z-index:10; display:grid; min-width:148px; padding:4px; background:var(--white,#fff); border:1px solid var(--line); border-radius:8px; }
.document-more-actions a,.document-more-actions button { padding:10px 12px; border:0; background:transparent; font:inherit; text-align:left; color:var(--text); white-space:nowrap; text-decoration:none; }
.document-more-actions a:hover,.document-more-actions button:hover { background:var(--green-light,#edf6ef); }
.document-more-actions button:disabled { opacity:.5; cursor:not-allowed; }
.document-processing-summary { display:flex; flex-wrap:wrap; justify-content:space-between; gap:16px; padding:16px 0; }
.document-processing-summary p { margin-top:8px; font-size:13px; line-height:1.7; }
.document-recovery-actions { display:flex; flex-wrap:wrap; gap:12px; }
.document-attempt-history { margin-top:24px; padding-top:16px; border-top:1px solid var(--line); line-height:1.8; }
.document-attempt-history summary { cursor:pointer; }
.document-attempt-history li { margin:8px 0; overflow-wrap:anywhere; }
.document-detail-page :focus-visible { outline:2px solid var(--green,#207c4a); outline-offset:3px; }
@media(max-width:700px) { .document-heading { gap:10px; }.document-detail-title { flex-basis:100%; }.document-detail-title h1 { font-size:19px; }.document-detail-actions { width:100%; }.document-detail-page { padding-inline:16px; } }
</style>
