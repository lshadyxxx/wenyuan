<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { listAccounts, type Account } from '../../api/auth'
import { listRuns, type TraceRun } from '../../api/telemetry'
import { DEFAULT_FILTER, formatCost, formatDuration, formatNumber, formatWhen, RANGE_LABELS, rangeDates, RUN_STATUS, type TraceFilter, type TraceRange } from '../../utils/telemetry'
import SelectMenu from '../shared/SelectMenu.vue'
import RunSpansDrawer from './RunSpansDrawer.vue'

const filter = defineModel<TraceFilter>('filter', { required: true })
const runs = ref<TraceRun[]>([])
const accounts = ref<Account[]>([])
const cursor = ref<string | null>(null)
const loading = ref(true), more = ref(false), error = ref('')
const open = ref<TraceRun>()
const emit = defineEmits<{ modal: [active: boolean] }>()
watch(open, value => emit('modal', !!value))
const rangeSelect = ref<InstanceType<typeof SelectMenu>>()
let opener: HTMLElement | null = null
let seq = 0, disposed = false

const RANGE_OPTIONS = Object.entries(RANGE_LABELS).map(([value, label]) => ({ value, label }))
const STATUS_OPTIONS = [
  { value: '', label: '全部状态' }, { value: 'succeeded', label: '成功' }, { value: 'failed', label: '出错' },
  { value: 'cancelled', label: '已取消' }, { value: 'running', label: '进行中' }, { value: 'interrupted', label: '已中断' },
]
const accountOptions = computed(() => {
  const options = [{ value: '', label: '全部账户' }]
  const account = filter.value.account
  if (account && !accounts.value.some(item => item.id === account)) options.push({ value: account, label: '所选账户' })
  return options.concat(accounts.value.map(item => ({ value: item.id, label: item.username })))
})

function query(extra: { cursor?: string } = {}) {
  const { from, to } = rangeDates(filter.value.range)
  return { from, to, account_id: filter.value.account || undefined, status: filter.value.status || undefined,
    missing_usage: filter.value.missing ? true : undefined, limit: 50, ...extra }
}

async function load() {
  const run = ++seq
  loading.value = true; error.value = ''
  try {
    const page = await listRuns(query())
    if (disposed || run !== seq) return
    runs.value = page.items; cursor.value = page.next_cursor
  } catch (cause) {
    if (!disposed && run === seq) error.value = cause instanceof Error && cause.message ? cause.message : '读取运行记录失败。'
  } finally {
    if (!disposed && run === seq) loading.value = false
  }
}

async function loadMore() {
  if (!cursor.value || more.value) return
  const run = seq
  more.value = true
  try {
    const page = await listRuns(query({ cursor: cursor.value }))
    if (disposed || run !== seq) return
    runs.value = [...runs.value, ...page.items]; cursor.value = page.next_cursor
  } catch (cause) {
    if (!disposed && run === seq) error.value = cause instanceof Error && cause.message ? cause.message : '读取更多运行失败。'
  } finally {
    if (!disposed) more.value = false
  }
}

function update(patch: Partial<TraceFilter>) { filter.value = { ...filter.value, ...patch, missing: 'missing' in patch ? !!patch.missing : false } }
async function clear() { filter.value = { ...DEFAULT_FILTER }; await nextTick(); rangeSelect.value?.focus() }
const filtered = () => filter.value.range !== 'today' || !!filter.value.account || !!filter.value.status || filter.value.missing

function kindLabel(run: TraceRun) { return run.kind === 'skill' ? `Skill · ${run.skill_name || '未命名'}` : '问答' }
function tokens(run: TraceRun) { return run.input_tokens === null && run.output_tokens === null ? null : (run.input_tokens || 0) + (run.output_tokens || 0) }
const total = () => runs.value.reduce((sum, run) => sum + (tokens(run) || 0), 0)

function openRun(run: TraceRun, event: Event) {
  opener = (event.currentTarget as HTMLElement).closest('tr')?.querySelector<HTMLElement>('[data-open]') || null
  open.value = run
}
function closeRun() {
  const target = opener
  opener = null; open.value = undefined
  void nextTick(() => { if (target?.isConnected) target.focus() })
}

watch(filter, () => void load(), { deep: true })
onMounted(() => {
  void load()
  void listAccounts().then(page => { if (!disposed) accounts.value = page.items }).catch(() => {})
})
onBeforeUnmount(() => { disposed = true; seq++; emit('modal', false) })
</script>

<template>
  <section class="tm-section" aria-labelledby="tm-runs-heading">
    <div class="sc-list-head"><h2 id="tm-runs-heading">运行记录</h2><p>每行是一次运行 · 只显示元数据，不显示提问和回答内容</p></div>
    <div class="tm-filters">
      <SelectMenu ref="rangeSelect" class="tm-field" label="时间范围" :options="RANGE_OPTIONS"
        :model-value="filter.range" @update:model-value="update({ range: $event as TraceRange })" />
      <SelectMenu class="tm-field" label="账户" :options="accountOptions"
        :model-value="filter.account" @update:model-value="update({ account: $event })" />
      <SelectMenu class="tm-field" label="状态" :options="STATUS_OPTIONS"
        :model-value="filter.status" @update:model-value="update({ status: $event })" />
      <span v-if="filter.missing" class="sc-pill sc-pill-small warning">仅含未返回 token 的运行</span>
      <span class="tm-spacer" />
      <button v-if="filtered()" type="button" class="tm-link" @click="clear">清除筛选</button>
    </div>

    <div v-if="error" class="sc-alert" role="alert"><div><p>无法读取运行记录：{{ error }}</p><button type="button" class="sc-inline-action" @click="load">重试读取</button></div></div>
    <p v-else-if="loading" class="sc-loading" role="status">正在读取运行记录…</p>
    <div v-else-if="runs.length" class="tm-table-wrap" role="region" aria-label="运行记录，可左右滚动" tabindex="0">
      <table class="tm-table tm-runs">
        <caption>{{ runs.length }}{{ cursor ? '+' : '' }} 次运行 · 共 {{ formatNumber(total()) }} token</caption>
        <thead><tr><th scope="col">时间</th><th scope="col">账户</th><th scope="col">类型</th><th scope="col" class="tm-num">模型调用</th><th scope="col" class="tm-num">工具调用</th><th scope="col" class="tm-num">token（输入 / 输出）</th><th scope="col" class="tm-num">费用</th><th scope="col" class="tm-num">耗时</th><th scope="col">状态</th><th scope="col"><span class="tm-hidden">操作</span></th></tr></thead>
        <tbody>
          <tr v-for="run in runs" :key="run.id" @click="openRun(run, $event)">
            <td>{{ formatWhen(run.started_at) }}</td>
            <td>{{ run.username || '—' }}</td>
            <td>{{ kindLabel(run) }}</td>
            <td class="tm-num">{{ run.model_calls }}</td>
            <td class="tm-num">{{ run.tool_calls }}</td>
            <td class="tm-num">{{ formatNumber(tokens(run)) }}<span class="tm-sub">{{ formatNumber(run.input_tokens) }} / {{ formatNumber(run.output_tokens) }}<template v-if="run.missing_usage"> · {{ run.missing_usage }} 次未返回</template></span></td>
            <td class="tm-num">{{ formatCost(run.cost_micro, run.currency) }}</td>
            <td class="tm-num">{{ formatDuration(run.duration_ms) }}</td>
            <td>
              <span :class="['sc-pill', 'sc-pill-small', RUN_STATUS[run.status].tone]">{{ RUN_STATUS[run.status].label }}</span>
              <span v-if="run.error_message" class="tm-sub tm-reason" :title="run.error_code || undefined">{{ run.error_message }}</span>
            </td>
            <td><button type="button" class="tm-link" data-open :aria-label="`查看调用明细：${run.username || ''} ${formatWhen(run.started_at)} ${kindLabel(run)}`" @click.stop="openRun(run, $event)">调用明细</button></td>
          </tr>
        </tbody>
      </table>
    </div>
    <div v-else class="tm-card tm-state">
      <template v-if="filtered()"><h3>没有符合筛选条件的运行</h3><p>换一个时间范围或账户试试。</p><button type="button" class="tm-link" @click="clear">清除筛选</button></template>
      <template v-else><h3>今天还没有运行记录</h3><p>员工提问或运行 Skill 后，每次运行的模型和工具调用会出现在这里。记录保留 180 天。</p></template>
    </div>
    <p v-if="cursor && !loading && !error" class="tm-more"><button type="button" class="tm-link" :disabled="more" @click="loadMore">{{ more ? '正在读取…' : '加载更多' }}</button></p>

    <RunSpansDrawer v-if="open" :run="open" :kind-label="kindLabel(open)" @close="closeRun" />
  </section>
</template>
