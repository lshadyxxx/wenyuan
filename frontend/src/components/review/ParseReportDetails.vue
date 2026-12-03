<script setup lang="ts">
import { computed } from 'vue'
import { parseStatus } from '../../utils/sourceLocator'
const props = defineProps<{ diagnostics?: Record<string, unknown>; status?: string }>()
const report = computed(() => parseStatus(props.diagnostics, props.status))
</script>
<template>
  <section class="parse-report-details" aria-label="解析分段状态与诊断">
    <strong>{{ report.text }}</strong>
    <details v-if="report.segments.length">
      <summary>{{ report.segments.length }} 个解析分段 · {{ report.segments.filter(item => item.status === 'failed').length }} 个失败</summary>
      <ul aria-label="逐段解析结果"><li v-for="(segment, index) in report.segments" :key="index" :data-segment-status="segment.status"><b>{{ segment.text }}</b> · {{ segment.label }}<span v-if="segment.error"> · {{ segment.error }}</span><span v-if="segment.unverified"> · 尚不能证明覆盖完整原文，不等同于识别失败。</span></li></ul>
    </details>
    <details v-if="report.diagnostics.length">
      <summary>{{ report.diagnostics.length }} 项解析诊断</summary>
      <ul aria-label="解析诊断"><li v-for="(diagnostic, index) in report.diagnostics" :key="index"><b>{{ diagnostic.severity }} · {{ diagnostic.title }}</b><span v-if="diagnostic.location"> · {{ diagnostic.location }}</span><p v-if="diagnostic.message">{{ diagnostic.message }}</p><p v-if="diagnostic.details">{{ diagnostic.details }}</p></li></ul>
    </details>
  </section>
</template>
<style scoped>
.parse-report-details { font-size:13px; line-height:1.65; overflow-wrap:anywhere; }
.parse-report-details details { margin-top:8px; }
.parse-report-details summary { cursor:pointer; }
.parse-report-details ul { margin:8px 0; padding-left:22px; }
.parse-report-details li + li { margin-top:8px; }
.parse-report-details p { margin:2px 0; }
.parse-report-details [data-segment-status="failed"] { color:var(--danger,#9b2929); }
.parse-report-details summary:focus-visible { outline:2px solid var(--green); outline-offset:3px; }
</style>