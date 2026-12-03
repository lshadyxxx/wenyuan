<script setup lang="ts">
import '../../styles/import-workbench.css'
import { computed, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import WorkspaceTopbar from '../../components/shared/WorkspaceTopbar.vue'
import WorkspaceShell from '../../components/shared/WorkspaceShell.vue'
import ProcessingTasks from '../../components/tasks/ProcessingTasks.vue'
import UploadDialog from '../../components/knowledge-base/UploadDialog.vue'
import { useServiceReadiness } from '../../composables/useServiceReadiness'
import { getKnowledgeBase, type KnowledgeBase } from '../../api/knowledgeBases'
import AppIcon from '../../components/shared/AppIcon.vue'

const route = useRoute(), router = useRouter()
const { status, refreshStatus } = useServiceReadiness()
const showUpload = ref(false), uploadNotice = ref('')
const taskList = ref<InstanceType<typeof ProcessingTasks>>()
const knowledgeBaseId = computed(() => typeof route.params.id === 'string' ? route.params.id : '')
const selected = ref<KnowledgeBase>(), loading = ref(false), pageError = ref('')
const backTo = computed(() => knowledgeBaseId.value && !pageError.value ? `/knowledge-bases/${knowledgeBaseId.value}` : '/')
let request = 0
async function loadScope() {
  const version = ++request
  selected.value = undefined; pageError.value = ''; showUpload.value = false; loading.value = !!knowledgeBaseId.value
  if (!knowledgeBaseId.value) return
  try {
    const result = await getKnowledgeBase(knowledgeBaseId.value)
    if (version === request) selected.value = result
  } catch (cause) {
    if (version === request) pageError.value = cause instanceof Error ? cause.message : '无法读取此知识库，请返回知识库列表重试。'
  } finally { if (version === request) loading.value = false }
}

function navigate(page: string) {
  void router.push(page === 'chat' || page === 'new-chat' ? '/chat' : page === 'models' ? '/services' : '/')
}
async function uploaded(kbId: string, count: number) {
  showUpload.value = false; uploadNotice.value = `已接收 ${count} 份文件，可在下方查看解析进度。`
  if (knowledgeBaseId.value && knowledgeBaseId.value !== kbId) await router.push(`/knowledge-bases/${kbId}/processing`)
  else taskList.value?.refresh()
}
watch(knowledgeBaseId, () => { uploadNotice.value = ''; void loadScope() }, { immediate: true })
onMounted(() => void refreshStatus())
</script>

<template>
  <WorkspaceShell page="knowledge" live ui2 @navigate="navigate">
    <template #history>
      <div class="history-heading">最近对话</div>
      <button class="history-unavailable" @click="router.push('/chat')">查看已保存的对话</button>
    </template>
    <WorkspaceTopbar crumb="知识库" home-to="/" :status="status" :detail-name="selected?.name" :detail-to="selected ? backTo : undefined" current-name="文档处理" />

    <p v-if="uploadNotice" class="upload-success-notice" role="status">{{ uploadNotice }}<button class="text-button" aria-label="关闭上传通知" @click="uploadNotice = ''">关闭</button></p>
    <main class="page tasks-page document-processing-page import-workbench">
      <nav class="processing-wayfinding" aria-label="处理记录范围导航"><router-link class="back-link" :to="backTo"><AppIcon name="arrow" :size="15" />{{ knowledgeBaseId && !pageError ? '返回知识库文档' : '返回全部知识库' }}</router-link><router-link v-if="knowledgeBaseId" class="text-button" to="/knowledge-bases/processing">查看全部知识库的处理记录</router-link></nav>
      <p v-if="loading" class="empty-state" role="status">正在读取知识库…</p>
      <div v-else-if="pageError" class="live-error" role="alert"><span>{{ pageError }} 当前页面不会提供全局上传入口。</span><button class="text-button" @click="loadScope">重试</button></div>
      <ProcessingTasks v-else :key="knowledgeBaseId" ref="taskList" :knowledge-base-id="knowledgeBaseId" :knowledge-base-name="selected?.name" @upload="showUpload = true" @open-knowledge-base="router.push(`/knowledge-bases/${$event}`)" />
    </main>

    <UploadDialog :visible="showUpload" :knowledge-base="selected" appearance="processing" @close="showUpload = false" @uploaded="uploaded" />
  </WorkspaceShell>
</template>
