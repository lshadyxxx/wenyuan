<script setup lang="ts">
import { computed, nextTick, ref, watch } from 'vue'
import AppIcon from '../shared/AppIcon.vue'
import ModalSurface from '../shared/ModalSurface.vue'
import { getRunContext, messageContext, messageReferences, sourceKind, sourceName, type ChatMessage, type CitationEvidence } from '../../api/qa'
import { contextCitationId, formatRefNo } from './evidenceSelection'

const props = withDefaults(defineProps<{
  message: ChatMessage
  selectedRefNo?: number | null
  focusRefNo?: number | null
}>(), { selectedRefNo: null, focusRefNo: null })
const emit = defineEmits<{ close: []; source: [value: CitationEvidence]; context: [runId: string, seq: number, value: Record<string, unknown>] }>()
const busy = ref(false), error = ref('')
const context = computed(() => messageContext(props.message))
const references = computed(() => messageReferences(props.message))
const json = (value: unknown) => JSON.stringify(value, null, 2)
const selection = computed(() => props.message.execution_context.attachment_selections || [])
// Focus the source entry used to reopen the drawer, without racing ModalSurface's mount focus.
const initialFocus = computed(() => props.focusRefNo
  ? '.context-source[data-modal-initial-focus]'
  : '[data-modal-initial-focus]')
let serial = 0

async function load() {
  const token = ++serial, runId = props.message.id, seq = props.message.last_seq
  busy.value = true; error.value = ''
  try {
    const value = await getRunContext(runId)
    if (token !== serial || runId !== props.message.id) return
    if (value.version !== 2 || value.run_id !== runId) throw new Error('上下文身份不匹配，请重新读取。')
    // GET has no event sequence. Parent only fills a missing snapshot at the captured seq.
    emit('context', runId, seq, value as unknown as Record<string, unknown>)
  } catch (reason) { if (token === serial) error.value = reason instanceof Error ? reason.message : '上下文读取失败，请重试。' }
  finally { if (token === serial) busy.value = false }
}

// Reopening after inspecting a source returns focus to that source entry once loaded.
watch([() => props.focusRefNo, context, references], async () => {
  if (!props.focusRefNo || !context.value) return
  await nextTick()
  document.getElementById(contextCitationId(props.message.id, props.focusRefNo))?.focus({ preventScroll: true })
}, { immediate: true })
watch(() => props.message.id, async () => { serial++; await nextTick(); if (!context.value) void load() }, { immediate: true })
</script>

<template>
  <ModalSurface label="本轮实际模型上下文" :initial-focus="initialFocus" overlay-class="context-overlay" @close="emit('close')">
    <section class="reference-drawer turn-context-drawer" role="dialog" aria-modal="true" aria-label="本轮实际模型上下文" tabindex="-1">
      <header>
        <div><small>发送时固定的资料与最终逻辑消息</small><h2 data-modal-initial-focus tabindex="-1">本轮实际模型上下文</h2></div>
        <button type="button" class="icon-button" aria-label="关闭模型上下文" @click="emit('close')"><AppIcon name="close"/></button>
      </header>
      <div class="reference-body">
        <p class="context-note">送入模型不证明模型实际依赖每个片段；正文引用只表示答案使用的编号。这里展示最终逻辑消息，不等于供应商 SDK 的网络请求 JSON。</p>
        <p v-if="busy" role="status">正在读取已保存的本轮上下文…</p><p v-if="error" role="alert">{{ error }}</p>
        <template v-if="context">
          <p v-if="context.coverage.legacy_context_unavailable" role="status">此历史回答未保存实际模型输入，无法由当前资料重建。</p><p role="status">{{ context.state === 'frozen' ? '本轮上下文已冻结' : '上下文仍在准备，尚未确认送入模型' }} · {{ context.mode }}</p>
          <section><h3>选择范围（selected）</h3><p>知识库 {{ context.selected_knowledge_base_ids.length }} 项 · 附件 {{ context.selected_attachment_ids.length }} 项</p><pre>{{ json({ knowledge_base_ids: context.selected_knowledge_base_ids, attachment_ids: context.selected_attachment_ids, attachment_selections: selection }) }}</pre></section>
          <section><h3>检索候选（retrieved） · {{ context.retrieved.length }}</h3><pre>{{ json(context.retrieved) }}</pre></section>
          <section><h3>实际纳入（included） · {{ context.included.length }}</h3><pre>{{ json(context.included) }}</pre>
            <p v-if="!references.length">没有可展示的结构化来源。</p>
            <button v-for="value in references" :key="value.ref_no" type="button" class="text-button context-source"
              :id="contextCitationId(message.id, value.ref_no)"
              :data-modal-initial-focus="value.ref_no === focusRefNo ? '' : undefined"
              :aria-current="value.ref_no === selectedRefNo ? 'true' : undefined"
              @click="emit('source', value)">查看{{ sourceKind(value) === 'attachment' ? '附件' : '知识库' }}来源 引用 {{ formatRefNo(value.ref_no) }} · {{ sourceName(value) }}<small>{{ context.cited_ref_nos.includes(value.ref_no) ? '答案已引用' : '未标为答案引用' }}</small></button>
          </section>
          <section><h3>跳过（skipped） · {{ context.skipped.length }}</h3><pre>{{ json(context.skipped) }}</pre></section>
          <section><h3>覆盖、截断与缺失（coverage）</h3><pre>{{ json(context.coverage) }}</pre></section>
          <section><h3>答案使用的编号（cited）</h3><p>{{ context.cited_ref_nos.length ? context.cited_ref_nos.map(n => '[' + n + ']').join('、') : '没有记录答案引用编号' }}</p></section>
          <section><h3>精确最终逻辑消息（prompt_messages） · {{ context.prompt_messages.length }}</h3><p v-if="context.state !== 'frozen'">尚未冻结，当前消息不代表已发送。</p><pre class="prompt-messages">{{ json(context.prompt_messages) }}</pre><p>冻结时间：{{ context.frozen_at || '尚未冻结' }}</p><p>Canonical 逻辑消息 SHA-256：{{ context.coverage.prompt_messages_sha256 || '未记录' }}</p></section>
        </template>
        <p v-else-if="!busy">此历史回答未记录 v2 上下文；不能由当前附件内容重建旧模型输入。</p>
        <button type="button" class="text-button" :disabled="busy" @click="load">重新读取已保存上下文</button>
      </div>
    </section>
  </ModalSurface>
</template>
<style scoped>
.turn-context-drawer { width:min(680px,100vw); max-width:100vw; min-width:0; display:flex; flex-direction:column; height:100vh; height:100dvh; overflow:hidden; background:#fbfdfb; }.turn-context-drawer:focus { outline:none; }.turn-context-drawer header>div { min-width:0; }.turn-context-drawer h2 { font-size:18px; overflow-wrap:anywhere; }.turn-context-drawer header small { font-size:11px; }.reference-body { overflow:auto; min-height:0; flex:1; padding:20px; font-size:13px; line-height:1.8; overflow-wrap:anywhere; }.reference-body section { border-top:1px solid var(--line); padding:16px 0; min-width:0; }.reference-body h3 { font-size:14px; margin-bottom:10px; }.reference-body pre { white-space:pre-wrap; overflow-wrap:anywhere; word-break:break-word; max-width:100%; font-size:12px; background:#f6f9f7; padding:10px; }.context-note { color:#56725f; margin-bottom:14px; }.context-source { display:block; width:100%; text-align:left; white-space:normal; overflow-wrap:anywhere; margin:12px 0; }.context-source small { display:block; color:#657c6d; }.turn-context-drawer :focus-visible { outline:2px solid #377b51; outline-offset:2px; }
@media(max-width:420px) { .turn-context-drawer header { padding:16px; }.reference-body { padding:16px; }.turn-context-drawer h2 { font-size:16px; } }
</style>
