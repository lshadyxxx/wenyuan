<script setup lang="ts">
import CapabilityDetail from './CapabilityDetail.vue'
import { nextTick, onBeforeUnmount, onMounted, ref, computed } from 'vue'
import { useRouter } from 'vue-router'
import WorkspaceShell from '../../components/shared/WorkspaceShell.vue'
import ModalSurface from '../../components/shared/ModalSurface.vue'
import AppIcon from '../../components/shared/AppIcon.vue'
import { listCapabilities, scanCapabilities, testCapability, type CapabilityEntry, type CapabilityTestResult } from '../../api/capabilities'

const router = useRouter()
const detailId = ref('')
const items = ref<CapabilityEntry[]>([])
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

const groups = computed(() => (['skill', 'mcp', 'builtin'] as const).map(source => ({ source, entries: items.value.filter(item => item.source === source) })))
const sourceLabels: Record<string, string> = { mcp: 'MCP 工具', skill: 'Skill 能力', builtin: '内置工具' }
const kindLabels: Record<string, string> = { erp: 'ERP 结果', calc: '计算结果', kb: '知识检索', capability_gap: '工具不可用', error: '执行异常' }
const kindClasses: Record<string, string> = { erp: 'good', calc: 'good', kb: 'good', capability_gap: 'warning', error: 'danger' }

function sourceOf(entry: CapabilityEntry) { return sourceLabels[entry.source] || entry.source }
function entryStatusLabel(entry: CapabilityEntry) { return entry.status === 'registered' ? '已注册' : entry.status }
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
  } catch (cause) {
    if (!disposed) { error.value = messageOf(cause, '读取能力列表失败。'); errorKind.value = 'load' }
  } finally {
    if (showLoading && !disposed) loading.value = false
  }
}

async function scan() {
  if (busy.value || loading.value) return
  busy.value = 'scan'; error.value = ''; errorKind.value = ''; notice.value = ''
  try {
    const page = await scanCapabilities()
    if (disposed) return
    const scanned = page.scanned
    try {
      const list = await listCapabilities()
      if (disposed) return
      items.value = list.items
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

function navigate(page: string) {
  void router.push(page === 'new-chat' ? '/chat' : page === 'models' ? '/services' : page === 'tasks' ? '/tasks' : '/')
}

onMounted(() => void load())
onBeforeUnmount(() => {
  disposed = true
  testSeq++
  result.value = undefined
  opener = null
})
</script>

<template>
  <WorkspaceShell page="capabilities" live ui2 @navigate="navigate">
    <main class="page capability-center">
      <header class="sc-page-head">
        <div class="sc-page-head-copy">
          <p class="sc-eyebrow">CAPABILITY CENTER</p>
          <h1 ref="heading" tabindex="-1">能力中心</h1>
          <p class="sc-lead">管理 Skill、MCP 与内置工具，维护账号授权与默认知识库。</p>
        </div>
        <t-button ref="scanButton" class="sc-action sc-primary" :loading="busy === 'scan'" :disabled="loading || !!busy" @click="scan">
          <template #icon><AppIcon name="refresh" :size="16" /></template>{{ busy === 'scan' ? '扫描中…' : '重新扫描来源' }}
        </t-button>
      </header>

      <div v-if="error" class="sc-alert" role="alert">
        <AppIcon name="warning" :size="18" />
        <div><p>{{ error }}</p><button v-if="errorKind === 'load' || errorKind === 'scan'" type="button" class="sc-inline-action" @click="retry">{{ errorKind === 'scan' ? '重试扫描' : '重试读取' }}</button></div>
      </div>
      <p v-if="notice" class="sc-notice" role="status">{{ notice }}</p>

      <p v-if="loading && !items.length" class="sc-loading" role="status">正在读取能力列表…</p>

      <template v-else-if="items.length">
        <section v-for="group in groups" :key="group.source" class="cap-list-section" :aria-label="sourceLabels[group.source]">
          <div class="sc-list-head">
            <h2>{{ sourceLabels[group.source] }}</h2>
            <p>{{ group.entries.length }} 项 · 来源与版本来自当前扫描结果</p>
          </div>
          <div class="cap-table-wrap" role="region" aria-label="能力列表，可左右滚动" tabindex="0" :aria-busy="busy ? 'true' : 'false'">
            <table class="cap-table">
              <caption>{{ sourceLabels[group.source] }} · {{ group.entries.length }} 项</caption>
              <thead><tr><th scope="col">名称</th><th scope="col">来源</th><th scope="col">说明</th><th scope="col" class="cap-numeric">版本</th><th scope="col" class="cap-col-status">状态</th><th scope="col" class="cap-col-actions">操作</th></tr></thead>
              <tbody>
                <tr v-for="entry in group.entries" :key="entry.id">
                  <th scope="row"><span class="cap-name">{{ entry.name }}</span></th>
                  <td><span class="cap-source">{{ sourceOf(entry) }}</span><small class="cap-origin">{{ entry.origin_path }}</small></td>
                  <td class="cap-desc">{{ entry.description || '—' }}</td>
                  <td class="cap-numeric"><span class="cap-version">{{ entry.origin_version || '—' }}</span></td>
                  <td class="cap-col-status"><span :class="['sc-pill', 'sc-pill-small', entry.status === 'registered' ? 'good' : 'neutral']">{{ entryStatusLabel(entry) }}</span><small>{{ entry.access === 'read' ? '只读' : '写入' }} {{ entry.status_reason }}</small></td>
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

      <CapabilityDetail v-if="detailId" :entry-id="detailId" @close="detailId = ''" @saved="notice = '授权与知识库绑定已保存。'; load()"/>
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
  </WorkspaceShell>
</template>
