import { request } from './client'
import type { ApiSchemas } from './generated'

export type MemorySettings = ApiSchemas['MemorySettings']
export type MemoryOverview = ApiSchemas['MemoryOverview']
export const getMemoryOverview = () => request<MemoryOverview>('/api/v1/memory/overview')
export type MemoryTopic = ApiSchemas['MemoryTopic']
export type MemoryReceipt = ApiSchemas['MemoryReceiptView']

export interface MemorySourceRef {
  source_id: string
  message_id: string
  status: string
  message_created_at: string | null
  quote: string | null
  quote_redacted: boolean
}

export interface MemoryRevisionView {
  id: string
  revision_no: number
  value: Record<string, unknown> | null
  text: string | null
  conditions: Array<string | Record<string, unknown>>
  valid_from: string | null
  valid_to: string | null
  recorded_at: string
  assertion_kind: string
  status: string
  redacted: boolean
  sources: MemorySourceRef[]
}

export interface MemoryItem {
  id: string
  topic: { id: string; name: string; status: string } | null
  attribute_key: string
  attribute_name: string
  assertion_kind: string
  identity_key: string
  status: string
  enabled: boolean
  conflict_pending: boolean
  version: number
  current_revision: MemoryRevisionView | null
  revisions: MemoryRevisionView[]
  created_at: string
  updated_at: string
  deleted_at: string | null
  deletion_id: string | null
}

export interface MemoryItemPage {
  items: MemoryItem[]
  next_offset: number | null
}

export interface MemoryCleanupComponent {
  component: string
  status: string
  attempts: number
  error_code: string | null
  deadline_at: string
  updated_at: string
  completed_at: string | null
}

export interface MemoryDeletion {
  id: string
  target_kind: string
  target_id: string
  status: string
  deadline_at: string
  created_at: string
  completed_at: string | null
  error_code: string | null
  overdue?: boolean
  components: MemoryCleanupComponent[]
}

export interface MemoryConflict {
  id: string
  item_id: string
  attribute_key: string
  attribute_name: string
  status: string
  version: number
  created_at: string
  resolved_at: string | null
  resolution_revision_id: string | null
  revisions: Array<{ id: string; revision_no: number; status: string; text: string | null; recorded_at: string }>
  item: MemoryItem
}

export interface MemoryProvided {
  index: number
  item_id: string
  revision_id: string
  revision_no: number | null
  topic_id: string | null
  topic_name: string | null
  topic_status: string
  attribute_key: string
  attribute_name: string
  assertion_kind: string | null
  mode: string
  delivery: string
  state: string
  value: Record<string, unknown> | null
  conditions: unknown[]
  valid_from: string | null
  valid_to: string | null
  revision_status: string | null
  sources: MemorySourceRef[]
}

export interface MemoryRunDetail {
  run_id: string
  status: string
  notice: string | null
  topic: { id: string; name: string } | null
  provided: MemoryProvided[]
  not_provided_count: number
  candidate_count: number
  supplement_actions: unknown[]
  budget: Record<string, unknown>
  manifests: Array<{ id: string; status: string; created_at: string }>
}

export const getMemorySettings = () => request<MemorySettings>('/api/v1/memory/settings')
export const patchMemorySettings = (enabled: boolean, expectedGeneration: number) =>
  request<MemorySettings>('/api/v1/memory/settings', {
    method: 'PATCH', body: JSON.stringify({ enabled, expected_generation: expectedGeneration }),
  })
export const listMemoryTopics = (includeArchived = true) =>
  request<MemoryTopic[]>(`/api/v1/memory/topics?include_archived=${includeArchived}`)
export const createMemoryTopic = (name: string, aliases: string[] = []) =>
  request<MemoryTopic>('/api/v1/memory/topics', { method: 'POST', body: JSON.stringify({ name, aliases }) })
export const patchMemoryTopic = (id: string, value: { name?: string; status?: 'active' | 'archived'; expected_version: number }) =>
  request<MemoryTopic>(`/api/v1/memory/topics/${encodeURIComponent(id)}`, { method: 'PATCH', body: JSON.stringify(value) })
export const deleteMemoryTopic = (id: string, expectedVersion: number) =>
  request<{ id: string; status: string }>(`/api/v1/memory/topics/${encodeURIComponent(id)}?expected_version=${expectedVersion}`, { method: 'DELETE' })
export const listMemoryItems = (params: { topicId?: string; status?: string; matchStatus?: 'display'; limit?: number; offset?: number } = {}) => {
  const query = new URLSearchParams()
  if (params.topicId) query.set('topic_id', params.topicId)
  if (params.status) query.set('status', params.status)
  if (params.matchStatus) query.set('match_status', params.matchStatus)
  query.set('limit', String(params.limit ?? 50))
  query.set('offset', String(params.offset ?? 0))
  return request<MemoryItemPage>(`/api/v1/memory/items?${query}`)
}
export const getMemoryItem = (id: string) => request<MemoryItem>(`/api/v1/memory/items/${encodeURIComponent(id)}`)
export const toggleMemoryItem = (id: string, enabled: boolean, expectedVersion: number) =>
  request<MemoryItem>(`/api/v1/memory/items/${encodeURIComponent(id)}`, {
    method: 'PATCH', body: JSON.stringify({ enabled, expected_version: expectedVersion }),
  })
export const deleteMemoryItem = (id: string, expectedVersion: number) =>
  request<MemoryDeletion>(`/api/v1/memory/items/${encodeURIComponent(id)}?expected_version=${expectedVersion}`, { method: 'DELETE' })
export const getMemoryDeletion = (id: string) => request<MemoryDeletion>(`/api/v1/memory/deletions/${encodeURIComponent(id)}`)
export const getMemoryReceipt = (id: string) => request<MemoryReceipt>(`/api/v1/memory/receipts/${encodeURIComponent(id)}`)
export const listMemoryConflicts = (status: 'pending' | 'resolved' | 'dismissed' | null = 'pending') =>
  request<MemoryConflict[]>(`/api/v1/memory/conflicts${status ? `?status=${status}` : ''}`)
export const resolveMemoryConflict = (id: string, revisionId: string, expectedVersion: number) =>
  request<{ id: string; status: string; resolution_revision_id: string }>(`/api/v1/memory/conflicts/${encodeURIComponent(id)}/resolve`, {
    method: 'POST', body: JSON.stringify({ revision_id: revisionId, expected_version: expectedVersion }),
  })
export const getRunMemory = (runId: string) => request<MemoryRunDetail>(`/api/v1/runs/${encodeURIComponent(runId)}/memory`)
