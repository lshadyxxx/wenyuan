import { request } from './client'
import type { ApiSchemas } from './generated'
export type Attachment = ApiSchemas['AttachmentResponse']
export type UploadResult = ApiSchemas['AttachmentUploadResult']
const root = (sid: string) => `/api/v1/sessions/${encodeURIComponent(sid)}/attachments`
export const listAttachments = (sid: string) => request<ApiSchemas['AttachmentList']>(root(sid))
export const getAttachment = (sid: string, aid: string) => request<Attachment>(`${root(sid)}/${encodeURIComponent(aid)}`)
export function uploadAttachments(sid: string, requestId: string, files: { clientId: string; file: File }[]) {
  const body = new FormData()
  // Null delegates MinerU mode to the server; omit unselected PDF-only options.
  body.append('manifest', JSON.stringify({ request_id: requestId, client_ids: files.map(item => item.clientId), parser_overrides: {}, mineru_mode: null, xlsx_first_row_as_header: null }))
  for (const item of files) body.append('files', item.file, item.file.name)
  return request<UploadResult>(root(sid), { method: 'POST', body })
}
export const retryAttachment = (sid: string, aid: string, requestId: string, attemptId: string) => request<Attachment>(`${root(sid)}/${encodeURIComponent(aid)}/retry`, {
  method: 'POST', body: JSON.stringify({ request_id: requestId, expected_attempt_id: attemptId } satisfies ApiSchemas['AttachmentRetry']),
})
