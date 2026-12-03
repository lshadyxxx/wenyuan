<script setup lang="ts">
import { computed, ref } from 'vue'
import CitationEvidencePanel from './CitationEvidencePanel.vue'
import AppIcon from '../shared/AppIcon.vue'
import type { ChatMessage, CitationEvidence } from '../../api/qa'

/**
 * Desktop (≥1180px) non-modal evidence rail. It is a region, not a dialog:
 * no aria-modal, no focus trap, no scroll lock. It shares the single
 * CitationEvidencePanel instance with the modal drawer so content and native
 * preview are never duplicated. Active selection/other references are passed
 * in; the rail only presents and reports actions.
 */
const props = withDefaults(defineProps<{
  owner?: string
  message?: ChatMessage | null
  evidence?: CitationEvidence | null
  references?: CitationEvidence[]
  citedReferences?: CitationEvidence[]
  selectedRefNo?: number | null
}>(), { owner: '', message: null, evidence: null, references: () => [], citedReferences: () => [], selectedRefNo: null })
const emit = defineEmits<{ 'return-to-answer': []; select: [refNo: number]; close: [] }>()
const panel = ref<InstanceType<typeof CitationEvidencePanel>>()

const hasSelection = computed(() => !!props.evidence && !!props.message)
const attempt = computed(() => (props.message?.attempt_no && props.message.attempt_no > 1) ? props.message.attempt_no : null)
// Rendered only inside the hasSelection branch, so the Panel's required props
// are guaranteed non-null there.
const loadedEvidence = computed(() => props.evidence as CitationEvidence)
const loadedMessageId = computed(() => props.message?.id || '')

// Parent may ask to move focus to a specific tab (used when a context source is
// chosen in wide mode and the context modal closes: the rail is not a dialog, so
// the caller performs the focus move after the modal releases inert).
function focusTab(refNo: number) { panel.value?.focusTab(refNo) }
defineExpose({ focusTab })
</script>

<template>
  <aside class="evidence-rail" aria-label="引用证据" :class="{ 'evidence-rail-inactive': !hasSelection }">
    <header class="evidence-rail-head">
      <div class="evidence-rail-title">
        <h2 id="evidence-rail-title">证据</h2>
        <p v-if="owner || message" class="evidence-rail-owner">{{ owner || '选中回答' }}<span v-if="attempt"> · 第 {{ attempt }} 次尝试</span></p>
      </div>
      <button type="button" class="icon-button" aria-label="收起证据" title="收起证据" @click="emit('close')"><AppIcon name="close"/></button>
    </header>
    <p v-if="!hasSelection" class="evidence-rail-empty">选择回答中的引用，查看本轮证据。</p>
    <div v-else class="evidence-rail-panel">
      <CitationEvidencePanel ref="panel"
        :mode="'rail'"
        :message-id="loadedMessageId"
        :evidence="loadedEvidence"
        :references="references"
        :cited-references="citedReferences"
        :selected-ref-no="selectedRefNo ?? loadedEvidence.ref_no"
        @select="emit('select', $event)"
        @return-to-answer="emit('return-to-answer')"/>
    </div>
  </aside>
</template>

<style scoped>
.evidence-rail { display: flex; flex-direction: column; min-width: 0; width: clamp(320px, 26vw, 380px); flex-shrink: 0; border-left: 1px solid var(--line); background: #fbfdfb; height: 100%; }
.evidence-rail-head { display:flex; align-items:flex-start; justify-content:space-between; gap:12px; flex-shrink: 0; padding: 14px 16px 10px; border-bottom: 1px solid var(--line); background: #fff; }
.evidence-rail-title { min-width:0; }
.evidence-rail-head .icon-button { flex-shrink:0; min-width:32px; min-height:32px; }
.evidence-rail-title h2 { margin: 0; font-size: 16px; font-weight: 600; color: #335441; }
.evidence-rail-owner { margin: 6px 0 0; font-size: 12px; color: #526e5b; overflow-wrap: anywhere; }
.evidence-rail-inactive { background: #fbfdfb; }
.evidence-rail-empty { flex: 1; display: grid; place-items: center; padding: 28px 20px; text-align: center; font-size: 13px; color: #526e5b; }
.evidence-rail-panel { flex: 1; min-height: 0; overflow: hidden; }
</style>
