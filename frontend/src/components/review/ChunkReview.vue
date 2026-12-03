<script setup lang="ts">
import { computed, onUnmounted, ref, watch } from 'vue'
import { ApiError } from '../../api/client'
import { checkChunk, confirmChunk, confirmationInput, getChunk, saveChunk, toggleChunk, chunkStatus, type DraftChunk, type Review } from '../../api/review'
import { getIndexStatus, retryIndex, indexLabels, type IndexStatus } from '../../api/indexing'
import RichDraftContent from './RichDraftContent.vue'
import MissingContentAcceptance from './MissingContentAcceptance.vue'
import type { DraftResourceScope } from '../../utils/draftMarkdown'
const props = defineProps<{ chunk: DraftChunk; scope: DraftResourceScope; embedded?: boolean }>()
const emit = defineEmits<{ updated: [chunk: DraftChunk]; editing: [value: boolean]; busy: [value: boolean] }>()
const report = ref<Review>(), checking = ref(false), busy = ref(false), error = ref(''), notice = ref('')
const editing = ref(false), text = ref(''), base = ref<DraftChunk>(), conflict = ref(false), latest = ref<DraftChunk>()
const acceptedMissing = ref(false)
const missingSegments = computed(() => report.value?.chunk.missing_segments || props.chunk.missing_segments || [])
const accepted = ref<string[]>([]), showPreview = ref(false), stale = ref(false)
const saveNotice = ref('')
const indexState = ref<IndexStatus>(), indexError = ref('')
let indexTimer: ReturnType<typeof setInterval> | undefined, indexEpoch = 0, indexBusy = false
async function loadIndex() {
  if (indexBusy) return
  const id = props.chunk.id, run = indexEpoch; indexBusy = true
  try { const result = await getIndexStatus(id); if (run === indexEpoch) { const previous = indexState.value; indexState.value = result; indexError.value = '';
    if (!editing.value && (!previous || previous.status !== result.status || previous.active_revision_id !== result.active_revision_id || previous.searchable !== result.searchable || props.chunk.index_status !== result.status)) {
      const fresh = await getChunk(id); if (run === indexEpoch && !editing.value) emit('updated', fresh)
    } } }
  catch (cause) { if (run === indexEpoch) indexError.value = cause instanceof Error ? cause.message : '索引状态读取失败' }
  finally { indexBusy = false }
}
async function retry() {
  if (!indexState.value?.index_id || busy.value) return
  busy.value = true; indexError.value = ''
  try { indexState.value = await retryIndex(props.chunk.id, indexState.value.index_id) }
  catch (cause) { indexError.value = cause instanceof Error ? cause.message : '重试失败，请刷新状态' }
  finally { busy.value = false }
}
watch(() => props.chunk.id, () => { saveNotice.value = ''; indexEpoch++; indexState.value = undefined; indexError.value = ''; void loadIndex() }, { immediate: true })
indexTimer = setInterval(() => { if (!document.hidden) void loadIndex() }, 3000)
let epoch = 0, controller: AbortController | undefined
const warningCodes = computed(() => report.value?.check.checks.filter(i => i.severity === 'warning' && i.code !== 'partial_parse_missing_content').map(i => i.code) || [])
function shortRevision(value?: string | null) { return value ? (value.length > 12 ? value.slice(0, 12) + '…' : value) : '' }
const confirmedTarget = computed(() => props.chunk.confirmed_revision_id || '')
const confirmedIsCurrent = computed(() => !!confirmedTarget.value && confirmedTarget.value === props.chunk.revision_id)
const currentState = computed(() => !confirmedTarget.value ? '尚未确认' : confirmedIsCurrent.value ? '已确认当前修订' : '当前草稿已变化，尚未确认')
const confirmedLabel = computed(() => confirmedIsCurrent.value ? `r${props.chunk.revision}` : confirmedTarget.value ? `修订 ${shortRevision(confirmedTarget.value)}` : '尚未确认')
const targetStatus = computed(() => {
  if (!confirmedTarget.value) return '尚未确认'
  if (indexError.value) return '已确认 · 索引状态未知'
  if (!indexState.value) return '已确认 · 正在读取索引状态'
  const label = indexLabels[indexState.value.status] || indexState.value.status
  const target = label.startsWith('已确认') ? label : `已确认 · ${label}`
  const disabled = indexState.value.enabled === false ? ' · 已停用' : ''
  return (indexState.value.revision_id && indexState.value.revision_id !== confirmedTarget.value ? `${target}（索引记录对应其他修订）` : target) + disabled
})
const activeRevision = computed(() => indexState.value?.active_revision_id || '')
const activeLabel = computed(() => !activeRevision.value ? '尚无生效修订' : activeRevision.value === props.chunk.revision_id ? `r${props.chunk.revision}` : `旧修订 ${shortRevision(activeRevision.value)}`)
const activeStatus = computed(() => {
  if (!indexState.value) return '正在读取索引状态'
  if (!activeRevision.value) return '当前不可检索'
  return indexState.value.searchable ? '具备检索资格' : '不具备检索资格'
})
const canConfirm = computed(() => report.value && !report.value.check.blocker_count && !busy.value && !checking.value && !editing.value && (!missingSegments.value.length || acceptedMissing.value) && warningCodes.value.every(code => accepted.value.includes(code)))
watch(editing, value => emit('editing', value))
watch(busy, value => emit('busy', value))
async function inspect() {
  controller?.abort(); controller = new AbortController(); const signal = controller.signal, run = ++epoch, chunk = props.chunk
  report.value = undefined; accepted.value = []; acceptedMissing.value = false; stale.value = false; error.value = ''; checking.value = true
  try { const result = await checkChunk(chunk, signal); if (run === epoch) report.value = result }
  catch (cause) { if (run === epoch && !signal.aborted) { error.value = cause instanceof Error ? cause.message : '检查失败，请重试。'; stale.value = cause instanceof ApiError && cause.status === 409 } }
  finally { if (run === epoch) checking.value = false }
}
watch(() => [props.chunk.id, props.chunk.revision_id], () => { editing.value = false; notice.value = ''; conflict.value = false; latest.value = undefined; void inspect() }, { immediate: true })
function edit() { base.value = { ...props.chunk }; text.value = props.chunk.content; editing.value = true; showPreview.value = false; error.value = ''; saveNotice.value = ''; conflict.value = false; latest.value = undefined }
async function save() {
  if (!base.value || busy.value) return
  busy.value = true; error.value = ''; saveNotice.value = ''
  try {
    const result = await saveChunk(base.value.id, { expected_edit_version: base.value.edit_version!, expected_revision_id: base.value.revision_id, content: text.value })
    report.value = result; accepted.value = []; acceptedMissing.value = false; editing.value = false; emit('updated', result.chunk); notice.value = '正文已保存；请查看新修订的检查结果，再人工确认。'; saveNotice.value = `正文已保存为新修订 r${result.chunk.revision}；旧检查与接受项已失效，尚未确认。请查看新修订检查结果后再确认。`
  } catch (cause) { error.value = cause instanceof Error ? cause.message : '保存失败'; conflict.value = cause instanceof ApiError && cause.status === 409 }
  finally { busy.value = false }
}
async function reloadBase() {
  if (!base.value) return
  busy.value = true
  try { latest.value = await getChunk(base.value.id); base.value = latest.value; conflict.value = false; error.value = '已读取最新正文，您的输入保留。请比较下方最新正文，再决定是否保存。' }
  catch (cause) { error.value = cause instanceof Error ? cause.message : '读取失败' }
  finally { busy.value = false }
}
async function confirm() {
  if (!report.value || !canConfirm.value) return
  busy.value = true; error.value = ''; saveNotice.value = ''
  try { const { chunk_id: _, ...payload } = confirmationInput(report.value, true); const result = await confirmChunk(props.chunk.id, { ...payload, accept_missing_content: acceptedMissing.value }); emit('updated', result.chunk); void loadIndex(); notice.value = '已确认当前修订，已登记索引目标；请查看下方持久化索引状态。' }
  catch (cause) { error.value = cause instanceof Error ? cause.message : '确认失败'; if (cause instanceof ApiError && cause.status === 409) { report.value = undefined; accepted.value = []; stale.value = true } }
  finally { busy.value = false }
}
async function reloadCurrent() {
  busy.value = true; error.value = ''
  try { const current = await getChunk(props.chunk.id); stale.value = false; emit('updated', current); if (current.revision_id === props.chunk.revision_id) await inspect() }
  catch (cause) { error.value = cause instanceof Error ? cause.message : '读取失败' }
  finally { busy.value = false }
}
async function toggle() {
  busy.value = true; error.value = ''
  try {
    const result = await toggleChunk(props.chunk, !props.chunk.enabled); emit('updated', result)
    if (indexState.value) indexState.value = { ...indexState.value, enabled: !!result.enabled, searchable: result.enabled === true ? indexState.value.searchable : false }
    void loadIndex()
    notice.value = result.enabled ? '分块已启用；仍需确认并完成索引才能检索。' : '分块已停用；仍可编辑、检查和确认，成功后保持停用。'
  }
  catch (cause) { error.value = cause instanceof Error ? cause.message : '切换失败'; stale.value = cause instanceof ApiError && cause.status === 409 }
  finally { busy.value = false }
}
onUnmounted(() => { indexEpoch++; if (indexTimer) clearInterval(indexTimer); epoch++; controller?.abort(); emit('editing', false); emit('busy', false) })
</script>
<template>
  <section class="chunk-review" :class="{ embedded }" aria-label="分块编辑与规则检查">
    <div class="chunk-review-heading"><div><strong v-if="embedded">当前草稿 · 修订 {{ chunk.revision }}</strong><strong v-else>修订 {{ chunk.revision }} · {{ chunkStatus(chunk) }}</strong><p v-if="embedded">{{ chunk.enabled ? '已启用' : '已停用' }} · {{ currentState }}</p><p v-else>{{ chunk.enabled ? '已启用' : '已停用' }} · {{ indexState?.active_revision_id ? '已有生效修订' : '尚无生效修订' }} · {{ indexState?.searchable ? '生效修订具备检索资格' : '当前不可检索' }}</p></div><button class="text-button" :disabled="busy || editing" @click="edit">编辑 Markdown 正文</button></div>
    <div v-if="embedded" class="review-state-grid" aria-label="确认、索引与生效状态">
      <div class="review-state"><span>当前草稿</span><b>r{{ chunk.revision }}</b><small>{{ currentState }}</small></div>
      <div class="review-state"><span>确认目标</span><b>{{ confirmedLabel }}</b><small>{{ targetStatus }}</small></div>
      <div class="review-state"><span>生效修订</span><b>{{ indexError ? '未知' : indexState ? activeLabel : '读取中' }}</b><small>{{ indexError ? '索引状态读取失败，不能判断当前可检索性' : activeStatus }}</small></div>
    </div>
    <div v-if="!embedded && indexState" class="review-report" aria-label="分块索引状态"><strong>{{ indexLabels[indexState.status] || indexState.status }}{{ !indexState.enabled ? ' · 已停用' : '' }}</strong><p>阶段 {{ indexState.phase || '尚未登记' }} · token {{ indexState.token_count ?? '—' }} · 重试 {{ indexState.retry_count }} 次</p><p v-if="indexState.error_message" role="alert">{{ indexState.error_message }}</p><p v-if="indexState.active_revision_id && indexState.active_revision_id !== chunk.revision_id">当前草稿尚未替换旧生效修订；旧版是否参与检索由启停状态决定。</p><button v-if="indexState.can_retry" class="text-button" :disabled="busy || editing" @click="retry">仅重试此分块索引</button></div>
    <div v-if="embedded && indexState && !indexError" class="review-report" aria-label="分块索引状态"><strong>{{ indexLabels[indexState.status] || indexState.status }}{{ !indexState.enabled ? ' · 已停用' : '' }}</strong><p>索引目标 {{ indexState.revision_id ? shortRevision(indexState.revision_id) : '尚未登记' }} · 阶段 {{ indexState.phase || '尚未登记' }} · token {{ indexState.token_count ?? '—' }} · 重试 {{ indexState.retry_count }} 次</p><p v-if="indexState.error_message" role="alert">{{ indexState.error_message }}</p><p v-if="indexState.active_revision_id && indexState.active_revision_id !== chunk.revision_id">旧修订 {{ shortRevision(indexState.active_revision_id) }} 仍生效；当前草稿尚未接替它为生效修订。</p><button v-if="indexState.can_retry" class="text-button" :disabled="busy || editing" @click="retry">仅重试此分块索引</button></div>
    <p v-if="!embedded && indexError" class="live-error" role="alert">{{ indexError }}<button class="text-button" @click="loadIndex">刷新索引状态</button></p>
    <div v-if="embedded && indexError" class="live-error" role="alert"><strong>索引状态未知</strong><span>未能读取当前索引与生效修订，不能判断是否可检索。</span><small>{{ indexError }}</small><button class="text-button" @click="loadIndex">重新读取索引状态</button></div>
    <p v-if="embedded && saveNotice" class="review-notice review-save-notice" role="status">{{ saveNotice }}</p>
    <p v-if="notice" class="review-notice" role="status">{{ notice }}</p>
    <div v-if="error" class="live-error" role="alert">{{ error }}<button v-if="conflict && editing" class="text-button" :disabled="busy" @click="reloadBase">读取最新修订并保留输入</button><button v-if="stale && !editing" class="text-button" :disabled="busy" @click="reloadCurrent">读取最新状态并重新检查</button></div>
    <form v-if="editing" class="chunk-editor" @submit.prevent="save">
      <p>保存为新的不可变修订。旧确认目标与生效正文保留；保存不会启用分块。</p>
      <label :for="'chunk-editor-' + chunk.id">Markdown 正文</label><textarea :id="'chunk-editor-' + chunk.id" v-model="text" aria-label="编辑分块 Markdown 正文" :disabled="busy" rows="12" maxlength="400000" />
      <div class="review-actions"><span>{{ Array.from(text).length.toLocaleString() }} 码点</span><button type="button" class="text-button" @click="showPreview = !showPreview">{{ showPreview ? '隐藏编辑预览' : '预览修改效果' }}</button><button type="button" class="text-button" :disabled="busy" @click="editing = false">取消编辑</button><t-button type="submit" :loading="busy" :disabled="conflict || busy || Array.from(text).length > 200000">保存新修订</t-button></div>
      <RichDraftContent v-if="showPreview" :content="text" :scope="scope" :context-header="chunk.context_header" :source-locations="chunk.source_locations" :source-start="chunk.source_start" :precise-location="false" />
      <details v-if="latest" open><summary>其他操作保存的最新正文 · 修订 {{ latest.revision }}</summary><pre class="draft-markdown">{{ latest.content }}</pre></details>
    </form>
    <template v-else>
      <p v-if="checking" role="status">正在检查当前修订…</p>
      <div v-if="report" class="review-report" :data-status="report.check.status">
        <strong>{{ report.check.blocker_count ? '存在阻断项' : report.check.warning_count ? '存在待接受警告' : '规则检查通过' }}</strong>
        <MissingContentAcceptance v-model="acceptedMissing" :segments="missingSegments" :disabled="busy || checking" />
        <ul v-if="report.check.checks.length"><li v-for="issue in report.check.checks.filter(issue => issue.code !== 'partial_parse_missing_content')" :key="issue.code" :class="'review-' + issue.severity"><label v-if="issue.severity === 'warning'"><input v-model="accepted" type="checkbox" :value="issue.code" :disabled="busy" />接受此警告：{{ issue.message }}</label><span v-else>{{ issue.severity === 'blocker' ? '阻断：' : '提示：' }}{{ issue.message }}</span><small v-if="issue.related_chunk_ids?.length">关联 {{ issue.related_chunk_ids?.length }} 个分块</small></li></ul>
        <small>规则 {{ report.check.rules_version }} · 正文 SHA-256 {{ report.check.body_hash.slice(0, 12) }} · 报告 {{ report.check.id.slice(0, 8) }}</small>
      </div>
      <div class="review-actions"><button class="text-button" :disabled="busy || checking" @click="inspect">重新检查</button><button class="text-button" :disabled="busy || checking" @click="toggle">{{ chunk.enabled ? '停用此分块' : '启用此分块' }}</button><t-button :disabled="!canConfirm" :loading="busy" @click="confirm">{{ chunk.confirmed_revision_id === chunk.revision_id ? '再次确认当前修订' : '仅确认此分块' }}</t-button></div>
    </template>
  </section>
</template>

<style scoped>
.review-state-grid { display:grid; grid-template-columns:repeat(3,minmax(0,1fr)); gap:8px; margin:10px 0 12px; }
.review-state { min-width:0; padding:8px 10px; border:1px solid var(--line); border-radius:7px; background:#fbfcfb; }
.review-state span, .review-state small { display:block; overflow-wrap:anywhere; }
.review-state span { font-size:11px; color:var(--muted); }
.review-state b { display:block; margin:3px 0; font-size:13px; overflow-wrap:anywhere; }
.review-state small { font-size:11px; line-height:1.5; color:#607869; }
.review-save-notice { border-left:3px solid #0bb962; }
.chunk-review.embedded { margin:0; padding:14px 0 0; border:0; border-top:1px solid var(--line); border-radius:0; background:transparent; }
.chunk-review.embedded .review-state { background:#f8faf8; }
@media(max-width:700px) {
  .review-state-grid { grid-template-columns:1fr; gap:6px; }
  .chunk-review.embedded .chunk-review-heading { flex-wrap:wrap; gap:6px 10px; }
  .chunk-review.embedded .review-actions { gap:8px; }
  .chunk-review.embedded .review-actions .text-button,
  .chunk-review.embedded .review-actions .t-button { min-height:36px; }
  .chunk-review.embedded .chunk-editor textarea { font-size:14px; }
}

/* UI1 embedded review state: 12/14/12 with an accessible muted ink. */
.chunk-review.embedded .review-state span { font-size:12px; line-height:1.6; color:#526e5b; }
.chunk-review.embedded .review-state b { font-size:14px; }
.chunk-review.embedded .review-state small { font-size:12px; line-height:1.6; color:#526e5b; }
.chunk-review.embedded button:focus-visible,
.chunk-review.embedded textarea:focus-visible,
.chunk-review.embedded :deep(.t-button:focus-visible) {
  outline:2px solid #0f563a;
  outline-offset:2px;
}
</style>
