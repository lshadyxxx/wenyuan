export function filters(topicId: string, status: string, offset = 0) {
  return { topicId, status, offset, limit: 50, matchStatus: status ? 'display' as const : undefined }
}

export function mergeItems<T extends { id: string }>(before: T[], page: T[]) {
  return [...new Map([...before, ...page].map(row => [row.id, row])).values()]
}

export function visibleText(item: { status: string; deleted_at?: string | null; current_revision: { text: string | null; redacted?: boolean } | null }) {
  if (item.deleted_at || item.status === 'deleted') return ''
  if (item.status === 'invalidated') return '来源已撤销'
  return !item.current_revision?.redacted && item.current_revision?.text || '正文已脱敏或不可用'
}
