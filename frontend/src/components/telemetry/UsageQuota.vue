<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref } from 'vue'
import { ApiError } from '../../api/client'
import {
  acknowledgeAlert, acknowledgeAll, listAlerts, readQuota, readUsage, saveQuota, unreadAlerts,
  type Quota, type UsageAlert, type UsageAlerts, type UsageSummary,
} from '../../api/telemetry'
import {
  alertTitle, formatClock, formatNumber, formatWan, formatWhen, LEVEL_PILL, parseQuota, percent, quotaForm, quotaLevel,
  type QuotaField, type QuotaForm,
} from '../../utils/telemetry'

const emit = defineEmits<{ 'view-runs': [target: { account?: string; period?: 'day' | 'month'; missing?: boolean }] }>()
const alerts = ref<UsageAlerts>({ open: [], acknowledged: [] })
const quota = ref<Quota>()
const usage = ref<UsageSummary>()
const form = ref<QuotaForm>({ workspace_day: '', workspace_month: '', account_day: '', account_month: '', warn_ratio: '80' })
const errors = ref<Partial<Record<QuotaField, string>>>({})
const loading = ref(true), error = ref(''), acking = ref(''), saving = ref(false)
const saveMessage = ref<{ text: string; error?: boolean } | null>(null)
const alertsHeading = ref<HTMLElement>(), formRoot = ref<HTMLFormElement>(), saveButton = ref<HTMLButtonElement>()
const live = ref('')
let disposed = false

const FIELDS: { key: QuotaField; label: string }[] = [
  { key: 'workspace_day', label: '日额度' }, { key: 'workspace_month', label: '月额度' },
  { key: 'account_day', label: '日额度' }, { key: 'account_month', label: '月额度' },
]
const anyLimit = computed(() => !!quota.value && [quota.value.workspace_day, quota.value.workspace_month, quota.value.account_day, quota.value.account_month].some(Boolean))
const ratio = computed(() => quota.value?.warn_ratio ?? 80)
const accounts = computed(() => {
  if (!usage.value) return []
  const rows = new Map<string, { id: string; username: string; day: number; month: number }>()
  for (const item of usage.value.month.accounts) rows.set(item.account_id, { id: item.account_id, username: item.username, day: 0, month: item.tokens })
  for (const item of usage.value.day.accounts) {
    const row = rows.get(item.account_id) || { id: item.account_id, username: item.username, day: 0, month: 0 }
    rows.set(item.account_id, { ...row, day: item.tokens })
  }
  return [...rows.values()].filter(row => row.day > 0 || row.month > 0).sort((a, b) => b.day - a.day || b.month - a.month || a.username.localeCompare(b.username))
})
const emptyReason = computed(() => alerts.value.acknowledged.length ? '已出现的提示都已知悉；出现新的预警或告警时侧栏会重新亮起红点。'
  : anyLimit.value ? '所有额度都在预警线以下。' : '还没有设置用量额度，在下方填写阈值后开始提示。')

function message(cause: unknown, fallback: string) { return cause instanceof Error && cause.message ? cause.message : fallback }
function announce(text: string) { live.value = ''; void nextTick(() => { live.value = text }) }
function settle(value: UsageAlerts) { alerts.value = value; unreadAlerts.value = value.open.length }

async function load() {
  loading.value = true; error.value = ''
  try {
    const [nextAlerts, nextQuota, nextUsage] = await Promise.all([listAlerts(), readQuota(), readUsage()])
    if (disposed) return
    settle(nextAlerts); quota.value = nextQuota; usage.value = nextUsage
    form.value = quotaForm(nextQuota); errors.value = {}
  } catch (cause) {
    if (!disposed) error.value = message(cause, '读取用量额度失败。')
  } finally {
    if (!disposed) loading.value = false
  }
}

async function acknowledge(alert?: UsageAlert) {
  if (acking.value) return
  acking.value = alert?.id || 'all'
  try {
    const value = alert ? await acknowledgeAlert(alert.id) : await acknowledgeAll()
    if (disposed) return
    settle(value)
    announce(alert ? '已标记为已知悉' : '全部标记为已知悉')
    await nextTick()
    alertsHeading.value?.focus()
  } catch (cause) {
    if (!disposed) announce(message(cause, '标记失败，请重试。'))
  } finally {
    if (!disposed) acking.value = ''
  }
}

async function save() {
  if (saving.value) return
  saveMessage.value = null
  const parsed = parseQuota(form.value)
  errors.value = parsed.errors
  if (!parsed.value) {
    await nextTick()
    formRoot.value?.querySelector<HTMLElement>('[aria-invalid=true]')?.focus()
    return
  }
  saving.value = true
  try {
    const saved = await saveQuota(parsed.value)
    if (disposed) return
    quota.value = saved; form.value = quotaForm(saved)
    saveMessage.value = { text: '已保存，已按新阈值重新判断。' }
    const [nextAlerts, nextUsage] = await Promise.all([listAlerts(), readUsage()])
    if (disposed) return
    settle(nextAlerts); usage.value = nextUsage
  } catch (cause) {
    if (disposed) return
    const fields = cause instanceof ApiError ? cause.details?.fields : undefined
    if (Array.isArray(fields)) errors.value = Object.fromEntries(fields.filter(item => item?.field).map(item => [item.field, item.message || '填写的值无效']))
    saveMessage.value = { error: true, text: `保存失败：${message(cause, '服务暂时不可用')}。填写的内容已保留，请重试。` }
  } finally {
    if (!disposed) {
      saving.value = false
      await nextTick()
      saveButton.value?.focus()
    }
  }
}

function used(alert: UsageAlert) { return `${alert.period === 'day' ? '今日' : '本月'}已用 ${formatNumber(alert.used_tokens)} token，额度 ${formatNumber(alert.limit_tokens)}（${percent(alert.used_tokens, alert.limit_tokens)}%）` }
function crossed(alert: UsageAlert) { return `${alert.level === 'alert' ? '达到额度' : '达到预警线'}于 ${formatWhen(alert.triggered_at)}` }

onMounted(() => void load())
onBeforeUnmount(() => { disposed = true })
</script>

<template>
  <div class="tm-quota">
    <p class="tm-hidden" role="status" aria-live="polite">{{ live }}</p>
    <div v-if="error" class="sc-alert" role="alert"><div><p>无法读取用量额度：{{ error }}</p><button type="button" class="sc-inline-action" @click="load">重试读取</button></div></div>
    <p v-else-if="loading" class="sc-loading" role="status">正在读取用量额度…</p>
    <template v-else-if="quota && usage">
      <section class="tm-section" aria-labelledby="tm-alerts-heading">
        <div class="sc-list-head"><h2 id="tm-alerts-heading" ref="alertsHeading" tabindex="-1">当前预警和告警</h2><p>只提示管理员，不限制员工使用 · 按北京时间零点和每月 1 日重新累计</p></div>
        <template v-if="alerts.open.length">
          <ul class="tm-card tm-alerts">
            <li v-for="alert in alerts.open" :key="alert.id" class="tm-alert">
              <span :class="['sc-pill', 'sc-pill-small', LEVEL_PILL[alert.level].tone]">{{ LEVEL_PILL[alert.level].label }}</span>
              <div><h3>{{ alertTitle(alert) }}</h3><p>{{ used(alert) }} · {{ crossed(alert) }}</p></div>
              <div class="tm-alert-actions">
                <button v-if="alert.account_id" type="button" class="tm-link" @click="emit('view-runs', { account: alert.account_id, period: alert.period })">查看运行</button>
                <button type="button" class="tm-button" :aria-disabled="!!acking" :aria-label="`标记为已知悉：${alertTitle(alert)}`" @click="acknowledge(alert)">已知悉</button>
              </div>
            </li>
          </ul>
          <p v-if="alerts.open.length > 1" class="tm-more"><button type="button" class="tm-link" :disabled="!!acking" @click="acknowledge()">全部标记为已知悉</button></p>
        </template>
        <div v-else class="tm-card tm-state"><h3>当前没有未处理的预警或告警</h3><p class="tm-note">{{ emptyReason }}</p></div>
        <details v-if="alerts.acknowledged.length" class="tm-acked">
          <summary>已知悉（{{ alerts.acknowledged.length }}）</summary>
          <ul class="tm-card tm-alerts">
            <li v-for="alert in alerts.acknowledged" :key="alert.id" class="tm-alert">
              <span :class="['sc-pill', 'sc-pill-small', LEVEL_PILL[alert.level].tone]">{{ LEVEL_PILL[alert.level].label }}</span>
              <div><h3>{{ alertTitle(alert) }}</h3><p>{{ used(alert) }} · {{ crossed(alert) }} · {{ alert.acknowledged_by || '管理员' }} 已知悉（{{ alert.acknowledged_at ? formatClock(alert.acknowledged_at) : '' }}）</p></div>
              <div class="tm-alert-actions"><button v-if="alert.account_id" type="button" class="tm-link" @click="emit('view-runs', { account: alert.account_id, period: alert.period })">查看运行</button></div>
            </li>
          </ul>
        </details>
      </section>

      <section class="tm-section" aria-labelledby="tm-usage-heading">
        <div class="sc-list-head"><h2 id="tm-usage-heading">工作空间用量</h2><p>统计聊天模型的输入和输出 token，不含 embedding 和 rerank</p></div>
        <div class="tm-meters">
          <div v-for="[period, title, limit] in ([['day', '今日', quota.workspace_day], ['month', '本月', quota.workspace_month]] as const)" :key="period" class="tm-card tm-meter">
            <div class="tm-meter-top"><h3>{{ title }}</h3>
              <span :class="['sc-pill', 'sc-pill-small', LEVEL_PILL[quotaLevel(usage[period].workspace_tokens || 0, limit, ratio)].tone]">{{ LEVEL_PILL[quotaLevel(usage[period].workspace_tokens || 0, limit, ratio)].label }}</span></div>
            <p class="tm-meter-value">{{ formatWan(usage[period].workspace_tokens || 0) }} <small>{{ limit ? `/ ${formatWan(limit)} token` : 'token' }}</small></p>
            <template v-if="limit">
              <div class="tm-bar" role="img" :aria-label="`已用 ${percent(usage[period].workspace_tokens || 0, limit)}%，预警线 ${ratio}%`">
                <div :class="['tm-bar-fill', quotaLevel(usage[period].workspace_tokens || 0, limit, ratio)]" :style="{ width: `${Math.min(percent(usage[period].workspace_tokens || 0, limit) || 0, 100)}%` }" />
                <span class="tm-bar-mark" :style="{ left: `${ratio}%` }" />
              </div>
              <p class="tm-meter-foot"><span>已用 {{ percent(usage[period].workspace_tokens || 0, limit) }}%</span><span>预警线 {{ ratio }}%</span></p>
            </template>
            <p v-else class="tm-meter-foot"><span>未设置额度，不会预警或告警</span></p>
          </div>
        </div>
        <p v-if="usage.day.workspace_missing_usage" class="tm-note tm-missing">今日有 {{ usage.day.workspace_missing_usage }} 次模型调用未返回 token，未计入用量。
          <button type="button" class="tm-link" @click="emit('view-runs', { period: 'day', missing: true })">查看这些运行</button></p>
      </section>

      <section class="tm-section" aria-labelledby="tm-accounts-heading">
        <div class="sc-list-head"><h2 id="tm-accounts-heading">账户用量</h2><p>按今日用量排序 · 每账户额度：日 {{ quota.account_day ? formatNumber(quota.account_day) : '未设置' }} / 月 {{ quota.account_month ? formatNumber(quota.account_month) : '未设置' }}</p></div>
        <div v-if="accounts.length" class="tm-table-wrap" role="region" aria-label="账户用量，可左右滚动" tabindex="0">
          <table class="tm-table tm-accounts">
            <thead><tr><th scope="col">账户</th><th scope="col" class="tm-num">今日 token</th><th scope="col" class="tm-num">占日额度</th><th scope="col">日状态</th><th scope="col" class="tm-num">本月 token</th><th scope="col" class="tm-num">占月额度</th><th scope="col">月状态</th><th scope="col"><span class="tm-hidden">操作</span></th></tr></thead>
            <tbody>
              <tr v-for="row in accounts" :key="row.id">
                <th scope="row">{{ row.username }}</th>
                <td class="tm-num">{{ formatNumber(row.day) }}</td>
                <td class="tm-num">{{ quota.account_day ? `${percent(row.day, quota.account_day)}%` : '—' }}</td>
                <td><span :class="['sc-pill', 'sc-pill-small', LEVEL_PILL[quotaLevel(row.day, quota.account_day, ratio)].tone]">{{ LEVEL_PILL[quotaLevel(row.day, quota.account_day, ratio)].label }}</span></td>
                <td class="tm-num">{{ formatNumber(row.month) }}</td>
                <td class="tm-num">{{ quota.account_month ? `${percent(row.month, quota.account_month)}%` : '—' }}</td>
                <td><span :class="['sc-pill', 'sc-pill-small', LEVEL_PILL[quotaLevel(row.month, quota.account_month, ratio)].tone]">{{ LEVEL_PILL[quotaLevel(row.month, quota.account_month, ratio)].label }}</span></td>
                <td><button type="button" class="tm-link" :aria-label="`查看运行：${row.username}`" @click="emit('view-runs', { account: row.id, period: row.day > 0 ? 'day' : 'month' })">查看运行</button></td>
              </tr>
            </tbody>
          </table>
        </div>
        <div v-else class="tm-card tm-state"><h3>本月还没有用量</h3><p class="tm-note">员工开始提问或运行 Skill 后，这里按账户列出今日和本月的 token 用量。</p></div>
      </section>

      <section class="tm-section" aria-labelledby="tm-settings-heading">
        <div class="sc-list-head"><h2 id="tm-settings-heading">额度设置</h2><p>最后修改：{{ quota.updated_at ? `${quota.updated_by || '管理员'} · ${formatWhen(quota.updated_at)}` : '尚未设置' }}</p></div>
        <form ref="formRoot" class="tm-card tm-settings" novalidate @submit.prevent="save">
          <div class="tm-settings-grid">
            <fieldset v-for="[scope, legend] in ([['workspace', '工作空间总量'], ['account', '每个账户（所有账户相同）']] as const)" :key="scope">
              <legend>{{ legend }}</legend>
              <div v-for="field in FIELDS.filter(item => item.key.startsWith(scope))" :key="field.key" class="tm-input">
                <label :for="`tm-${field.key}`">{{ field.label }}</label>
                <div class="tm-input-row">
                  <input :id="`tm-${field.key}`" v-model="form[field.key]" inputmode="numeric" autocomplete="off" placeholder="留空表示不启用"
                    :aria-invalid="errors[field.key] ? 'true' : undefined" :aria-describedby="errors[field.key] ? `tm-${field.key}-error` : undefined" />
                  <span class="tm-unit">token</span>
                </div>
                <p v-if="errors[field.key]" :id="`tm-${field.key}-error`" class="tm-field-error">{{ errors[field.key] }}</p>
              </div>
            </fieldset>
          </div>
          <div class="tm-input tm-ratio">
            <label for="tm-warn_ratio">预警线</label>
            <div class="tm-input-row">
              <input id="tm-warn_ratio" v-model="form.warn_ratio" inputmode="numeric" autocomplete="off"
                :aria-invalid="errors.warn_ratio ? 'true' : undefined" :aria-describedby="errors.warn_ratio ? 'tm-warn_ratio-error' : 'tm-warn_ratio-hint'" />
              <span class="tm-unit">% 的额度</span>
            </div>
            <p v-if="errors.warn_ratio" id="tm-warn_ratio-error" class="tm-field-error">{{ errors.warn_ratio }}</p>
            <p v-else id="tm-warn_ratio-hint" class="tm-hint">对四个额度统一生效，填 1–99</p>
          </div>
          <div class="tm-settings-foot">
            <p class="tm-hint">保存后立即按新阈值重新判断；后台调用（如记忆抽取）计入触发它的账户。</p>
            <div class="tm-save">
              <p v-if="saveMessage" :class="['tm-save-message', { 'is-error': saveMessage.error }]" :role="saveMessage.error ? 'alert' : 'status'">{{ saveMessage.text }}</p>
              <button ref="saveButton" type="submit" class="tm-button tm-primary" :aria-disabled="saving" :aria-busy="saving">{{ saving ? '正在保存…' : '保存额度' }}</button>
            </div>
          </div>
        </form>
      </section>
    </template>
  </div>
</template>
