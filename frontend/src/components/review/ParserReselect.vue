<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { request } from '../../api/client'
import { Drawer as TDrawer } from 'tdesign-vue-next'
import { getGenerations, getUploadCapabilities, previewProcessing, rebuildProcessing, type ParserEngine } from '../../api/documents'
import type { ApiSchemas } from '../../api/generated'
import type { ChunkOverrides } from '../../api/chunking'
import ChunkConfigFields from '../knowledge-base/ChunkConfigFields.vue'
import { imageStrategyNote, parserStrategy, parserStrategyLabel } from '../../utils/parserStrategies'

const props = defineProps<{ documentId: string; filename: string }>()
const emit = defineEmits<{ close: []; updated: []; viewDraft: [draftSetId: string] }>()
const config = ref<ApiSchemas['ReprocessConfig']>(), engines = ref<ApiSchemas['EngineCapability'][]>([])
const selected = ref<ParserEngine | ''>(''), mode = ref<'vlm' | 'pipeline'>('vlm'), forceScanned = ref(false), firstRowHeader = ref(false)
const overrides = ref<ChunkOverrides>({}), valid = ref(true), loading = ref(true), busy = ref(false), error = ref(''), notice = ref('')
const impact = ref<ApiSchemas['ProcessingPreview']>(), acknowledged = ref(false), submitted = ref(false), generation = ref<ApiSchemas['GenerationResponse']>()
const controller = new AbortController()
let alive = true, timer: ReturnType<typeof setTimeout> | undefined
const choices = computed(() => engines.value.filter(item => item.available || item.engine === config.value?.engine))
const options = computed<ApiSchemas['ReselectOptions']>(() => selected.value === 'mineru_cloud' ? { mineru_mode: mode.value }
  : selected.value === 'builtin' && config.value?.format === 'pdf' ? { pdf_force_scanned: forceScanned.value }
    : selected.value === 'builtin' && config.value?.format === 'xlsx' ? { xlsx_first_row_as_header: firstRowHeader.value } : {})
const normalizeOptions = (values: Record<string, unknown>) => Object.fromEntries(Object.entries(values).filter(([, value]) => value !== null).sort(([a], [b]) => a.localeCompare(b)))
const parserChanged = computed(() => !!config.value && (selected.value !== config.value.engine || JSON.stringify(normalizeOptions(options.value)) !== JSON.stringify(normalizeOptions(config.value.options))))
const effective = computed(() => config.value ? { ...config.value.chunking, ...overrides.value } : undefined)
const chunkChanged = computed(() => !!config.value && Object.keys(config.value.chunking).some(key => JSON.stringify(effective.value?.[key as keyof typeof effective.value]) !== JSON.stringify(config.value!.chunking[key as keyof typeof config.value.chunking])))
const changed = computed(() => parserChanged.value || chunkChanged.value)
const rebuildOnly = computed(() => !parserChanged.value && chunkChanged.value && config.value?.can_rebuild)
const unavailable = computed(() => !rebuildOnly.value && !engines.value.find(item => item.engine === selected.value)?.available)
const blocked = computed(() => loading.value || busy.value || submitted.value || config.value?.busy || !valid.value || !selected.value || !changed.value || unavailable.value)
const actionLabel = computed(() => rebuildOnly.value ? '生成新分块' : '开始重新解析')
watch([selected, mode, forceScanned, firstRowHeader, overrides], () => { impact.value = undefined; acknowledged.value = false; error.value = '' }, { deep: true })
watch(selected, value => {
  const previous = value === config.value?.engine ? config.value.options : {}
  const definition = engines.value.find(item => item.engine === value)?.options?.mineru_mode
  mode.value = previous.mineru_mode === 'pipeline' || (!previous.mineru_mode && definition && typeof definition === 'object' && 'default' in definition && definition.default === 'pipeline') ? 'pipeline' : 'vlm'
  forceScanned.value = previous.pdf_force_scanned === true; firstRowHeader.value = previous.xlsx_first_row_as_header === true
})
async function load() {
  loading.value = true; error.value = ''
  try {
    const [actual, capabilities] = await Promise.all([
      request<ApiSchemas['ReprocessConfig']>(`/api/v1/documents/${encodeURIComponent(props.documentId)}/parsing/config`, { signal: controller.signal }), getUploadCapabilities(),
    ])
    if (!alive) return
    config.value = actual; engines.value = capabilities.formats.find(item => item.format === actual.format)?.engines || []
    overrides.value = {}; selected.value = actual.engine
    mode.value = actual.options.mineru_mode === 'pipeline' ? 'pipeline' : 'vlm'
    forceScanned.value = actual.options.pdf_force_scanned === true; firstRowHeader.value = actual.options.xlsx_first_row_as_header === true
  } catch (cause) { if (alive) error.value = cause instanceof Error ? cause.message : '读取上次配置失败，请刷新重试。' }
  finally { if (alive) loading.value = false }
}
async function preview() {
  if (blocked.value) return
  busy.value = true; error.value = ''; impact.value = undefined; acknowledged.value = false
  try {
    const value = await previewProcessing(props.documentId, effective.value!, controller.signal)
    if (value.attempt_id !== config.value?.attempt_id) throw new Error('当前解析尝试已变化，请刷新配置后重试。')
    if (alive) impact.value = value
  } catch (cause) { if (alive) error.value = cause instanceof Error ? cause.message : '预览失败，请刷新配置后重试。' }
  finally { if (alive) busy.value = false }
}
async function poll() {
  try {
    const values = await getGenerations(props.documentId, controller.signal)
    if (!alive) return
    const value = values.find(item => item.id === generation.value?.id)
    if (!value) throw new Error('暂未读取到已提交代次，请稍后刷新。')
    generation.value = value; error.value = ''
    if (['completed', 'failed', 'superseded'].includes(value.status)) { emit('updated'); return }
  } catch (cause) { if (alive) error.value = cause instanceof Error ? cause.message : '状态读取失败，可关闭后在处理详情查看。' }
  if (alive) timer = setTimeout(() => void poll(), 2000)
}
async function submit() {
  if (blocked.value || !config.value || (rebuildOnly.value && (!impact.value || !acknowledged.value))) return
  busy.value = true; error.value = ''
  try {
    if (rebuildOnly.value) {
      const value = await rebuildProcessing(props.documentId, effective.value!, impact.value!.preview_token, controller.signal)
      if (!alive) return
      generation.value = value; submitted.value = true
      notice.value = '已复用保存产物生成分块；旧草稿和已生效内容保留，新分块需要审核。'
      if (value.status !== 'completed') void poll()
    } else {
      const payload: ApiSchemas['ReprocessParser'] = { engine: selected.value as ParserEngine, expected_attempt_id: config.value.attempt_id, expected_config_fingerprint: config.value.config_fingerprint, options: options.value, chunking: effective.value! }
      await request(`/api/v1/documents/${encodeURIComponent(props.documentId)}/parsing/reprocess`, { method: 'POST', body: JSON.stringify(payload), signal: controller.signal })
      if (!alive) return
      submitted.value = true; notice.value = '新解析尝试已排队；旧尝试、旧草稿和已生效内容保留，新分块需要审核。'
    }
    emit('updated')
  } catch (cause) { if (alive) { error.value = cause instanceof Error ? cause.message : '提交结果不明，请刷新状态后核验。'; impact.value = undefined; acknowledged.value = false } }
  finally { if (alive) busy.value = false }
}
onMounted(load)
onBeforeUnmount(() => { alive = false; controller.abort(); clearTimeout(timer) })
</script>

<template>
  <TDrawer :visible="true" header="重新解析" size="min(660px, 100vw)" :footer="false" :close-on-overlay-click="false" :close-on-esc-keydown="!busy" :close-btn="!busy" @close="!busy && emit('close')">
    <div class="parser-reselect">
      <p class="reprocess-filename"><strong>{{ filename }}</strong></p>
      <p v-if="loading" role="status">正在读取上次实际生效的配置…</p>
      <div v-if="error" class="live-error" role="alert"><span>{{ error }}</span><button v-if="!submitted" class="text-button" :disabled="busy" @click="load">刷新配置</button></div>
      <p v-if="notice" role="status">{{ notice }}</p>
      <p v-if="generation" role="status">{{ generation.status === 'completed' ? (generation.is_current ? '新分块已就绪，可以前往审核。' : '相同配置的历史分块已存在，当前集合保持。') : generation.status === 'failed' ? '生成失败，旧草稿保留；请在处理详情检查。' : generation.status === 'superseded' ? '已由后续处理取代。' : '正在后台生成分块，关闭后仍会继续。' }}</p>
      <button v-if="generation?.status === 'completed' && generation.draft_set_id" class="text-button" @click="emit('viewDraft', generation.is_current ? '' : generation.draft_set_id)">查看生成的分块</button>
      <form v-if="!loading && config && !submitted" @submit.prevent="submit">
        <p class="inline-note">已回填上次实际配置。可保留当前解析策略调整参数；保存后生成新的待审核分块。</p>
        <p v-if="config.busy" class="live-error" role="status">当前正在处理，请等待完成后刷新配置。</p>
        <fieldset :disabled="busy || config.busy" class="parser-config">
          <legend>解析设置</legend>
          <label for="reselect-engine">解析策略</label>
          <select id="reselect-engine" v-model="selected" aria-describedby="reselect-strategy-help"><option v-for="item in choices" :key="item.engine" :value="item.engine">{{ parserStrategyLabel(item.engine, config.format) }}{{ item.engine === config.engine ? '（上次使用）' : '' }}{{ !item.available ? ' · 当前不可用' : '' }}</option></select>
          <p v-if="selected" id="reselect-strategy-help" class="strategy-help">{{ parserStrategy(selected, config.format).description }}</p>
          <p v-if="['png','jpg'].includes(config.format)" class="strategy-help">{{ imageStrategyNote }}</p>
          <label v-if="selected === 'mineru_cloud'">MinerU 模式<select v-model="mode"><option value="vlm">视觉语言模式（vlm）</option><option value="pipeline">流水线模式（pipeline）</option></select></label>
          <label v-if="selected === 'builtin' && config.format === 'pdf'"><input v-model="forceScanned" type="checkbox" />全部页面按扫描页识别（会增加处理时间与模型费用）</label>
          <label v-if="selected === 'builtin' && config.format === 'xlsx'"><input v-model="firstRowHeader" type="checkbox" />将首行作为表头（仅对至少两行的工作表生效）</label>
        </fieldset>
        <h3>分块设置</h3>
        <ChunkConfigFields v-model="overrides" :defaults="config.chunking" prefix="reprocess-chunk" :disabled="busy || config.busy" default-source-label="上次实际配置" @validity="valid = $event" />
        <p v-if="rebuildOnly" class="reprocess-outcome">仅分块设置变化，将复用已保存的解析产物，无需重新调用解析服务。</p>
        <p v-else-if="changed" class="reprocess-outcome">{{ !config.can_rebuild && !parserChanged ? '尚无保存产物，需要重新读取原文并解析。' : '解析设置已变化，将使用原文件创建独立解析尝试。' }}</p>
        <p v-if="unavailable" role="status">所选解析策略当前不可用；可选择其他可用策略。</p>
        <button v-if="rebuildOnly" type="button" class="text-button" :disabled="blocked" @click="preview">预览生成影响</button>
        <section v-if="impact && rebuildOnly" class="reprocess-impact" aria-label="生成影响">
          <h3>生成影响</h3><p>当前 {{ impact.current_children }} 个子块 · {{ impact.edited_children }} 个已编辑 · {{ impact.confirmed_children }} 个已确认 · {{ impact.active_children }} 个已生效 · {{ impact.disabled_children }} 个已停用</p>
          <p>旧版本保留；新分块需要检查与确认。已有停用内容不会自动启用，无法证明关联的替代内容仍须人工处理。</p>
          <label><input v-model="acknowledged" type="checkbox" :disabled="busy" />我已了解影响，生成新的待审核分块。</label>
        </section>
        <div class="reprocess-footer"><t-button variant="outline" :disabled="busy" @click="emit('close')">取消</t-button><t-button type="submit" :loading="busy" :disabled="blocked || (!!rebuildOnly && (!impact || !acknowledged))">{{ actionLabel }}</t-button></div>
      </form>
      <div v-if="submitted" class="modal-footer"><t-button variant="outline" @click="emit('close')">关闭</t-button></div>
    </div>
  </TDrawer>
</template>

<style scoped>
.parser-reselect { line-height:1.7; overflow-wrap:anywhere; }
.parser-reselect form { display:grid; gap:16px; }
.parser-reselect h3 { margin:8px 0 0; font-size:15px; }
.parser-config { border:0; padding:0; margin:0; display:grid; gap:10px; min-width:0; }
.parser-config legend { font-weight:600; margin-bottom:12px; }
.parser-config label { display:block; }
.parser-reselect select { width:100%; max-width:100%; padding:8px 10px; border:1px solid var(--line); border-radius:6px; background:var(--td-bg-color-container,#fff); color:inherit; }
.parser-reselect .strategy-help { margin:0; color:var(--td-text-color-secondary,#54675a); font-size:12px; line-height:1.7; }
.reprocess-outcome,.reprocess-impact { padding:12px; border:1px solid var(--line); border-radius:8px; }
.reprocess-footer { position:sticky; bottom:-24px; display:flex; justify-content:flex-end; gap:10px; background:var(--td-bg-color-container,#fff); padding:16px 0; border-top:1px solid var(--line); }
</style>
