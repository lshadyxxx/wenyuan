<script setup lang="ts">
import '../../styles/knowledge-workbench.css'
import { isAdmin } from '../../api/auth'
import { computed, nextTick, onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import WorkspaceTopbar from '../../components/shared/WorkspaceTopbar.vue'
import KnowledgeWorkspaceShell from '../../components/knowledge-base/KnowledgeWorkspaceShell.vue'
import ChunkConfigFields from '../../components/knowledge-base/ChunkConfigFields.vue'
import AppIcon from '../../components/shared/AppIcon.vue'
import { getChunkCapabilities, type ChunkCapabilities, type ChunkOverrides } from '../../api/chunking'
import { ApiError } from '../../api/client'
import { createKnowledgeBase, listKnowledgeBases, getKnowledgeOverview, type KnowledgeOverview, type KnowledgeBase } from '../../api/knowledgeBases'
import { formatDate } from '../../utils/datetime'
import { useServiceReadiness } from '../../composables/useServiceReadiness'

const router = useRouter()
const { status, refreshStatus } = useServiceReadiness()
const knowledgeBases = ref<KnowledgeBase[]>([])
const loading = ref(true), loadedList = ref(false)
const pageError = ref(''), search = ref(''), view = ref<'list' | 'cards'>('list')
const showCreate = ref(false), submitting = ref(false), formError = ref(''), createTab = ref('basic')
const createClosing = ref(false)
const businessModalActive = computed(() => showCreate.value || createClosing.value)
const nameInput = ref<HTMLInputElement>()
const form = ref({ name: '', description: '' })
const createConfigEpoch = ref(0)
const createOverrides = ref<ChunkOverrides>({}), createConfigValid = ref(true), chunkCapabilities = ref<ChunkCapabilities>()
const createConfigError = ref(''), loadingCreateConfig = ref(false)
const nameLength = computed(() => Array.from(form.value.name.trim()).length)
const descriptionLength = computed(() => Array.from(form.value.description).length)
const canCreate = computed(() => nameLength.value > 0 && nameLength.value <= 100 && descriptionLength.value <= 2000)
const filteredKbs = computed(() => {
  const query = search.value.trim().toLocaleLowerCase()
  return knowledgeBases.value.filter(item => (item.name + ' ' + item.description).toLocaleLowerCase().includes(query))
})
const searchActive = computed(() => search.value.trim().length > 0)
const cardsView = computed(() => view.value === 'cards')
const listCount = computed(() => loadedList.value && !pageError.value ? knowledgeBases.value.length : '—')
const listCountReady = computed(() => loadedList.value && !pageError.value)
const overview = ref<KnowledgeOverview>()
const overviewLoading = ref(true), overviewError = ref('')
let latestOverviewLoad = 0

function overviewValue(key: keyof KnowledgeOverview) {
  if (overviewLoading.value) return '—'
  if (overviewError.value || !overview.value) return '读取失败'
  return overview.value[key].toLocaleString('zh-CN')
}
function overviewHasValue(key: keyof KnowledgeOverview) {
  return !overviewLoading.value && !overviewError.value && !!overview.value && key in overview.value
}
async function loadOverview() {
  const load = ++latestOverviewLoad
  overviewLoading.value = true; overviewError.value = ''
  try {
    const result = await getKnowledgeOverview()
    if (load === latestOverviewLoad) overview.value = result
  } catch (error) {
    if (load === latestOverviewLoad) {
      overview.value = undefined
      overviewError.value = error instanceof Error ? error.message : '读取概览统计失败，请重试。'
    }
  } finally { if (load === latestOverviewLoad) overviewLoading.value = false }
}
async function refreshKnowledge() { await Promise.all([loadList(), loadOverview()]) }
let latestLoad = 0

function navigate(page: string) {
  void router.push(page === 'chat' || page === 'new-chat' ? '/chat' : page === 'models' ? '/services' : page === 'tasks' ? '/tasks' : '/')
}
async function loadList() {
  const load = ++latestLoad
  pageError.value = ''
  loading.value = true
  try {
    const items = await listKnowledgeBases()
    if (load === latestLoad) { knowledgeBases.value = items; loadedList.value = true }
  } catch (error) {
    if (load === latestLoad) pageError.value = error instanceof Error ? error.message : '读取知识库失败，请重试。'
  } finally { if (load === latestLoad) loading.value = false }
}
function selectView(next: 'list' | 'cards') {
  view.value = next
}
async function beginCreate() {
  if (!isAdmin.value) return
  form.value = { name: '', description: '' }; formError.value = ''; createTab.value = 'basic'; createClosing.value = false; showCreate.value = true
  createConfigEpoch.value++; createOverrides.value = {}; createConfigValid.value = true
  void loadCreateCapabilities()
  await nextTick(); nameInput.value?.focus()
}
async function loadCreateCapabilities() {
  loadingCreateConfig.value = true; createConfigError.value = ''
  try { chunkCapabilities.value = await getChunkCapabilities() }
  catch (error) { createConfigError.value = error instanceof Error ? error.message : '无法读取分块默认配置，请重试。' }
  finally { loadingCreateConfig.value = false }
}
function cancelCreate() {
  if (submitting.value) return
  createClosing.value = true
  showCreate.value = false; formError.value = ''; form.value = { name: '', description: '' }
}
function onCreateClosed() { createClosing.value = false }
async function submitCreate() {
  if (!canCreate.value || !createConfigValid.value || !chunkCapabilities.value || submitting.value) return
  submitting.value = true; formError.value = ''
  try {
    const created = await createKnowledgeBase({ name: form.value.name.trim(), description: form.value.description, processing_defaults: createOverrides.value })
    createClosing.value = true
    showCreate.value = false; form.value = { name: '', description: '' }
    await router.push(`/knowledge-bases/${created.id}`)
  } catch (error) {
    createTab.value = 'basic'
    formError.value = error instanceof ApiError && error.status === 409 ? '该工作空间已有同名知识库，请修改名称后重试。'
      : error instanceof Error ? error.message : '创建失败，请检查输入后重试。'
  } finally { submitting.value = false }
}
onMounted(() => { void refreshKnowledge(); void refreshStatus() })
</script>

<template>
  <KnowledgeWorkspaceShell :business-modal-active="businessModalActive" :ui2="true" @navigate="navigate">
    <template #history>
      <div class="history-heading">最近对话</div>
      <button class="history-unavailable" @click="router.push('/chat')">查看已保存的对话</button>
    </template>
    <WorkspaceTopbar crumb="知识库" home-to="/" :status="status" />

    <main class="kb-page kb-home-page">
      <header class="kb-page-head">
        <div class="kb-page-head-copy">
          <p class="kb-eyebrow">KNOWLEDGE WORKBENCH</p>
          <h1>知识库工作台</h1>
          <p class="kb-lead">{{ isAdmin ? '浏览共享资料，维护知识库，并从选定资料开始问答。' : '浏览共享资料，并从选定资料开始问答。' }}</p>
        </div>
        <div class="kb-head-actions">
          <t-button v-if="isAdmin" size="large" @click="beginCreate"><template #icon><AppIcon name="plus" :size="18" /></template>创建知识库</t-button>
          <router-link class="kb-button kb-button-primary" to="/chat"><AppIcon name="spark" :size="18" />开始问答</router-link>
        </div>
      </header>

      <section class="kb-overview" :class="{ 'kb-overview-member': !isAdmin }" aria-label="知识库概览">
        <article class="kb-stat">
          <span class="kb-stat-icon kb-stat-icon-green"><AppIcon name="book" :size="20" /></span>
          <span class="kb-stat-copy"><small>知识库</small><strong>{{ listCount }}<em v-if="listCountReady"> 个知识库</em></strong></span>
        </article>
        <article class="kb-stat">
          <span class="kb-stat-icon kb-stat-icon-blue"><AppIcon name="file" :size="20" /></span>
          <span class="kb-stat-copy"><small>已收集文档</small><strong>{{ overviewValue('document_count') }}<em v-if="overviewHasValue('document_count')"> 份文档</em></strong></span>
        </article>
        <article class="kb-stat">
          <span class="kb-stat-icon kb-stat-icon-green"><AppIcon name="check" :size="20" /></span>
          <span class="kb-stat-copy"><small>可检索分块</small><strong>{{ overviewValue('searchable_chunk_count') }}<em v-if="overviewHasValue('searchable_chunk_count')"> 个分块</em></strong><span class="kb-stat-note">已启用且索引就绪</span></span>
        </article>
        <article v-if="isAdmin" class="kb-stat">
          <span class="kb-stat-icon kb-stat-icon-warning"><AppIcon name="clock" :size="20" /></span>
          <span class="kb-stat-copy"><small>待人工确认</small><strong>{{ overviewValue('pending_review_count') }}<em v-if="overviewHasValue('pending_review_count')"> 个分块</em></strong></span>
        </article>
      </section>
      <p v-if="overviewError" class="kb-alert" role="alert"><AppIcon name="warning" :size="18" /><span>概览统计读取失败：{{ overviewError }}</span><button type="button" class="kb-text-button" @click="loadOverview">重试统计</button></p>

      <div class="kb-toolbar">
        <div class="kb-toolbar-scope">
          <span class="kb-toolbar-title">全部知识库 <b>{{ listCount }}</b></span>
          <span class="kb-toolbar-shared">实例内共享</span>
          <span v-if="searchActive" class="kb-search-count" role="status">找到 {{ filteredKbs.length }} 个知识库</span>
        </div>
        <div class="kb-toolbar-actions">
          <router-link v-if="isAdmin" class="kb-link-button" to="/knowledge-bases/processing"><AppIcon name="clock" :size="16" />文档处理</router-link>
          <label class="kb-search">
            <AppIcon name="search" :size="17" />
            <span class="kb-visually-hidden">搜索知识库</span>
            <input v-model="search" aria-label="搜索知识库" placeholder="搜索知识库" autocomplete="off" />
          </label>
          <div class="kb-view-toggle" role="group" aria-label="知识库视图">
            <button type="button" :class="{ active: view === 'list' }" :aria-pressed="view === 'list'" aria-label="列表视图" @click="selectView('list')"><AppIcon name="list" :size="17" />列表</button>
            <button type="button" :class="{ active: view === 'cards' }" :aria-pressed="view === 'cards'" aria-label="卡片视图" @click="selectView('cards')"><AppIcon name="grid" :size="17" />卡片</button>
          </div>
          <button type="button" class="kb-icon-button" aria-label="刷新知识库" title="刷新知识库" :disabled="loading || overviewLoading" @click="refreshKnowledge"><AppIcon name="refresh" :size="17" /></button>
        </div>
      </div>

      <p v-if="pageError" class="kb-alert" role="alert"><AppIcon name="warning" :size="18" /><span>{{ pageError }}</span><button type="button" class="kb-text-button" @click="loadList">重试</button></p>
      <section v-else-if="!loadedList" class="kb-state" role="status"><span class="kb-state-mark"><AppIcon name="book" :size="32" /></span><h2>正在加载知识库…</h2><p>正在读取共享工作空间中的知识库与概览统计。</p></section>
      <section v-else-if="!knowledgeBases.length" class="kb-state">
        <span class="kb-state-mark"><AppIcon name="book" :size="38" /></span>
        <h2>还没有知识库</h2>
        <p v-if="isAdmin">创建第一个知识库，按业务场景整理团队资料。</p>
        <p v-else>管理员创建并发布知识库后，你可在这里查看资料并提问。</p>
        <div class="kb-state-actions">
          <t-button v-if="isAdmin" @click="beginCreate">创建第一个知识库</t-button>
          <router-link class="kb-button kb-button-primary" to="/chat">开始问答</router-link>
        </div>
      </section>
      <section v-else-if="searchActive && !filteredKbs.length" class="kb-state">
        <span class="kb-state-mark"><AppIcon name="search" :size="34" /></span>
        <h2>没有找到相关知识库</h2>
        <p>搜索范围是知识库名称与描述，不包含资料正文。</p>
        <button type="button" class="kb-text-button" @click="search = ''">清除搜索</button>
      </section>
      <section v-else class="kb-list" :class="cardsView ? 'kb-list-cards' : 'kb-list-rows'" :aria-busy="loading" aria-label="知识库列表">
        <router-link v-for="item in filteredKbs" :key="item.id" class="kb-item" :to="`/knowledge-bases/${item.id}`">
          <span class="kb-item-icon"><AppIcon name="book" :size="24" /></span>
          <span class="kb-item-copy"><strong>{{ item.name }}</strong><span class="kb-item-desc">{{ item.description || '暂无描述' }}</span></span>
          <span class="kb-item-type">文档知识库</span>
          <span class="kb-item-date">创建于 {{ formatDate(item.created_at) }}</span>
          <span class="kb-item-open" aria-hidden="true">打开<AppIcon name="arrow" :size="15" /></span>
        </router-link>
        <button v-if="isAdmin && !searchActive" type="button" class="kb-create-card" @click="beginCreate">
          <span class="kb-create-mark"><AppIcon name="plus" :size="24" /></span>
          <strong>创建新的知识库</strong>
          <small>按业务场景整理团队知识</small>
        </button>
      </section>
      <p v-if="loading && loadedList" class="kb-visually-hidden" role="status">正在刷新知识库列表…</p>
      <p class="kb-footnote">知识库全员共享 · 聊天和附件仅本人可见</p>
    </main>

    <t-dialog v-if="isAdmin" :visible="showCreate" header="创建知识库" dialog-class-name="kb-create-dialog-av2" width="min(790px, calc(100vw - 24px))" :footer="false" :close-on-overlay-click="false" :close-on-esc-keydown="!submitting" :close-btn="!submitting" @close="cancelCreate" @closed="onCreateClosed">
      <form class="live-create-form" @submit.prevent="submitCreate">
        <p class="modal-intro">为一个业务场景建立共同的知识空间。</p>
        <div class="modal-tabs" aria-label="创建知识库设置"><button v-for="item in [{ id: 'basic', name: '基本信息' }, { id: 'chunk', name: '分块配置' }, { id: 'resources', name: '模型与扩展' }]" :key="item.id" type="button" :class="{ active: createTab === item.id }" :aria-pressed="createTab === item.id" @click="createTab = item.id">{{ item.name }}</button></div>
        <div v-show="createTab === 'basic'" class="modal-body">
          <div class="field"><label for="kb-name">知识库名称 <em>*</em><small>{{ nameLength }}/100</small></label><input id="kb-name" ref="nameInput" v-model="form.name" required autocomplete="off" placeholder="例如：独立站运营知识库" :disabled="submitting" :aria-invalid="nameLength > 100" aria-describedby="name-hint" /><small id="name-hint" :class="{ 'form-validation': nameLength > 100 }">名称去除首尾空白后为 1–100 个字符，同一工作空间内不可重名。</small></div>
          <div class="field"><label for="kb-description">描述<small>{{ descriptionLength }}/2000 · 可选</small></label><textarea id="kb-description" v-model="form.description" rows="3" placeholder="这里会收集哪些资料，为团队解决什么问题？" :disabled="submitting" :aria-invalid="descriptionLength > 2000" aria-describedby="description-hint" /><small id="description-hint" :class="{ 'form-validation': descriptionLength > 2000 }">最多 2000 个字符。</small></div>
          <div class="type-card"><AppIcon name="book" :size="22" /><span><strong>文档知识库</strong><small>上传文档 → 人工确认 → 索引 → 问答</small></span><AppIcon name="check" :size="18" /></div><p class="field-hint">当前仅创建文档知识库；标签、FAQ 与 Wiki 在后续批次开放。</p>
        </div>
        <div v-show="createTab === 'chunk'" class="modal-body"><p v-if="loadingCreateConfig" role="status">正在读取系统默认配置…</p><div v-else-if="createConfigError" class="live-error" role="alert"><span>{{ createConfigError }}</span><button type="button" class="text-button" @click="loadCreateCapabilities">重试</button></div><ChunkConfigFields v-else-if="chunkCapabilities" :key="createConfigEpoch" v-model="createOverrides" :defaults="chunkCapabilities.system_defaults" prefix="kb-create" :disabled="submitting" @validity="createConfigValid = $event" /><p class="field-hint">创建后可在“处理默认配置”中用样本文本预览效果。</p></div>
        <div v-show="createTab === 'resources'" class="modal-body"><div class="info-box">模型由后端部署配置统一管理，创建知识库时无需选择模型。实际可用状态请查看“模型与服务状态”。</div><div class="reserved-capabilities"><div v-for="item in [{name: 'PDF 解析与分块审核', status: '已接入'}, {name: 'Embedding 与 Milvus 索引', status: '已接入 · 按服务配置启用'}, {name: '单知识库问答与证据引用', status: '已接入 · 按服务配置启用'}, {name: '多模态、摘要、FAQ / Wiki / 图谱 / ASR', status: '后续批次 · 未开放'}]" :key="item.name"><span>{{ item.name }}</span><span class="outline-badge">{{ item.status }}</span></div></div></div>
        <p v-if="!createConfigValid" class="config-validation" role="alert">分块参数无效，请切换到“分块配置”检查。</p><p v-if="createConfigError && createTab !== 'chunk'" class="config-validation" role="alert">无法读取分块默认值，请切换到“分块配置”重试。</p>
        <p v-if="formError" class="live-error form-error" role="alert">{{ formError }}</p>
        <footer class="modal-footer"><span>共享工作空间 · 仅管理员维护</span><t-button type="button" variant="outline" theme="default" :disabled="submitting" @click="cancelCreate">取消</t-button><t-button type="submit" :disabled="!canCreate || !createConfigValid || !chunkCapabilities || submitting" :loading="submitting">创建知识库</t-button></footer>
      </form>
    </t-dialog>
  </KnowledgeWorkspaceShell>
</template>
