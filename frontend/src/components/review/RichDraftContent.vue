<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import type { ApiSchemas } from '../../api/generated'
import { draftContentParts, locatorLabel, sourceLocationLocator } from '../../utils/sourceLocator'
import { renderDraftMarkdown, tableContextPreview, type DraftResourceScope } from '../../utils/draftMarkdown'
import 'katex/dist/katex.min.css'
import 'highlight.js/styles/github.css'
import '../../rich-draft.css'

const props = withDefaults(defineProps<{ content: string; scope: DraftResourceScope; contextHeader?: string; sourceLocations?: ApiSchemas["SourceLocation"][]; sourceStart?: number; preciseLocation?: boolean }>(), { preciseLocation: true })
const mode = ref<'rendered' | 'source'>('rendered'), failedImages = ref(0)
const preview = computed(() => tableContextPreview(props.content, props.contextHeader))
const parts = computed(() => draftContentParts(props.content, props.sourceLocations, props.sourceStart, props.preciseLocation !== false))
const sourceLabels = computed(() => [...new Set((props.sourceLocations || []).map(sourceLocationLocator).filter(item => item?.kind === 'slide').map(locatorLabel))])
const rendered = computed(() => {
  try {
    const sections = parts.value.map(part => ({ ...part, ...renderDraftMarkdown(parts.value.length === 1 ? preview.value.markdown : part.content, props.scope) }))
    return { sections, notices: [...new Set(sections.flatMap(part => part.notices))], failed: false }
  } catch { return { sections: [], notices: [], failed: true } }
})
watch(() => [props.content, props.scope.generationId], () => { failedImages.value = 0 })
function imageError(event: Event) {
  if (!(event.target instanceof HTMLImageElement)) return
  const image = event.target
  const placeholder = document.createElement('span')
  placeholder.className = 'preview-resource-notice'
  placeholder.textContent = `图片暂不可读取${image.alt ? `：${image.alt}` : ''}。请刷新或查看原文件。`
  image.replaceWith(placeholder); failedImages.value++
}
</script>
<template>
  <div class="rich-draft">
    <div class="draft-view-modes" role="group" aria-label="正文显示方式"><button :aria-pressed="mode === 'rendered'" @click="mode = 'rendered'">渲染预览</button><button :aria-pressed="mode === 'source'" @click="mode = 'source'">Markdown 原文</button></div>
    <p v-if="sourceLabels.length && (mode === 'source' || !parts.some(part => part.label))" class="preview-notice" role="note">来源包含：{{ sourceLabels.join('；') }}。{{ mode === 'source' ? 'Markdown 原文保持完整；切换渲染预览查看可验证的内容分区。' : '当前正文无法可靠按来源分段，未作精确对应标注。' }}</p>
    <p v-if="rendered.failed" class="preview-notice" role="status">富内容渲染失败，已回退 Markdown 原文。正文未被修改。</p>
    <template v-if="mode === 'rendered' && !rendered.failed">
      <p v-if="preview.restoredTableHeader" class="preview-notice">渲染时补充显示上下文中的表头，便于阅读；Markdown 原文仍为本块正文。</p>
      <p v-for="notice in rendered.notices" :key="notice" class="preview-notice" role="status">{{ notice }}</p>
      <p v-if="failedImages" class="preview-notice" role="status">{{ failedImages }} 张图片暂不可读取，可刷新后重试或打开原文件核对。</p>
      <section v-for="(part, index) in rendered.sections" :key="index" :class="{ 'draft-speaker-notes': part.notes, 'draft-slide-visible': !!part.label && !part.notes }" :aria-label="part.label || undefined" :data-content-part="part.notes ? 'notes' : part.label ? 'visible' : undefined">
        <p v-if="part.label" class="draft-part-label">{{ part.label }}</p>
        <div class="rich-markdown" @error.capture="imageError" v-html="part.html" />
      </section>
    </template>
    <pre v-else class="draft-markdown">{{ content }}</pre>
  </div>
</template>
<style scoped>
.draft-speaker-notes { background:#f5f9f6; padding:12px 16px; margin:12px 0; border:1px dashed #688570; border-radius:7px; }
.draft-part-label { font-size:12px; font-weight:600; color:#355840; margin:12px 0 6px; }
.draft-speaker-notes .draft-part-label { margin-top:0; }
</style>
