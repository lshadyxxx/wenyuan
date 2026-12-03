<script setup lang="ts">
import { imageStrategyNote, parserStrategy, parserStrategyLabel } from '../../utils/parserStrategies'
import { computed, ref, watch } from 'vue'
import AppIcon from '../shared/AppIcon.vue'
import { useModalFocus } from '../../composables/useModalFocus'
import ChunkConfigFields from './ChunkConfigFields.vue'
import { getChunkDefaults, type ChunkDefaults, type ChunkOverrides } from '../../api/chunking'
import { ApiError } from '../../api/client'
import { listKnowledgeBases, type KnowledgeBase } from '../../api/knowledgeBases'
import { checkUpload, formatBytes, getUploadCapabilities, uploadDocuments, engineLabels, formatLabel, type DuplicateMatch, type UploadCapabilities, type FormatCapability, type UploadFormat, type ParserEngine } from '../../api/documents'

const props = withDefaults(defineProps<{ visible: boolean; knowledgeBase?: KnowledgeBase; appearance?: 'processing' }>(), { appearance: undefined })
const emit = defineEmits<{ close: []; uploaded: [knowledgeBaseId: string, count: number]; closed: [] }>()
const processingAppearance = computed(() => props.appearance === 'processing')
const dialogClass = computed(() => processingAppearance.value ? 'multi-format-upload-dialog import-upload-dialog' : 'multi-format-upload-dialog')
const fileInput = ref<HTMLInputElement>()
const uploadForm = ref<HTMLFormElement>()
const kbs = ref<KnowledgeBase[]>([]), kbId = ref(''), capabilities = ref<UploadCapabilities>(), defaults = ref<ChunkDefaults>()
const files = ref<File[]>([]), mode = ref<'vlm' | 'pipeline'>('vlm'), overrides = ref<ChunkOverrides>({})
const useOverrides = ref(false), validOverrides = ref(true), section = ref('parser')
const loading = ref(false), busy = ref(false), checking = ref(false), error = ref(''), selectionError = ref('')
const duplicates = ref<DuplicateMatch[]>([]), allowDuplicates = ref(false), resultUnknown = ref(false)
useModalFocus(uploadForm, () => props.visible, () => { if (!busy.value) emit('close') })
const pdfForceScanned = ref(false)
const parserOverrides = ref<Partial<Record<UploadFormat, ParserEngine>>>({})
let batchId = '', epoch = 0, checkEpoch = 0
const availableFormats = computed(() => capabilities.value?.formats.filter(item => item.engines.some(engine => engine.available)) || [])
const accept = computed(() => availableFormats.value.flatMap(item => item.extensions).join(','))
const selectedFormats = computed(() => capabilities.value?.formats.filter(item => files.value.some(file => fileFormat(file)?.format === item.format)) || [])
function fileFormat(file: File) {
  const name = file.name.toLowerCase()
  return capabilities.value?.formats.find(item => item.extensions.some(ext => name.endsWith(ext.toLowerCase())))
}
function defaultEngine(item: FormatCapability): ParserEngine {
  const inherited = defaults.value?.overrides.parser_overrides
  return inherited?.[item.format] || item.default_engine
}
function engineFor(item: FormatCapability) { return parserOverrides.value[item.format] || defaultEngine(item) }
const builtinPdfRoute = computed(() => selectedFormats.value.some(item => item.format === 'pdf' && engineFor(item) === 'builtin'))
watch(builtinPdfRoute, enabled => { if (!enabled) pdfForceScanned.value = false })
const xlsxHeaderOverride = ref<boolean | undefined>()
const builtinXlsx = computed(() => selectedFormats.value.some(item => item.format === 'xlsx' && engineFor(item) === 'builtin'))
const xlsxFirstRowAsHeader = computed({
  get: () => xlsxHeaderOverride.value ?? (defaults.value?.overrides.xlsx_first_row_as_header ?? false),
  set: (value: boolean) => { xlsxHeaderOverride.value = value },
})
function engineSource(item: FormatCapability) {
  return parserOverrides.value[item.format] ? '上传覆盖' : defaults.value?.overrides.parser_overrides?.[item.format] ? '知识库默认' : '系统默认'
}
const xlsxHeaderSource = computed(() => xlsxHeaderOverride.value !== undefined ? '上传覆盖' : Object.hasOwn(defaults.value?.overrides || {}, 'xlsx_first_row_as_header') ? '知识库默认' : '系统默认')
const mineruRoutes = computed(() => selectedFormats.value.filter(item => engineFor(item) === 'mineru_cloud'))
const mineruModes = computed(() => {
  const options = mineruRoutes.value.map(item => item.engines.find(engine => engine.engine === 'mineru_cloud')?.options?.mineru_mode?.values || [])
  return (options[0] || []).filter(value => options.every(values => values.includes(value)))
})
const routeError = computed(() => {
  for (const item of selectedFormats.value) {
    const engine = item.engines.find(engine => engine.engine === engineFor(item))
    if (!engine?.available) return `${formatLabel(item.format)} 的${parserOverrides.value[item.format] ? '所选' : '默认'}引擎不可用：${engine?.reason || '该组合暂未开放'}。请明确改选可用引擎。`
  }
  if (mineruRoutes.value.length && !mineruModes.value.includes(mode.value)) return '本批 MinerU 路线没有可用的共同解析模式，请调整引擎选择。'
  return ''
})
function selectEngine(item: FormatCapability, event: Event) {
  const engine = (event.target as HTMLSelectElement).value as ParserEngine
  if (!engine) delete parserOverrides.value[item.format]
  else if (item.engines.some(choice => choice.engine === engine && choice.available)) parserOverrides.value[item.format] = engine
}
watch(mineruModes, values => { if (values.length && !values.includes(mode.value)) mode.value = values.includes('vlm') ? 'vlm' : 'pipeline' })
const mineruOptions = computed(() => capabilities.value?.formats.flatMap(item => item.engines).find(item => item.engine === 'mineru_cloud')?.options?.mineru_mode)
const totalBytes = computed(() => files.value.reduce((sum, file) => sum + file.size, 0))
const targetName = computed(() => props.knowledgeBase?.name || kbs.value.find(kb => kb.id === kbId.value)?.name || '')
const locked = computed(() => busy.value || resultUnknown.value)
const limitError = computed(() => {
  const cap = capabilities.value
  if (!cap || !files.value.length) return ''
  if (files.value.length > cap.max_files) return `每批最多 ${cap.max_files} 份文件，请移除多余文件。`
  for (const file of files.value) {
    const format = fileFormat(file)
    if (!format) return `${file.name}：格式未开放，请移除该文件。`
    if (!format.engines.some(engine => engine.available)) return `${file.name}：${format.engines.map(engine => engine.reason || '引擎不可用').join('；')}。请移除该文件。`
    if (!file.size) return `${file.name} 是空文件，请移除后重新选择。`
  }
  if (files.value.some(file => file.size > cap.max_file_bytes)) return `单文件最多 ${formatBytes(cap.max_file_bytes)}，请移除超限文件。`
  if (totalBytes.value > cap.max_batch_bytes) return `整批最多 ${formatBytes(cap.max_batch_bytes)}，请减少文件。`
  return ''
})
const canSubmit = computed(() => !!kbId.value && !!defaults.value && !!capabilities.value && files.value.length > 0 && !limitError.value && !routeError.value && !selectionError.value && !loading.value && !busy.value && !checking.value && (!useOverrides.value || validOverrides.value) && (!duplicates.value.length || allowDuplicates.value))

watch(() => props.visible, visible => { if (visible) void initialize(); else { epoch++; checkEpoch++ } }, { immediate: true })
async function initialize() {
  const run = ++epoch
  checkEpoch++; checking.value = false; parserOverrides.value = {}; xlsxHeaderOverride.value = undefined; batchId = crypto.randomUUID(); files.value = []; error.value = ''; selectionError.value = ''; duplicates.value = []; allowDuplicates.value = false
  resultUnknown.value = false; pdfForceScanned.value = false; useOverrides.value = false; overrides.value = {}; validOverrides.value = true; section.value = 'parser'
  loading.value = true; defaults.value = undefined; capabilities.value = undefined; kbId.value = props.knowledgeBase?.id || ''
  try {
    const [cap, choices] = await Promise.all([getUploadCapabilities(), props.knowledgeBase ? Promise.resolve([]) : listKnowledgeBases()])
    if (run !== epoch) return
    capabilities.value = cap; mode.value = mineruOptions.value?.default === 'pipeline' ? 'pipeline' : 'vlm'; kbs.value = choices
    if (kbId.value) { const config = await getChunkDefaults(kbId.value); if (run === epoch) defaults.value = config }
  } catch (cause) { if (run === epoch) error.value = cause instanceof Error ? cause.message : '上传设置读取失败，请重试。' }
  finally { if (run === epoch) loading.value = false }
}
async function targetChanged() {
  const run = ++epoch; checkEpoch++; checking.value = false
  pdfForceScanned.value = false; defaults.value = undefined; duplicates.value = []; error.value = ''; selectionError.value = ''; allowDuplicates.value = false; parserOverrides.value = {}; xlsxHeaderOverride.value = undefined
  if (!kbId.value) { loading.value = false; return }
  loading.value = true
  try { const config = await getChunkDefaults(kbId.value); if (run === epoch) { defaults.value = config; overrides.value = {}; useOverrides.value = false } }
  catch (cause) { if (run === epoch) error.value = cause instanceof Error ? cause.message : '无法读取知识库设置。' }
  finally { if (run === epoch) { loading.value = false; void preflight() } }
}
function addFiles(selected: File[]) {
  if (locked.value) return
  files.value.push(...selected); selectionError.value = ''; error.value = ''; allowDuplicates.value = false
  void preflight()
}
function fileChanged(event: Event) { const input = event.target as HTMLInputElement; addFiles(Array.from(input.files || [])); input.value = '' }
function remove(index: number) {
  files.value.splice(index, 1); allowDuplicates.value = false
  for (const format of Object.keys(parserOverrides.value) as UploadFormat[]) if (!selectedFormats.value.some(item => item.format === format)) delete parserOverrides.value[format]
  void preflight()
}
async function preflight() {
  const run = ++checkEpoch; duplicates.value = []; selectionError.value = ''; checking.value = false
  if (!kbId.value || !files.value.length || limitError.value) return
  checking.value = true
  try { const result = await checkUpload(kbId.value, files.value); if (run === checkEpoch) duplicates.value = result.duplicates }
  catch (cause) { if (run === checkEpoch) selectionError.value = cause instanceof Error ? cause.message : '重复检查失败，请重试。' }
  finally { if (run === checkEpoch) checking.value = false }
}
async function submit() {
  if (!canSubmit.value) return
  busy.value = true; error.value = ''
  try {
    const result = await uploadDocuments(kbId.value, files.value, { batch_id: batchId, parser_overrides: { ...parserOverrides.value }, ...(builtinPdfRoute.value ? { pdf_force_scanned: pdfForceScanned.value } : {}), ...(builtinXlsx.value && xlsxHeaderOverride.value !== undefined ? { xlsx_first_row_as_header: xlsxHeaderOverride.value } : {}), ...(mineruRoutes.value.length ? { mineru_mode: mode.value } : {}), import_overrides: useOverrides.value ? overrides.value : {}, allow_duplicates: allowDuplicates.value })
    resultUnknown.value = false; emit('uploaded', kbId.value, result.documents.length)
  } catch (cause) {
    if (cause instanceof ApiError && cause.code === 'duplicate_documents') { duplicates.value = (cause.details?.duplicates || []) as DuplicateMatch[]; allowDuplicates.value = false; resultUnknown.value = false }
    else if (cause instanceof ApiError && (cause.status === 0 || cause.status >= 500)) resultUnknown.value = true
    error.value = cause instanceof Error ? cause.message : '上传失败，请重试。'
  } finally { busy.value = false }
}
</script>

<template>
  <t-dialog :visible="visible" header="上传文件" width="min(980px, calc(100vw - 32px))" :dialog-class-name="dialogClass" :footer="false" :close-on-overlay-click="false" :close-on-esc-keydown="false" :close-btn="!busy" @close="!busy && emit('close')" @closed="emit('closed')">
    <form ref="uploadForm" class="live-upload-form" :class="{ 'import-upload-form': processingAppearance }" role="dialog" aria-modal="true" aria-label="上传文件" tabindex="-1" @submit.prevent="submit">
      <p class="modal-intro">{{ processingAppearance ? '按顺序确认目标库、文件和本批处理设置；提交只登记接收与处理任务。' : '把资料交给知识库，保留可核对的原文。' }}</p>
      <div v-if="processingAppearance" class="import-upload-step-head"><span aria-hidden="true">01</span><div><h3>上传目标</h3><p>这里决定文件实际归属的知识库；与处理记录列表的筛选不同。</p></div></div>
      <div v-if="knowledgeBase" class="upload-target"><AppIcon name="book" :size="18" /><span>上传到 <strong>{{ knowledgeBase.name }}</strong><template v-if="processingAppearance"> · 由当前页面固定</template></span></div>
      <div v-else class="field upload-target-select"><label for="upload-kb">{{ processingAppearance ? '选择上传目标知识库' : '选择知识库' }}</label><select id="upload-kb" v-model="kbId" :disabled="locked || loading" @change="targetChanged"><option value="">请选择目标知识库</option><option v-for="kb in kbs" :key="kb.id" :value="kb.id">{{ kb.name }}</option></select><small v-if="!loading && !kbs.length">请先在知识库页面创建文档知识库。</small><small v-else-if="processingAppearance">列表筛选不会预选这里；每次上传都需要明确目标。</small></div>
      <p v-if="loading" role="status" class="inline-note">正在读取服务端上传与处理配置…</p>
      <div v-if="capabilities" class="upload-layout">
        <section class="upload-source" aria-label="待上传文件">
          <div v-if="processingAppearance" class="import-upload-step-head"><span aria-hidden="true">02</span><div><h3>文件与检查</h3><p>格式、容量和数量由服务端能力决定；重复检查只做提示，不代你确认。</p></div></div>
          <input ref="fileInput" type="file" :accept="accept" multiple hidden aria-label="选择待上传文件" :disabled="locked || !accept" @change="fileChanged" />
          <div class="drop-zone" :class="{ 'is-busy': locked }" @dragover.prevent @drop.prevent="addFiles(Array.from($event.dataTransfer?.files || []))">
            <span><AppIcon name="upload" :size="28" /></span><h3>把资料放进来</h3><p>拖放已开放格式，或选择本地文件</p><t-button type="button" variant="outline" :disabled="locked || !accept" @click="fileInput?.click()">选择文件</t-button>
            <small>单文件 {{ formatBytes(capabilities.max_file_bytes) }} · PDF 最多 {{ capabilities.max_pdf_pages }} 页 · 每批 {{ capabilities.max_files }} 份<br />整批总计 {{ formatBytes(capabilities.max_batch_bytes) }}</small>
          </div>
          <p class="upload-file-hint">已开放：{{ availableFormats.map(item => formatLabel(item.format)).join('、') || '暂无可用格式' }}</p>
          <details class="format-capabilities"><summary>格式与引擎可用情况</summary><ul><li v-for="item in capabilities.formats" :key="item.format"><strong>{{ formatLabel(item.format) }}（{{ item.extensions.join('、') }}）</strong><ul><li v-for="engine in item.engines" :key="engine.engine">{{ engineLabels[engine.engine] }}：{{ engine.available ? '可用' : engine.reason || '暂不可用' }}</li></ul></li></ul></details>
          <p v-if="limitError" class="config-validation" role="alert">{{ limitError }}</p>
          <div class="selected-files"><div v-for="(file, index) in files" :key="index"><AppIcon name="file" :size="20" /><span>{{ file.name }}<small>{{ formatBytes(file.size) }} · {{ fileFormat(file) ? formatLabel(fileFormat(file)!.format) : '未开放格式' }}</small></span><button type="button" class="icon-button" :aria-label="'移除 ' + file.name" :disabled="locked" @click="remove(index)"><AppIcon name="close" :size="16" /></button></div></div>
          <p v-if="checking" class="inline-note" role="status">正在检查同名文件…</p>
          <p v-if="selectionError" class="config-validation" role="alert">{{ selectionError }} <button type="button" class="text-button" @click="preflight">重试检查</button></p>
          <div v-if="duplicates.length" class="upload-duplicates" role="status"><strong>发现重复资料</strong><ul><li v-for="match in duplicates" :key="match.file_index">{{ match.filename }} · {{ match.reasons.map(reason => reason === 'same_content' ? '相同内容' : '同名文件').join('、') }}</li></ul><label><input v-model="allowDuplicates" type="checkbox" :disabled="busy || resultUnknown" />仍然导入为新文档，保留原有资料</label></div>
          <small class="upload-file-hint">选择文件后检查重名；提交时再校验文件结构和内容重复。每批全部接收成功后才登记文档与任务。</small>
        </section>
        <section class="upload-options" aria-label="整批处理设置">
          <div v-if="processingAppearance" class="import-upload-step-head"><span aria-hidden="true">03</span><div><h3>解析与分块设置</h3><p>默认继承知识库配置；这里的改动仅对本批文件生效。</p></div></div>
          <div class="modal-tabs"><button type="button" :class="{ active: section === 'parser' }" @click="section = 'parser'">解析设置</button><button type="button" :class="{ active: section === 'chunk' }" @click="section = 'chunk'">分块覆盖</button></div>
          <div v-show="section === 'parser'">
            <p v-if="!selectedFormats.length" class="field-hint">选择文件后，按格式设置本批解析引擎。</p>
            <div v-for="item in selectedFormats" :key="item.format" class="field format-engine-field">
              <label :for="'upload-engine-' + item.format">{{ formatLabel(item.format) }} 解析引擎 · 同格式整批统一</label>
              <small :id="'upload-default-' + item.format" class="field-hint">当前：{{ engineLabels[engineFor(item)] }} · 来源：{{ engineSource(item) }}</small>
              <select :id="'upload-engine-' + item.format" :value="parserOverrides[item.format] || ''" :disabled="locked || !item.engines.some(engine => engine.available)" :aria-describedby="'upload-default-' + item.format + ' upload-strategy-help-' + item.format" @change="selectEngine(item, $event)">
                <option value="">继承默认 · {{ parserStrategyLabel(defaultEngine(item), item.format) }}</option>
                <option v-for="engine in item.engines.filter(engine => engine.available)" :key="engine.engine" :value="engine.engine">{{ parserStrategyLabel(engine.engine, item.format) }}</option>
              </select>
              <div :id="'upload-strategy-help-' + item.format" class="strategy-help">
                <p>{{ parserStrategy(engineFor(item), item.format).description }}</p>
                <p v-if="['png', 'jpg'].includes(item.format) && ['lightweight', 'builtin'].includes(engineFor(item))">{{ imageStrategyNote }}</p>
              </div>
            </div>
            <div v-if="builtinPdfRoute" class="field"><label for="upload-pdf-force-scanned"><input id="upload-pdf-force-scanned" v-model="pdfForceScanned" type="checkbox" :disabled="locked" />强制扫描本批 PDF</label><small class="field-hint">默认逐页提取原生文字、识别扫描页。开启后所有 PDF 页面均通过视觉模型识别，会增加处理时间和模型费用；仅对本批内置 PDF 路线生效。</small></div>
            <div v-if="builtinXlsx" class="field"><label for="upload-xlsx-header"><input id="upload-xlsx-header" v-model="xlsxFirstRowAsHeader" type="checkbox" :disabled="locked" />XLSX 首行作为表头</label><small class="field-hint">仅用于本批内置 XLSX 解析；至少两行时首行作为列名，单行工作表仍保留数据。来源：{{ xlsxHeaderSource }}。<button type="button" class="text-button" :disabled="locked || xlsxHeaderOverride === undefined" @click="xlsxHeaderOverride = undefined">恢复继承默认</button></small></div>
            <p v-if="routeError" class="config-validation" role="alert">{{ routeError }}</p>
            <div v-if="mineruRoutes.length" class="field"><label for="upload-mode">MinerU 解析模式</label><select id="upload-mode" v-model="mode" :disabled="locked"><option v-for="item in mineruModes" :key="item" :value="item">{{ item === 'vlm' ? 'vlm · 视觉语言模式' : 'pipeline · 流水线模式' }}</option></select><small class="field-hint">本批所有 MinerU 路线使用同一模式，设置随任务保存。</small></div><div class="info-box">{{ capabilities.message }}</div><h4>后续处理路径</h4><div class="upload-process"><span>解析</span> → <span>分块草稿</span> → <b>人工确认</b></div><p class="field-hint">只有人工确认后才建立索引。当前上传不会直接触发向量化。</p></div>
          <div v-show="section === 'chunk'"><label class="upload-override-switch"><input v-model="useOverrides" type="checkbox" :disabled="locked || !defaults" />覆盖知识库处理默认值<small>仅对本次整批上传生效</small></label><ChunkConfigFields v-if="defaults && useOverrides" v-model="overrides" :defaults="defaults.effective" prefix="upload-chunk" default-source-label="知识库默认" :disabled="locked" @validity="validOverrides = $event" /><div v-else-if="defaults" class="effective-config">继承 {{ targetName }} 的默认配置。<br />{{ defaults.effective.strategy }} · {{ defaults.effective.parent_child_enabled ? '父 ' + defaults.effective.parent_size + ' / 子 ' + defaults.effective.child_size : '普通 ' + defaults.effective.chunk_size }}<br />接收时保存有效配置，后续更改默认值不会改动本批任务。</div><p v-else class="field-hint">选择知识库后读取默认配置。</p></div>
        </section>
      </div>
      <p v-if="error" class="live-error" role="alert">{{ error }}<button v-if="!capabilities || (kbId && !defaults)" type="button" class="text-button" @click="capabilities ? targetChanged() : initialize()">重新读取设置</button></p>
      <p v-if="useOverrides && !validOverrides" class="config-validation" role="alert">请在“分块覆盖”中修正无效参数。</p>
      <p v-if="resultUnknown" class="upload-retry-note"><template v-if="processingAppearance">本地上传结果暂未确认（与后台解析供应商的 <code>upload_outcome_unknown</code> 不同）。保留当前文件、目标库和设置；点击“重试本批上传”会沿用同一 batch_id，不换 ID、不重复登记。也可关闭窗口后到处理记录页核对。</template><template v-else>上传结果暂未确认。保留当前文件和设置，点击重试会沿用同一批次，不重复登记。也可关闭窗口后到处理任务页核对。</template></p>
      <footer class="modal-footer import-upload-footer"><span><b v-if="processingAppearance" class="import-upload-footer-step">04 提交</b>{{ busy ? '正在上传并校验，请稍候…' : '已选择 ' + files.length + ' 份 · ' + formatBytes(totalBytes) }}</span><t-button type="button" theme="default" variant="outline" :disabled="busy" @click="emit('close')">关闭</t-button><t-button type="submit" :loading="busy" :disabled="!canSubmit">{{ resultUnknown ? '重试本批上传' : '上传并创建任务' }}</t-button></footer>
    </form>
  </t-dialog>
</template>

<style scoped>
.format-capabilities { margin: 16px 0; color: #304c3b; font-size: 12px; line-height: 1.8; overflow-wrap: anywhere; }
.format-capabilities summary { cursor: pointer; }
.format-capabilities summary:focus-visible { outline: 2px solid #11834b; outline-offset: 3px; }
.format-capabilities ul { padding-inline-start: 18px; }
.format-engine-field { margin-bottom: 18px; }
.live-upload-form { min-width: 0; overflow-wrap: anywhere; }
.live-upload-form select { max-width: 100%; min-width: 0; }
@media (max-width: 600px) {
  .live-upload-form .upload-layout { grid-template-columns: minmax(0, 1fr); }
  .live-upload-form .upload-options { padding: 20px 0 0; border-left: 0; max-height: none; }
  .live-upload-form .modal-footer { flex-wrap: wrap; }
  .live-upload-form .modal-footer > span { flex-basis: 100%; }
}
.upload-options .strategy-help { color:var(--td-text-color-secondary, #54675a); font-size:12px; line-height:1.7; }
</style>
