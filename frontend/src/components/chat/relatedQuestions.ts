export interface RelatedQuestion { id: string; question: string; evidence_keys: string[]; source_manifest_sha256: string }
export type Continuation = { clarification_of: string } | { suggestion_of: { run_id: string; suggestion_id: string } }
const uuid = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i
export function relatedQuestions(message: { id: string; run_state: unknown; result_context?: Record<string, any>; turn_context?: Record<string, any> }): RelatedQuestion[] {
  const result = message.result_context, frozen = message.turn_context
  if (message.run_state !== 'succeeded' || result?.version !== 1 || result.related_questions_status !== 'ready' || frozen?.state !== 'frozen' || frozen.run_id !== message.id || !Array.isArray(result.related_questions)) return []
  const manifest = frozen.coverage?.evidence_review?.source_manifest_sha256
  const keys = frozen.coverage?.evidence_keys
  if (typeof manifest !== 'string' || !/^[a-f0-9]{64}$/.test(manifest) || !Array.isArray(keys) || !keys.length) return []
  const seen = new Set<string>()
  return result.related_questions.filter((item: any) => {
    if (!item || typeof item.id !== 'string' || !uuid.test(item.id) || seen.has(item.id) || typeof item.question !== 'string' || !item.question.trim() || item.question.length > 4000 || item.source_manifest_sha256 !== manifest || !Array.isArray(item.evidence_keys) || !item.evidence_keys.length || !item.evidence_keys.every((key: unknown) => typeof key === 'string' && keys.includes(key))) return false
    seen.add(item.id); return true
  }).slice(0, 3)
}
export function offerQuestion(draft: string, candidate: RelatedQuestion, replace = false) {
  return draft.trim() && !replace ? { draft, needsConfirmation: true } : { draft: candidate.question, needsConfirmation: false }
}
export function continuationKey(value: Continuation | null) { return value ? JSON.stringify(value) : '' }
export function clarificationQuestion(context: Record<string, any> | undefined): string {
  return typeof context?.clarification?.question === 'string' ? context.clarification.question : ''
}
export interface SkillOption { entry_id: string; name: string }
export interface TaskResult { task_id: string; outcome: string; limitations: string[]; actual_route?: string; error?: Record<string, string> | null; skill_options?: SkillOption[]; suggested_question?: string | null }
export interface SkillSuggestion { task_id: string; skill_options: SkillOption[]; suggested_question: string }
export function taskResults(context: Record<string, any> | undefined): TaskResult[] {
  if (context?.version !== 1 || !Array.isArray(context.task_results)) return []
  return context.task_results.filter((item: any) => item && /^t[1-9][0-9]*$/.test(item.task_id) && ['ready', 'needs_clarification', 'needs_source', 'capability_gap', 'source_conflict', 'coverage_gap', 'unsupported', 'technical_error', 'needs_skill_selection'].includes(item.outcome)).slice(0, 6)
}
// Offers the planner matched to a granted Skill; the server rechecks every choice.
export function skillSuggestions(context: Record<string, any> | undefined): SkillSuggestion[] {
  return taskResults(context).flatMap(task => {
    const options = Array.isArray(task.skill_options) ? task.skill_options.filter(item => item && uuid.test(String(item.entry_id)) && typeof item.name === 'string' && item.name.trim()).slice(0, 3) : []
    const question = typeof task.suggested_question === 'string' ? task.suggested_question.trim() : ''
    return task.outcome === 'needs_skill_selection' && options.length && question && question.length <= 4000
      ? [{ task_id: task.task_id, skill_options: options, suggested_question: question }] : []
  })
}
const taskSummaries: Record<string, string> = {
  needs_clarification: '请补充需要处理的对象或适用条件。',
  needs_source: '还需要相关资料，才能回答这个问题。',
  capability_gap: '目前还无法完成这个请求，所需功能暂不可用。',
  source_conflict: '资料中的信息存在分歧，需要先确认。',
  coverage_gap: '现有资料不完整，暂时无法给出完整结论。',
  unsupported: '现有资料不足以支持这个结论。',
  technical_error: '这次未能完成回答核验，请重试。',
  needs_skill_selection: '这个问题可以交给 Skill 处理。',
}
const genericLimitations = new Set([
  '当前未交付该任务所需能力。',
  '该执行路径尚未交付，未生成任务结论。',
])

function taskSummary(task: { outcome: string; actual_route?: string; error?: Record<string, string> | null; limitations?: string[] }) {
  if (task.outcome === 'needs_skill_selection' && typeof task.limitations?.[0] === 'string' && task.limitations[0].trim()) return task.limitations[0]
  if (task.actual_route === 'skill_execution' && typeof task.error?.message === 'string' && task.error.message.trim()) return task.error.message
  return task.actual_route === 'memory_operation' && task.outcome === 'capability_gap'
    ? '请在个人记忆页查看和管理已保存的内容。'
    : taskSummaries[task.outcome]
}

export function taskAnswerNotes(context: Record<string, any> | undefined, answer: string): string[] {
  const notes: string[] = []
  const question = clarificationQuestion(context)
  for (const task of taskResults(context)) {
    const summary = task.outcome === 'needs_clarification' && question
      ? question
      : taskSummary(task)
    if (summary) notes.push(summary)
    if (Array.isArray(task.limitations)) {
      notes.push(...task.limitations.filter(text => typeof text === 'string' && !genericLimitations.has(text)))
    }
  }
  return [...new Set(notes)].filter(note => note.trim() && !answer.includes(note))
}

// Recognize the application-generated fallback exactly. Model answers and
// answers with additional content keep their original text.
export function taskAnswerText(content: string, context: Record<string, any> | undefined) {
  const results = taskResults(context)
  if (!results.length || results.some(task => !Array.isArray(task.limitations))) return content
  const labels: Record<string, string> = {
    needs_clarification: '需要澄清', needs_source: '需要补充资料', capability_gap: '能力尚未交付',
    source_conflict: '资料存在待确认分歧', coverage_gap: '资料覆盖不足',
    unsupported: '现有资料不能支持结论', technical_error: '本轮未能完成证据验证',
    needs_skill_selection: '可用 Skill 处理',
  }
  const lines = results.map(task => task.outcome === 'needs_skill_selection' && task.limitations.length
    ? task.limitations.join('；')
    : `${task.task_id}：${labels[task.outcome] || task.outcome}${task.limitations.length ? '；' + task.limitations.join('；') : ''}`)
  const question = clarificationQuestion(context)
  if (question) lines.push(question)
  if (content.trim() !== lines.join('\n')) return content
  return results.map((task, index) => {
    const summary = task.outcome === 'needs_clarification' && question ? question : taskSummary(task) || '请求已处理。'
    const details = task.limitations.filter(text => !genericLimitations.has(text) && text !== summary)
    return `${results.length > 1 ? `第 ${index + 1} 项请求\n` : ''}${[summary, ...details].join('\n')}`
  }).join('\n\n')
}
