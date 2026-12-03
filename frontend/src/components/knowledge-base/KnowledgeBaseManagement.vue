<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, ref, watch } from 'vue'
import { ApiError } from '../../api/client'
import { getKnowledgeBase, updateKnowledgeBase, previewKnowledgeBaseDeletion, deleteKnowledgeBase, type KnowledgeBase } from '../../api/knowledgeBases'
import type { ApiSchemas } from '../../api/generated'

const props = defineProps<{ knowledgeBase: KnowledgeBase }>()
const emit = defineEmits<{ saved: [value: KnowledgeBase]; deleted: []; 'modal-active': [active: boolean] }>()
const editing = ref(false), removing = ref(false), busy = ref(false), error = ref(''), editConflict = ref(false)
const editClosing = ref(false), removeClosing = ref(false)
let reportedActive = false
function reportModalActivity() {
  const active = editing.value || removing.value || editClosing.value || removeClosing.value
  if (active === reportedActive) return
  reportedActive = active
  emit('modal-active', active)
}
watch([editing, removing, editClosing, removeClosing], reportModalActivity)
const nameInput = ref<HTMLInputElement>(), form = ref({ name: '', description: '', version: 1 })
const scope = ref<ApiSchemas['DeletionPreview']>(), acknowledged = ref(false), info = ref('')
const nameLength = computed(() => Array.from(form.value.name.trim()).length)
const descriptionLength = computed(() => Array.from(form.value.description).length)
const valid = computed(() => nameLength.value > 0 && nameLength.value <= 100 && descriptionLength.value <= 2000)
const message = (cause: unknown) => cause instanceof Error ? cause.message : '操作失败，请重试。'
async function beginEdit() {
  form.value = { name: props.knowledgeBase.name, description: props.knowledgeBase.description, version: props.knowledgeBase.edit_version }
  error.value = ''; info.value = ''; editConflict.value = false; editClosing.value = false; editing.value = true
  await nextTick(); nameInput.value?.focus()
}
function close() {
  if (busy.value) return
  if (editing.value) editClosing.value = true
  if (removing.value) removeClosing.value = true
  editing.value = false; removing.value = false
}
async function save() {
  if (!valid.value || busy.value || editConflict.value) return
  busy.value = true; error.value = ''
  try {
    const result = await updateKnowledgeBase(props.knowledgeBase.id, { name: form.value.name.trim(), description: form.value.description, expected_edit_version: form.value.version })
    emit('saved', result); editClosing.value = true; editing.value = false
  } catch (cause) { error.value = message(cause); editConflict.value = cause instanceof ApiError && cause.code === 'knowledge_base_edit_conflict' }
  finally { busy.value = false }
}
async function readLatest() {
  busy.value = true; error.value = ''
  try {
    const latest = await getKnowledgeBase(props.knowledgeBase.id)
    form.value.version = latest.edit_version; emit('saved', latest); editConflict.value = false
    info.value = `已读取最新版本（当前名称：${latest.name}）。保留了你的输入，请核对后再保存。`
  } catch (cause) { error.value = message(cause) }
  finally { busy.value = false }
}
async function loadScope() {
  busy.value = true; error.value = ''; scope.value = undefined; acknowledged.value = false
  try { scope.value = await previewKnowledgeBaseDeletion(props.knowledgeBase.id) }
  catch (cause) { error.value = message(cause) }
  finally { busy.value = false }
}
async function beginDelete() { removeClosing.value = false; removing.value = true; await loadScope() }
async function remove() {
  if (!scope.value || !acknowledged.value || busy.value) return
  busy.value = true; error.value = ''
  try { await deleteKnowledgeBase(props.knowledgeBase.id, scope.value.preview_token); removeClosing.value = true; removing.value = false; emit('deleted') }
  catch (cause) {
    if (cause instanceof ApiError && cause.code === 'deletion_scope_changed') {
      busy.value = false; await loadScope(); error.value = '确认期间知识库信息或文档范围发生变化，请核对最新范围并重新勾选确认。'
    } else error.value = message(cause)
  } finally { busy.value = false }
}
onBeforeUnmount(() => {
  if (!reportedActive) return
  reportedActive = false
  emit('modal-active', false)
})
</script>

<template>
  <span class="knowledge-management-actions"><button type="button" class="text-button" @click="beginEdit">编辑知识库</button><button type="button" class="text-button management-danger" @click="beginDelete">删除知识库</button></span>
  <t-dialog :visible="editing" header="编辑知识库" dialog-class-name="kb-edit-dialog" width="600px" :footer="false" :close-on-overlay-click="false" :close-on-esc-keydown="!busy" :close-btn="!busy" @close="close" @closed="editClosing = false">
    <form class="live-create-form" @submit.prevent="save">
      <p class="modal-intro">修改名称和描述立即生效，不会重新解析已有文档。知识库类型保持为文档知识库。</p>
      <div class="modal-body"><div class="field"><label for="kb-edit-name">知识库名称 <em>*</em><small>{{ nameLength }}/100</small></label><input id="kb-edit-name" ref="nameInput" v-model="form.name" required autocomplete="off" :disabled="busy" :aria-invalid="nameLength > 100" /><small>去除首尾空白后为 1–100 个字符，同一工作空间内不可重名。</small></div>
      <div class="field"><label for="kb-edit-description">描述<small>{{ descriptionLength }}/2000</small></label><textarea id="kb-edit-description" v-model="form.description" rows="4" :disabled="busy" :aria-invalid="descriptionLength > 2000" /></div></div>
      <p v-if="info" class="inline-note" role="status">{{ info }}</p><p v-if="error" class="form-validation" role="alert">{{ error }}</p>
      <div class="modal-footer"><button v-if="editConflict" type="button" class="text-button" :disabled="busy" @click="readLatest">读取最新版本并保留输入</button><t-button type="button" variant="outline" :disabled="busy" @click="close">取消</t-button><t-button type="submit" :loading="busy" :disabled="!valid || editConflict">保存修改</t-button></div>
    </form>
  </t-dialog>
  <t-dialog :visible="removing" header="删除知识库" dialog-class-name="kb-delete-dialog" width="600px" :footer="false" :close-on-overlay-click="false" :close-on-esc-keydown="!busy" :close-btn="!busy" @close="close" @closed="removeClosing = false">
    <div class="management-delete-body">
      <p v-if="busy && !scope" role="status">正在读取删除范围…</p>
      <template v-if="scope"><p>将删除知识库 <strong>{{ scope.name }}</strong> 及其中的 <strong>{{ scope.document_count }} 份文档</strong>。</p><p>此知识库在实例内共享，删除影响所有使用者。删除后原文、分块草稿、图片和任务详情均不可访问，未完成的本地处理任务停止继续执行。</p>
      <p class="inline-note">原文件和解析产物保留在私有存储，当前没有恢复入口。已提交给 MinerU 的远端任务可能继续运行。</p>
      <label class="management-confirm"><input v-model="acknowledged" type="checkbox" :disabled="busy" />我已核对上述范围，确认删除共享知识库及其文档</label></template>
      <p v-if="error" class="form-validation" role="alert">{{ error }}</p>
    </div>
    <div class="modal-footer"><button v-if="!scope && !busy" class="text-button" @click="loadScope">重新读取范围</button><t-button variant="outline" :disabled="busy" @click="close">取消</t-button><t-button theme="danger" :loading="busy" :disabled="!scope || !acknowledged" @click="remove">确认删除知识库</t-button></div>
  </t-dialog>
</template>

<style>
.knowledge-management-actions { display: inline-flex; gap: 16px; flex-wrap: wrap; align-items: center; }
.text-button.management-danger { color: #b53535; }
.management-delete-body { line-height: 1.8; overflow-wrap: anywhere; }
.management-delete-body strong { color: #292f35; }
.management-confirm { display: flex; align-items: flex-start; gap: 8px; margin: 20px 0; cursor: pointer; }
.management-confirm input { margin-top: 7px; flex: 0 0 auto; accent-color: #b53535; }
</style>
