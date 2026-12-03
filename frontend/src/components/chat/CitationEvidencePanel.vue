<script setup lang="ts">
import { computed, nextTick, ref, toRef, watch } from 'vue'
import AppIcon from '../shared/AppIcon.vue'
import { sourceKind, sourceName, type CitationEvidence, type Evidence, type EvidenceLocation, type EvidenceSegment, type SourceReference } from '../../api/qa'
import SourcePreview from '../source/SourcePreview.vue'
import { fileFormat } from '../source/previewModel'
import { sourceLocationLocator, sourceLocationView } from '../../utils/sourceLocator'
import { renderDraftMarkdown } from '../../utils/draftMarkdown'
import { citationFields, citationPathLabel } from './citationPresentation'
import { evidencePanelId, evidenceTabId, formatRefNo } from './evidenceSelection'
import {
  fileStatusMessage, missingSourceIdentity, retryableFileStatus, sourceUrlFor, useCitationSource,
} from '../../composables/citationSource'

const props = withDefaults(defineProps<{
  messageId: string
  evidence: CitationEvidence
  references: CitationEvidence[]
  citedReferences: CitationEvidence[]
  selectedRefNo: number
  mode?: 'modal' | 'rail'
}>(), { mode: 'modal' })
const emit = defineEmits<{ select: [refNo: number]; 'return-to-answer': []; close: [] }>()

const { state: fileState, check } = useCitationSource(toRef(props, 'evidence'))
const tabStrip = ref<HTMLElement>()
const tabRefs = new Map<number, HTMLElement>()
const preview = ref<{ location?: EvidenceLocation; quote: string; precise: boolean }>()
const previewHost = ref<HTMLElement>()
let previewFocus: HTMLElement | null = null

const attachment = computed(() => sourceKind(props.evidence) === 'attachment')
const legacy = computed(() => attachment.value ? undefined : props.evidence as Evidence)
const frozen = computed<SourceReference | undefined>(() =>
  'version' in props.evidence && props.evidence.version === 2 ? props.evidence as SourceReference : undefined)
const filename = computed(() => sourceName(props.evidence))
const sourceFormat = computed(() => props.evidence.source_format || fileFormat(filename.value) || (legacy.value?.source_page_count || legacy.value?.page_ranges?.length ? 'pdf' : ''))
const isPdf = computed(() => sourceFormat.value === 'pdf')
const coverage = computed(() => frozen.value?.coverage || {})
const missingUnits = computed(() => Array.isArray(coverage.value.missing) ? coverage.value.missing : [])
const limitations = computed(() => Array.isArray(coverage.value.limitations) ? coverage.value.limitations : [])
const identityMissing = computed(() => missingSourceIdentity(props.evidence))
const json = (value: unknown) => JSON.stringify(value, null, 2)
const panelId = computed(() => evidencePanelId(props.messageId))

const citedNumbers = computed(() => new Set(props.citedReferences.map(value => value.ref_no)))
const isCited = (refNo: number) => citedNumbers.value.has(refNo)
const otherReferences = computed(() => props.references.filter(value => !citedNumbers.value.has(value.ref_no)))
const tabLabel = (value: CitationEvidence) =>
  '引用 ' + formatRefNo(value.ref_no) + '，' + sourceName(value) + '，' + (citedNumbers.value.has(value.ref_no) ? '答案已引用' : '未直接引用')

const sourceUrl = computed(() => sourceUrlFor(props.evidence))
const pages = computed(() => {
  if (!isPdf.value || !['located', 'partial'].includes(props.evidence.location_status)) return []
  const raw = legacy.value?.page_ranges || (attachment.value
    ? (props.evidence.source_locations?.flatMap(location => {
      const locator = sourceLocationLocator(location)
      return locator?.kind === 'page' ? [{ start: locator.page, end: locator.page }] : []
    }) || []).filter((page, index, values) => values.findIndex(value => value.start === page.start) === index)
    : [])
  return raw.filter(page => Number.isSafeInteger(page.start) && Number.isSafeInteger(page.end) && page.start >= 1 &&
    page.end >= page.start && (!legacy.value?.source_page_count || page.end <= legacy.value.source_page_count))
})
const pageLabel = (page: { start: number; end: number }) => page.start === page.end ? String(page.start) : page.start + '–' + page.end

const positionText = computed(() => {
  const status = props.evidence.location_status
  if (isPdf.value) {
    if (status === 'located') return pages.value.length
      ? '位置已记录 · 原文页码：' + pages.value.map(pageLabel).join('、')
      : '位置已记录，但没有可核验的页码；可打开整份原文件核对'
    if (status === 'partial') return pages.value.length
      ? '部分正文无法定位到具体页；已核验页码：' + pages.value.map(pageLabel).join('、')
      : '部分正文无法定位到具体页；可打开整份原文件核对'
    if (status === 'unavailable') return '无法定位到具体页，可打开整份原文件核对'
    return '位置状态未记录；不能据此生成页码、高亮或精确跳转'
  }
  if (status === 'located') return '来源结构已记录，可打开原件核验文字或区域'
  if (status === 'partial') return '部分覆盖，仍有正文未定位'
  if (status === 'unavailable') return '来源位置不可用，可打开整份原件核对'
  return '位置状态未记录；不能据此生成结构定位'
})
const fileMessage = computed(() => fileStatusMessage(fileState.value))
const canRetry = computed(() => retryableFileStatus(fileState.value.status))
const fileAlert = computed(() => ['network_error', 'http_error'].includes(fileState.value.status))
const checking = computed(() => fileState.value.status === 'checking')

function setTabRef(refNo: number, element: unknown) {
  if (element instanceof HTMLElement) tabRefs.set(refNo, element)
  else tabRefs.delete(refNo)
}
function revealTab(refNo: number) {
  const active = tabRefs.get(refNo), strip = tabStrip.value
  if (!active || !strip) return
  if (active.offsetLeft < strip.scrollLeft) strip.scrollLeft = active.offsetLeft - 8
  else if (active.offsetLeft + active.offsetWidth > strip.scrollLeft + strip.clientWidth) {
    strip.scrollLeft = active.offsetLeft + active.offsetWidth - strip.clientWidth + 8
  }
}
function focusTab(refNo: number) {
  revealTab(refNo)
  tabRefs.get(refNo)?.focus({ preventScroll: true })
}
function choose(refNo: number, moveFocus = false) {
  if (refNo !== props.selectedRefNo) emit('select', refNo)
  if (moveFocus) void nextTick(() => focusTab(refNo))
}
function onTabKey(event: KeyboardEvent) {
  const numbers = props.references.map(value => value.ref_no)
  if (!numbers.length) return
  const index = Math.max(0, numbers.indexOf(props.selectedRefNo))
  let next = -1
  if (event.key === 'ArrowRight') next = (index + 1) % numbers.length
  else if (event.key === 'ArrowLeft') next = (index - 1 + numbers.length) % numbers.length
  else if (event.key === 'Home') next = 0
  else if (event.key === 'End') next = numbers.length - 1
  else return
  event.preventDefault()
  choose(numbers[next]!, true)
}

const segments = computed(() => legacy.value?.segments?.length ? legacy.value.segments : [{
  chunk_id: '', revision_id: legacy.value?.revision_id || '', actual_text: props.evidence.actual_text,
  content_hash: props.evidence.content_hash, source_locations: props.evidence.source_locations,
  precise_location: props.evidence.precise_location,
}])
const presented = computed(() => segments.value.map(segment => ({ ...segment, fields: citationFields(segment.actual_text, sourceFormat.value) })))
function locationLabel(location: EvidenceLocation) {
  const view = sourceLocationView(location, sourceUrl.value)
  return view.target?.kind === 'json_path' ? citationPathLabel(view.target.path) || '字段位置' : view.label
}
const markdown = (text: string) => renderDraftMarkdown(text, { documentId: '', generationId: null, resourceUrls: [] }).html

function openPreview(location?: EvidenceLocation, segment?: EvidenceSegment) {
  if (fileState.value.status !== 'ready' || isPdf.value) return
  previewFocus = document.activeElement instanceof HTMLElement ? document.activeElement : null
  preview.value = {
    location: location && { ...location, partial: location.partial || (segment?.location_status || props.evidence.location_status) === 'partial' },
    quote: segment?.actual_text || props.evidence.actual_text,
    precise: segment?.precise_location ?? props.evidence.precise_location ?? true,
  }
  void nextTick(() => previewHost.value?.scrollIntoView({ block: 'nearest' }))
}
async function closePreview() {
  preview.value = undefined
  await nextTick()
  if (previewFocus?.isConnected) previewFocus.focus({ preventScroll: true })
}
function dismissPreview() {
  if (!preview.value) return false
  void closePreview()
  return true
}

watch(() => props.selectedRefNo, async () => {
  preview.value = undefined
  await nextTick()
  revealTab(props.selectedRefNo)
})
watch(() => props.evidence, () => { preview.value = undefined })

defineExpose({ dismissPreview, focusTab })
</script>

<template>
  <div class="citation-panel" :class="'citation-panel-' + mode">
    <header class="citation-panel-head">
      <div class="citation-panel-copy">
        <small>本轮冻结的采用文字 · 引用 {{ formatRefNo(evidence.ref_no) }}</small>
        <h2>{{ filename }}</h2>
        <p>{{ attachment ? '会话附件' : '知识库 · ' + (legacy?.knowledge_base_name || '历史知识库') }}</p>
      </div>
      <button v-if="mode === 'modal'" type="button" class="icon-button" aria-label="关闭引用" @click="emit('close')"><AppIcon name="close"/></button>
    </header>

    <div class="citation-tabbar">
      <div class="citation-tabbar-label">本轮来源<span v-if="otherReferences.length">（浅色“未引用”为未直接引用来源）</span></div>
      <div ref="tabStrip" class="citation-tabs" role="tablist" aria-label="本轮来源" @keydown="onTabKey">
        <button v-for="value in references" :key="value.ref_no" :ref="element => setTabRef(value.ref_no, element)"
          :id="evidenceTabId(messageId, value.ref_no)" type="button" role="tab" class="citation-tab"
          :class="{ active: value.ref_no === selectedRefNo, uncited: !isCited(value.ref_no) }"
          :aria-selected="value.ref_no === selectedRefNo" :aria-controls="panelId"
          :tabindex="value.ref_no === selectedRefNo ? 0 : -1" :title="tabLabel(value)" :aria-label="tabLabel(value)"
          :data-modal-initial-focus="value.ref_no === selectedRefNo ? '' : undefined"
          @click="choose(value.ref_no)">{{ formatRefNo(value.ref_no) }}<span v-if="!isCited(value.ref_no)" class="citation-tab-state">未引用</span></button>
      </div>
    </div>

    <div :id="panelId" class="citation-panel-body" role="tabpanel" :aria-labelledby="evidenceTabId(messageId, selectedRefNo)" tabindex="0">
      <p class="citation-position-state">{{ positionText }}</p>
      <p v-if="isPdf && legacy?.source_page_count" class="source-badge source-detail">原 PDF 共 {{ legacy.source_page_count }} 页</p>
      <p v-if="frozen" class="source-badge">{{ coverage.complete === true && coverage.text_complete !== false ? '解析覆盖完整' : '覆盖受限，不代表全文' }}<span v-if="coverage.total_units != null">可用 {{ coverage.available_units ?? '未知' }} / {{ coverage.total_units }} 个单元 · 缺失 {{ missingUnits.length }} 项</span><span v-for="(note, index) in limitations" :key="index">{{ typeof note === 'string' ? note : json(note) }}</span></p>
      <p v-if="sourceFormat === 'gif'" class="source-badge">GIF 仅识别首帧，未读取后续帧。</p>
      <p v-if="identityMissing" class="source-badge">历史身份不完整，无法精确恢复此轮原件预览。</p>

      <details v-if="frozen" class="citation-identifiers">
        <summary>冻结身份、覆盖与诊断</summary>
        <p>原件 SHA-256：{{ frozen.source_hash }}</p>
        <p>解析尝试：{{ frozen.attempt_id || '未记录' }}</p>
        <p>内容代次：{{ frozen.generation_id || '未记录' }}</p>
        <pre>{{ json(frozen.source_locations) }}</pre>
        <p v-if="frozen.span_start != null">本轮采用范围：{{ frozen.span_start }}–{{ frozen.span_end }}（规范化全文 offset）</p>
        <p>位置为规范化全文 offset，并非原文件字节坐标；派生结构位置不代表原件页码。</p>
        <pre>{{ json(coverage) }}</pre>
      </details>

      <article v-for="(segment, index) in presented" :key="segment.revision_id + ':' + index" class="citation-segment">
        <h3 v-if="segment.chunk_id">{{ segment.chunk_seq === undefined ? '分块' : '分块 ' + (segment.chunk_seq + 1) }}<span v-if="segment.revision !== undefined"> · 修订 {{ segment.revision }}</span></h3>
        <h3 v-else-if="presented.length > 1">引用片段 {{ index + 1 }}</h3>
        <p v-if="segment.location_status === 'unavailable'" class="citation-location-note">{{ isPdf ? '此段无法定位到具体页' : '此段来源位置不可用' }}</p>
        <dl v-if="segment.fields" class="citation-fields"><div v-for="(field, fieldIndex) in segment.fields" :key="fieldIndex"><dt><small v-if="field.parents.length">{{ field.parents.join(' › ') }}</small>{{ field.label }}</dt><dd>{{ field.value === '' ? '（空字符串）' : field.value }}</dd></div></dl>
        <pre v-else-if="attachment" class="citation-actual-text">{{ segment.actual_text }}</pre>
        <pre v-else-if="sourceFormat === 'json'" class="citation-unstructured">{{ segment.actual_text }}</pre>
        <div v-else class="draft-markdown" v-html="markdown(segment.actual_text)"/>
        <div v-if="!isPdf && fileState.status === 'ready' && ['located', 'partial'].includes(segment.location_status || evidence.location_status)" class="citation-locators">
          <div v-for="(location, locatorIndex) in (segment.source_locations || (segments.length === 1 ? evidence.source_locations : []) || [])" :key="locatorIndex">
            <button type="button" class="text-button" @click="openPreview(location, segment)">核对原文：{{ locationLabel(location) }}</button>
          </div>
        </div>
        <details class="citation-identifiers">
          <summary>原始证据与技术详情</summary>
          <p v-if="segment.chunk_id">{{ segment.chunk_seq === undefined ? '分块' : '分块 ' + (segment.chunk_seq + 1) }}<span v-if="segment.revision !== undefined"> · 修订 {{ segment.revision }}</span> · {{ segment.chunk_id }}</p>
          <p>修订标识：{{ segment.revision_id }}</p>
          <p>正文 SHA-256：{{ segment.content_hash }}</p>
          <ul v-if="segment.fields"><li v-for="(field, fieldIndex) in segment.fields" :key="fieldIndex">{{ field.path }}</li></ul>
          <p v-for="(location, locationIndex) in (segment.source_locations || (segments.length === 1 ? evidence.source_locations : []) || [])" :key="locationIndex">{{ sourceLocationView(location, sourceUrl, segment.precise_location ?? evidence.precise_location ?? true).label }} · {{ sourceLocationView(location, sourceUrl, segment.precise_location ?? evidence.precise_location ?? true).mapping }}</p>
          <pre class="citation-raw">{{ segment.actual_text }}</pre>
        </details>
      </article>

      <section v-if="otherReferences.length" class="citation-other" aria-label="同轮其他证据">
        <h3>同轮其他证据 <small>未直接引用</small></h3>
        <button v-for="value in otherReferences" :key="value.ref_no" type="button" class="citation-other-item"
          :aria-label="tabLabel(value)" @click="choose(value.ref_no, true)">
          <span class="citation-other-no">{{ formatRefNo(value.ref_no) }}</span>
          <span class="citation-other-copy"><strong>{{ sourceName(value) }}</strong><small>{{ sourceKind(value) === 'attachment' ? '会话附件' : '知识库来源' }} · 未直接支撑本轮回答</small></span>
        </button>
      </section>

      <div ref="previewHost">
        <SourcePreview v-if="preview && fileState.status === 'ready' && !isPdf" :url="sourceUrl" :filename="filename"
          :attempt-id="frozen?.attempt_id || undefined" :generation-id="frozen?.generation_id || undefined"
          :format="sourceFormat" :location="preview.location" :quote="preview.quote" :precise="preview.precise"
          @close="closePreview"/>
      </div>
    </div>

    <footer class="citation-panel-actions">
      <p class="citation-file-state" :class="fileState.status" :role="fileAlert ? 'alert' : undefined">{{ fileMessage }}</p>
      <div class="citation-action-row">
        <button type="button" class="text-button citation-return" @click="emit('return-to-answer')">返回回答</button>
        <template v-if="fileState.status === 'ready'">
          <template v-if="isPdf">
            <a v-for="page in pages" :key="page.start + ':' + page.end" class="text-button citation-source-link"
              :href="sourceUrl + '#page=' + page.start" target="_blank" rel="noopener noreferrer"
              :aria-label="'打开原文第 ' + page.start + ' 页'">第 {{ pageLabel(page) }} 页</a>
            <a v-if="!pages.length || evidence.location_status === 'partial'" class="text-button citation-source-link"
              :href="sourceUrl" target="_blank" rel="noopener noreferrer">打开整份原文件</a>
          </template>
          <button v-else type="button" class="text-button citation-source-preview" @click="openPreview()">打开原件预览</button>
        </template>
        <button v-else-if="canRetry" type="button" class="text-button" :disabled="checking" @click="check">重新检查原件</button>
        <span v-else-if="checking" class="citation-action-note">正在核对原文件…</span>
      </div>
      <small v-if="fileState.status === 'ready'" class="citation-action-note">引用正文来自本轮实际修订；HEAD 成功不保证预览或打开动作必然成功。</small>
    </footer>
  </div>
</template>

<style scoped>
.citation-panel { display:flex; flex-direction:column; min-height:0; height:100%; color:var(--text); background:#fbfdfb; }
.citation-panel-head { flex-shrink:0; display:flex; align-items:flex-start; justify-content:space-between; gap:12px; padding:18px 20px 12px; background:#fff; }
.citation-panel-copy { min-width:0; }
.citation-panel-copy small { display:block; font-size:12px; color:#526e5b; margin-bottom:6px; }
.citation-panel-copy h2 { margin:0; font-size:18px; font-weight:600; line-height:1.5; color:#335441; overflow-wrap:anywhere; }
.citation-panel-copy p { margin:5px 0 0; font-size:12px; color:#526e5b; overflow-wrap:anywhere; }
.citation-panel-head > button { flex-shrink:0; }
.citation-tabbar { flex-shrink:0; padding:8px 20px 0; background:#fff; border-bottom:1px solid var(--line); }
.citation-tabbar-label { font-size:12px; color:#526e5b; }
.citation-tabs { display:flex; gap:6px; overflow-x:auto; overscroll-behavior-x:contain; padding:8px 0 10px; scrollbar-width:thin; }
.citation-tab { flex:0 0 auto; display:inline-flex; align-items:center; gap:5px; min-height:34px; padding:3px 10px; border:1px solid #dbe7de; border-radius:6px; background:#fff; color:#5c7a67; font:inherit; font-size:12px; font-variant-numeric:tabular-nums; cursor:pointer; }
.citation-tab.uncited { border-style:dashed; color:#526e5b; background:#fcfdfc; }
.citation-tab.active { border-color:#4b9a6b; border-style:solid; background:#eaf7ee; color:#145f39; font-weight:600; }
.citation-tab-state { font-size:12px; font-weight:400; color:#526e5b; }
.citation-tab:focus-visible { outline:2px solid #0f563a; outline-offset:2px; }
.citation-panel-body { flex:1; min-height:0; overflow:auto; overscroll-behavior:contain; padding:14px 20px 20px; }
.citation-panel-body:focus-visible { outline:2px solid #0f563a; outline-offset:-2px; }
.citation-position-state { margin:0 0 10px; font-size:12px; line-height:1.7; color:#526e5b; }
.source-badge { font-size:12px; line-height:1.6; margin:0 0 10px; color:#526e5b; overflow-wrap:anywhere; }
.source-badge span { margin-left:8px; }
.source-detail { color:#526e5b; }
.citation-segment { min-width:0; margin-bottom:18px; }
.citation-segment h3 { font-size:12px; margin:0 0 8px; color:#526e5b; }
.citation-fields { margin:0; font-size:15px; line-height:1.8; }
.citation-fields > div { display:grid; grid-template-columns:minmax(80px,.3fr) minmax(0,1fr); gap:8px 16px; padding:9px 0; border-bottom:1px solid var(--line); }
.citation-fields dt { font-weight:500; color:#526e5b; overflow-wrap:anywhere; }
.citation-fields dt small { display:block; font-size:12px; font-weight:400; color:#526e5b; }
.citation-fields dd { margin:0; white-space:pre-wrap; overflow-wrap:anywhere; }
.citation-identifiers { margin-top:10px; font-size:12px; color:#526e5b; overflow-wrap:anywhere; }
.citation-identifiers summary { cursor:pointer; min-height:32px; display:flex; align-items:center; }
.citation-identifiers p { margin:6px 0; }
.citation-identifiers ul { padding-left:20px; }
.citation-identifiers pre { white-space:pre-wrap; overflow-wrap:anywhere; word-break:break-word; }
.citation-unstructured { margin:0; white-space:pre-wrap; overflow-wrap:anywhere; font:inherit; font-size:15px; line-height:1.8; color:#344d3e; }
.citation-actual-text { white-space:pre-wrap; overflow-wrap:anywhere; font:inherit; font-size:15px; line-height:1.8; margin:0; color:#344d3e; }
.citation-raw { white-space:pre-wrap; overflow-wrap:anywhere; font-size:12px; line-height:1.7; color:#526e5b; padding:10px 0; }
.citation-location-note { margin:0 0 10px; font-size:12px; color:#795218; }
.citation-locators { margin:10px 0; display:flex; flex-wrap:wrap; gap:6px 12px; font-size:12px; color:#526e5b; }
.citation-locators button { max-width:100%; text-align:left; white-space:normal; overflow-wrap:anywhere; min-height:32px; }
.citation-other { border-top:1px solid var(--line); padding-top:14px; margin-top:6px; }
.citation-other h3 { margin:0 0 10px; font-size:12px; color:#526e5b; }
.citation-other h3 small { font-weight:400; color:#526e5b; margin-left:6px; }
.citation-other-item { display:flex; gap:10px; width:100%; text-align:left; padding:10px; margin:0 0 8px; border:1px solid #e1ebe4; border-radius:8px; background:#fff; color:#456653; }
.citation-other-item:hover { background:#f4faf6; }
.citation-other-item:focus-visible { outline:2px solid #0f563a; outline-offset:2px; }
.citation-other-no { flex-shrink:0; font-size:12px; font-variant-numeric:tabular-nums; color:#1d7248; font-weight:600; }
.citation-other-copy { min-width:0; display:flex; flex-direction:column; gap:3px; }
.citation-other-copy strong { font-size:12px; font-weight:500; overflow-wrap:anywhere; }
.citation-other-copy small { font-size:12px; color:#526e5b; }
.citation-panel-actions { flex-shrink:0; border-top:1px solid var(--line); background:#fff; padding:10px 20px 12px; }
.citation-file-state { margin:0 0 8px; font-size:12px; line-height:1.7; color:#526e5b; overflow-wrap:anywhere; }
.citation-file-state.network_error, .citation-file-state.http_error, .citation-file-state.expired, .citation-file-state.version_mismatch { color:#8b5b25; }
.citation-file-state.inaccessible, .citation-file-state.identity_missing { color:#8a4b3d; }
.citation-action-row { display:flex; flex-wrap:wrap; align-items:center; gap:8px 14px; }
.citation-action-row .text-button { min-height:32px; }
.citation-return { font-weight:600; color:#235f3d; }
.citation-action-row a { color:#176b40; text-decoration:underline; text-underline-offset:3px; }
.citation-action-note { font-size:12px; color:#526e5b; }
.citation-panel-body .draft-markdown { overflow-wrap:anywhere; min-width:0; font-size:15px; line-height:1.8; color:#344d3e; }
.citation-panel-body .draft-markdown :deep(p) { margin:0 0 10px; }
.citation-panel-body .draft-markdown :deep(table) { display:block; max-width:100%; overflow-x:auto; }
.citation-panel :focus-visible { outline:2px solid #0f563a; outline-offset:3px; }
.citation-panel-rail { background:#fbfdfb; }
.citation-panel-rail .citation-panel-head { padding:12px 16px 10px; }
.citation-panel-rail .citation-tabbar { padding-left:16px; padding-right:16px; }
.citation-panel-rail .citation-panel-body { padding-left:16px; padding-right:16px; }
.citation-panel-rail .citation-panel-actions { padding-left:16px; padding-right:16px; }
@media(max-width:1179.98px) {
  .citation-panel-head { padding:14px 18px 10px; }
  .citation-tabbar { padding-left:18px; padding-right:18px; }
  .citation-tabs { padding-bottom:8px; }
  .citation-tab { min-height:44px; padding-left:12px; padding-right:12px; }
  .citation-panel-body { padding:14px 18px 18px; }
  .citation-actual-text, .citation-panel-body .draft-markdown, .citation-unstructured { font-size:15px; line-height:1.8; }
  .citation-fields { font-size:15px; line-height:1.8; }
  .citation-panel-actions { padding:10px 18px calc(12px + env(safe-area-inset-bottom)); }
  .citation-action-row .text-button, .citation-action-row a { min-height:44px; display:inline-flex; align-items:center; }
  .citation-locators button { min-height:44px; }
}
@media(max-width:700px) {
  .citation-fields > div { grid-template-columns:minmax(70px,.3fr) minmax(0,1fr); gap:8px 12px; }
  .citation-panel-copy h2 { font-size:16px; }
}
@media(prefers-reduced-motion:reduce) {
  .citation-tabs { scroll-behavior:auto; }
}
</style>
