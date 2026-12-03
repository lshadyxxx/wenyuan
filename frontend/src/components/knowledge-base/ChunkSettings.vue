<script setup lang="ts">
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import { onBeforeRouteLeave } from 'vue-router'
import ChunkConfigFields from './ChunkConfigFields.vue'
import ParserDefaultsFields from './ParserDefaultsFields.vue'
import { ApiError } from '../../api/client'
import { getChunkDefaults, previewChunks, saveChunkDefaults, type ChunkDefaults, type ChunkOverrides, type PreviewResult } from '../../api/chunking'

const props = defineProps<{ knowledgeBaseId: string }>()
const emit = defineEmits<{ saved: [version: number] }>()
const loaded = ref<ChunkDefaults>(), overrides = ref<ChunkDefaults['overrides']>({}), loading = ref(true), saving = ref(false), valid = ref(true)
const loadError = ref(''), saveError = ref(''), saveNotice = ref(''), conflict = ref(false), rebasing = ref(false)
const sample = ref(''), result = ref<PreviewResult>(), previewError = ref(''), previewing = ref(false), stale = ref(false), selectedParent = ref('all')
let loadSequence = 0, previewSequence = 0, controller: AbortController | undefined
const configEpoch = ref(0)
const configKey = computed(() => JSON.stringify(overrides.value))
const dirty = computed(() => !!loaded.value && configKey.value !== JSON.stringify(loaded.value.overrides))
// Use the chunk contract keys so resets and preview cannot leak parser options.
const chunkOverrides = computed<ChunkOverrides>({
  get: () => Object.fromEntries(Object.entries(overrides.value).filter(([key]) => Object.hasOwn(loaded.value?.system_defaults || {}, key))),
  set: value => { overrides.value = { ...Object.fromEntries(Object.entries(overrides.value).filter(([key]) => !Object.hasOwn(loaded.value?.system_defaults || {}, key))), ...value } },
})
const sampleSize = computed(() => Array.from(sample.value).length)
const sampleTooLarge = computed(() => sampleSize.value > (loaded.value?.preview_max_codepoints ?? 65536))
const visibleChunks = computed(() => !result.value ? [] : selectedParent.value === 'all' ? result.value.chunks : result.value.chunks.filter(chunk => String(chunk.parent_index ?? 'none') === selectedParent.value))
const selectedParentContent = computed(() => result.value?.parents.find(parent => String(parent.seq) === selectedParent.value)?.content)
const strategyLabels: Record<string, string> = { auto: '自动选择', heading: '按标题', heuristic: '结构启发式', legacy: '递归分隔' }
const rejectionLabels: Record<string, string> = { no_chunks: '未产生可用分块', single_chunk_for_large_document: '大段文本未被拆分', too_many_tiny_chunks: '过短分块过多', all_chunks_far_below_target: '所有分块明显小于目标', chunk_exceeds_twice_target: '存在超过两倍目标的分块' }
const warningLabels: Record<string, string> = { model_token_limits_not_checked: '未做模型 Token 硬限额校验；本次结果不能作为可入库判定。', user_token_budget_is_estimate: '附加 Token 预算仅用于估算目标大小，不是精确 Token 计数。', target_exceeded_to_preserve_structure: '为保留结构，部分分块超过字符目标；请查看正文和偏移。', protected_region_split_at_safety_limit: '超长结构单元已按 7,500 码点安全边界拆分，请核对完整性。' }

function invalidate() {
  ++previewSequence
  controller?.abort(); controller = undefined
  previewing.value = false; previewError.value = ''
  if (result.value) stale.value = true
}
watch([configKey, sample, valid], () => { invalidate(); saveNotice.value = '' }, { flush: 'sync' })
async function load() {
  const sequence = ++loadSequence, id = props.knowledgeBaseId
  invalidate(); result.value = undefined; loading.value = true; loadError.value = ''; saveError.value = ''; conflict.value = false
  try {
    const response = await getChunkDefaults(id)
    if (sequence !== loadSequence) return
    loaded.value = response; overrides.value = { ...response.overrides }
  } catch (error) { if (sequence === loadSequence) loadError.value = error instanceof Error ? error.message : '读取配置失败，请重试。' }
  finally { if (sequence === loadSequence) loading.value = false }
}
async function save() {
  if (!loaded.value || saving.value || !valid.value || !dirty.value || conflict.value) return
  saving.value = true; saveError.value = ''; saveNotice.value = ''
  const id = props.knowledgeBaseId
  try {
    const response = await saveChunkDefaults(id, { expected_config_version: loaded.value.config_version, overrides: overrides.value })
    if (id !== props.knowledgeBaseId) return
    loaded.value = response; overrides.value = { ...response.overrides }
    saveNotice.value = '已保存。仅影响后续导入，不重新处理已有文档。'
    emit('saved', response.config_version)
  } catch (error) {
    if (id !== props.knowledgeBaseId) return
    conflict.value = error instanceof ApiError && error.status === 409
    saveError.value = error instanceof Error ? error.message : '保存失败，请重试。'
  } finally { saving.value = false }
}
async function rebase() {
  if (rebasing.value) return
  rebasing.value = true
  const id = props.knowledgeBaseId
  try {
    const response = await getChunkDefaults(id)
    if (id !== props.knowledgeBaseId) return
    loaded.value = response; conflict.value = false; saveError.value = ''
    invalidate(); saveNotice.value = '已读取最新版本，你的输入仍保留。请核对后点击保存配置。'
  } catch (error) { saveError.value = error instanceof Error ? error.message : '读取最新版本失败，请重试。' }
  finally { rebasing.value = false }
}
async function preview() {
  if (!valid.value || !sample.value.trim() || sampleTooLarge.value || previewing.value) return
  invalidate()
  const sequence = previewSequence, key = configKey.value, text = sample.value
  controller = new AbortController(); previewing.value = true; stale.value = !!result.value
  try {
    const response = await previewChunks(text, { ...chunkOverrides.value }, controller.signal)
    if (sequence !== previewSequence || key !== configKey.value || text !== sample.value) return
    result.value = response; stale.value = false; selectedParent.value = 'all'
  } catch (error) {
    if (sequence === previewSequence && !(error instanceof DOMException && error.name === 'AbortError')) previewError.value = error instanceof Error ? error.message : '预览失败，请重试。'
  } finally { if (sequence === previewSequence) { previewing.value = false; controller = undefined } }
}
function beforeUnload(event: BeforeUnloadEvent) { if (dirty.value || !valid.value) event.preventDefault() }
onBeforeRouteLeave(() => (!dirty.value && valid.value) || window.confirm('处理配置尚未保存，确定离开并放弃这些修改吗？'))
watch(() => props.knowledgeBaseId, load, { immediate: true })
window.addEventListener('beforeunload', beforeUnload)
onBeforeUnmount(() => { ++loadSequence; invalidate(); window.removeEventListener('beforeunload', beforeUnload) })
</script>

<template>
  <section class="live-chunk-settings">
    <div v-if="loadError" class="live-error" role="alert"><span>{{ loadError }}</span><button class="text-button" @click="load">重试</button></div>
    <p v-else-if="loading" role="status">正在读取处理配置…</p>
    <template v-else-if="loaded">
      <div class="chunk-settings-heading"><div><h2>知识库默认处理配置</h2><p>保存后用于后续导入；已有文档和在途任务不受影响。</p></div><span>配置版本 {{ loaded.config_version }}</span></div>
      <div class="chunk-settings-layout">
        <div class="chunk-settings-editor">
          <ParserDefaultsFields v-model="overrides" :disabled="saving || rebasing" />
          <ChunkConfigFields :key="configEpoch" v-model="chunkOverrides" :defaults="loaded.system_defaults" prefix="kb-settings" :disabled="saving || rebasing" @validity="valid = $event" />
          <div v-if="saveError" class="live-error" role="alert"><span>{{ saveError }}</span><button v-if="conflict" type="button" class="text-button" :disabled="rebasing" @click="rebase">读取最新版本，保留我的输入</button></div>
          <p v-if="saveNotice" class="config-save-notice" role="status">{{ saveNotice }}</p>
          <div class="config-save-actions"><span>{{ dirty ? '有未保存修改' : '与已保存配置一致' }}</span><button type="button" class="text-button" :disabled="saving || rebasing || (!Object.keys(overrides).length && valid)" @click="overrides = {}; configEpoch++">全部恢复系统默认</button><t-button :loading="saving" :disabled="!dirty || !valid || saving || conflict || rebasing" @click="save">保存配置</t-button></div>
        </div>
        <section class="chunk-sample" aria-label="分块样本预览">
          <h3>样本文本预览</h3><p>使用左侧当前参数，不必先保存。仅调试分块，不创建文档、任务或索引，也不调用模型。</p>
          <label for="chunk-sample-text">样本文本 <span>{{ sampleSize.toLocaleString() }} / {{ loaded.preview_max_codepoints.toLocaleString() }} 码点</span></label>
          <textarea id="chunk-sample-text" v-model="sample" rows="10" placeholder="粘贴带有标题、段落或表格的文本，查看实际分块结果。" :aria-invalid="sampleTooLarge" aria-describedby="chunk-sample-hint" />
          <small id="chunk-sample-hint" :class="{ 'config-validation': sampleTooLarge }">{{ sampleTooLarge ? '样本文本超限，请缩短后重试，不会自动截断。' : `最多等待 ${loaded.preview_timeout_seconds} 秒；超时或取消会终止独立计算进程。` }}</small>
          <div class="sample-actions"><t-button :loading="previewing" :disabled="!valid || !sample.trim() || sampleTooLarge || previewing" @click="preview">{{ result ? '重新预览' : '预览分块' }}</t-button><button v-if="previewing" class="text-button" @click="invalidate">取消预览</button></div>
          <p v-if="stale" class="sample-stale" role="status">旧结果已失效。参数或样本已变化，请重新预览。</p>
          <p v-if="previewError" class="live-error" role="alert">{{ previewError }}</p>
          <p v-if="!result && !previewing && !previewError" class="sample-empty">输入样本后，查看父子分组、来源偏移和策略诊断。</p>
        </section>
      </div>
      <section v-if="result" class="chunk-preview-results" :class="{ 'is-stale': stale }" aria-label="样本分块结果">
        <div class="preview-result-heading"><h3>{{ stale ? '上次结果 · 已失效' : '样本分块结果' }}</h3><span>{{ result.parents.length }} 个父分组 · {{ result.chunks.length }} 个{{ result.effective.parent_child_enabled ? '子块' : '普通块' }} · {{ result.elapsed_ms }} ms</span></div>
        <p class="preview-strategy">实际策略：{{ strategyLabels[result.diagnostics.selected_strategy] || result.diagnostics.selected_strategy }} · {{ result.normalized_codepoints.toLocaleString() }} 个规范化码点 · {{ result.core_version }}</p>
        <ul class="preview-warnings"><li v-for="warning in result.diagnostics.warnings" :key="warning">{{ warningLabels[warning] || warning }}</li></ul>
        <details v-if="result.diagnostics.rejected.length || result.diagnostics.child_runs.some(run => run.rejected.length)" class="preview-diagnostics"><summary>策略选择与回退诊断</summary><p v-for="(item, index) in result.diagnostics.rejected" :key="index">主分块 {{ strategyLabels[item.strategy] }}：{{ rejectionLabels[item.reason] || item.reason }}</p><template v-for="(run, index) in result.diagnostics.child_runs" :key="index"><p v-if="run.rejected.length">子分块组 {{ index + 1 }}：{{ strategyLabels[run.selected_strategy] }}；{{ run.rejected.map(item => rejectionLabels[item.reason] || item.reason).join('；') }}</p></template></details>
        <div class="preview-filter"><label for="preview-parent">查看分组</label><select id="preview-parent" v-model="selectedParent"><option value="all">全部分块</option><option v-for="parent in result.parents" :key="parent.seq" :value="String(parent.seq)">父分组 {{ parent.seq + 1 }}（{{ parent.end - parent.start }} 码点）</option><option v-if="result.chunks.some(chunk => chunk.parent_index === null)" value="none">无需独立父分组</option></select></div>
        <details v-if="selectedParentContent" class="parent-content"><summary>父分组原文（只读，不能代表内容已确认）</summary><pre>{{ selectedParentContent }}</pre></details>
        <div class="preview-chunk-list"><article v-for="chunk in visibleChunks" :key="chunk.seq" class="preview-chunk"><header><strong>{{ result.effective.parent_child_enabled ? '子块' : '普通块' }} {{ chunk.seq + 1 }}</strong><span>{{ chunk.end - chunk.start }} 码点 · [{{ chunk.start }}, {{ chunk.end }})<template v-if="chunk.parent_index !== null"> · 父 {{ chunk.parent_index + 1 }}</template></span></header><details v-if="chunk.context_header" class="chunk-context"><summary>标题／表头上下文（不计入原文偏移）</summary><pre>{{ chunk.context_header }}</pre></details><pre>{{ chunk.content }}</pre></article></div>
        <p class="field-hint">偏移从 0 起，结束位置不包含在内；对应统一为 LF 换行后的样本。这里没有正式分块确认或入库操作。</p>
      </section>
    </template>
  </section>
</template>
