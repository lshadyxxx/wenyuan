import { ref } from 'vue'
import { isAdmin } from '../api/auth'
import { getServiceReadiness, type ServiceComponent } from '../api/knowledgeBases'

export function useServiceReadiness() {
  const status = ref<'ready' | 'degraded' | 'unknown'>('unknown')
  const components = ref<Record<string, ServiceComponent>>({})
  const loadingStatus = ref(false)
  async function refreshStatus() {
    if (!isAdmin.value || loadingStatus.value) return
    loadingStatus.value = true
    try { const result = await getServiceReadiness(); status.value = result.status; components.value = result.components }
    catch { status.value = 'unknown'; components.value = {} }
    finally { loadingStatus.value = false }
  }
  return { status, components, loadingStatus, refreshStatus }
}
