import { request } from './client'

export interface CapabilityEntry {
  id: string
  source: 'skill' | 'mcp' | 'builtin'
  name: string
  origin_path: string | null
  origin_version: string | null
  schema_fingerprint: string | null
  description: string
  status: string
  enabled: boolean
  server_id: string | null
  access: 'read' | 'write'
  status_reason: string | null
  display_name: string
  domain: string | null
  executable: boolean
  unavailable_reason: string | null
  missing_tools: string[]
  required_tools: string[]
  grant_count: number
  bound_kb_ids: string[]
  inputs: Record<string, unknown>
}
export interface CapabilityDetail extends CapabilityEntry { body?: string; manifest: Record<string, any>; tools?: { name: string; status: string }[] }
export interface McpServer { id: string; url: string; label: string }
export interface CapabilityPage { items: CapabilityEntry[]; servers?: McpServer[] }
export interface CapabilityTestResult { result_kind: 'erp' | 'calc' | 'kb' | 'capability_gap' | 'error'; status: string; result_ref: string | null; content: Record<string, unknown> }
export interface ScanResult { scanned: number; added: number; updated: number; missing: number; invalid: number; unavailable: number }
export const listCapabilities = () => request<CapabilityPage>('/api/v1/capabilities')
export const listSkills = () => request<CapabilityPage>('/api/v1/skills')
export const scanCapabilities = () => request<ScanResult>('/api/v1/capabilities/scan', { method: 'POST' })
export const getCapability = (id: string) => request<CapabilityDetail>(`/api/v1/capabilities/${encodeURIComponent(id)}`)
export const setCapabilityEnabled = (id: string, enabled: boolean) => request<{ enabled: boolean }>(`/api/v1/capabilities/${id}/enabled`, { method: 'PUT', body: JSON.stringify({ enabled }) })
export const getGrants = (id: string) => request<{ account_ids: string[] }>(`/api/v1/capabilities/${id}/grants`)
export const saveGrants = (id: string, account_ids: string[]) => request(`/api/v1/capabilities/${id}/grants`, { method: 'PUT', body: JSON.stringify({ account_ids }) })
export const saveBindings = (id: string, knowledge_base_ids: string[]) => request(`/api/v1/capabilities/${id}/knowledge-bases`, { method: 'PUT', body: JSON.stringify({ knowledge_base_ids }) })
export const testCapability = (id: string, args: Record<string, unknown>) => request<CapabilityTestResult>(`/api/v1/capabilities/${id}/test`, { method: 'POST', body: JSON.stringify({ args }) })
