import { request } from './client'
import type { ApiSchemas } from './generated'
export type ChatSession = ApiSchemas['SessionResponse']
export type ChatMessage = ApiSchemas['MessageResponse']
export type EvidenceLocation = Partial<ApiSchemas['SourceLocation']> & { span_start?: number; span_end?: number; text_offset_basis?: 'normalized_full_text' }
export interface EvidenceSegment {
  chunk_id: string; chunk_seq?: number; revision_id: string; revision?: number; actual_text: string;
  source_locations?: EvidenceLocation[]; precise_location?: boolean;
  content_hash: string; page_ranges?: Array<{ start: number; end: number }>; location_status?: string;
}
export interface Evidence {
  ref_no: number; actual_text: string; knowledge_base_name: string; document_name: string;
  source_object_id: string; revision_id: string; content_hash: string; location_status: string;
  source_locations?: EvidenceLocation[]; source_format?: string; precise_location?: boolean;
  page_ranges?: Array<{ start: number; end: number }>; source_version?: string; source_page_count?: number; segments?: EvidenceSegment[];
}
// Frozen Q2 source v2. Attachment identities deliberately have no Document/KB fields.
export interface SourceReferenceBase {
  version: 2; source_kind: 'attachment' | 'knowledge_base'; ref_no: number;
  filename: string; source_format: string; source_hash: string;
  attempt_id: string | null; generation_id: string | null; actual_text: string;
  content_hash: string; source_locations: EvidenceLocation[]; location_status: string;
  precise_location: boolean; coverage: Record<string, unknown>;
  span_start?: number; span_end?: number; text_offset_basis?: 'normalized_full_text';
}
export interface AttachmentEvidence extends SourceReferenceBase {
  source_kind: 'attachment'; attachment_id: string; session_id: string;
}
export type KnowledgeEvidence = SourceReferenceBase & Evidence & { source_kind: 'knowledge_base' }
export type SourceReference = AttachmentEvidence | KnowledgeEvidence
export type CitationEvidence = Evidence | SourceReference
export type TurnContext = Required<Omit<ApiSchemas['TurnContext'], 'skill_trace'>> & Pick<ApiSchemas['TurnContext'], 'skill_trace'>
export const sourceKind = (value: CitationEvidence) => 'source_kind' in value ? value.source_kind : 'knowledge_base'
export const sourceName = (value: CitationEvidence) => 'filename' in value ? value.filename : value.document_name
export function messageReferences(message: ChatMessage): CitationEvidence[] {
  const values = message.source_references?.length ? message.source_references : message.knowledge_references
  const seen = new Set<number>()
  return (values || []).filter(value => {
    if (!value || typeof value !== 'object' || !Number.isSafeInteger(value.ref_no) || Number(value.ref_no) < 1 || typeof value.actual_text !== 'string' || seen.has(Number(value.ref_no))) return false
    if (value.source_kind && !['attachment', 'knowledge_base'].includes(String(value.source_kind))) return false
    seen.add(Number(value.ref_no)); return true
  }) as unknown as CitationEvidence[]
}
export function messageContext(message: ChatMessage): TurnContext | null {
  const value = message.turn_context
  if (value?.version !== 2 || value.run_id !== message.id || !['pending', 'frozen'].includes(String(value.state))) return null
  return { selected_knowledge_base_ids: [], selected_attachment_ids: [], retrieved: [], included: [], skipped: [], prompt_messages: [], cited_ref_nos: [], coverage: {}, frozen_at: null, ...value } as unknown as TurnContext
}
export const getRunContext = (id: string) => request<TurnContext>(`/api/v1/runs/${encodeURIComponent(id)}/context`)
export function listSessions(cursor?: string, options: { limit?: number; title?: string; signal?: AbortSignal } = {}) {
  const params = new URLSearchParams({ limit: String(options.limit ?? 30) })
  if (cursor) params.set('cursor', cursor)
  if (options.title) params.set('title', options.title)
  return request<ApiSchemas['SessionPage']>(`/api/v1/sessions?${params}`, { signal: options.signal })
}
export const createSession = () => request<ChatSession>('/api/v1/sessions', { method: 'POST', body: '{}' })
export const getSession = (id: string) => request<ChatSession>(`/api/v1/sessions/${id}`)
export const getRun = (id: string) => request<ChatMessage>(`/api/v1/runs/${id}`)
export const getMessages = (id: string, cursor?: string) => request<ApiSchemas['MessagePage']>(`/api/v1/sessions/${id}/messages?limit=50&order=desc${cursor ? '&cursor=' + encodeURIComponent(cursor) : ''}`)
export const askQuestion = (id: string, requestId: string, question: string, kbIds: string[], attachmentIds: string[] = [], continuation: Pick<ApiSchemas['QuestionCreate'], 'clarification_of' | 'suggestion_of' | 'skill_suggestion_of'> = {}, memory: { memory_topic_id?: string | null; clear_memory_topic?: boolean } = {}, skillId: string | null = null, skillTurn: ApiSchemas['SkillTurn'] | null = null, skillSelection: 'explicit' | 'default' = 'explicit') => request<ApiSchemas['QuestionResponse']>(`/api/v1/sessions/${id}/questions`, {
  method: 'POST', body: JSON.stringify({ request_id: requestId, question, knowledge_base_ids: kbIds, attachment_ids: attachmentIds, skill_id: skillId, skill_turn: skillTurn, skill_selection: skillSelection, ...continuation, ...memory } satisfies ApiSchemas['QuestionCreate']),
})

export const stopRun = (id: string) => request<ChatMessage>(`/api/v1/runs/${id}/stop`, { method: 'POST' })
export const retryRun = (id: string, requestId: string) => request<ApiSchemas['QuestionResponse']>(`/api/v1/runs/${id}/retry`, {
  method: 'POST', body: JSON.stringify({ request_id: requestId }),
})

export interface SkillTaskView {
  id: string; session_id: string; skill_id: string; name: string; display_name: string;
  expires_at?: string; ended_at?: string | null; outcome?: string; permitted_actions?: string[];
  status: string; version: number; parameters: Record<string, unknown>; field_sources: Record<string, unknown>;
  scope: string[]; result_run_id: string | null; last_run_id: string | null;
  input_schema: { properties?: Record<string, { type?: string; description?: string }> };
  interaction: { id: string; kind: string; task_version: number; payload: { question: string; fields?: string[]; parameters?: Record<string, unknown>; options?: Array<{ id: string; label: string; description?: string }>; differences?: { tool: string; before: unknown; after: unknown }[]; scope_evidence?: {field:string;sources:{source:string;quote:string}[]}[]; allow_other?: boolean; allow_skip?: boolean } } | null;
}
export const getSkillTasks = (sid: string) => request<{ items: SkillTaskView[]; active_task: SkillTaskView | null; selection_revision: number }>(`/api/v1/sessions/${sid}/skill-tasks`)
export const getSkillTask = (id: string) => request<SkillTaskView>(`/api/v1/skill-tasks/${id}`)
export const respondSkillTask = (taskId: string, reply: ApiSchemas['InteractionReply']) => request<ApiSchemas['QuestionResponse']>(`/api/v1/skill-tasks/${taskId}/respond`, { method: 'POST', body: JSON.stringify(reply) })

export interface TaskCommandResult { command_id: string; status: string; task: SkillTaskView | null; target_session_id: string | null; resume_request_id: string | null; resume_status?: string | null; resume_run_id?: string | null; error_code?: string | null }
export const controlSkillTask = (taskId: string, payload: { command_id: string; source_session_id: string; expected_version: number; expected_selection_revision: number; action: 'pause' | 'resume' | 'close' | 'transfer_to_new_session' }) => request<TaskCommandResult>(`/api/v1/skill-tasks/${taskId}/commands`, { method: 'POST', body: JSON.stringify(payload) })
export const getSkillCommand = (id: string) => request<TaskCommandResult>(`/api/v1/skill-task-commands/${id}`)
