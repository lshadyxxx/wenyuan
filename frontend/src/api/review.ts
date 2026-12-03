import type { ApiSchemas } from './generated'
import { request } from './client'
export type DraftChunk = ApiSchemas['DraftChunkResponse']
export type Review = ApiSchemas['ReviewResponse']
export type ConfirmationInput = ApiSchemas['BatchConfirmItem']
const endpoint = (id: string) => '/api/v1/chunks/' + encodeURIComponent(id)
export const getChunk = (id: string): Promise<DraftChunk> => request(endpoint(id))
export const saveChunk = (id: string, body: ApiSchemas['RevisionCreate']): Promise<Review> => request(endpoint(id) + '/revisions', { method: 'POST', body: JSON.stringify(body) })
export const checkChunk = (chunk: DraftChunk, signal?: AbortSignal): Promise<Review> => request(endpoint(chunk.id) + '/check', { method: 'POST', body: JSON.stringify({ revision_id: chunk.revision_id, expected_edit_version: chunk.edit_version }), signal })
export const confirmChunk = (id: string, body: ApiSchemas['ConfirmRequest']): Promise<ApiSchemas['ConfirmResponse']> => request(endpoint(id) + '/confirm', { method: 'POST', body: JSON.stringify(body) })
export const toggleChunk = (chunk: DraftChunk, enabled: boolean): Promise<DraftChunk> => request(endpoint(chunk.id) + '/enabled', { method: 'PATCH', body: JSON.stringify({ enabled, expected_toggle_version: chunk.toggle_version }) })
export function reviewDocument(id: string, set: string, ids?: string[], offset = 0, signal?: AbortSignal): Promise<ApiSchemas['ReviewPage']> {
  return request(`/api/v1/documents/${encodeURIComponent(id)}/review?limit=100&offset=${offset}`, { method: 'POST', body: JSON.stringify({ draft_set_id: set, chunk_ids: ids }), signal })
}
export const confirmDocument = (id: string, set: string, items: ConfirmationInput[]): Promise<ApiSchemas['BatchConfirmResponse']> => request(`/api/v1/documents/${encodeURIComponent(id)}/confirm`, { method: 'POST', body: JSON.stringify({ draft_set_id: set, items }) })
export function confirmationInput(row: Review, accept: boolean): ConfirmationInput {
  return { chunk_id: row.chunk.id, revision_id: row.chunk.revision_id, expected_edit_version: row.chunk.edit_version!, check_id: row.check.id,
    accepted_warning_codes: accept ? row.check.checks.filter(issue => issue.severity === 'warning').map(issue => issue.code) : [] }
}
export const chunkStatus = (chunk: DraftChunk) => {
  const labels: Record<string, string> = { ready: '索引已就绪', queued: '等待索引', running: '索引中', retry_wait: '等待重试', failed: '索引失败', cancelled: '目标已失效', configuration_changed: '配置变化 · 需重新确认', awaiting_configuration: '已确认 · 待索引配置' }
  const label = labels[chunk.index_status || ''] || (chunk.confirmed_revision_id === chunk.revision_id ? '已确认 · 待索引' : '待人工确认')
  return (chunk.confirmed_revision_id && chunk.confirmed_revision_id !== chunk.revision_id ? '草稿待确认 · ' : '') + label
}
