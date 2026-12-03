import { escapeHtml } from '../../utils/draftMarkdown'
import { readLocator } from '../../utils/sourceLocator'
import { unit, type PreviewModel } from './previewModel'
import { readLimited, safeSourceUrl } from './sourceFetch'

export interface ExtractedView {
  source_version: string; attempt_id: string; generation_id: string | null; current: boolean;
  units: Array<{ text: string; locator: unknown }>; diagnostics: Array<{ message: string }>; warnings: string[];
  manifest: { entries?: Array<{ locator: unknown; target: { kind: string; page_number?: number; artifact?: string; label?: string; member?: { filename: string } } }> } | null;
  resources: Array<{ reference: string; url: string; sha256: string; media_type: string }>;
}

// JSON object key order does not change the identity of a source locator.
export function locatorIdentity(value: unknown): string {
  if (Array.isArray(value)) return '[' + value.map(locatorIdentity).join(',') + ']'
  if (value && typeof value === 'object') {
    const entries = Object.entries(value).filter(([, item]) => item != null).sort(([a], [b]) => a.localeCompare(b))
    return '{' + entries.map(([key, item]) => JSON.stringify(key) + ':' + locatorIdentity(item)).join(',') + '}'
  }
  return JSON.stringify(value) ?? 'null'
}

async function fetchExtractedView(url: string, signal: AbortSignal, generationId?: string, attemptId?: string): Promise<ExtractedView> {
  const original = new URL(safeSourceUrl(url), window.location.origin)
  const version = original.searchParams.get('version')
  if (!version || !/^[0-9a-f]{64}$/.test(version)) throw new Error('结构预览需要固定原件版本，请刷新文档后重试。')
  const query = new URLSearchParams({ version })
  if (generationId) query.set('generation_id', generationId)
  if (attemptId) query.set('attempt_id', attemptId)
  const attachment = original.pathname.match(/^(\/api\/v1\/sessions\/[^/]+\/attachments\/[^/]+)\/original$/)
  const path = attachment ? attachment[1] + '/source' : original.pathname + '/view'
  const response = await fetch(path + '?' + query, { signal, cache: 'no-store', redirect: 'error' })
  if (!response.ok) throw new Error(response.status === 404 ? '此来源尚无可核验的结构预览，可查看已采用文字或下载原件。' : '来源预览读取或身份核验失败，请重试。')
  const raw = JSON.parse(new TextDecoder().decode(await readLimited(response, signal, '结构预览', 16 * 1024 * 1024)))
  if (attachment && (raw.attachment_id !== attachment[1]!.split('/').at(-1) || raw.session_id !== attachment[1]!.split('/')[4])) throw new Error('预览不属于此会话附件。')
  const view = { ...raw, warnings: raw.warnings || [], source_version: attachment ? raw.source_hash : raw.source_version } as ExtractedView
  if (view.source_version !== version || generationId && view.generation_id !== generationId || attemptId && view.attempt_id !== attemptId) throw new Error('预览版本与请求的冻结来源不一致。')
  return view
}

export async function originalImageModel(url: string, bytes: ArrayBuffer, signal: AbortSignal, generationId?: string, attemptId?: string): Promise<PreviewModel> {
  if (!generationId && !attemptId) throw new Error('历史引用缺少解析尝试身份，不能猜测原图资源；可下载原件核对。')
  const view = await fetchExtractedView(url, signal, generationId, attemptId)
  const digest = await crypto.subtle.digest('SHA-256', bytes)
  const hash = Array.from(new Uint8Array(digest)).map(value => value.toString(16).padStart(2, '0')).join('')
  if (hash !== view.source_version) throw new Error('原图内容与冻结来源版本不一致。')
  const names = new Set(view.resources.filter(item => item.sha256 === hash && /^image\/(png|jpeg)$/.test(item.media_type)).map(item => item.reference))
  const resources = new Set(view.units.flatMap(item => {
    const locator = readLocator(item.locator)
    return locator?.kind === 'image' && names.has(locator.resource) ? [locator.resource] : []
  }))
  return {
    units: Array.from(resources, resource => unit({ kind: 'image', resource }, '', '')),
    notices: ['原图资源已按冻结解析尝试与内容 hash 核验；仅提供图片区域核对，不将 OCR 或描述冒充精确文字高亮。', ...(resources.size ? [] : ['此解析尝试没有可核验的原图资源位置，请下载原件核对。'])],
  }
}

export async function extractedModel(url: string, signal: AbortSignal, generationId?: string, attemptId?: string): Promise<{ model: PreviewModel; images: Record<string, string>; release: () => void }> {
  const view = await fetchExtractedView(url, signal, generationId, attemptId)
  const notices = ['以下是此解析尝试保存的文字和来源结构；转换结果不代表原件页码或版式。', ...view.diagnostics.map(item => item.message), ...view.warnings]
  const entries = new Map(view.manifest?.entries?.map(entry => [locatorIdentity(entry.locator), entry]))
  const units = view.units.map(item => {
    const locator = readLocator(item.locator)
    if (!locator) throw new Error('来源结构无效，不能猜测定位。')
    const target = entries.get(locatorIdentity(item.locator))?.target
    const label = target?.kind === 'original_page' ? `原 TIFF 第 ${target.page_number} 页` : target?.kind === 'archive_member' ? `原件成员：${target.member?.filename || ''}` : target?.kind === 'derived_position' ? `派生文件：${target.artifact || ''}（${target.label || '位置仅适用于派生内容'}）` : ''
    return unit(locator, `<p>${escapeHtml(item.text).replace(/\r?\n/g, '<br>')}</p>${label ? `<small>${escapeHtml(label)}</small>` : ''}`, item.text)
  })
  const images: Record<string, string> = {}, created: string[] = []
  const release = () => { for (const value of created) URL.revokeObjectURL(value) }
  try {
    const names = new Set(units.flatMap(item => item.locator.kind === 'image' ? [item.locator.resource] : []))
    let total = 0
    for (const name of names) {
      const resource = view.resources.find(item => item.reference === name)
      if (!resource || !/^image\/(png|jpeg|webp|gif|bmp)$/.test(resource.media_type)) continue
      const resourceUrl = new URL(resource.url, window.location.origin)
      const original = new URL(safeSourceUrl(url), window.location.origin)
      const attachment = original.pathname.match(/^(\/api\/v1\/sessions\/[^/]+\/attachments\/[^/]+)\/original$/)
      const sameResource = attachment ? resourceUrl.pathname.startsWith(attachment[1] + '/resources/')
        && resourceUrl.searchParams.get('version') === view.source_version
        && resourceUrl.searchParams.get('attempt_id') === view.attempt_id
        && resourceUrl.searchParams.get('generation_id') === view.generation_id
        : /^\/api\/v1\/documents\/[^/]+\/artifacts\/[^/]+$/.test(resourceUrl.pathname)
      if (resourceUrl.origin !== window.location.origin || !sameResource) throw new Error('图片来源地址不安全。')
      const image = await fetch(resourceUrl.pathname + resourceUrl.search, { signal, cache: 'no-store', redirect: 'error' })
      if (!image.ok) throw new Error('来源图片读取失败。')
      const bytes = await readLimited(image, signal, '来源图片', 25 * 1024 * 1024 - total); total += bytes.byteLength
      const digest = await crypto.subtle.digest('SHA-256', bytes)
      const hash = Array.from(new Uint8Array(digest)).map(v => v.toString(16).padStart(2, '0')).join('')
      if (hash !== resource.sha256) throw new Error('来源图片校验失败。')
      const objectUrl = URL.createObjectURL(new Blob([bytes], { type: resource.media_type })); images[name] = objectUrl; created.push(objectUrl)
    }
    return { model: { units, notices }, images, release }
  } catch (error) { release(); throw error }
}
