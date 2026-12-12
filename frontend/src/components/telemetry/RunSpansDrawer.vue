<script setup lang="ts">
import { onBeforeUnmount, onMounted, ref } from 'vue'
import ModalSurface from '../shared/ModalSurface.vue'
import AppIcon from '../shared/AppIcon.vue'
import { runSpans, type TraceRun, type TraceSpan } from '../../api/telemetry'
import { formatCost, formatDuration, formatNumber, formatWhen, offsetSeconds, purposeLabel, RUN_STATUS, SPAN_STATUS } from '../../utils/telemetry'

const props = defineProps<{ run: TraceRun; kindLabel: string }>()
const emit = defineEmits<{ close: [] }>()
const spans = ref<TraceSpan[]>([])
const loading = ref(true), error = ref('')
let disposed = false

async function load() {
  loading.value = true; error.value = ''
  try {
    const page = await runSpans(props.run.id)
    if (!disposed) spans.value = page.items
  } catch (cause) {
    if (!disposed) error.value = cause instanceof Error && cause.message ? cause.message : '读取调用明细失败。'
  } finally {
    if (!disposed) loading.value = false
  }
}
function name(span: TraceSpan) { return span.kind === 'tool' ? span.tool_name || '—' : span.response_model || span.request_model || '—' }
function tokens() { return (props.run.input_tokens || 0) + (props.run.output_tokens || 0) }

onMounted(() => void load())
onBeforeUnmount(() => { disposed = true })
</script>

<template>
  <ModalSurface overlay-class="tm-drawer-overlay" initial-focus=".tm-drawer-close" @close="emit('close')">
    <section class="tm-drawer" role="dialog" aria-modal="true" aria-labelledby="tm-drawer-title">
      <header class="tm-drawer-head">
        <div>
          <p class="tm-eyebrow">RUN TRACE</p>
          <h2 id="tm-drawer-title">{{ kindLabel }} · {{ run.username || '—' }}</h2>
          <p class="tm-note">{{ formatWhen(run.started_at) }} · 运行 <code>{{ run.id }}</code></p>
        </div>
        <button type="button" class="tm-drawer-close" aria-label="关闭调用明细" @click="emit('close')"><AppIcon name="close" :size="18" /></button>
      </header>
      <div class="tm-drawer-meta">
        <div><span>状态</span><strong><span :class="['sc-pill', 'sc-pill-small', RUN_STATUS[run.status].tone]">{{ RUN_STATUS[run.status].label }}</span></strong></div>
        <div><span>调用</span><strong>模型 {{ run.model_calls }} · 工具 {{ run.tool_calls }}</strong></div>
        <div><span>token</span><strong>{{ formatNumber(tokens()) }}</strong></div>
        <div><span>费用 · 耗时</span><strong>{{ formatCost(run.cost_micro, run.currency) }} · {{ formatDuration(run.duration_ms) }}</strong></div>
      </div>
      <div class="tm-drawer-body" role="region" aria-label="调用记录列表，可滚动" tabindex="0">
        <p v-if="run.error_code" class="tm-reason">失败原因：{{ run.error_message }} <code>{{ run.error_code }}</code></p>
        <div v-if="error" class="tm-error" role="alert"><p>{{ error }}</p><button type="button" class="sc-inline-action" @click="load">重试读取</button></div>
        <p v-else-if="loading" role="status">正在读取调用明细…</p>
        <p v-else-if="!spans.length" class="tm-note">这次运行没有调用记录，可能发生在链路追踪启用之前。</p>
        <table v-else class="tm-table">
          <caption>按开始时间排列 · {{ spans.length }} 条调用记录</caption>
          <thead><tr><th scope="col" class="tm-num">#</th><th scope="col" class="tm-num">开始</th><th scope="col">用途</th><th scope="col">模型 / 工具</th><th scope="col" class="tm-num">输入</th><th scope="col" class="tm-num">输出</th><th scope="col" class="tm-num">耗时</th><th scope="col">状态</th></tr></thead>
          <tbody>
            <tr v-for="(span, index) in spans" :key="span.id" :class="{ 'tm-error-row': span.status === 'error' }">
              <td class="tm-num">{{ index + 1 }}</td>
              <td class="tm-num">{{ offsetSeconds(span.started_at, run.started_at) }}</td>
              <td>{{ purposeLabel(span.purpose) }}<span v-if="span.background" class="tm-tag">后台</span></td>
              <td><code>{{ name(span) }}</code></td>
              <td class="tm-num"><template v-if="span.kind === 'tool'">—</template><span v-else-if="span.input_tokens === null" class="tm-sub">未返回</span><template v-else>{{ formatNumber(span.input_tokens) }}</template></td>
              <td class="tm-num"><template v-if="span.kind === 'tool'">—</template><span v-else-if="span.output_tokens === null" class="tm-sub">未返回</span><template v-else>{{ formatNumber(span.output_tokens) }}</template></td>
              <td class="tm-num">{{ formatDuration(span.duration_ms) }}<span v-if="span.first_token_ms !== null" class="tm-sub">首字 {{ formatDuration(span.first_token_ms) }}</span></td>
              <td><span :class="['sc-pill', 'sc-pill-small', SPAN_STATUS[span.status].tone]">{{ SPAN_STATUS[span.status].label }}</span><span v-if="span.error_code" class="tm-sub"><code>{{ span.error_code }}</code></span></td>
            </tr>
          </tbody>
        </table>
        <p class="tm-privacy">这里不展示 prompt 和模型响应的全文。全文开关打开时，全文只供离线回放脚本使用，保留 7 天。工具调用没有 token，费用只按聊天模型计算。</p>
      </div>
    </section>
  </ModalSurface>
</template>
