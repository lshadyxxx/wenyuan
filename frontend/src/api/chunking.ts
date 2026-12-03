import type { ApiPaths, ApiSchemas } from './generated'
import { request } from './client'

export type ChunkConfig = ApiSchemas['ChunkConfig']
export type ChunkOverrides = ApiSchemas['ChunkOverrides']
export type ChunkDefaults = ApiSchemas['DefaultsResponse']
export type PreviewResult = ApiSchemas['PreviewResponse']
export type ChunkCapabilities = ApiSchemas['ConfigCapabilities']

export function getChunkCapabilities(): Promise<ChunkCapabilities> {
  return request('/api/v1/chunking/defaults')
}
export function getChunkDefaults(id: string): Promise<ChunkDefaults> {
  return request(`/api/v1/knowledge-bases/${encodeURIComponent(id)}/processing-defaults`)
}
export function saveChunkDefaults(id: string, input: ApiPaths['/api/v1/knowledge-bases/{knowledge_base_id}/processing-defaults']['patch']['body']): Promise<ChunkDefaults> {
  return request(`/api/v1/knowledge-bases/${encodeURIComponent(id)}/processing-defaults`, { method: 'PATCH', body: JSON.stringify(input) })
}
export function previewChunks(text: string, overrides: ChunkOverrides, signal: AbortSignal): Promise<PreviewResult> {
  return request('/api/v1/chunking/preview', { method: 'POST', body: JSON.stringify({ text, overrides }), signal })
}
