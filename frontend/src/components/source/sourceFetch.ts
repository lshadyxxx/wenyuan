// Private, same-origin source boundary shared by original readers.
const limit = 25 * 1024 * 1024
export function safeSourceUrl(value: string) {
  const url = new URL(value, window.location.origin)
  if (url.origin !== window.location.origin || !(/^\/api\/v1\/files\/[^/]+$/.test(url.pathname) || /^\/api\/v1\/sessions\/[^/]+\/attachments\/[^/]+\/original$/.test(url.pathname))) throw new Error('原文件地址不可用于安全预览。')
  url.hash = ''
  return url.pathname + url.search
}
export async function fetchSource(value: string, signal: AbortSignal) {
  const url = safeSourceUrl(value)
  const response = await fetch(url, { signal, cache: 'no-store', redirect: 'error' })
  if (!response.ok) throw new Error(response.status === 409 ? '原文件版本不一致，请刷新后核对。' : response.status === 410 ? '附件原文件已过期，请重新上传；历史采用文字仍保留。' : response.status === 404 ? '原文件已删除或不可访问。' : '原文件暂时不可读取，请重试。')
  const buffer = await readLimited(response, signal)
  if (!buffer.byteLength) throw new Error('原文件为空，无法预览。')
  return buffer
}
export async function readLimited(response: Response, signal: AbortSignal, label = '原文件', maxBytes = limit) {
  if (Number(response.headers.get('content-length')) > maxBytes) throw new Error(label + '超过预览上限，请下载核对。')
  if (!response.body) throw new Error('原文件响应为空，请重试。')
  const reader = response.body.getReader(), chunks: Uint8Array[] = []
  let size = 0
  try {
    while (true) {
      const { value, done } = await reader.read()
      if (signal.aborted) throw new Error('读取已取消。')
      if (done) break
      size += value.byteLength
      if (size > maxBytes) throw new Error(label + '超过预览上限，请下载核对。')
      chunks.push(value)
    }
  } finally { await reader.cancel().catch(() => {}) }
  const output = new Uint8Array(size); let at = 0
  for (const chunk of chunks) { output.set(chunk, at); at += chunk.length }
  return output.buffer
}
