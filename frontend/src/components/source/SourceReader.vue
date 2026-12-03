<script setup lang="ts">
import { defineAsyncComponent, onMounted, ref } from 'vue'
import SourcePreview from './SourcePreview.vue'
import { fileFormat } from './previewModel'
const PdfReader = defineAsyncComponent(() => import('./PdfReader.vue'))
const visible = ref(false)
onMounted(() => { visible.value = true })
defineProps<{ url: string; filename: string; format?: string; location?: unknown; quote?: string; precise?: boolean; generationId?: string; attemptId?: string }>()
defineEmits<{ close: [] }>()
</script>
<template>
  <t-dialog :visible="visible" :header="filename + ' · 原文'" width="96vw" dialog-class-name="original-reader-dialog" :footer="false" :close-on-overlay-click="false" :close-on-esc-keydown="true" @close="$emit('close')">
    <PdfReader v-if="(format || fileFormat(filename)) === 'pdf'" :url="url" :filename="filename" :location="location" />
    <SourcePreview v-else embedded :url="url" :filename="filename" :format="format" :location="location" :quote="quote" :precise="precise" :generation-id="generationId" :attempt-id="attemptId" @close="$emit('close')" />
  </t-dialog>
</template>
<style scoped>
:global(.original-reader-dialog) { max-width:1600px; max-height:calc(100dvh - 76px); display:flex; flex-direction:column; }:global(.original-reader-dialog .t-dialog__body) { padding-top:12px; min-height:0; max-height:none; overflow:auto; overscroll-behavior:contain; }:global(.original-reader-dialog .source-preview) { margin-top:0; }
:global(.original-reader-dialog .t-dialog__header-content) { min-width:0; white-space:nowrap; overflow:hidden; text-overflow:ellipsis; padding-right:32px; }
@media(max-width:600px) {
  :global(.original-reader-dialog) { padding:16px; max-height:calc(100dvh - 40px); }
  :global(.original-reader-dialog .t-dialog__header) { flex-shrink:0; }
}
</style>
