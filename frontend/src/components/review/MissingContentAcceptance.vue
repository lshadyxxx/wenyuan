<script setup lang="ts">
import type { ApiSchemas } from '../../api/generated'
import { locatorLabel } from '../../utils/sourceLocator'
defineProps<{ segments: NonNullable<ApiSchemas['DraftChunkResponse']['missing_segments']>; modelValue: boolean; disabled?: boolean; compact?: boolean }>()
defineEmits<{ 'update:modelValue': [value: boolean] }>()
</script>
<template>
  <section v-if="segments.length" class="missing-content-gate" :class="{ compact }" aria-label="部分解析成功确认门禁">
    <strong>部分解析成功：以下内容缺失，不能整篇完整确认入库。</strong>
    <details v-if="compact"><summary>查看缺失内容（{{ segments.length }}）</summary><ul><li v-for="(segment, index) in segments" :key="index">{{ locatorLabel(segment.locator) }} · {{ segment.error_code }}</li></ul></details>
    <ul v-else><li v-for="(segment, index) in segments" :key="index">{{ locatorLabel(segment.locator) }} · {{ segment.error_code }}</li></ul>
    <p>图片描述或其他增强内容不能代替缺失正文。接受缺失后，仅确认成功部分；其他阻断检查仍须满足。</p>
    <label><input type="checkbox" :checked="modelValue" :disabled="disabled" aria-label="接受缺失内容，仅确认成功部分入库" @change="$emit('update:modelValue', ($event.target as HTMLInputElement).checked)" />我已核对并接受以上缺失内容，仅确认成功部分入库</label>
  </section>
</template>
<style scoped>
.missing-content-gate { border:1px solid #c58a34; border-radius:7px; padding:10px 12px; margin:10px 0; color:#795218; background:#fffaf0; font-size:12px; line-height:1.7; overflow-wrap:anywhere; }
.missing-content-gate.compact { margin:8px 0 0; padding:8px 12px; }
.missing-content-gate summary { cursor:pointer; }
.missing-content-gate ul { margin:6px 0; padding-left:20px; }
.missing-content-gate p { margin:4px 0; }
.missing-content-gate label { display:flex; align-items:flex-start; gap:6px; }
.missing-content-gate input { margin-top:5px; flex-shrink:0; }
</style>
