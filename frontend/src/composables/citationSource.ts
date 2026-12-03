import { computed, onBeforeUnmount, ref, watch } from 'vue'
import type { CitationEvidence, Evidence, SourceReference } from '../api/qa'

/** File availability is a front-end-only check on the frozen URL; it never edits frozen evidence. */
export type SourceFileStatus =
  | 'idle' | 'checking' | 'ready' | 'identity_missing' | 'expired'
  | 'inaccessible' | 'version_mismatch' | 'network_error' | 'http_error'

export type SourceFileState = {
  status: SourceFileStatus
  httpStatus?: number
  checkedAt?: number
  url?: string
}

export function frozenEvidence(evidence: CitationEvidence): SourceReference | undefined {
  return 'version' in evidence && evidence.version === 2 ? evidence as SourceReference : undefined
}

/** Same classification as api/qa.ts sourceKind(), kept local so the rule module has no API import. */
function kindOf(evidence: CitationEvidence): 'attachment' | 'knowledge_base' {
  return 'source_kind' in evidence && evidence.source_kind === 'attachment' ? 'attachment' : 'knowledge_base'
}

/** Legacy knowledge evidence has no attempt/generation identity; attachments use only frozen v2 sources. */
export function missingSourceIdentity(evidence: CitationEvidence): boolean {
  const frozen = frozenEvidence(evidence)
  return !!frozen && (!frozen.attempt_id || !frozen.generation_id || !frozen.source_hash)
}

/** Keep the exact frozen URL and identity parameters; never substitute the latest version. */
export function sourceUrlFor(evidence: CitationEvidence): string {
  const frozen = frozenEvidence(evidence)
  const legacy = kindOf(evidence) === 'attachment' ? undefined : evidence as Evidence
  const params = new URLSearchParams()
  const version = frozen?.source_hash || legacy?.source_version
  if (version) params.set('version', version)
  if (frozen?.attempt_id) params.set('attempt_id', frozen.attempt_id)
  if (frozen?.generation_id) params.set('generation_id', frozen.generation_id)
  const attachment = 'source_kind' in evidence && evidence.source_kind === 'attachment'
  const path = attachment
    ? '/api/v1/sessions/' + encodeURIComponent(evidence.session_id) + '/attachments/' + encodeURIComponent(evidence.attachment_id) + '/original'
    : '/api/v1/files/' + encodeURIComponent(legacy?.source_object_id || '')
  return path + (params.size ? '?' + params.toString() : '')
}

export function classifyHead(status: number): SourceFileStatus {
  if (status >= 200 && status < 300) return 'ready'
  if (status === 410) return 'expired'
  if (status === 404 || status === 401 || status === 403) return 'inaccessible'
  if (status === 409) return 'version_mismatch'
  return 'http_error'
}

export function retryableFileStatus(status: SourceFileStatus): boolean {
  return ['expired', 'inaccessible', 'version_mismatch', 'network_error', 'http_error'].includes(status)
}

export function fileStatusMessage(state: SourceFileState): string {
  switch (state.status) {
    case 'idle': return '尚未核对原文件；冻结正文可先阅读。'
    case 'checking': return '正在核对原文件…冻结正文可先阅读。'
    case 'ready': return '已核对到冻结原件；打开预览仍以实际读取结果为准。'
    case 'identity_missing': return '历史来源缺少冻结的原件 hash、attempt 或 generation，不能借用当前内容预览；本轮采用文字仍保留。'
    case 'expired': return '原文件已过期；本轮历史采用文字仍保留，重新上传不会修复旧引用身份。'
    case 'inaccessible': return state.httpStatus === 404
      ? '原文件当前不可访问（404）；不能据此判断删除原因，本轮引用正文仍保留。'
      : state.httpStatus === 401 || state.httpStatus === 403
        ? '当前账号无权访问原文件（' + state.httpStatus + '）；本轮引用正文仍保留。'
        : '原文件当前不可访问；本轮引用正文仍保留。'
    case 'version_mismatch': return '原文件版本与本轮引用不一致；不能移除冻结参数重试，本轮引用正文仍保留。'
    case 'network_error': return '无法连接原文件服务或读取超时，可重试；不能据此判断文件不存在。'
    case 'http_error': return '原文件检查返回状态 ' + (state.httpStatus ?? '未知') + '；本轮引用正文仍保留。'
  }
}

/**
 * HEAD lifecycle for exactly one selected source. A new selection or unmount aborts the
 * previous request and sequences late responses out, so the panel never shows stale ready.
 */
export function useCitationSource(evidence: { readonly value: CitationEvidence | undefined }) {
  const state = ref<SourceFileState>({ status: 'idle' })
  const url = computed(() => evidence.value ? sourceUrlFor(evidence.value) : '')
  let controller: AbortController | undefined
  let serial = 0

  function reset() {
    serial++
    controller?.abort()
    controller = undefined
    state.value = { status: 'idle' }
  }

  async function check() {
    const value = evidence.value
    const target = url.value
    serial++
    controller?.abort()
    controller = undefined
    if (!value) { state.value = { status: 'idle' }; return }
    if (missingSourceIdentity(value)) {
      state.value = { status: 'identity_missing', url: target, checkedAt: Date.now() }
      return
    }
    const request = new AbortController()
    const token = serial
    controller = request
    state.value = { status: 'checking', url: target, checkedAt: Date.now() }
    const timer = setTimeout(() => request.abort(), 15000)
    try {
      const response = await fetch(target, { method: 'HEAD', cache: 'no-store', redirect: 'error', signal: request.signal })
      if (controller !== request || token !== serial) return
      state.value = {
        status: classifyHead(response.status),
        httpStatus: response.status,
        checkedAt: Date.now(),
        url: target,
      }
    } catch {
      if (controller === request && token === serial) {
        state.value = { status: 'network_error', checkedAt: Date.now(), url: target }
      }
    } finally {
      clearTimeout(timer)
      if (controller === request) controller = undefined
    }
  }

  watch(() => evidence.value, () => { reset(); if (evidence.value) void check() }, { immediate: true })
  onBeforeUnmount(reset)
  return { state, url, check, reset }
}
