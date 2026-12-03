import type { ApiSchemas } from './generated'
import type { ChunkOverrides } from './chunking'
import { request } from './client'

export type FormatCapability = ApiSchemas['FormatCapability']
export type UploadFormat = FormatCapability['format']
export type ParserEngine = FormatCapability['default_engine']
export const engineLabels: Record<ParserEngine, string> = { lightweight: '轻量引擎', builtin: '内置引擎', markitdown: 'MarkItDown', mineru_cloud: 'MinerU Cloud' }
export function formatLabel(format: UploadFormat) { return format === 'markdown' ? 'Markdown' : format.toUpperCase() }
export function parserLabel(parser: DocumentItem['parser']) { return parser ? engineLabels[parser.engine] : '引擎未记录' }
export type UploadCapabilities = ApiSchemas['UploadCapabilities']
export type DocumentItem = ApiSchemas['DocumentResponse']
export type ProcessingTask = ApiSchemas['TaskResponse']
export type TaskTimelineData = ApiSchemas['TaskTimeline']
export type TaskStage = ApiSchemas['StageResponse']
export type DuplicateMatch = ApiSchemas['DuplicateMatch']
export const taskLabels: Record<ProcessingTask['status'], string> = {
  queued: '等待派发', running: '处理中', awaiting_parser: '等待解析配置', waiting_parser: '等待解析结果',
  waiting_timeout: '等待超时', needs_attention: '需要人工处理', awaiting_review: '草稿待审核', failed: '处理失败',
}
export function taskDetail(task: ProcessingTask) {
  if (task.dispatch_error_code && task.status === 'queued') return '消息队列暂不可用，任务已保存，后台将重试投递。'
  if (task.error_message) return task.error_message
  if (task.status === 'awaiting_review') return '解析产物和分块草稿已保存，可逐块编辑、检查并确认；确认且索引就绪的已启用分块可用于问答。'
  if (task.status === 'awaiting_parser') return '原文已保存，等待解析引擎配置就绪后继续解析。'
  if (task.status === 'waiting_parser') return '远端任务已关联，后台定期查询结果；离开页面不会中断任务。'
  const stages: Record<string, string> = { accepting_source: '正在登记原文和处理配置。', submitting_parser: '正在建立远端解析任务。', uploading_to_parser: '正在将原文发送给解析服务。', downloading_artifacts: '正在下载并保存解析产物。', generating_drafts: '正在生成分块草稿。', waiting_parser_dispatch: '等待 Worker 继续解析。' }
  const local: Record<string, string> = { submit_provider: '正在提交供应商任务。', upload_provider: '正在向供应商上传原文。', poll_provider: '正在查询供应商结果。', download_artifacts: '正在获取并保存原始产物。', read_saved_result: '正在读取并校验保存产物。', structure: '正在识别文档结构与正文。', tables: '正在规范化表格。', image_binding: '正在校验图片并绑定正文引用。', source_mapping: '正在映射来源位置。', chunking: '正在生成父子分块并分配来源。', save_artifacts: '正在保存处理产物。', save_drafts: '正在原子保存草稿与资源。', processing_saved_artifacts: '正在处理保存产物。', waiting_processing_dispatch: '等待 Worker 重建保存产物。', waiting_recovery_dispatch: '执行中断，等待 Worker 恢复。' }
  return local[task.stage] || stages[task.stage] || (task.status === 'running' ? '后台正在处理，展开详情查看实际阶段。' : '任务已保存，等待后台处理。')
}
export function canRetry(task: ProcessingTask) { return task.status === 'failed' || task.status === 'awaiting_parser' }
export function canContinue(task: ProcessingTask) { return task.status === 'waiting_timeout' || task.error_code === 'upload_outcome_unknown' }
export function canRecoverUpload(task: ProcessingTask) { return task.status === 'needs_attention' && task.error_code === 'upload_outcome_unknown' }
export function recoverUpload(id: string): Promise<ProcessingTask> {
  return request('/api/v1/documents/' + encodeURIComponent(id) + '/parsing/recover-upload', { method: 'POST' })
}
export function resumeParsing(id: string, continuing = false): Promise<ProcessingTask> {
  return request('/api/v1/documents/' + encodeURIComponent(id) + '/parsing/' + (continuing ? 'continue' : 'retry'), { method: 'POST' })
}
export function getDrafts(id: string, offset = 0, limit = 50, draftSetId = '', signal?: AbortSignal): Promise<ApiSchemas['DraftPage']> {
  const query = new URLSearchParams({ limit: String(limit), offset: String(offset) })
  if (draftSetId) query.set('draft_set_id', draftSetId)
  return request(`/api/v1/documents/${encodeURIComponent(id)}/chunks?${query}`, { signal })
}
export function getParsing(id: string, signal?: AbortSignal): Promise<ApiSchemas['ParsingResponse']> { return request('/api/v1/documents/' + encodeURIComponent(id) + '/parsing', { signal }) }
export function getGenerations(id: string, signal?: AbortSignal): Promise<ApiSchemas['GenerationResponse'][]> {
  return request(`/api/v1/documents/${encodeURIComponent(id)}/generations`, { signal })
}
export function previewProcessing(id: string, chunking: ChunkOverrides, signal?: AbortSignal): Promise<ApiSchemas['ProcessingPreview']> {
  return request(`/api/v1/documents/${encodeURIComponent(id)}/processing/preview`, { method: 'POST', body: JSON.stringify({ chunking }), signal })
}
export function rebuildProcessing(id: string, chunking: ChunkOverrides, previewToken: string, signal?: AbortSignal): Promise<ApiSchemas['GenerationResponse']> {
  return request(`/api/v1/documents/${encodeURIComponent(id)}/processing/rebuild`, { method: 'POST', body: JSON.stringify({ chunking, preview_token: previewToken }), signal })
}
export const artifactUrl = (documentId: string, artifactId: string) => '/api/v1/documents/' + encodeURIComponent(documentId) + '/artifacts/' + encodeURIComponent(artifactId)
export function formatBytes(value: number) { if (value === 0) return '0 B'; return value >= 1024 * 1024 ? `${(value / (1024 * 1024)).toFixed(1)} MiB` : `${Math.max(1, Math.ceil(value / 1024))} KiB` }
export function taskTiming(task: ProcessingTask) {
  const start = new Date(task.started_at || task.created_at).getTime()
  const stopped = ['awaiting_review', 'awaiting_parser', 'waiting_timeout', 'needs_attention', 'failed'].includes(task.status)
  const end = stopped ? new Date(task.updated_at).getTime() : Date.now()
  const seconds = Math.max(0, Math.floor((end - start) / 1000))
  const duration = seconds < 60 ? `${seconds} 秒` : `${Math.floor(seconds / 60)} 分 ${seconds % 60} 秒`
  return `记录跨度 ${duration}（含等待与历史间隔）`
}
export function formatTime(value: string) { return new Intl.DateTimeFormat('zh-CN', { month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit' }).format(new Date(value)) }
export const sourceUrl = (id: string, download = false) => `/api/v1/files/${encodeURIComponent(id)}${download ? '?download=true' : ''}`
export function getUploadCapabilities(): Promise<UploadCapabilities> { return request('/api/v1/upload-capabilities') }
export function checkUpload(kb: string, files: File[]): Promise<ApiSchemas['UploadCheckResult']> {
  return request(`/api/v1/knowledge-bases/${encodeURIComponent(kb)}/uploads/check`, { method: 'POST', body: JSON.stringify({ files: files.map(file => ({ filename: file.name, size_bytes: file.size })) }) })
}
export function uploadDocuments(kb: string, files: File[], manifest: { batch_id: string; parser_overrides?: Partial<Record<UploadFormat, ParserEngine>>; mineru_mode?: 'vlm' | 'pipeline'; import_overrides: ChunkOverrides; allow_duplicates: boolean }): Promise<ApiSchemas['UploadResult']> {
  const body = new FormData()
  body.append('manifest', JSON.stringify(manifest))
  files.forEach(file => body.append('files', file, file.name))
  return request(`/api/v1/knowledge-bases/${encodeURIComponent(kb)}/uploads`, { method: 'POST', body })
}
export function listDocuments(kb: string, offset = 0): Promise<ApiSchemas['DocumentPage']> { return request(`/api/v1/knowledge-bases/${encodeURIComponent(kb)}/documents?limit=50&offset=${offset}`) }
export function listTasks(kb = '', offset = 0): Promise<ApiSchemas['TaskPage']> { return request(`/api/v1/tasks?limit=50&offset=${offset}${kb ? '&knowledge_base_id=' + encodeURIComponent(kb) : ''}`) }
export function getTaskTimeline(taskId: string, offset = 0, generationId = '', signal?: AbortSignal): Promise<TaskTimelineData> {
  const query = new URLSearchParams({ limit: '10', offset: String(offset) })
  if (generationId) query.set('generation_id', generationId)
  return request(`/api/v1/tasks/${encodeURIComponent(taskId)}/timeline?${query}`, { signal })
}

export function deleteDocument(id: string): Promise<void> {
  return request(`/api/v1/documents/${encodeURIComponent(id)}`, { method: 'DELETE' })
}

// Tasks expose format only; read immutable engine snapshots through document responses.
export async function taskDocumentParsers(tasks: ProcessingTask[]): Promise<Record<string, DocumentItem['parser']>> {
  const result: Record<string, DocumentItem['parser']> = {}
  const groups = new Map<string, Set<string>>()
  for (const task of tasks) {
    if (!task.format || task.format === 'pdf') continue
    if (!groups.has(task.knowledge_base_id)) groups.set(task.knowledge_base_id, new Set())
    groups.get(task.knowledge_base_id)!.add(task.document_id)
  }
  await Promise.all([...groups].map(async ([kb, missing]) => {
    let offset = 0
    while (missing.size) {
      const page = await listDocuments(kb, offset)
      for (const doc of page.items) if (missing.delete(doc.id)) result[doc.id] = doc.parser
      offset += page.items.length
      if (!page.items.length || offset >= page.total) break
    }
    for (const id of missing) result[id] = null
  }))
  return result
}

export function getDocument(id: string, knowledgeBaseId = '', signal?: AbortSignal): Promise<DocumentItem> {
  return request(`/api/v1/documents/${encodeURIComponent(id)}${knowledgeBaseId ? '?knowledge_base_id=' + encodeURIComponent(knowledgeBaseId) : ''}`, { signal })
}
