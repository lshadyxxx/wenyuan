<script setup lang="ts">
import { onMounted, onUnmounted, ref, watch } from 'vue'
import { formatTime, getGenerations, getTaskTimeline, taskLabels, type TaskStage, type TaskTimelineData } from '../../api/documents'
import type { ApiSchemas } from '../../api/generated'
import { ApiError } from '../../api/client'

const props = defineProps<{ taskId: string }>()
defineEmits<{ close: []; openDraft: [documentId: string] }>()
const result = ref<TaskTimelineData | null>(null), versions = ref<ApiSchemas['GenerationResponse'][]>([])
const selected = ref(''), offset = ref(0), error = ref(''), loading = ref(false)
let epoch = 0, inFlight = 0, controller: AbortController | undefined, timer: ReturnType<typeof setInterval> | undefined
const stageNames: Record<string, string> = {
  embedding: '生成分块向量', index_write: '写入共享向量集合', index_verify: '核验读取与混合检索', activate: '切换生效修订',
  verify_provider_upload: '核对远端文件接收状态', submit_provider: '提交供应商任务', upload_provider: '上传原文到供应商', poll_provider: '查询供应商结果',
  provider_wait: '等待下一次供应商查询', retry_delay: '等待失败重试', download_artifacts: '获取并保存原始 ZIP',
  read_saved_result: '读取并校验保存产物', structure: '识别结构与正文', tables: '规范化表格', image_binding: '校验图片与绑定正文引用',
  source_mapping: '重映射来源位置', chunking: '生成父子分块与分配来源', save_artifacts: '保存或复用解析产物', save_drafts: '原子保存草稿与资源',
}
const stateNames: Record<TaskStage['status'], string> = {
  pending: '未执行', running: '执行中', waiting: '等待中', completed: '完成', failed: '失败', paused: '已暂停',
  cancelled: '上游中止，未执行', interrupted: '执行中断',
}
const metricNames: Record<string, string> = {
  embedding_tokens: '最终输入 token', received_files: '已接收文件', source_bytes: '原文字节', archive_files: 'ZIP 内文件', zip_bytes: 'ZIP 字节',
  markdown_codepoints: '正文码点', layout_blocks: '可识别结构块', source_pages: '原文页数', reported_pages: '结构报告页数',
  image_files: '图片文件', readable_image_files: '可读图片文件', unreadable_image_files: '不可读图片文件',
  html_tables: 'HTML 表格', tables_converted_gfm: '转为 Markdown 表格', tables_retained_html: '保留结构表格',
  image_references: '正文图片引用', bound_image_references: '已绑定引用', referenced_image_files: '可显示图片文件',
  filtered_image_references: '过滤小图标引用', missing_image_references: '缺失图片引用', unreadable_image_references: '损坏图片引用',
  unsafe_image_references: '不安全路径引用', external_image_references: '未导入远程引用', unsupported_image_references: '不支持格式引用',
  mapped_blocks: '已映射来源片段', bbox_blocks: '有位置坐标片段', parents: '父块', children: '子块', located_children: '已定位子块',
  partial_children: '部分定位子块', unknown_children: '未知来源子块', saved_artifacts: '已保存或复用产物', saved_bytes: '产物字节',
  stored_images: '实际保存可显示图片', saved_parents: '保存父块', saved_children: '保存子块', extracted_pages: '供应商已解析页', total_pages: '供应商总页数',
}
const reasons: Record<string, string> = { lease_expired: '执行租约过期，已隔离旧进程。', upstream_failed: '前序阶段失败，本阶段没有执行。', scheduled_wait_elapsed: '调度等待已结束，由后续执行继续。' }
function duration(stage: TaskStage) {
  if (stage.duration_ms === null) return '尚未开始'
  if (stage.duration_ms < 1000) return `${stage.duration_ms} 毫秒`
  const seconds = Math.floor(stage.duration_ms / 1000)
  return `${stage.finished_at ? '耗时' : '已持续'} ${seconds < 60 ? `${seconds} 秒` : `${Math.floor(seconds / 60)} 分 ${seconds % 60} 秒`}`
}
function versionLabel(id: string | null) {
  if (!id) return '供应商解析 / 原文接收'
  const value = versions.value.find(v => v.id === id)
  return `${value?.is_current ? '当前草稿代次' : id === result.value?.active_generation_id ? '本次处理代次' : '历史处理代次'} · ${id.slice(0, 8)}`
}
async function load(quiet = false) {
  const run = ++epoch
  inFlight++
  controller?.abort(); controller = new AbortController()
  const signal = controller.signal
  if (!quiet) loading.value = true
  try {
    const data = await getTaskTimeline(props.taskId, offset.value, selected.value, signal)
    if (run !== epoch) return
    if (data.total && data.offset >= data.total) { offset.value = Math.floor((data.total - 1) / data.limit) * data.limit; await load(); return }
    if (data.total && !data.executions.length) throw new Error('阶段列表返回空页，请重试。')
    const history = await getGenerations(data.task.document_id, signal)
    if (run !== epoch) return
    result.value = data; versions.value = history; error.value = ''
  } catch (cause) {
    if (run !== epoch || signal.aborted) return
    if (cause instanceof ApiError && cause.status === 404) { result.value = null; versions.value = [] }
    error.value = cause instanceof Error ? cause.message : '处理详情读取失败，请重试。'
  } finally { inFlight--; if (run === epoch) loading.value = false }
}
function page(delta: number) { offset.value += delta; void load() }
watch(selected, () => { offset.value = 0; result.value = null; void load() })
watch(() => props.taskId, () => { offset.value = 0; selected.value = ''; result.value = null; versions.value = []; void load() })
onMounted(() => { void load(); timer = setInterval(() => { if (!document.hidden && !inFlight) void load(true) }, 5000) })
onUnmounted(() => { epoch++; controller?.abort(); if (timer) clearInterval(timer) })
</script>

<template>
  <section class="task-timeline" aria-label="处理阶段详情">
    <header class="timeline-heading"><div><h2>处理阶段详情</h2><p v-if="result">{{ result.task.filename }} · {{ taskLabels[result.task.status] }}</p></div><button class="text-button" @click="$emit('close')">收起详情</button></header>
    <div class="timeline-toolbar"><label>查看代次<select v-model="selected" aria-label="查看处理代次"><option value="">全部执行记录</option><option v-for="v in versions" :key="v.id" :value="v.id">{{ v.is_current ? '当前草稿' : '处理代次' }} · {{ v.id.slice(0, 8) }} · {{ v.pipeline_version }}</option></select></label><button class="text-button" :disabled="loading" @click="load()">刷新详情</button></div>
    <div v-if="error" class="live-error" role="alert"><span>{{ error }}</span><button class="text-button" @click="load()">重试详情</button></div>
    <p v-else-if="loading && !result" class="inline-note" role="status">正在读取持久化阶段…</p>
    <template v-else-if="result">
      <p v-if="result.history_incomplete" class="timeline-notice">部分历史任务早于阶段记录功能，没有可靠的细分耗时与计数。已有草稿仍可查看；显式重建后会记录本次实际过程。</p>
      <p v-if="!result.executions.length" class="inline-note">{{ selected ? '此代次没有记录过阶段详情。' : '尚无执行记录，任务可能正在等待派发，或属于未记录详情的历史任务。' }}</p>
      <ol class="timeline-executions">
        <li v-for="run in result.executions" :key="run.id" class="timeline-execution">
          <details :open="result.executions[0]?.id === run.id">
            <summary><strong>{{ run.kind === 'index_chunk' ? '分块索引与生效' : run.kind === 'reprocess_saved' ? '保存产物重建' : run.kind === 'accept_source' ? '接收原文' : '供应商解析与结果处理' }}</strong><span class="timeline-state" :data-state="run.status">{{ stateNames[run.status] }}</span><span>{{ duration(run) }}</span></summary>
            <p class="timeline-association">{{ versionLabel(run.generation_id) }} · 执行序号 {{ run.lease_epoch }}<span v-if="run.retry_of_id"> · 恢复先前失败或中断的执行</span></p>
            <p v-if="run.lease_expired" class="timeline-notice">执行租约已过期，正在等待后台恢复；不会把旧进程视为仍在有效执行。</p>
            <p v-if="run.error_code" class="timeline-failure">{{ run.error_message }} · {{ run.error_code }}</p>
            <ol class="timeline-stages">
              <li v-for="stage in run.children" :key="stage.id" class="timeline-stage" :data-state="stage.status">
                <div class="timeline-stage-heading"><strong>{{ stageNames[stage.name] || stage.name }}</strong><span class="timeline-state" :data-state="stage.status">{{ stateNames[stage.status] }}</span><span>{{ duration(stage) }}</span></div>
                <p v-if="stage.started_at" class="timeline-time">开始 {{ formatTime(stage.started_at) }}<span v-if="stage.finished_at"> · 结束 {{ formatTime(stage.finished_at) }}</span></p>
                <dl v-if="Object.keys(stage.counts).length" class="timeline-counts"><div v-for="(value, key) in stage.counts" :key="key"><dt>{{ metricNames[key] || key }}</dt><dd>{{ value.toLocaleString('zh-CN') }}</dd></div></dl>
                <p v-if="stage.error_code" class="timeline-failure">{{ stage.error_message }} · {{ stage.error_code }}</p>
                <p v-if="stage.reason_code" class="inline-note">{{ reasons[stage.reason_code] || stage.reason_code }}</p>
                <details class="timeline-identifiers"><summary>阶段标识与关联</summary><p>阶段 {{ stage.id }}</p><p>父执行 {{ stage.parent_id }}</p><p v-if="stage.retry_of_id">重试来源 {{ stage.retry_of_id }}</p></details>
              </li>
            </ol>
            <details class="timeline-identifiers"><summary>执行标识与关联</summary><p>执行 {{ run.id }}</p><p>解析尝试 {{ run.attempt_id || '尚未建立' }}</p><p>处理代次 {{ run.generation_id || '此执行尚无本地处理代次' }}</p><p v-if="run.retry_of_id">重试来源 {{ run.retry_of_id }}</p></details>
          </details>
        </li>
      </ol>
      <nav v-if="result.total > result.limit" class="live-pagination" aria-label="处理执行记录分页"><span>共 {{ result.total }} 次执行 · {{ result.offset + 1 }}–{{ Math.min(result.offset + result.executions.length, result.total) }}</span><button class="text-button" :disabled="!result.offset || loading" @click="page(-result.limit)">较新记录</button><button class="text-button" :disabled="result.offset + result.limit >= result.total || loading" @click="page(result.limit)">较早记录</button></nav>
      <div class="timeline-downstream"><h3>审核与问答</h3><p>分块正文可在草稿预览中编辑、检查并人工确认。确认后自动执行 Embedding 与索引核验，可在分块预览中查看状态及逐块重试。索引就绪的已启用分块可用于问答；图片增强、摘要和问题生成尚未接入。</p><button v-if="result.current_draft_set_id" class="text-button" @click="$emit('openDraft', result.task.document_id)">查看保留的分块草稿</button></div>
      <p class="inline-note">执行总耗时包含该次调度等待；子阶段分别计时。可显示图片仅在草稿与资源保存成功后计入实际保存数，原始归档中的图片另计。没有可信分母时不展示百分比。</p>
    </template>
  </section>
</template>
