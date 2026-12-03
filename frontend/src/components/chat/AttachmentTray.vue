<script setup lang="ts">
import AttachmentCard from './AttachmentCard.vue'
import type { DraftAttachment } from '../../composables/chatUploadAttachments'
defineProps<{ items: DraftAttachment[]; now: number; history?: boolean; disabled?: boolean }>()
defineEmits<{ remove: [clientId: string]; retry: [clientId: string]; reuse: [attachmentId: string] }>()
</script>
<template><div v-if="items.length" class="chat-upload-tray" :aria-label="history ? '本轮消息附件' : '待发送附件'"><AttachmentCard v-for="item in items" :key="item.clientId" :item="item" :now="now" :history="history" :disabled="disabled" @remove="$emit('remove', item.clientId)" @retry="$emit('retry', item.clientId)" @reuse="(item.attachment?.id || item.attachmentId) && $emit('reuse', (item.attachment?.id || item.attachmentId)!)"/></div></template>
