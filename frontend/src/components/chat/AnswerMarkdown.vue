<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { sourceKind, sourceName, type CitationEvidence } from '../../api/qa'
import {
  renderAnswerMarkdown, type AnswerMarkdownButtonEntry, type AnswerMarkdownPlan,
} from '../../utils/answerMarkdown'
import { formatRefNo } from './evidenceSelection'

const props = defineProps<{
  plan: AnswerMarkdownPlan
  references: CitationEvidence[]
  messageId: string
  selectedRefNo: number | null
  syncEntries: (entries: AnswerMarkdownButtonEntry[]) => void
  externalSources?: Record<string, any>[]
}>()
const emit = defineEmits<{
  open: [value: { refNo: number; occurrence: number }]
  fallback: [reason: string]
  external: [ref: string]
}>()

const root = ref<HTMLElement>()
let entries: AnswerMarkdownButtonEntry[] = []
let scheduled = false
const referencesByNo = computed(() => new Map(props.references.map(reference => [reference.ref_no, reference])))
const referenceSignature = computed(() => props.references
  .map(reference => `${reference.ref_no}\u0000${sourceKind(reference)}\u0000${sourceName(reference)}`)
  .join('\u0001'))
const externalReferenceSignature = computed(() =>
  [...new Set((props.externalSources || []).map(source => String(source.ref)))].sort().join('\u0001'))

function ariaLabel(refNo: number) {
  const reference = referencesByNo.value.get(refNo)
  if (!reference) return '引用 ' + formatRefNo(refNo)
  return '引用 ' + formatRefNo(refNo) + '，' + (sourceKind(reference) === 'attachment' ? '附件' : '知识库') + '，' + sourceName(reference)
}
function updateSelection() {
  if (!root.value) return
  for (const button of root.value.querySelectorAll<HTMLButtonElement>('button.inline-citation')) {
    if (props.selectedRefNo !== null && button.dataset.refNo === String(props.selectedRefNo)) button.setAttribute('aria-current', 'true')
    else button.removeAttribute('aria-current')
  }
}
function render() {
  if (!root.value) return
  const result = renderAnswerMarkdown(props.plan, {
    messageId: props.messageId,
    selectedRefNo: props.selectedRefNo,
    ariaLabel,
  })
  if (result.mode !== 'block' || !result.fragment) {
    entries = []
    props.syncEntries([])
    root.value.replaceChildren()
    emit('fallback', result.reason || 'render-failed')
    return
  }
  entries = result.entries
  root.value.replaceChildren(result.fragment)
  const known = new Set((props.externalSources || []).map(source => String(source.ref)))
  const walker = document.createTreeWalker(root.value, NodeFilter.SHOW_TEXT)
  const textNodes: Text[] = []
  while (walker.nextNode()) textNodes.push(walker.currentNode as Text)
  for (const node of textNodes) {
    if (node.parentElement?.closest('a,button,code,pre')) continue
    const matches = [...(node.textContent || '').matchAll(/\[([EC][1-9][0-9]*)\]/g)]
    if (!matches.some(match => known.has(match[1]!))) continue
    const fragment = document.createDocumentFragment()
    let start = 0
    for (const match of matches) {
      if (!known.has(match[1]!)) continue
      fragment.append(document.createTextNode(node.data.slice(start, match.index)))
      const button = document.createElement('button')
      button.type = 'button'; button.className = 'inline-citation external-citation'
      button.dataset.externalRef = match[1]; button.textContent = match[0]
      button.setAttribute('aria-label', '查看来源 ' + match[1])
      fragment.append(button); start = match.index + match[0].length
    }
    fragment.append(document.createTextNode(node.data.slice(start)))
    node.replaceWith(fragment)
  }
  props.syncEntries(entries)
  updateSelection()
}
function schedule() {
  if (scheduled) return
  scheduled = true
  void nextTick(() => {
    scheduled = false
    render()
  })
}
function onClick(event: MouseEvent) {
  const external = (event.target as Element | null)?.closest<HTMLButtonElement>('button.external-citation')
  if (external && root.value?.contains(external)) { emit('external', external.dataset.externalRef!); return }
  const button = (event.target as Element | null)?.closest<HTMLButtonElement>('button.inline-citation')
  if (!button || !root.value?.contains(button)) return
  const refNo = Number(button.dataset.refNo), occurrence = Number(button.dataset.occurrence)
  if (!Number.isSafeInteger(refNo) || !Number.isSafeInteger(occurrence)) return
  emit('open', { refNo, occurrence })
}

onMounted(render)
watch(() => props.plan, schedule, { flush: 'post' })
watch(referenceSignature, schedule, { flush: 'post' })
watch(externalReferenceSignature, schedule, { flush: 'post' })
watch(() => props.selectedRefNo, updateSelection)
onBeforeUnmount(() => {
  entries = []
  props.syncEntries([])
})
</script>

<template>
  <div ref="root" class="answer-markdown" @click="onClick"/>
</template>

<style scoped>
.answer-markdown {
  min-width: 0;
  max-width: 100%;
  white-space: normal;
  overflow-wrap: anywhere;
  font-size: 12px;
  line-height: 1.95;
  color: #6f8b78;
}
.answer-markdown :deep(p) { margin: 0 0 11px; }
.answer-markdown :deep(p:last-child) { margin-bottom: 0; }
.answer-markdown :deep(h1),
.answer-markdown :deep(h2),
.answer-markdown :deep(h3),
.answer-markdown :deep(h4),
.answer-markdown :deep(h5),
.answer-markdown :deep(h6) {
  margin: 18px 0 9px;
  color: #3f604c;
  font-weight: 650;
  line-height: 1.45;
}
.answer-markdown :deep(h1) { font-size: 18px; }
.answer-markdown :deep(h2) { font-size: 16px; }
.answer-markdown :deep(h3) { font-size: 14px; }
.answer-markdown :deep(h4),
.answer-markdown :deep(h5),
.answer-markdown :deep(h6) { font-size: 13px; }
.answer-markdown :deep(h1:first-child),
.answer-markdown :deep(h2:first-child),
.answer-markdown :deep(h3:first-child),
.answer-markdown :deep(h4:first-child),
.answer-markdown :deep(h5:first-child),
.answer-markdown :deep(h6:first-child) { margin-top: 0; }
.answer-markdown :deep(ul),
.answer-markdown :deep(ol) { margin: 0 0 11px; padding-left: 22px; }
.answer-markdown :deep(li) { margin: 3px 0; }
.answer-markdown :deep(li > p) { margin: 0; }
.answer-markdown :deep(blockquote) {
  margin: 11px 0;
  padding: 2px 0 2px 12px;
  border-left: 3px solid #a7d9b8;
  color: #5d7f69;
}
.answer-markdown :deep(hr) {
  margin: 16px 0;
  border: 0;
  border-top: 1px solid #e0ece4;
}
.answer-markdown :deep(.answer-limitation) {
  margin: 0 0 13px;
  padding: 9px 11px;
  border: 1px solid #e5ecdb;
  border-radius: 6px;
  background: #f7f9ef;
  color: #776229;
  line-height: 1.8;
}
.answer-markdown :deep(.answer-table-scroll) {
  max-width: 100%;
  overflow-x: auto;
  overscroll-behavior-x: contain;
  margin: 12px 0;
  padding-bottom: 2px;
}
.answer-markdown :deep(.answer-table-scroll:focus-visible) {
  outline: 2px solid #2f8a5b;
  outline-offset: 2px;
}
.answer-markdown :deep(table) {
  width: max-content;
  min-width: 100%;
  border-collapse: collapse;
  font-size: 11px;
  line-height: 1.7;
  color: #5d7f69;
}
.answer-markdown :deep(th),
.answer-markdown :deep(td) {
  padding: 6px 9px;
  border: 1px solid #e0ece4;
  text-align: left;
  vertical-align: top;
}
.answer-markdown :deep(th) { background: #f4f9f6; color: #416a53; font-weight: 650; }
.answer-markdown :deep(pre) {
  max-width: 100%;
  overflow-x: auto;
  overscroll-behavior-x: contain;
  margin: 12px 0;
  padding: 11px 12px;
  border: 1px solid #e0ece4;
  border-radius: 6px;
  background: #f4f9f6;
  color: #416a53;
  white-space: pre;
  overflow-wrap: normal;
  line-height: 1.65;
  tab-size: 2;
}
.answer-markdown :deep(pre:focus-visible) {
  outline: 2px solid #2f8a5b;
  outline-offset: 2px;
}
.answer-markdown :deep(pre code) {
  padding: 0;
  border: 0;
  background: none;
  color: inherit;
  white-space: inherit;
  font-size: 11px;
}
.answer-markdown :deep(button.inline-citation) {
  min-width: 24px;
  min-height: 24px;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  margin: 0 1px;
  font-variant-numeric: tabular-nums;
}
.answer-markdown :deep(button.inline-citation[aria-current="true"]) {
  background: #c6e9d3;
  box-shadow: 0 0 0 1px #4b9a6b;
  color: #145f39;
}
.answer-markdown :deep(button.inline-citation:focus-visible) {
  outline: 2px solid #2f8a5b;
  outline-offset: 2px;
}

/* UI1 explicit reading scale; the component's standalone defaults stay unchanged. */
.reading-ui1 .answer-markdown { font-size: 15px; line-height: 1.8; color: #344d3e; }
.reading-ui1 .answer-markdown :deep(p) { margin: 0 0 12px; }
.reading-ui1 .answer-markdown :deep(p:last-child) { margin-bottom: 0; }
.reading-ui1 .answer-markdown :deep(ul),
.reading-ui1 .answer-markdown :deep(ol) { margin: 0 0 12px; }
.reading-ui1 .answer-markdown :deep(h1) { font-size: 22px; line-height: 1.35; }
.reading-ui1 .answer-markdown :deep(h2) { font-size: 19px; line-height: 1.4; }
.reading-ui1 .answer-markdown :deep(h3) { font-size: 17px; line-height: 1.45; }
.reading-ui1 .answer-markdown :deep(h4),
.reading-ui1 .answer-markdown :deep(h5),
.reading-ui1 .answer-markdown :deep(h6) { font-size: 15px; line-height: 1.45; }
.reading-ui1 .answer-markdown :deep(blockquote) { font-size: 14px; line-height: 1.75; color: #435f4f; }
.reading-ui1 .answer-markdown :deep(table) { font-size: 14px; line-height: 1.65; color: #3f5a49; }
.reading-ui1 .answer-markdown :deep(th),
.reading-ui1 .answer-markdown :deep(td) { padding: 7px 9px; }
.reading-ui1 .answer-markdown :deep(pre),
.reading-ui1 .answer-markdown :deep(pre code) { font-size: 13px; line-height: 1.6; color: #3f604c; }
.reading-ui1 .answer-markdown :deep(.answer-table-scroll:focus-visible),
.reading-ui1 .answer-markdown :deep(pre:focus-visible) { outline: 2px solid #0f563a; outline-offset: 2px; }
.reading-ui1 .answer-markdown :deep(button.inline-citation) {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  min-width: 28px;
  min-height: 24px;
  padding: 0 5px;
  font-size: 12px;
  line-height: 1.6;
  color: #145f39;
  background: #e5efe8;
  border-radius: 3px;
  vertical-align: 1px;
}
.reading-ui1 .answer-markdown :deep(button.inline-citation[aria-current="true"]) {
  background: #c6e9d3;
  box-shadow: 0 0 0 1px #4b9a6b;
  color: #145f39;
}
.reading-ui1 .answer-markdown :deep(button.inline-citation:focus-visible) {
  outline: 2px solid #0f563a;
  outline-offset: 2px;
}
</style>
