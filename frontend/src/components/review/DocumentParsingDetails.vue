<script setup lang="ts">
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import type { ApiSchemas } from '../../api/generated'
import { formatTime, getGenerations } from '../../api/documents'
import ParseReportDetails from './ParseReportDetails.vue'
const props = defineProps<{ documentId: string; draftSetId?: string }>()
const generations = ref<ApiSchemas['GenerationResponse'][]>([]), selected = ref(''), loading = ref(false), error = ref('')
let controller: AbortController | undefined, epoch = 0
const generation = computed(() => generations.value.find(item => item.id === selected.value))
async function load() {
  controller?.abort(); const request = new AbortController(); controller = request
  const mine = ++epoch; loading.value = true; error.value = ''; generations.value = []
  try {
    const values = await getGenerations(props.documentId, request.signal)
    if (mine !== epoch) return
    generations.value = values
    selected.value = (props.draftSetId ? values.find(item => item.draft_set_id === props.draftSetId) : values.find(item => item.is_current))?.id || ''
  } catch (cause) { if (mine === epoch && !request.signal.aborted) error.value = cause instanceof Error ? cause.message : '解析记录读取失败。' }
  finally { if (mine === epoch) loading.value = false }
}
watch(() => [props.documentId, props.draftSetId], () => { void load() }, { immediate:true })
onBeforeUnmount(() => { epoch++; controller?.abort() })
</script>
<template>
  <section class="document-parse-details" aria-label="解析详情">
    <div class="parse-details-heading"><h3>解析详情</h3><label v-if="generations.length">解析记录<select v-model="selected" aria-label="解析详情版本"><option v-for="item in generations" :key="item.id" :value="item.id">{{ item.is_current ? '当前' : '历史' }} · {{ formatTime(item.created_at) }} · {{ item.id.slice(0,8) }}</option></select></label><button class="text-button" :disabled="loading" @click="load">刷新诊断</button></div>
    <p v-if="loading" role="status">正在读取解析诊断…</p>
    <p v-else-if="error" role="alert">{{ error }}<button class="text-button" @click="load">重试读取诊断</button></p>
    <template v-else-if="generation"><p v-if="!generation.is_current" class="parse-history-note">正在查看历史解析记录，诊断对应此版本。</p><ParseReportDetails :diagnostics="generation.diagnostics" :status="generation.status" /></template>
    <p v-else>未取得此版本的解析诊断，不能据此判断全文成功。</p>
  </section>
</template>
<style scoped>
.document-parse-details { padding:16px 0; border-top:1px solid var(--line); color:var(--text); }
.parse-details-heading { display:flex; align-items:center; flex-wrap:wrap; gap:12px 20px; margin-bottom:12px; }
.parse-details-heading h3 { font-size:15px; }
.parse-details-heading label { display:flex; align-items:center; flex-wrap:wrap; gap:8px; min-width:0; font-size:12px; }
.parse-details-heading select { max-width:100%; padding:6px 8px; border:1px solid var(--line); border-radius:6px; background:var(--white,#fff); color:inherit; }
.parse-history-note { margin-bottom:8px; font-size:12px; color:var(--muted); }
</style>