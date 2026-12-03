import type { ApiPaths, ApiSchemas } from './generated'
import { request } from './client'

type KnowledgeBaseEndpoint = ApiPaths['/api/v1/knowledge-bases']
export type KnowledgeBase = ApiSchemas['KnowledgeBaseResponse']
export type ServiceComponent = ApiSchemas['ServiceComponent']
export type ServiceReadiness = ApiSchemas['ServiceReadiness']

export function listKnowledgeBases(): Promise<KnowledgeBaseEndpoint['get']['responses']['200']> {
  return request('/api/v1/knowledge-bases')
}

export function getKnowledgeBase(id: string): Promise<KnowledgeBase> {
  return request(`/api/v1/knowledge-bases/${encodeURIComponent(id)}`)
}

export function createKnowledgeBase(input: KnowledgeBaseEndpoint['post']['body']): Promise<KnowledgeBaseEndpoint['post']['responses']['201']> {
  return request('/api/v1/knowledge-bases', {
    method: 'POST',
    body: JSON.stringify(input),
  })
}

export function getServiceReadiness(): Promise<ServiceReadiness> {
  return request('/api/v1/health/ready')
}

export function updateKnowledgeBase(id: string, input: ApiSchemas['KnowledgeBaseUpdate']): Promise<KnowledgeBase> {
  return request(`/api/v1/knowledge-bases/${encodeURIComponent(id)}`, { method: 'PATCH', body: JSON.stringify(input) })
}
export function previewKnowledgeBaseDeletion(id: string): Promise<ApiSchemas['DeletionPreview']> {
  return request(`/api/v1/knowledge-bases/${encodeURIComponent(id)}/deletion-preview`)
}
export function deleteKnowledgeBase(id: string, previewToken: string): Promise<void> {
  return request(`/api/v1/knowledge-bases/${encodeURIComponent(id)}`, { method: 'DELETE', body: JSON.stringify({ preview_token: previewToken }) })
}

export type KnowledgeOverview = ApiSchemas['KnowledgeOverview']
export function getKnowledgeOverview(): Promise<KnowledgeOverview> {
  return request('/api/v1/knowledge-bases/overview')
}
