export type ReplayActivity = {
  group: string
  key: string
  text: string
  status: 'busy' | 'done' | 'warn'
  at: number
  duration?: number
}

export const MAX_ACTIVITIES = 40

function replayItem(items: ReplayActivity[], group: string, text: string, at: number) {
  if (!text || items[items.length - 1]?.group === group) return
  items.push({ group, key: `${group}:replay:${items.length}`, text, status: 'done', at })
}

/**
 * Rebuilds the activity feed from a `/runs/{id}/events` SSE body.
 *
 * Malformed lines and events for another run are ignored. An empty result is
 * returned when the body carries no replayable events; the caller decides
 * whether that is an error. A non-succeeded terminal run marks the last row
 * warn so a failed replay never looks like a successful one.
 */
export function parseRunEvents(
  body: string,
  runId: string,
  initialRunState: string | null | undefined,
  stageLabel: (stage: string) => string,
  compactionLabel: (value: any) => string,
): { rows: ReplayActivity[]; finished: string | null | undefined } {
  const rows: ReplayActivity[] = []
  let kind = '', finished = initialRunState
  for (const line of body.split(/\r?\n/)) {
    if (line.startsWith('event:')) { kind = line.slice(6).trim(); continue }
    if (!line.startsWith('data:')) continue
    let envelope: any
    try { envelope = JSON.parse(line.slice(5).trim()) } catch { continue }
    if (!envelope || envelope.run_id !== runId) continue
    const at = Date.parse(envelope.time) || Date.now()
    if (kind === 'stage_changed') {
      const stage = String(envelope.data?.stage || '')
      replayItem(rows, `stage:${stage}`, stageLabel(stage), at)
    } else if (kind === 'activity') {
      replayItem(rows, `activity:${envelope.seq}`, String(envelope.data?.text || '正在处理'), at)
    } else if (kind === 'history_compaction') {
      replayItem(rows, 'compaction', compactionLabel(envelope.data), at)
    } else if (kind === 'run_finished') {
      finished = envelope.data?.run_state || finished
    }
  }
  rows.forEach((row, index) => {
    row.duration = index + 1 < rows.length ? Math.max(0, rows[index + 1].at - row.at) : 0
  })
  if (finished && finished !== 'succeeded' && rows.length) rows[rows.length - 1].status = 'warn'
  return { rows, finished }
}
