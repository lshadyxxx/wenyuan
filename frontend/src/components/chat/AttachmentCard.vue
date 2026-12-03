<script setup lang="ts">
import { computed } from 'vue'
import AppIcon from '../shared/AppIcon.vue'
import { attachmentExpired, type DraftAttachment } from '../../composables/chatUploadAttachments'
const props = defineProps<{ item: DraftAttachment; now: number; history?: boolean; disabled?: boolean }>()
defineEmits<{ remove: []; retry: []; reuse: [] }>()
const expired = computed(() => !!props.item.attachment && attachmentExpired(props.item.attachment, props.now))
const status = computed(() => {
  if (props.item.localState) return { local: '待上传 · 发送时上传', uploading: '正在上传…', upload_failed: '上传失败' }[props.item.localState]
  if (expired.value) return '文件已过期，请重新上传'
  const labels = { queued: '已上传 · 等待解析', parsing: '已上传 · 解析中', ready: '解析就绪', partially_ready: '部分解析成功 · 非全文', no_text_content: '已完成识别，未发现可提取文字', failed: '解析失败', expired: '文件已过期，请重新上传', deleted: '文件已删除，请重新上传' }
  return props.item.attachment ? labels[props.item.attachment.parse_status] : '正在核对附件状态'
})
const retryable = computed(() => !expired.value && (props.item.localState === 'upload_failed' || !props.item.localState && props.item.attachment?.parse_status === 'failed' && !!props.item.attachment.attempt_id))
const unavailable = computed(() => expired.value || ['failed', 'no_text_content'].includes(props.item.attachment?.parse_status || '') || props.item.localState === 'upload_failed')
const coverage = computed(() => props.item.attachment?.coverage)
</script>
<template>
  <article class="chat-upload-card" :class="{ 'chat-upload-card-error': unavailable }" :aria-label="item.filename">
    <AppIcon name="file" :size="20"/><div class="chat-upload-file"><strong :title="item.filename">{{ item.filename }}</strong><span role="status">{{ status }}</span><small v-if="coverage?.total_units">可用 {{ coverage.available_units }} / {{ coverage.total_units }} 个单元<span v-if="coverage.missing?.length"> · 缺失 {{ coverage.missing.length }} 项</span></small><small v-if="coverage?.missing?.length">缺失单元：{{ JSON.stringify(coverage.missing) }}</small><small v-if="item.attachment?.format === 'gif'">GIF 仅识别首帧，未读取后续帧</small><small v-for="(entry, index) in item.attachment?.diagnostics" :key="index">{{ String(entry.message || entry.code || JSON.stringify(entry)) }}</small><small v-for="text in coverage?.limitations" :key="text">{{ text }}</small><small v-if="item.error || item.attachment?.error?.message">{{ item.error || item.attachment?.error?.message }}</small></div>
    <div class="chat-upload-file-actions"><button v-if="history" type="button" class="text-button" :disabled="disabled || expired || unavailable" :aria-label="'再次用于本轮 ' + item.filename" @click="$emit('reuse')">再次用于本轮</button><template v-else><button v-if="retryable" type="button" class="text-button" :disabled="disabled" :aria-label="'重试附件 ' + item.filename" @click="$emit('retry')">重试</button><button type="button" class="icon-button" :disabled="disabled || item.localState === 'uploading'" :aria-label="'移除附件 ' + item.filename" @click="$emit('remove')"><AppIcon name="close" :size="15"/></button></template></div>
  </article>
</template>

<style scoped>
.chat-upload-file small { white-space:normal; overflow-wrap:anywhere; }.chat-upload-file-actions { flex-wrap:wrap; }
</style>
