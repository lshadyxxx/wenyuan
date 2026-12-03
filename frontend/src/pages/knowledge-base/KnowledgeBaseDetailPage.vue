<script setup lang="ts">
import '../../styles/knowledge-workbench.css'
import { isAdmin } from '../../api/auth'
import { computed, defineComponent, h, nextTick, onBeforeUnmount, onMounted, ref, watch, type PropType } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import WorkspaceTopbar from '../../components/shared/WorkspaceTopbar.vue'
import KnowledgeWorkspaceShell from '../../components/knowledge-base/KnowledgeWorkspaceShell.vue'
import UploadDialog from '../../components/knowledge-base/UploadDialog.vue'
import DocumentList from '../../components/knowledge-base/DocumentList.vue'
import KnowledgeBaseManagement from '../../components/knowledge-base/KnowledgeBaseManagement.vue'
import ChunkSettings from '../../components/knowledge-base/ChunkSettings.vue'
import AppIcon from '../../components/shared/AppIcon.vue'
import { getKnowledgeBase, type KnowledgeBase } from '../../api/knowledgeBases'
import { formatDate } from '../../utils/datetime'
import { useServiceReadiness } from '../../composables/useServiceReadiness'

const UploadSessionDialog = defineComponent({
  name: 'UploadSessionDialog',
  props: {
    session: { type: Number, required: true },
    visible: { type: Boolean, required: true },
    knowledgeBase: { type: Object as PropType<KnowledgeBase | undefined>, default: undefined },
  },
  emits: {
    close: (_session: number) => true,
    uploaded: (_id: string, _count: number, _session: number) => true,
    closed: (_session: number) => true,
  },
  setup(props, { emit }) {
    return () => h(UploadDialog, {
      visible: props.visible,
      knowledgeBase: props.knowledgeBase,
      onClose: () => emit('close', props.session),
      onUploaded: (id: string, count: number) => emit('uploaded', id, count, props.session),
      onClosed: () => emit('closed', props.session),
    })
  },
})

const route = useRoute(), router = useRouter()
const { status, refreshStatus } = useServiceReadiness()
const selected = ref<KnowledgeBase | null>(null)
const loading = ref(true)
const pageError = ref(''), detailTab = ref('documents')
const showUpload = ref(false), uploadNotice = ref('')
const uploadClosing = ref(false), managementModal = ref(false), documentModal = ref(false)
const businessModalActive = computed(() => showUpload.value || uploadClosing.value || managementModal.value || documentModal.value)
const documentList = ref<InstanceType<typeof DocumentList>>()
const uploadSession = ref(0)
let uploadOpener: HTMLElement | undefined
let uploadPreOpenFocus: HTMLElement | undefined
let uploadOpenRoute = ''
let uploadClosePending = false
let uploadUserMoved = false
let uploadReleaseRestored = false
let uploadFocusListener: ((event: FocusEvent) => void) | undefined
let latestLoad = 0

function navigate(page: string) {
  void router.push(page === 'chat' || page === 'new-chat' ? '/chat' : page === 'models' ? '/services' : page === 'tasks' ? '/tasks' : '/')
}
function removeUploadFocusListener() {
  if (uploadFocusListener) document.removeEventListener('focusin', uploadFocusListener, true)
  uploadFocusListener = undefined
}
function resetUploadCloseTracking() {
  removeUploadFocusListener()
  uploadClosePending = false
  uploadUserMoved = false
  uploadReleaseRestored = false
}
function invalidateUploadSession() {
  uploadSession.value += 1
}
function discardUploadSession() {
  invalidateUploadSession()
  resetUploadCloseTracking()
  uploadClosing.value = false
  showUpload.value = false
  uploadOpener = undefined
  uploadPreOpenFocus = undefined
  uploadOpenRoute = ''
}
function isUploadSessionCurrent(session: number) {
  return session === uploadSession.value && route.fullPath === uploadOpenRoute
}
function openerFrom(source?: MouseEvent | HTMLElement) {
  if (source instanceof HTMLElement) return source
  if (source && source.currentTarget instanceof HTMLElement) return source.currentTarget
  return undefined
}
async function loadDetail() {
  const load = ++latestLoad
  const id = String(route.params.id || '')
  discardUploadSession()
  pageError.value = ''; selected.value = null; detailTab.value = 'documents'
  managementModal.value = false; documentModal.value = false
  loading.value = true
  try {
    const item = await getKnowledgeBase(id)
    if (load === latestLoad) selected.value = item
  } catch (error) {
    if (load === latestLoad) pageError.value = error instanceof Error ? error.message : '读取知识库失败，请重试。'
  } finally { if (load === latestLoad) loading.value = false }
}
function openUpload(source?: MouseEvent | HTMLElement) {
  if (showUpload.value) return
  resetUploadCloseTracking()
  uploadSession.value += 1
  uploadOpener = openerFrom(source)
  uploadPreOpenFocus = document.activeElement instanceof HTMLElement ? document.activeElement : undefined
  uploadOpenRoute = route.fullPath
  uploadClosing.value = false
  showUpload.value = true
}
function isVisibleFocusTarget(element: Element | null | undefined): element is HTMLElement {
  if (!element || !(element instanceof HTMLElement) || !element.isConnected) return false
  if (element.getClientRects().length === 0) return false
  if (getComputedStyle(element).visibility === 'hidden') return false
  if (element.matches(':disabled')) return false
  if (element.closest('[hidden], [inert], [aria-hidden="true"]')) return false
  return true
}
function restoreUploadFocus() {
  const active = document.activeElement
  const dialog = document.querySelector('.multi-format-upload-dialog')
  const residue = !active || active === document.body || active === document.documentElement ||
    (!!dialog && dialog.contains(active)) || active === uploadPreOpenFocus
  if (!residue) return
  const target = [
    uploadOpener,
    document.querySelector<HTMLElement>('.kb-detail-actions .t-button'),
    document.querySelector<HTMLElement>('.kb-doc-empty .t-button'),
    document.querySelector<HTMLElement>('.kb-back-link'),
  ].find(isVisibleFocusTarget)
  if (!target) return
  target.focus({ preventScroll: true })
  const rect = target.getBoundingClientRect()
  if (rect.bottom <= 0 || rect.top >= innerHeight || rect.right <= 0 || rect.left >= innerWidth) {
    target.scrollIntoView({ block: 'nearest', inline: 'nearest' })
  }
}
function beginUploadClose(session: number) {
  if (!isUploadSessionCurrent(session) || !showUpload.value) return
  uploadClosePending = true
  uploadUserMoved = false
  uploadReleaseRestored = false
  removeUploadFocusListener()
  uploadFocusListener = event => {
    if (!uploadClosePending) return
    const target = event.target
    if (!(target instanceof HTMLElement)) return
    if (target === document.body || target === document.documentElement) return
    const dialog = document.querySelector('.multi-format-upload-dialog')
    if (dialog?.contains(target)) return
    if (!uploadReleaseRestored && target === uploadPreOpenFocus) {
      uploadReleaseRestored = true
      return
    }
    uploadUserMoved = true
  }
  document.addEventListener('focusin', uploadFocusListener, true)
  uploadClosing.value = true
  showUpload.value = false
  void nextTick(() => {
    if (!uploadClosePending) return
    if (uploadPreOpenFocus && document.activeElement === uploadPreOpenFocus) uploadReleaseRestored = true
  })
}
function handleUploadClosed(session: number) {
  if (!isUploadSessionCurrent(session)) return
  const wasPending = uploadClosePending
  uploadClosePending = false
  removeUploadFocusListener()
  uploadClosing.value = false
  if (!wasPending) return
  if (uploadUserMoved) return
  restoreUploadFocus()
}
function closeUpload(session: number) {
  beginUploadClose(session)
}
async function uploaded(kbId: string, count: number, session: number) {
  if (!isUploadSessionCurrent(session)) return
  beginUploadClose(session)
  uploadNotice.value = `已接收 ${count} 份文件，原文与处理任务已保存。`
  if (String(route.params.id || '') === kbId) { detailTab.value = 'documents'; documentList.value?.refresh() }
  else await router.push(`/knowledge-bases/${kbId}`)
}
watch(() => route.params.id, () => { if (route.params.id) void loadDetail() }, { immediate: true })
onMounted(() => void refreshStatus())
watch(isAdmin, admin => { if (!admin) discardUploadSession() })
onBeforeUnmount(() => {
  invalidateUploadSession()
  resetUploadCloseTracking()
})
</script>

<template>
  <KnowledgeWorkspaceShell :business-modal-active="businessModalActive" :ui2="true" @navigate="navigate">
    <template #history>
      <div class="history-heading">最近对话</div>
      <button class="history-unavailable" @click="router.push('/chat')">查看已保存的对话</button>
    </template>
    <WorkspaceTopbar crumb="知识库" home-to="/" :status="status" :detail-name="selected?.name" />

    <p v-if="uploadNotice" class="kb-upload-notice" role="status">{{ uploadNotice }}<button type="button" class="kb-text-button" aria-label="关闭上传通知" @click="uploadNotice = ''">关闭</button></p>
    <main class="kb-page kb-detail-page">
      <button type="button" class="kb-back-link" @click="navigate('knowledge')"><AppIcon name="arrow" :size="15" />返回全部知识库</button>
      <div v-if="pageError" class="kb-alert" role="alert"><AppIcon name="warning" :size="18" /><span>{{ pageError }}</span><button type="button" class="kb-text-button" @click="loadDetail">重试</button></div>
      <section v-else-if="loading" class="kb-state kb-state-compact" role="status"><span class="kb-state-mark"><AppIcon name="book" :size="30" /></span><h2>正在加载知识库…</h2><p>正在读取共享工作空间中的资料与状态。</p></section>
      <template v-else-if="selected">
        <header class="kb-detail-head">
          <div class="kb-detail-title">
            <span class="kb-detail-icon"><AppIcon name="book" :size="28" /></span>
            <div class="kb-detail-copy">
              <p class="kb-eyebrow">KNOWLEDGE BASE</p>
              <h1>{{ selected.name }}</h1>
              <p class="kb-detail-desc">{{ selected.description || '暂无描述' }}</p>
            </div>
          </div>
          <div class="kb-detail-actions">
            <t-button v-if="isAdmin" size="large" @click="openUpload($event)"><template #icon><AppIcon name="upload" :size="17" /></template>上传文件</t-button>
            <button type="button" class="kb-button kb-button-primary" @click="router.push({ path: '/chat', query: { kb: selected.id } })">在此知识库提问<AppIcon name="arrow" :size="15" /></button>
          </div>
        </header>
        <div class="kb-detail-meta">
          <span class="kb-chip">文档知识库</span>
          <span>创建于 {{ formatDate(selected.created_at) }}</span>
          <span>实例内共享</span>
          <KnowledgeBaseManagement v-if="isAdmin" :key="selected.id" :knowledge-base="selected" @saved="selected = $event" @deleted="router.push('/')" @modal-active="managementModal = $event" />
        </div>
        <div class="kb-detail-nav">
          <div class="kb-tabs" aria-label="知识库详情">
            <button type="button" :class="{ active: detailTab === 'documents' }" :aria-pressed="detailTab === 'documents'" @click="detailTab = 'documents'">文档</button>
            <button v-if="isAdmin" type="button" :class="{ active: detailTab === 'settings' }" :aria-pressed="detailTab === 'settings'" @click="detailTab = 'settings'">处理默认配置</button>
            <button v-if="isAdmin" type="button" :class="{ active: detailTab === 'information' }" :aria-pressed="detailTab === 'information'" @click="detailTab = 'information'">基本信息</button>
          </div>
          <router-link v-if="isAdmin" class="kb-link-button" :to="`/knowledge-bases/${selected.id}/processing`"><AppIcon name="clock" :size="16" />文档处理<AppIcon name="arrow" :size="14" /></router-link>
        </div>
        <DocumentList v-if="detailTab === 'documents'" ref="documentList" :key="selected.id" :knowledge-base-id="selected.id" @upload="openUpload" @modal-active="documentModal = $event" />
        <ChunkSettings v-if="isAdmin" v-show="detailTab === 'settings'" :key="selected.id" :knowledge-base-id="selected.id" @saved="selected && (selected.config_version = $event)" />
        <dl v-if="detailTab === 'information'" class="kb-info-grid">
          <div><dt>知识库名称</dt><dd>{{ selected.name }}</dd></div>
          <div><dt>类型</dt><dd>文档知识库</dd></div>
          <div><dt>描述</dt><dd>{{ selected.description || '暂无描述' }}</dd></div>
          <div><dt>创建时间</dt><dd>{{ formatDate(selected.created_at) }}</dd></div>
          <div><dt>知识库 ID</dt><dd>{{ selected.id }}</dd></div>
        </dl>
      </template>
    </main>

    <UploadSessionDialog
      v-if="isAdmin"
      :key="uploadSession"
      :session="uploadSession"
      :visible="showUpload"
      :knowledge-base="selected || undefined"
      @close="closeUpload"
      @uploaded="uploaded"
      @closed="handleUploadClosed"
    />
  </KnowledgeWorkspaceShell>
</template>
