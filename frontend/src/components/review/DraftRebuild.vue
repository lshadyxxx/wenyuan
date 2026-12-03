<script setup lang="ts">
import { onMounted, onUnmounted, ref, watch } from 'vue'
import ChunkConfigFields from '../knowledge-base/ChunkConfigFields.vue'
import { getGenerations, previewProcessing, rebuildProcessing } from '../../api/documents'
import type { ChunkConfig, ChunkOverrides } from '../../api/chunking'
import type { ApiSchemas } from '../../api/generated'

const props = defineProps<{ documentId: string }>()
const emit = defineEmits<{ updated: []; viewDraft: [draftSetId: string] }>()
const defaults = ref<ChunkConfig>(), overrides = ref<ChunkOverrides>({}), valid = ref(true)
const impact = ref<ApiSchemas['ProcessingPreview']>(), submitted = ref<ApiSchemas['GenerationResponse']>()
const busy = ref(false), error = ref(''), acknowledged = ref(false), pollError = ref('')
const controller = new AbortController()
let pollTimer: ReturnType<typeof setTimeout> | undefined, alive = true
watch(overrides, () => { impact.value = undefined; acknowledged.value = false; error.value = '' }, { deep: true })
async function initialize() {
  busy.value = true; error.value = ''
  try {
    const value = await previewProcessing(props.documentId, {}, controller.signal)
    if (alive) { defaults.value = value.chunking; impact.value = value }
  } catch (cause) { if (alive) error.value = cause instanceof Error ? cause.message : '无法读取保存产物，请重试。' }
  finally { if (alive) busy.value = false }
}
async function preview() {
  busy.value = true; error.value = ''; impact.value = undefined; acknowledged.value = false
  try { const value = await previewProcessing(props.documentId, overrides.value, controller.signal); if (alive) impact.value = value }
  catch (cause) { if (alive) error.value = cause instanceof Error ? cause.message : '影响预览失败，请重试。' }
  finally { if (alive) busy.value = false }
}
async function poll() {
  try {
    const items = await getGenerations(props.documentId, controller.signal)
    if (!alive) return
    const value = items.find(item => item.id === submitted.value?.id)
    if (!value) throw new Error('暂未读取到已提交代次，请刷新状态。')
    submitted.value = value; pollError.value = ''
    if (['completed', 'failed', 'superseded'].includes(value.status)) { emit('updated'); return }
  } catch (cause) { if (alive) pollError.value = cause instanceof Error ? cause.message : '暂无法读取重建状态，可刷新重试。' }
  if (alive) pollTimer = setTimeout(() => void poll(), 2000)
}
async function submit() {
  if (!impact.value || !valid.value || !acknowledged.value || busy.value || submitted.value) return
  busy.value = true; error.value = ''
  try {
    const value = await rebuildProcessing(props.documentId, overrides.value, impact.value.preview_token, controller.signal)
    if (!alive) return
    submitted.value = value
    if (value.status === 'completed') emit('updated')
    else void poll()
  } catch (cause) {
    if (alive) { error.value = cause instanceof Error ? cause.message : '重建提交失败；旧草稿仍保留，请重新预览影响。'; impact.value = undefined; acknowledged.value = false }
  } finally { if (alive) busy.value = false }
}
onMounted(() => void initialize())
onUnmounted(() => { alive = false; controller.abort(); clearTimeout(pollTimer) })
</script>
<template>
  <section class="draft-rebuild" aria-label="从保存产物重建草稿" :aria-busy="busy">
    <h3>从保存产物重建草稿</h3>
    <p>复用已保存的解析产物，不重新调用解析引擎。新草稿保存成功后切换当前待审核集合；旧草稿、编辑与生效修订保留。新集合需要重新检查和人工确认。</p>
    <div v-if="error" class="live-error" role="alert">{{ error }}<button class="text-button" :disabled="busy" @click="defaults ? preview() : initialize()">{{ defaults ? '重新预览影响' : '重试读取产物' }}</button></div>
    <p v-if="busy" role="status">{{ defaults ? '正在处理请求…' : '正在读取保存产物与原解析配置…' }}</p>
    <template v-if="!submitted">
      <ChunkConfigFields v-if="defaults" v-model="overrides" :defaults="defaults" prefix="rebuild-chunk" :disabled="busy" default-source-label="原解析配置" @validity="valid = $event" />
      <button v-if="defaults" class="text-button" :disabled="busy || !valid" @click="preview">预览重建影响</button>
      <section v-if="impact" class="rebuild-impact" aria-label="重建影响">
        <h4>重建影响</h4>
        <dl><div><dt>当前子块</dt><dd>{{ impact.current_children }}</dd></div><div><dt>已有编辑</dt><dd>{{ impact.edited_children }}</dd></div><div><dt>已确认</dt><dd>{{ impact.confirmed_children }}</dd></div><div><dt>已有生效修订</dt><dd>{{ impact.active_children }}</dd></div><div><dt>已停用</dt><dd>{{ impact.disabled_children }}</dd></div></dl>
        <p>原产物 SHA-256：<code>{{ impact.input_sha256 }}</code><br />处理版本：{{ impact.pipeline_version }} · 无新增解析调用</p>
        <p v-if="impact.disabled_children">停用状态不会因重建而自动启用；无法证明关联的替代内容仍须人工处理。</p>
        <label class="rebuild-ack"><input v-model="acknowledged" type="checkbox" :disabled="busy" />我已了解影响，生成新的待审核草稿并保留旧版本。</label>
        <t-button :disabled="busy || !valid || !acknowledged" :loading="busy" @click="submit">确认重建草稿</t-button>
      </section>
    </template>
    <section v-else class="rebuild-result" aria-live="polite">
      <h4>{{ submitted.status === 'completed' ? (submitted.is_current ? '草稿已就绪' : '此配置的历史草稿已存在') : submitted.status === 'failed' ? '重建失败，旧草稿保留' : submitted.status === 'superseded' ? '本次重建已被后续处理取代' : '重建已提交，正在后台处理' }}</h4>
      <p>代次 {{ submitted.id }} · {{ submitted.status }}</p>
      <p v-if="submitted.status === 'failed'">错误代码：{{ submitted.error_code }}。请返回草稿核对旧结果；可重新打开重建面板恢复本次处理。</p>
      <p v-else-if="submitted.status !== 'completed'">关闭窗口后任务仍保留，可稍后重新打开查看结果。</p>
      <p v-else-if="!submitted.is_current">相同产物与配置复用已有结果，当前待审核集合未改变。</p>
      <p v-if="pollError" class="live-error" role="alert">{{ pollError }}</p>
      <t-button v-if="submitted.status === 'completed' && submitted.draft_set_id" @click="$emit('viewDraft', submitted.is_current ? '' : submitted.draft_set_id)">{{ submitted.is_current ? '查看当前草稿' : '查看该历史草稿' }}</t-button>
    </section>
  </section>
</template>
