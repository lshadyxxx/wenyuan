<script setup lang="ts">
import { ref } from 'vue'
import type { KnowledgeBase } from '../../api/knowledgeBases'
import type { DraftAttachment } from '../../composables/chatUploadAttachments'
import AppIcon from '../shared/AppIcon.vue'
import KnowledgeBasePicker from './KnowledgeBasePicker.vue'
import AttachmentTray from './AttachmentTray.vue'
defineProps<{ skillSelected?: boolean; modelValue: string; kbIds: string[]; knowledgeBases: KnowledgeBase[]; attachments: DraftAttachment[]; now: number; canSend: boolean; busy: boolean; active: boolean; stopping: boolean; notice: string }>()
const emit = defineEmits<{ 'update:modelValue': [text: string]; 'update:kbIds': [ids: string[]]; files: [files: File[]]; remove: [clientId: string]; retry: [clientId: string]; send: []; stop: [] }>()
const fileInput = ref<HTMLInputElement>(), textarea = ref<HTMLTextAreaElement>()
defineExpose({ focus: () => textarea.value?.focus() })
const accept = '.pdf,.doc,.docx,.xls,.xlsx,.ppt,.pptx,.epub,.mhtml,.xmind,.txt,.md,.markdown,.csv,.json,.xml,.html,.htm,.yaml,.yml,.log,.jpg,.jpeg,.png,.gif,.bmp,.tiff,.webp,.docm,.pptm,.xlsm,.odt,.ods,.odp,.rtf'
function files(event: Event) { const input = event.target as HTMLInputElement; emit('files', Array.from(input.files || [])); input.value = '' }
function enter(event: KeyboardEvent) { if (event.isComposing || event.shiftKey || event.ctrlKey || event.altKey || event.metaKey) return; event.preventDefault(); emit('send') }
</script>
<template>
  <div class="composer-area chat-upload-composer">
    <form class="composer" @submit.prevent="emit('send')">
      <AttachmentTray :items="attachments" :now="now" :disabled="busy" @remove="emit('remove', $event)" @retry="emit('retry', $event)" />
      <textarea ref="textarea" :value="modelValue" aria-label="输入问题" title="Enter 发送，Shift + Enter 换行" placeholder="输入问题…" rows="1" maxlength="4000"
        @input="emit('update:modelValue', ($event.target as HTMLTextAreaElement).value)" @keydown.enter="enter" />
      <div class="chat-upload-tools">
        <div class="chat-upload-controls">
          <input ref="fileInput" type="file" multiple :accept="accept" aria-label="选择附件文件" class="chat-upload-input" :disabled="busy || skillSelected" @change="files" />
          <button type="button" class="chat-upload-tool" aria-label="添加附件" :title="skillSelected ? '技能任务暂不支持附件' : undefined"
            :disabled="busy || skillSelected || attachments.length >= 20" @click="fileInput?.click()"><AppIcon name="plus" :size="17" />添加文件</button>
          <KnowledgeBasePicker :model-value="kbIds" :knowledge-bases="knowledgeBases" @update:model-value="emit('update:kbIds', $event)" />
          <slot name="skills" />
        </div>
        <button v-if="active" type="button" class="send-button stop-button" aria-label="停止生成" :disabled="stopping" @click="emit('stop')"><AppIcon name="stop" :size="16" />{{ stopping ? '正在停止…' : '停止' }}</button>
        <button v-else type="submit" class="send-button" aria-label="发送问题" :disabled="!canSend"><AppIcon name="send" :size="19" /></button>
      </div>
      <slot name="notice" />
      <p v-if="notice" role="status" class="chat-upload-notice">{{ notice }}</p>
    </form>
    <span v-if="busy || active" class="composer-status" role="status">{{ active ? '正在生成回答' : '正在提交，请稍候…' }}</span>
  </div>
</template>

<style scoped>
.composer-status { position:absolute; width:1px; height:1px; padding:0; overflow:hidden; clip-path:inset(50%); white-space:nowrap; }
</style>
