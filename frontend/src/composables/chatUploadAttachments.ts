import { computed, onBeforeUnmount, ref } from 'vue'
import { ApiError } from '../api/client'
import { getAttachment, listAttachments, retryAttachment, uploadAttachments, type Attachment } from '../api/attachments'
export interface DraftAttachment {
  clientId: string; filename: string; file?: File; attachment?: Attachment; attachmentId?: string
  localState?: 'local' | 'uploading' | 'upload_failed'; error?: string
}
export function attachmentExpired(item: Attachment, now = Date.now()) {
  return ['expired', 'deleted'].includes(item.parse_status) || Date.parse(item.expires_at) <= now
}
export function attachmentBlocked(item: DraftAttachment, now = Date.now()) {
  return item.localState === 'uploading' || item.localState === 'upload_failed' || !!item.attachment && (attachmentExpired(item.attachment, now) || ['failed', 'no_text_content'].includes(item.attachment.parse_status))
}
export function attachmentError(error: unknown) {
  if (error instanceof ApiError && error.code === 'attachment_expired') return '文件已过期，请移除后重新上传。'
  if (error instanceof ApiError && error.code === 'attachments_not_ready') return '会话附件尚未启用，请稍后重试；草稿与已上传文件已保留。'
  return error instanceof Error ? error.message : '附件操作失败，请重试。'
}
export function useChatUploadAttachments(sessionId: () => string | undefined) {
  const drafts = ref<DraftAttachment[]>([]), library = ref<Record<string, Attachment>>({}), notice = ref(''), now = ref(Date.now())
  const blocked = computed(() => drafts.value.some(item => attachmentBlocked(item, now.value)))
  let generation = 0, refreshGeneration: number | undefined, refreshError = ''
  type Batch = { requestId: string; entries: DraftAttachment[]; sid: string }
  const uncertainBatches = new Set<Batch>()
  const retryKeys = new Map<string, { requestId: string; attemptId: string }>()
  let uploading: Promise<void> | undefined
  function remember(item: Attachment) {
    library.value[item.id] = item
    for (const draft of drafts.value) if (draft.attachment?.id === item.id) draft.attachment = item
  }
  async function uploadBatch(batch: Batch, version: number) {
    batch.entries.forEach(item => { item.localState = 'uploading'; item.error = '' })
    try {
      const result = await uploadAttachments(batch.sid, batch.requestId, batch.entries.map(item => ({ clientId: item.clientId, file: item.file! })))
      if (version !== generation) return
      if (result.request_id !== batch.requestId || result.items.length !== batch.entries.length || new Set(result.items.map(item => item.client_id)).size !== batch.entries.length) throw new Error('上传响应与本批文件不一致，请重试。')
      for (const entry of batch.entries) {
        const item = result.items.find(row => row.client_id === entry.clientId)
        if (!item || !!item.attachment === !!item.error || item.attachment && (item.attachment.session_id !== batch.sid || item.attachment.client_id !== entry.clientId)) throw new Error('上传响应缺少有效文件身份，请重试。')
      }
      uncertainBatches.delete(batch)
      for (const entry of batch.entries) {
        const item = result.items.find(row => row.client_id === entry.clientId)!
        if (item.attachment) { remember(item.attachment); entry.attachment = item.attachment; entry.localState = undefined }
        else { entry.localState = 'upload_failed'; entry.error = item.error!.message }
      }
    } catch (error) {
      if (version !== generation) return
      // Unknown transport outcomes replay the exact multipart payload and request UUID.
      uncertainBatches.add(batch)
      batch.entries.forEach(item => { item.localState = 'upload_failed'; item.error = attachmentError(error) })
    }
  }
  async function flush() {
    if (uploading) { await uploading; if (drafts.value.some(item => item.localState === 'local')) await flush(); return }
    const sid = sessionId(), entries = drafts.value.filter(item => item.localState === 'local')
    if (!sid || !entries.length) return
    const version = generation
    const operation = uploadBatch({ requestId: crypto.randomUUID(), entries, sid }, version)
    uploading = operation
    await operation; if (uploading === operation) uploading = undefined
    if (version === generation && drafts.value.some(item => item.localState === 'local')) await flush()
  }
  function add(files: File[]) {
    notice.value = ''
    if (files.length + drafts.value.length > 20) { notice.value = '每轮最多选择 20 个附件，请减少文件后重试。'; return }
    for (const file of files) drafts.value.push({ clientId: crypto.randomUUID(), filename: file.name, file, localState: 'local' })
    if (sessionId()) void flush()
  }
  function remove(clientId: string) { drafts.value = drafts.value.filter(item => item.clientId !== clientId) }
  async function retry(clientId: string) {
    const entry = drafts.value.find(item => item.clientId === clientId), sid = sessionId(), version = generation
    if (!entry || !sid || entry.localState === 'uploading') return
    if (entry.localState === 'upload_failed') {
      const batch = [...uncertainBatches].find(item => item.entries.includes(entry))
      if (batch) { await uploadBatch(batch, version); return }
      entry.localState = 'local'; await flush(); return
    }
    const attachment = entry.attachment
    if (!attachment || attachment.parse_status !== 'failed' || !attachment.attempt_id || attachmentExpired(attachment)) return
    if (!retryKeys.has(attachment.id)) retryKeys.set(attachment.id, { requestId: crypto.randomUUID(), attemptId: attachment.attempt_id })
    const key = retryKeys.get(attachment.id)!
    entry.localState = 'uploading'; entry.error = ''
    try {
      const next = await retryAttachment(sid, attachment.id, key.requestId, key.attemptId)
      if (version !== generation) return
      remember(next); retryKeys.delete(attachment.id)
    } catch (error) {
      if (version !== generation) return
      entry.error = attachmentError(error)
      if (error instanceof ApiError && error.code === 'attachment_attempt_conflict') {
        retryKeys.delete(attachment.id)
        try { const latest = await getAttachment(sid, attachment.id); if (version === generation) remember(latest) } catch { /* keep the visible retry error */ }
      }
    } finally { if (version === generation) entry.localState = undefined }
  }
  async function refresh() {
    const sid = sessionId(), version = generation
    if (!sid || refreshGeneration === version) return
    refreshGeneration = version
    try {
      const result = await listAttachments(sid)
      if (version === generation) { result.items.forEach(remember); if (notice.value === refreshError) notice.value = ''; refreshError = '' }
    } catch (error) { if (version === generation) { refreshError = attachmentError(error); notice.value = refreshError } }
    finally { if (refreshGeneration === version) refreshGeneration = undefined }
  }
  async function reuse(aid: string) {
    const sid = sessionId(), version = generation
    if (!sid) return
    notice.value = ''
    try {
      const attachment = await getAttachment(sid, aid)
      if (version !== generation) return
      remember(attachment)
      if (attachmentExpired(attachment)) { notice.value = '文件已过期，请重新上传；历史已采用文字仍保留。'; return }
      if (drafts.value.some(item => item.attachment?.id === aid)) { notice.value = '文件已在本轮待发附件中。'; return }
      if (drafts.value.length >= 20) { notice.value = '每轮最多选择 20 个附件。'; return }
      drafts.value.push({ clientId: attachment.client_id, filename: attachment.filename, attachment })
    } catch (error) { if (version === generation) notice.value = attachmentError(error) }
  }
  function clearSent(entries: DraftAttachment[]) { const ids = new Set(entries.map(item => item.clientId)); drafts.value = drafts.value.filter(item => !ids.has(item.clientId)) }
  function reset() { generation++; drafts.value = []; library.value = {}; notice.value = ''; uncertainBatches.clear(); retryKeys.clear(); uploading = undefined }
  const timer = setInterval(() => {
    now.value = Date.now()
    if (Object.values(library.value).some(item => ['queued', 'parsing'].includes(item.parse_status))) void refresh()
  }, 2000)
  onBeforeUnmount(() => { generation++; clearInterval(timer) })
  return { drafts, library, notice, now, blocked, add, remove, retry, flush, refresh, reuse, clearSent, reset }
}
