<script setup lang="ts">
import { computed, ref } from 'vue'
import ModalSurface from '../shared/ModalSurface.vue'
import CitationEvidencePanel from './CitationEvidencePanel.vue'
import type { CitationEvidence } from '../../api/qa'

const props = defineProps<{
  messageId?: string
  evidence: CitationEvidence
  references?: CitationEvidence[]
  citedReferences?: CitationEvidence[]
  selectedRefNo?: number
}>()
const emit = defineEmits<{ close: []; select: [refNo: number]; 'return-to-answer': [] }>()
const panel = ref<InstanceType<typeof CitationEvidencePanel>>()
// A standalone usage (existing browser fixture) still renders one frozen source.
const references = computed(() => props.references ?? [props.evidence])
const citedReferences = computed(() => props.citedReferences ?? [props.evidence])
const selectedRefNo = computed(() => props.selectedRefNo ?? props.evidence.ref_no)
const messageId = computed(() => props.messageId || 'standalone-evidence')

// A single Escape closes an open embedded preview first; the next Escape closes evidence.
function beforeClose() {
  return panel.value?.dismissPreview() === true
}
</script>

<template>
  <ModalSurface label="引用原文" initial-focus="[data-modal-initial-focus]" overlay-class="citation-overlay" :before-close="beforeClose" @close="emit('close')">
    <section class="reference-drawer citation-drawer" role="dialog" aria-modal="true" aria-label="引用原文" tabindex="-1">
      <CitationEvidencePanel ref="panel" mode="modal" :message-id="messageId" :evidence="evidence"
        :references="references" :cited-references="citedReferences" :selected-ref-no="selectedRefNo"
        @select="emit('select', $event)" @return-to-answer="emit('return-to-answer')" @close="emit('close')"/>
    </section>
  </ModalSurface>
</template>

<style scoped>
.citation-drawer { display:flex; flex-direction:column; width:min(540px,100vw); max-width:100vw; height:100vh; height:100dvh; overflow:hidden; color:var(--text); background:#fbfdfb; box-shadow:-8px 0 30px #173c2310; }
.citation-drawer:focus { outline:none; }
/* Below 1180px the evidence layer is full-screen; ≥1180px keeps the rail-width drawer (until P3 repurposes it). */
@media(max-width:1179.98px) { .citation-drawer { width:100%; max-width:100vw; } }
</style>
