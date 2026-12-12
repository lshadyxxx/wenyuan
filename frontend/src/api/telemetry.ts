import { ref, watch } from 'vue'
import { isAdmin } from './auth'
import { request } from './client'
import type { ApiSchemas } from './generated'

export type TraceRun = ApiSchemas['TraceRun']
export type TraceRunPage = ApiSchemas['TraceRunPage']
export type TraceSpan = ApiSchemas['TraceSpanView']
export type UsageSummary = ApiSchemas['UsageSummary']
export type Quota = ApiSchemas['QuotaView']
export type QuotaUpdate = ApiSchemas['QuotaUpdate']
export type UsageAlert = ApiSchemas['UsageAlertView']
export type UsageAlerts = ApiSchemas['UsageAlerts']

export type RunQuery = { from?: string; to?: string; account_id?: string; status?: string; missing_usage?: boolean; cursor?: string; limit?: number }

export function listRuns(query: RunQuery) {
  const params = new URLSearchParams()
  for (const [key, value] of Object.entries(query)) if (value !== undefined && value !== '') params.set(key, String(value))
  return request<TraceRunPage>(`/api/v1/telemetry/runs?${params}`)
}
export const runSpans = (id: string) => request<ApiSchemas['TraceRunSpans']>(`/api/v1/telemetry/runs/${id}/spans`)
export const readUsage = () => request<UsageSummary>('/api/v1/telemetry/usage')
export const readQuota = () => request<Quota>('/api/v1/telemetry/quota')
export const saveQuota = (value: QuotaUpdate) => request<Quota>('/api/v1/telemetry/quota', { method: 'PUT', body: JSON.stringify(value) })
export const listAlerts = () => request<UsageAlerts>('/api/v1/telemetry/alerts')

// Unread alert count for the sidebar dot and the quota tab badge.
export const unreadAlerts = ref(0)
function settle(value: UsageAlerts) { unreadAlerts.value = value.open.length; return value }
export const acknowledgeAlert = (id: string) => request<UsageAlerts>(`/api/v1/telemetry/alerts/${id}/ack`, { method: 'POST' }).then(settle)
export const acknowledgeAll = () => request<UsageAlerts>('/api/v1/telemetry/alerts/ack-all', { method: 'POST' }).then(settle)
export async function refreshAlerts() {
  if (!isAdmin.value) { unreadAlerts.value = 0; return }
  unreadAlerts.value = (await request<ApiSchemas['AlertSummary']>('/api/v1/telemetry/alerts/summary')).unread
}

// Admins only, while the page is visible. The backend judges every 30 seconds, so a
// 20-second poll shows the dot within about 50 seconds of usage reaching a level.
export const ALERT_POLL_MS = 20000
export function watchAlerts() {
  const check = () => {
    if (!isAdmin.value) { unreadAlerts.value = 0; return }
    if (location.pathname !== '/login' && !document.hidden) void refreshAlerts().catch(() => {})
  }
  document.addEventListener('visibilitychange', check)
  window.setInterval(check, ALERT_POLL_MS)
  watch(isAdmin, check, { immediate: true })
}
