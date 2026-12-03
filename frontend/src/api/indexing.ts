import type { ApiSchemas } from './generated'
import { request } from './client'
export type IndexStatus = ApiSchemas['IndexStatus']
export type DocumentIndexStatus = ApiSchemas['DocumentIndexStatus']
export const getIndexStatus = (id: string, signal?: AbortSignal): Promise<IndexStatus> => request(`/api/v1/chunks/${encodeURIComponent(id)}/indexing`, { signal })
export const retryIndex = (id: string, indexId: string): Promise<IndexStatus> => request(`/api/v1/chunks/${encodeURIComponent(id)}/indexing/retry`, { method: 'POST', body: JSON.stringify({ index_id: indexId }) })
export const getDocumentIndexStatus = (id: string): Promise<DocumentIndexStatus> => request(`/api/v1/documents/${encodeURIComponent(id)}/indexing`)
export const indexLabels: Record<string, string> = { unconfirmed: '待人工确认', awaiting_configuration: '已确认 · 待配置索引', queued: '等待索引', running: '索引中', retry_wait: '等待自动重试', ready: '索引已就绪', failed: '索引失败', cancelled: '目标已失效', configuration_changed: '配置变化 · 需重新确认', superseded: '等待最新确认目标' }
