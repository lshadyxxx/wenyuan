<script setup lang="ts">
import { computed, onUnmounted, ref } from 'vue'
import { confirmDocument, confirmationInput, reviewDocument, type DraftChunk, type Review } from '../../api/review'
import type { ApiSchemas } from '../../api/generated'
import RichDraftContent from './RichDraftContent.vue'
import type { DraftResourceScope } from '../../utils/draftMarkdown'
const props = defineProps<{ documentId: string; draftSetId: string; selectedIds?: string[]; scope: DraftResourceScope }>()
const emit = defineEmits<{ close: []; updated: [chunks: DraftChunk[]]; busy: [value: boolean] }>()
const rows = ref<Review[]>([]), loading = ref(false), submitting = ref(false), error = ref(''), loaded = ref(false)
const accepted = ref<Record<string, string[]>>({}), results = ref<Record<string, ApiSchemas['BatchConfirmResult']>>({})
const progress = ref(''), controller = new AbortController()
const eligible = computed(() => rows.value.filter(row => !row.check.blocker_count && results.value[row.chunk.id]?.status !== 'confirmed' && row.check.checks.filter(i => i.severity === 'warning').every(i => accepted.value[row.chunk.id]?.includes(i.code))))
const confirmed = computed(() => Object.values(results.value).filter(r => r.status === 'confirmed').length)
async function load() {
  loading.value = true; loaded.value = false; error.value = ''; rows.value = []; accepted.value = {}; results.value = {}; emit('busy', true)
  try {
    if (props.selectedIds) {
      for (let at = 0; at < props.selectedIds.length; at += 100) {
        const page = await reviewDocument(props.documentId, props.draftSetId, props.selectedIds.slice(at, at + 100), 0, controller.signal)
        rows.value.push(...page.items); progress.value = `已检查 ${rows.value.length}/${props.selectedIds.length} 块`
      }
    } else {
      let at = 0, total = 1
      while (at < total) {
        const page = await reviewDocument(props.documentId, props.draftSetId, undefined, at, controller.signal)
        if (at && !page.items.length) throw new Error('确认范围已变化，请重新检查。')
        total = page.total; rows.value.push(...page.items); at += page.items.length
        progress.value = `已检查 ${rows.value.length}/${total} 块`
      }
    }
    rows.value.sort((a, b) => a.chunk.seq - b.chunk.seq)
    for (const row of rows.value) accepted.value[row.chunk.id] = []
    loaded.value = true
  } catch (cause) { if (!controller.signal.aborted) error.value = cause instanceof Error ? cause.message : '读取检查报告失败' }
  finally { loading.value = false; emit('busy', false) }
}
async function submit() {
  if (!loaded.value || submitting.value || !eligible.value.length) return
  const snapshot = [...eligible.value]; submitting.value = true; error.value = ''; emit('busy', true)
  try {
    for (let at = 0; at < snapshot.length; at += 100) {
      const response = await confirmDocument(props.documentId, props.draftSetId, snapshot.slice(at, at + 100).map(row => confirmationInput(row, true)))
      for (const result of response.results) results.value[result.chunk_id] = result
      emit('updated', response.results.flatMap(result => result.confirmation ? [result.confirmation.chunk] : []))
      progress.value = `已处理 ${Math.min(at + 100, snapshot.length)}/${snapshot.length} 块`
    }
  } catch (cause) { error.value = (cause instanceof Error ? cause.message : '提交失败') + '。已返回的逐块结果保留；未返回部分状态不确定，可重新检查后确认。' }
  finally { submitting.value = false; emit('busy', false) }
}
void load()
onUnmounted(() => controller.abort())
</script>
<template>
  <section class="chunk-batch-review" aria-label="批量分块确认">
    <div class="chunk-review-heading"><div><h3>{{ selectedIds ? '确认选中分块' : '确认本文档分块' }}</h3><p>只作用于当前草稿集合；警告逐项接受，阻断项不会确认。</p></div><button class="text-button" :disabled="submitting" @click="$emit('close')">返回分块预览</button></div>
    <p v-if="loading" role="status">正在生成检查报告… {{ progress }}</p>
    <div v-if="error" class="live-error" role="alert">{{ error }}</div>
    <div v-if="loaded" class="batch-summary" role="status">范围 {{ rows.length }} 块 · 可提交 {{ eligible.length }} 块 · 本轮已确认 {{ confirmed }} 块。确认后登记索引任务；完成情况请返回预览查看，各分块独立保留成功结果。</div>
    <div class="batch-review-items">
      <article v-for="row in rows" :key="row.chunk.id" class="batch-review-item" :data-chunk-id="row.chunk.id">
        <strong>分块 {{ row.chunk.seq + 1 }} · 修订 {{ row.chunk.revision }} · {{ row.chunk.enabled ? '启用' : '停用（确认后仍停用）' }}</strong>
        <details><summary>查看正文与来源（{{ Array.from(row.chunk.content).length }} 码点）</summary><RichDraftContent :content="row.chunk.content" :context-header="row.chunk.context_header" :scope="scope" /><p>来源：{{ row.chunk.source_locations.length ? row.chunk.source_locations.map(i => '第 ' + i.page + ' 页').join('、') : '无法定位具体页，可打开整份原 PDF 核对' }}</p></details>
        <p v-if="!row.check.checks.length">规则检查通过</p>
        <ul><li v-for="issue in row.check.checks" :key="issue.code" :class="'review-' + issue.severity"><label v-if="issue.severity === 'warning'"><input v-model="accepted[row.chunk.id]" type="checkbox" :value="issue.code" :disabled="submitting || results[row.chunk.id]?.status === 'confirmed'" />接受此修订的警告：{{ issue.message }}</label><span v-else>{{ issue.severity === 'blocker' ? '阻断：' : '提示：' }}{{ issue.message }}</span><small v-if="issue.related_chunk_ids?.length">关联 {{ issue.related_chunk_ids?.length }} 个分块</small></li></ul>
        <p v-if="results[row.chunk.id]" :role="results[row.chunk.id]?.status === 'rejected' ? 'alert' : 'status'" :class="results[row.chunk.id]?.status === 'rejected' ? 'live-error' : 'review-notice'">{{ results[row.chunk.id]?.message }}</p>
        <small>规则 {{ row.check.rules_version }} · 正文 {{ row.check.body_hash.slice(0, 12) }} · 报告 {{ row.check.id.slice(0, 8) }}</small>
      </article>
    </div>
    <div class="review-actions"><span>{{ progress }}</span><button class="text-button" :disabled="loading || submitting" @click="load">重新检查全部</button><t-button :loading="submitting" :disabled="!loaded || loading || submitting || !eligible.length" @click="submit">确认可提交的 {{ eligible.length }} 块</t-button></div>
  </section>
</template>
