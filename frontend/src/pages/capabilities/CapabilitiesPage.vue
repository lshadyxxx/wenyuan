<script setup lang="ts">
import CapabilityDetail from './CapabilityDetail.vue'
import CapabilitySwitch from './CapabilitySwitch.vue'
import McpServiceDirectory from './McpServiceDirectory.vue'
import { nextTick, onBeforeUnmount, onMounted, ref, computed, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import TraceRuns from '../../components/telemetry/TraceRuns.vue'
import UsageQuota from '../../components/telemetry/UsageQuota.vue'
import { unreadAlerts } from '../../api/telemetry'
import { DEFAULT_FILTER, periodRange, type TraceFilter } from '../../utils/telemetry'
import WorkbenchFrame from '../../components/shared/WorkbenchFrame.vue'
import { vTabMotion } from '../../composables/useWorkbenchMotion'
import ModalSurface from '../../components/shared/ModalSurface.vue'
import AppIcon from '../../components/shared/AppIcon.vue'
import { listCapabilities, scanCapabilities, setCapabilityEnabled, testCapability, type CapabilityEntry, type CapabilityTestResult, type McpServer } from '../../api/capabilities'

const router = useRouter()
const route = useRoute()

// Tabs: the existing capability list, run traces and usage quota; ?tab= keeps the choice.
type CenterTab = 'capabilities' | 'trace' | 'quota'
const TABS: CenterTab[] = ['capabilities', 'trace', 'quota']
const TAB_LABELS: Record<CenterTab, string> = { capabilities: '能力', trace: '链路追踪', quota: '用量额度' }
const parseTab = (value: unknown): CenterTab => TABS.includes(value as CenterTab) ? value as CenterTab : 'capabilities'
const tab = ref<CenterTab>(parseTab(route.query.tab))
const tabButtons = ref<Partial<Record<CenterTab, HTMLButtonElement>>>({})
const traceFilter = ref<TraceFilter>({ ...DEFAULT_FILTER })
const detailId = ref('')
let detailOpener: HTMLElement | null = null
watch(detailId, id => {
  if (id) detailOpener = document.activeElement as HTMLElement | null
  else void nextTick(() => {
    const target = detailOpener?.isConnected ? detailOpener : heading.value
    target?.focus({ preventScroll: true })
    detailOpener = null
  })
})
const items = ref<CapabilityEntry[]>([])
const servers = ref<McpServer[]>([])
const disableTarget = ref<CapabilityEntry>()
const togglePendingId = ref('')
const toggleError = ref('')
const toggleFeedback = ref<{ id: string; text: string; error?: boolean } | null>(null)
const toggleConfirm = ref<HTMLButtonElement>()
let toggleOpener: HTMLElement | null = null
const loading = ref(true)
const busy = ref('')
const error = ref('')
const errorKind = ref<'load' | 'scan' | 'test' | ''>('')
const notice = ref('')
const result = ref<{ entry: CapabilityEntry; value: CapabilityTestResult }>()
const heading = ref<HTMLElement>()
const scanButton = ref<{ $el?: unknown } | null>(null)
let opener: HTMLElement | null = null
let disposed = false
let testSeq = 0

const skills = computed(() => items.value.filter(item => item.source === 'skill'))
const builtins = computed(() => items.value.filter(item => item.source === 'builtin'))
const mcpTools = computed(() => items.value.filter(item => item.source === 'mcp'))
const affectedSkills = computed(() => disableTarget.value?.source === 'mcp' ? items.value.filter(item =>
  item.source === 'skill' && item.required_tools?.includes(disableTarget.value!.name)) : [])
const sourceLabels: Record<string, string> = { mcp: 'MCP 工具', skill: 'Skill 能力', builtin: '内置工具' }
const kindLabels: Record<string, string> = { erp: 'ERP 结果', calc: '计算结果', kb: '知识检索', capability_gap: '工具不可用', error: '执行异常' }
const kindClasses: Record<string, string> = { erp: 'good', calc: 'good', kb: 'good', capability_gap: 'warning', error: 'danger' }

function sourceOf(entry: CapabilityEntry) { return sourceLabels[entry.source] || entry.source }
function entryStatusLabel(entry: CapabilityEntry) { return !entry.enabled ? '已禁用' : entry.status === 'registered' ? '已注册' : entry.status }
function labelOf(value: CapabilityTestResult) { return kindLabels[value.result_kind] || value.result_kind }
function kindClass(value: CapabilityTestResult) { return kindClasses[value.result_kind] || 'neutral' }
function payloadOf(value: CapabilityTestResult): string {
  if (value.content?.error) return JSON.stringify(value.content.error, null, 2)
  const payload = value.content?.payload
  if (payload !== undefined && payload !== null && payload !== '') {
    return typeof payload === 'string' ? payload : JSON.stringify(payload, null, 2)
  }
  if (value.result_kind === 'error' && value.content && typeof value.content === 'object') {
    const detail = { ...value.content } as Record<string, unknown>
    delete detail.label
    return Object.keys(detail).length ? JSON.stringify(detail, null, 2) : ''
  }
  return ''
}
function messageOf(cause: unknown, fallback: string) { return cause instanceof Error && cause.message ? cause.message : fallback }
function kindNote(value: CapabilityTestResult) {
  const failure = value.content?.error as Record<string, unknown> | undefined
  if (typeof failure?.message === 'string') return [failure.message, failure.detail,
    typeof failure.attempts === 'number' ? `已尝试 ${failure.attempts} 次。` : '', failure.suggestion].filter(Boolean).join(' ')
  if (value.content?.data_label === 'demo') return '该载荷为固定模拟数据，不代表任何真实订单、库存或业务结果。'
  if (value.result_kind === 'capability_gap') return '当前能力存在缺口，没有返回可执行的业务结果。'
  if (value.result_kind === 'error') return '执行返回异常，未产生业务结果；请根据错误信息重试或联系管理员。'
  return '接口返回了未识别的结果类型，按原值展示，不推断为成功。'
}

async function load() {
  const showLoading = items.value.length === 0
  if (showLoading) loading.value = true
  error.value = ''; errorKind.value = ''
  try {
    const page = await listCapabilities()
    if (disposed) return
    items.value = page.items
    servers.value = page.servers || []
  } catch (cause) {
    if (!disposed) { error.value = messageOf(cause, '读取能力列表失败。'); errorKind.value = 'load' }
  } finally {
    if (showLoading && !disposed) loading.value = false
  }
}

async function scan() {
  if (busy.value || loading.value) return
  toggleFeedback.value = null
  busy.value = 'scan'; error.value = ''; errorKind.value = ''; notice.value = ''
  try {
    const page = await scanCapabilities()
    if (disposed) return
    const scanned = page.scanned
    try {
      const list = await listCapabilities()
      if (disposed) return
      items.value = list.items
      servers.value = list.servers || []
      notice.value = scanned > 0
        ? `扫描完成。新增 ${page.added}，更新 ${page.updated}，缺失 ${page.missing}，无效 ${page.invalid}，不可用 ${page.unavailable}。`
        : `扫描完成：未发现新的或变更的能力，当前列表 ${items.value.length} 项。`
    } catch (cause) {
      if (!disposed) { error.value = messageOf(cause, '扫描已完成，但刷新能力列表失败。'); errorKind.value = 'load' }
    }
  } catch (cause) {
    if (!disposed) { error.value = messageOf(cause, '重新扫描失败。'); errorKind.value = 'scan' }
  } finally {
    if (!disposed) busy.value = ''
  }
}

function requestToggle(entry: CapabilityEntry) {
  if (busy.value) return
  toggleError.value = ''
  toggleFeedback.value = null
  if (entry.enabled) {
    toggleOpener = document.activeElement instanceof HTMLElement ? document.activeElement : null
    disableTarget.value = entry
  }
  else void updateEnabled(entry, true)
}

async function closeToggle() {
  const target = toggleOpener
  toggleOpener = null
  disableTarget.value = undefined
  toggleError.value = ''
  await nextTick()
  if (target?.isConnected && target.getClientRects().length) focusWithVisibility(target)
  else focusFallback()
}

async function updateEnabled(entry: CapabilityEntry, enabled: boolean) {
  if (busy.value) return
  const target = document.activeElement instanceof HTMLButtonElement ? document.activeElement : null
  togglePendingId.value = entry.id
  busy.value = 'toggle'
  toggleError.value = ''
  let saved = false
  try {
    const result = await setCapabilityEnabled(entry.id, enabled)
    if (disposed) return
    saved = true
    items.value = items.value.map(item => item.id === entry.id
      ? { ...item, enabled: result.enabled, executable: result.enabled && item.executable } : item)
    await load()
    if (disposed) return
    const current = items.value.find(item => item.id === entry.id)
    const reason = enabled && !error.value && !current?.executable
      ? current?.source === 'mcp' && current.status !== 'registered' ? '来源仍不可用' : current?.unavailable_reason : ''
    toggleFeedback.value = { id: entry.id, text: `${entry.display_name}已${enabled ? '启用' : '禁用'}${reason ? `，${reason}` : ''}。` }
  } catch (cause) {
    if (disposed) return
    const message = messageOf(cause, '更新失败，请重试。')
    if (disableTarget.value) toggleError.value = message
    else toggleFeedback.value = { id: entry.id, text: message, error: true }
  } finally {
    if (!disposed) {
      busy.value = ''
      togglePendingId.value = ''
      if (saved && disableTarget.value) await closeToggle()
      else {
        await nextTick()
        if (disableTarget.value) toggleConfirm.value?.focus()
        else if (target?.isConnected) focusWithVisibility(target)
        else focusFallback()
      }
    }
  }
}

async function test(entry: CapabilityEntry) {
  if (busy.value || loading.value) return
  const seq = ++testSeq
  const target = document.activeElement instanceof HTMLElement ? document.activeElement : null
  busy.value = entry.id; error.value = ''; errorKind.value = ''; notice.value = ''
  try {
    const value = await testCapability(entry.id, {})
    if (disposed || seq !== testSeq) return
    opener = target
    result.value = { entry, value }
  } catch (cause) {
    if (!disposed && seq === testSeq) { error.value = messageOf(cause, '测试执行失败。'); errorKind.value = 'test' }
  } finally {
    if (!disposed && seq === testSeq) busy.value = ''
  }
}

function focusWithVisibility(target: HTMLElement) {
  const rect = target.getBoundingClientRect()
  const outsideViewport = rect.top < 0 || rect.left < 0 || rect.bottom > window.innerHeight || rect.right > window.innerWidth
  if (outsideViewport) target.scrollIntoView({ block: 'nearest', inline: 'nearest' })
  target.focus({ preventScroll: true })
}

function focusFallback() {
  const element = scanButton.value?.$el
  if (element instanceof HTMLElement && element.isConnected && element.getClientRects().length > 0) {
    focusWithVisibility(element)
    return
  }
  if (heading.value?.isConnected && heading.value.getClientRects().length > 0) focusWithVisibility(heading.value)
}

function closeResult() {
  const target = opener
  opener = null
  result.value = undefined
  void nextTick(() => {
    if (disposed) return
    // ModalSurface releases the body scroll lock during the unmount above, so
    // the restored layout is measurable here; reveal only when the chosen
    // target is outside the viewport, then focus without a second jump.
    if (target && target.isConnected && !target.matches(':disabled') && target.getClientRects().length > 0) {
      focusWithVisibility(target)
      return
    }
    focusFallback()
  })
}

function retry() {
  if (errorKind.value === 'scan') void scan()
  else void load()
}

function changeTab(value: CenterTab, focus = false) {
  tab.value = value
  void router.replace({ query: { ...route.query, tab: value === 'capabilities' ? undefined : value } })
  if (focus) void nextTick(() => tabButtons.value[value]?.focus())
}
function onTabKeydown(event: KeyboardEvent, current: CenterTab) {
  if (event.altKey || event.ctrlKey || event.metaKey) return
  const index = TABS.indexOf(current)
  const next = event.key === 'ArrowRight' ? TABS[(index + 1) % TABS.length]
    : event.key === 'ArrowLeft' ? TABS[(index - 1 + TABS.length) % TABS.length]
    : event.key === 'Home' ? TABS[0] : event.key === 'End' ? TABS[TABS.length - 1] : null
  if (!next) return
  event.preventDefault()
  changeTab(next, true)
}
function viewRuns(target: { account?: string; period?: 'day' | 'month'; missing?: boolean }) {
  traceFilter.value = { ...DEFAULT_FILTER, range: periodRange(target.period || 'day'), account: target.account || '', missing: !!target.missing }
  changeTab('trace', true)
}
watch(() => route.query.tab, value => { tab.value = parseTab(value) })

const traceOpen = ref(false)

onMounted(() => void load())
onBeforeUnmount(() => {
  disposed = true
  testSeq++
  result.value = undefined
  opener = null
})
</script>

<template>
  <WorkbenchFrame page="capabilities" :business-modal-active="!!(detailId || disableTarget || result || traceOpen)">
    <main class="page capability-center">
      <header class="sc-page-head wb-head">
        <div class="sc-page-head-copy">
          <p class="sc-eyebrow wb-eyebrow">CAPABILITY CENTER</p>
          <h1 ref="heading" tabindex="-1">能力中心</h1>
          <p class="sc-lead wb-lead">管理工具与授权，查看运行记录和用量额度。</p>
        </div>
        <div class="scan-slot"><t-button v-if="tab === 'capabilities'" ref="scanButton" class="sc-action sc-primary" :loading="busy === 'scan'" :disabled="loading || !!busy" @click="scan">
          <template #icon><AppIcon name="refresh" :size="16" /></template>{{ busy === 'scan' ? '扫描中…' : '重新扫描来源' }}
        </t-button></div>
      </header>

      <div v-tab-motion="tab" class="tm-tabs wb-tabs" role="tablist" aria-label="能力中心分区">
        <button v-for="name in TABS" :id="`cap-tab-${name}`" :key="name" :ref="element => { if (element) tabButtons[name] = element as HTMLButtonElement }"
          type="button" role="tab" :aria-selected="tab === name" :aria-controls="`cap-panel-${name}`" :tabindex="tab === name ? 0 : -1"
          @click="changeTab(name)" @keydown="onTabKeydown($event, name)">{{ TAB_LABELS[name] }}<template v-if="name === 'quota' && unreadAlerts"><span
            class="tm-badge" aria-hidden="true">{{ unreadAlerts }}</span><span class="tm-hidden">，{{ unreadAlerts }} 条未处理</span></template></button>
      </div>

      <div v-if="tab === 'trace'" id="cap-panel-trace" role="tabpanel" aria-labelledby="cap-tab-trace">
        <TraceRuns v-model:filter="traceFilter" @modal="traceOpen = $event" />
      </div>

      <div v-if="tab === 'quota'" id="cap-panel-quota" role="tabpanel" aria-labelledby="cap-tab-quota">
        <UsageQuota @view-runs="viewRuns" />
      </div>

      <div v-show="tab === 'capabilities'" id="cap-panel-capabilities" role="tabpanel" aria-labelledby="cap-tab-capabilities">
      <div v-if="error" class="sc-alert" role="alert">
        <AppIcon name="warning" :size="18" />
        <div><p>{{ error }}</p><button v-if="errorKind === 'load' || errorKind === 'scan'" type="button" class="sc-inline-action" @click="retry">{{ errorKind === 'scan' ? '重试扫描' : '重试读取' }}</button></div>
      </div>
      <p v-if="notice" class="sc-notice" role="status">{{ notice }}</p>

      <p v-if="loading && !items.length" class="sc-loading wb-skeleton" role="status">正在读取能力列表…</p>

      <template v-else-if="items.length || servers.length">
        <McpServiceDirectory :entries="mcpTools" :servers="servers" :busy="!!busy" :pending-id="togglePendingId" :feedback="toggleFeedback"
          @detail="detailId = $event" @toggle="requestToggle" @scan="scan" />
        <section v-if="skills.length" class="cap-list-section" aria-labelledby="cap-skill-heading">
          <div class="sc-list-head"><h2 id="cap-skill-heading">Skill 能力</h2><p>{{ skills.length }} 项</p></div>
          <ul class="cap-skill-list">
            <li v-for="entry in skills" :key="entry.id" class="cap-skill-row">
              <div class="cap-skill-copy">
                <strong>{{ entry.display_name }}</strong><code v-if="entry.display_name !== entry.name">{{ entry.name }}</code>
                <p v-if="entry.description || entry.unavailable_reason">{{ entry.unavailable_reason || entry.description }}</p>
              </div>
              <div class="cap-skill-states">
                <span :class="['sc-pill', 'sc-pill-small', entry.enabled ? 'good' : 'neutral']">{{ entry.enabled ? '已启用' : '已禁用' }}</span>
                <span v-if="entry.enabled" :class="['sc-pill', 'sc-pill-small', entry.executable ? 'good' : 'warning']">{{ entry.executable ? '可用' : entry.status === 'registered' ? '依赖不可用' : '来源不可用' }}</span>
              </div>
              <div class="cap-skill-actions">
                <button type="button" class="cap-skill-detail" :disabled="!!busy" :aria-label="`查看详情：${entry.display_name}`" @click="detailId = entry.id">详情</button>
                <CapabilitySwitch :label="entry.display_name" :enabled="entry.enabled" :busy="!!busy" :pending="togglePendingId === entry.id" @toggle="requestToggle(entry)" />
              </div>
              <p v-if="toggleFeedback?.id === entry.id" :class="['cap-skill-feedback', { 'is-error': toggleFeedback.error }]"
                :role="toggleFeedback.error ? 'alert' : 'status'">{{ toggleFeedback.text }}</p>
            </li>
          </ul>
        </section>
        <section v-if="builtins.length" class="cap-list-section" aria-label="内置工具">
          <div class="sc-list-head">
            <h2>内置工具</h2>
            <p>{{ builtins.length }} 项 · 来源与版本来自当前扫描结果</p>
          </div>
          <div class="cap-table-wrap" role="region" aria-label="能力列表，可左右滚动" tabindex="0" :aria-busy="busy ? 'true' : 'false'">
            <table class="cap-table">
              <caption>内置工具 · {{ builtins.length }} 项</caption>
              <thead><tr><th scope="col">名称</th><th scope="col">来源</th><th scope="col">说明</th><th scope="col" class="cap-numeric">版本</th><th scope="col" class="cap-col-status">状态</th><th scope="col" class="cap-col-actions">操作</th></tr></thead>
              <tbody>
                <tr v-for="entry in builtins" :key="entry.id">
                  <th scope="row"><span class="cap-name">{{ entry.name }}</span></th>
                  <td><span class="cap-source">{{ sourceOf(entry) }}</span><small class="cap-origin">{{ entry.origin_path }}</small></td>
                  <td class="cap-desc">{{ entry.description || '—' }}</td>
                  <td class="cap-numeric"><span class="cap-version">{{ entry.origin_version || '—' }}</span></td>
                  <td class="cap-col-status"><span :class="['sc-pill', 'sc-pill-small', entry.executable ? 'good' : 'neutral']">{{ entryStatusLabel(entry) }}</span><small>{{ entry.unavailable_reason || entry.status_reason }}</small></td>
                  <td class="cap-col-actions"><div class="cap-row-actions"><button type="button" class="cap-test-button" :disabled="!!busy || loading" :aria-label="`查看详情：${entry.name}`" @click="detailId = entry.id">查看详情</button></div></td>
                </tr>
              </tbody>
            </table>
          </div>
        </section>
      </template>

      <div v-else-if="!loading && !error" class="sc-empty">
        <AppIcon name="box" :size="30" />
        <h2>还没有已发现的能力</h2>
        <p>点击“重新扫描来源”从 MCP 与 Skill 目录加载工具；扫描结果为 0 时会在此保留空状态。</p>
      </div>

      <p class="sc-footnote">Skill 执行使用已授权的只读工具，示例服务的业务结果标记为演示数据。</p>
      </div>

      <CapabilityDetail v-if="detailId" :entry-id="detailId" @close="detailId = ''" @saved="notice = '授权与知识库绑定已保存。'; load()"/>

      <ModalSurface v-if="disableTarget" overlay-class="cap-result-overlay" initial-focus=".cap-toggle-cancel" @close="!busy && closeToggle()">
        <section class="cap-toggle-dialog" role="dialog" aria-modal="true" aria-labelledby="cap-toggle-title">
          <header class="cap-toggle-header">
            <span class="cap-toggle-icon"><AppIcon name="warning" :size="19" /></span>
            <div><h2 id="cap-toggle-title">禁用「{{ disableTarget.display_name }}」？</h2><code>{{ disableTarget.name }}</code></div>
          </header>
          <div class="cap-toggle-body">
            <p class="cap-toggle-muted">作用范围为当前问源实例</p>
            <template v-if="disableTarget.source === 'skill'">
              <div class="cap-toggle-impact"><h3>禁用后的影响</h3><p>聊天中此 Skill 将置灰，无法启动或恢复此流程。</p></div>
              <p class="cap-toggle-muted">已有对话和结果仍可查看。</p>
            </template>
            <template v-else>
              <div class="cap-toggle-impact">
                <h3>受影响的 Skill</h3>
                <ul v-if="affectedSkills.length"><li v-for="skill in affectedSkills" :key="skill.id"><strong>{{ skill.display_name }}</strong><small>依赖此工具，聊天中将不可选。</small></li></ul>
                <p v-else>当前没有 Skill 依赖此工具。</p>
              </div>
              <p class="cap-toggle-muted">已发出的调用可以返回，新的调用、重试和工具测试将被拦截。</p>
            </template>
            <p v-if="toggleError" class="cap-toggle-error" role="alert">{{ toggleError }}</p>
          </div>
          <footer class="cap-toggle-actions">
            <button type="button" class="cap-toggle-cancel" :disabled="!!busy" @click="closeToggle">取消</button>
            <button ref="toggleConfirm" type="button" class="cap-toggle-danger" :aria-disabled="!!busy" :aria-busy="!!busy" @click="updateEnabled(disableTarget, false)">
              {{ busy ? '正在禁用…' : disableTarget.source === 'skill' ? '禁用 Skill' : '禁用工具' }}
            </button>
          </footer>
        </section>
      </ModalSurface>
      <ModalSurface v-if="result" overlay-class="cap-result-overlay" initial-focus=".cap-dialog-close" @close="closeResult">
        <section class="cap-result-dialog" role="dialog" aria-modal="true" aria-labelledby="cap-result-title" tabindex="-1">
          <header class="cap-dialog-head">
            <div>
              <p class="sc-eyebrow">CAPABILITY TEST</p>
              <h2 id="cap-result-title">{{ result.entry.name }} · 测试结果</h2>
            </div>
            <button type="button" class="cap-dialog-close" aria-label="关闭测试结果" @click="closeResult"><AppIcon name="close" :size="18" /></button>
          </header>

          <div class="cap-result-meta">
            <div><span>来源</span><strong>{{ sourceOf(result.entry) }}</strong></div>
            <div><span>版本</span><strong class="cap-version">{{ result.entry.origin_version || '—' }}</strong></div>
            <div><span>状态</span><strong>{{ entryStatusLabel(result.entry) }}</strong></div>
            <div><span>结果类型</span><span :class="['sc-pill', 'sc-pill-small', kindClass(result.value)]">{{ labelOf(result.value) }}</span></div>
          </div>

          <div class="cap-result-body" role="region" aria-label="测试结果详情，可用键盘滚动" tabindex="0">
            <p v-if="result.value.result_ref" class="cap-ref">结果引用：<code>{{ result.value.result_ref }}</code></p>
            <p v-if="result.value.content?.label" class="cap-ref">标签：<code>{{ result.value.content.label }}</code></p>
            <div v-if="payloadOf(result.value)" class="cap-payload">
              <p>{{ result.value.result_kind === 'error' ? '异常详情' : '示例载荷' }}</p>
              <pre role="region" aria-label="测试结果载荷，可用键盘滚动" tabindex="0">{{ payloadOf(result.value) }}</pre>
            </div>
            <p :class="['sc-result-note', kindClass(result.value)]">{{ kindNote(result.value) }}</p>
          </div>

          <footer class="cap-dialog-actions">
            <button type="button" class="cap-dialog-secondary" @click="closeResult">关闭</button>
          </footer>
        </section>
      </ModalSurface>
    </main>
  </WorkbenchFrame>
</template>

<style scoped>
.scan-slot { min-height: 44px; flex-shrink: 0; }
.scan-slot .sc-action { height: 44px; }
.workbench .capability-center .wb-tabs { margin: 14px 0 20px; }
.workbench .capability-center .cap-name { overflow-wrap: anywhere; }
.workbench .capability-center :deep(.tm-table-wrap) { max-width: 100%; background: var(--wb-surface); }
.cap-skill-list { margin:0; padding:0 12px; list-style:none; border:1px solid #dce5de; border-radius:9px; background:#fff; }
.cap-skill-row { display:grid; grid-template-columns:minmax(0,1fr) 100px 84px; gap:5px 10px; align-items:center; padding:9px 0; border-bottom:1px solid #dce5de; }
.cap-skill-row:last-child { border-bottom:0; }
.cap-skill-copy { min-width:0; overflow-wrap:anywhere; }
.cap-skill-copy code { margin-inline-start:8px; color:#526458; font-size:12px; }
.cap-skill-copy p { margin:2px 0 0; color:#526458; }
.cap-skill-states { display:grid; gap:3px; justify-items:start; }
.cap-skill-actions { display:flex; align-items:center; justify-content:end; gap:4px; }
.cap-skill-detail { color:#176347; padding:5px; border-radius:5px; white-space:nowrap; }
.cap-skill-detail:hover:enabled { background:#e9f3ec; }
.cap-skill-feedback { grid-column:1/-1; margin:0; color:#176347; }
.cap-skill-feedback.is-error { color:#9d3b30; }
.cap-toggle-dialog { display:flex; flex-direction:column; width:min(100%,462px); max-height:calc(100dvh - 32px); overflow:auto; border-radius:12px; background:#fff; color:#1e2c25; box-shadow:0 16px 40px #122d2140; }
.cap-toggle-header { display:flex; align-items:start; gap:11px; padding:17px 18px 0; }
.cap-toggle-header h2 { margin:0; font-size:20px; line-height:1.35; overflow-wrap:anywhere; }
.cap-toggle-header code { display:block; margin-top:3px; color:#526458; font-size:12px; overflow-wrap:anywhere; }
.cap-toggle-icon { display:grid; place-items:center; flex:none; width:36px; height:36px; border-radius:8px; color:#8d3029; background:#faeeeb; }
.cap-toggle-body { padding:13px 18px 16px; }
.cap-toggle-body p { margin:0; }
.cap-toggle-muted { color:#526458; }
.cap-toggle-impact { margin:11px 0; padding:9px 11px; border-radius:7px; background:#f3f7f4; }
.cap-toggle-impact h3 { margin:0 0 4px; font-size:14px; }
.cap-toggle-impact ul { display:grid; gap:5px; margin:0; padding-inline-start:18px; }
.cap-toggle-impact small { display:block; color:#526458; }
.cap-toggle-body .cap-toggle-error { margin-top:10px; padding:8px; border-radius:6px; background:#faeeeb; color:#8d3029; }
.cap-toggle-actions { display:flex; justify-content:end; flex-wrap:wrap; gap:8px; padding:11px 18px; border-top:1px solid #dce5de; }
.cap-toggle-actions button { min-height:36px; padding:5px 11px; border:1px solid #dce5de; border-radius:6px; }
.cap-toggle-cancel:hover:enabled { background:#eef5f0; }
.cap-toggle-actions .cap-toggle-danger { background:#a13b33; border-color:#a13b33; color:#fff; }
.cap-toggle-actions .cap-toggle-danger:hover:not([aria-disabled=true]) { background:#892f29; }
.cap-toggle-danger[aria-disabled=true] { opacity:.7; cursor:wait; }
.cap-toggle-actions button:focus-visible { outline:2px solid #176347; outline-offset:2px; }
@media (max-width:700px) {
  .cap-skill-row { grid-template-columns:minmax(0,1fr) auto; }
  .cap-skill-copy { grid-column:1/-1; }
  .cap-skill-states { display:flex; flex-wrap:wrap; }
}
</style>
