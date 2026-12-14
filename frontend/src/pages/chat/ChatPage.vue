<script setup lang="ts">
import { computed, h, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ApiError } from '../../api/client'
import { MessagePlugin } from 'tdesign-vue-next'
import { listSkills, type CapabilityEntry } from '../../api/capabilities'
import SkillSources from '../../components/chat/SkillSources.vue'
import SkillTaskPanel from '../../components/chat/SkillTaskPanel.vue'
import SkillTaskDock from '../../components/chat/SkillTaskDock.vue'
import { getSkillTasks, getSkillTask, respondSkillTask, controlSkillTask, getSkillCommand, type SkillTaskView } from '../../api/qa'
import type { ApiSchemas } from '../../api/generated'
import WorkspaceShell from '../../components/shared/WorkspaceShell.vue'
import AppIcon from '../../components/shared/AppIcon.vue'
import ChatHistory from '../../components/chat/ChatHistory.vue'
import AnswerMarkdown from '../../components/chat/AnswerMarkdown.vue'
import { citationNumbers, citationParts, modelAnswerOffset } from '../../components/chat/citations'
import { planAnswerMarkdown, type AnswerMarkdownButtonEntry, type AnswerMarkdownPlan } from '../../utils/answerMarkdown'
import { renderInlineMarkdown } from '../../utils/draftMarkdown'
import { MAX_ACTIVITIES, parseRunEvents } from '../../utils/runEvents'
import { listKnowledgeBases, type KnowledgeBase } from '../../api/knowledgeBases'
import { askQuestion, stopRun, retryRun, createSession, getMessages, getRun, getSession, listSessions, type ChatMessage, type ChatSession, type CitationEvidence, messageReferences, messageContext, sourceKind, sourceName } from '../../api/qa'
import LiveCitationDrawer from '../../components/chat/LiveCitationDrawer.vue'
import TurnContextDrawer from '../../components/chat/TurnContextDrawer.vue'
import CitationEvidenceRail from '../../components/chat/CitationEvidenceRail.vue'
import ModalSurface from '../../components/shared/ModalSurface.vue'
import WorkspaceSidebarContent from '../../components/shared/WorkspaceSidebarContent.vue'
import { useWideRef } from '../../composables/useChatLayout'
import {
  answerContainerId, answerListCitationId, citedReferences, contextCitationId,
  formatRefNo, inlineCitationId, pickReturnTarget, selectionValid,
  type EvidenceOrigin, type EvidenceSelection, type ReturnTargetEntry,
} from '../../components/chat/evidenceSelection'
import ChatComposer from '../../components/chat/ChatComposer.vue'
import ChatStarters from '../../components/chat/ChatStarters.vue'
import WorkspaceTopbar from '../../components/shared/WorkspaceTopbar.vue'
import { isAdmin } from '../../api/auth'
import { useServiceReadiness } from '../../composables/useServiceReadiness'
import RelatedQuestions from '../../components/chat/RelatedQuestions.vue'
import { relatedQuestions, offerQuestion, continuationKey, taskResults, taskAnswerText, taskAnswerNotes, clarificationQuestion, skillSuggestions, type RelatedQuestion, type Continuation, type SkillSuggestion } from '../../components/chat/relatedQuestions'
import AttachmentTray from '../../components/chat/AttachmentTray.vue'
import { attachmentBlocked, attachmentError, useChatUploadAttachments, type DraftAttachment } from '../../composables/chatUploadAttachments'
import { getMemoryReceipt, getRunMemory, type MemoryReceipt, type MemoryRunDetail } from '../../api/memory'

const route = useRoute(), router = useRouter()
const isWide = useWideRef()
const sessions = ref<ChatSession[]>([]), items = ref<ChatMessage[]>([]), kbs = ref<KnowledgeBase[]>([])
const skills = ref<CapabilityEntry[]>([]), skillId = ref('')
const skillCatalogLoading = ref(false), skillCatalogError = ref('')
const activeSkillTask = ref<SkillTaskView | null>(null), skillTaskError = ref('')
const skillSelection = ref<'explicit' | 'default'>('default')
const skillTasks = ref<SkillTaskView[]>([]), taskSelectionRevision = ref(0), taskControlBusy = ref(false), plainConsult = ref(false)
const taskDrafts = new Map<string,string>()
// The waiting question is already the body of the latest message; the panel then shows only the reply controls.
const taskQuestionShown = computed(() => {
  const task = activeSkillTask.value, latest = items.value[items.value.length - 1]
  const question = task?.interaction?.payload.question?.trim()
  return !!question && latest?.id === task?.last_run_id && latest?.content.trim() === question
})
let taskTimer: ReturnType<typeof setInterval> | undefined
let pendingTaskCommand: { key: string; payload: Parameters<typeof controlSkillTask>[1] } | null = null
let taskReplyPending: { key: string; id: string } | null = null
async function refreshSkillTask() {
  if (!session.value) return
  const sid = session.value.id
  try {
    const result = await getSkillTasks(sid)
    if (session.value?.id !== sid) return
    skillTasks.value = result.items
    taskSelectionRevision.value = result.selection_revision
    const endedSelection = result.items.some(task => task.status === 'ended' &&
      (task.id === activeSkillTask.value?.id || task.id === session.value?.last_request_state.skill_task_id))
    activeSkillTask.value = plainConsult.value ? null : result.active_task
    if (result.active_task && !plainConsult.value) skillId.value = result.active_task.skill_id
    else if (endedSelection && skillSelection.value === 'default') {
      skillId.value = ''
      delete session.value.last_request_state.skill_id
      delete session.value.last_request_state.skill_task_id
    }
    else if (!plainConsult.value && skillSelection.value === 'default') skillId.value = String(session.value.last_request_state.skill_id || '')
    skillTaskError.value = ''
    if (result.active_task?.last_run_id && !items.value.some(message => message.id === result.active_task!.last_run_id)) {
      const latest = await getMessages(sid)
      if (session.value?.id === sid) for (const message of latest.items) { mergeMessage(message); if (isActive(message)) subscribe(message) }
    }
  } catch (e) { skillTaskError.value = e instanceof Error ? e.message : '读取业务任务失败' }
}
async function replySkillTask(value: Omit<ApiSchemas['InteractionReply'], 'request_id' | 'expected_version' | 'interaction_id'>) {
  const task = activeSkillTask.value
  if (!task?.interaction || active.value || sending.value) return
  const key = JSON.stringify([task.id, task.version, task.interaction.id, value])
  if (taskReplyPending?.key !== key) taskReplyPending = { key, id: crypto.randomUUID() }
  sending.value = true; skillTaskError.value = ''
  const version = epoch
  try {
    const result = await respondSkillTask(task.id, { ...value, source_session_id:task.session_id, request_id: taskReplyPending.id, expected_version: task.version, interaction_id: task.interaction.id })
    if (session.value?.id !== task.session_id) return
    mergeMessage(result.user_message); mergeMessage(result.assistant_message)
    subscribe(result.assistant_message); taskReplyPending = null
    await refreshSkillTask()
  } catch (e) {
    if (version === epoch) {
      await refreshSkillTask()
      skillTaskError.value = e instanceof Error ? e.message : '提交任务回复失败'
    }
  }
  finally { if (version === epoch) sending.value = false }
}
async function exitSkillTask() {
  if (activeSkillTask.value) await taskCommand(activeSkillTask.value,'close')
}
function restartSkillTask() {
  if (!activeSkillTask.value) return
  changeSkill(activeSkillTask.value.skill_id)
  activeSkillTask.value = null
  skillTaskError.value = ''
  void nextTick(() => composer.value?.focus())
}
async function consultNormally() {
  if (activeSkillTask.value && ['running','waiting','ready'].includes(activeSkillTask.value.status)) {
    await taskCommand(activeSkillTask.value,'pause')
    if (skillTaskError.value) return
  }
  if (activeSkillTask.value) taskDrafts.set(activeSkillTask.value.id, question.value)
  plainConsult.value = true; activeSkillTask.value = null; skillId.value = ''; continuation.value = null
}
async function taskCommand(task: SkillTaskView, action: 'pause' | 'resume' | 'close' | 'transfer_to_new_session') {
  if (taskControlBusy.value) return
  taskControlBusy.value = true; skillTaskError.value = ''
  const sourceSession = session.value?.id
  if (activeSkillTask.value) taskDrafts.set(activeSkillTask.value.id, question.value)
  try {
    const key = JSON.stringify([task.id,action])
    if (!pendingTaskCommand) { try { pendingTaskCommand = JSON.parse(sessionStorage.getItem('wenyuan-task-command') || 'null') } catch {} }
    if (pendingTaskCommand?.key !== key) pendingTaskCommand = { key, payload: { command_id: crypto.randomUUID(), source_session_id:task.session_id, expected_version:task.version, expected_selection_revision:taskSelectionRevision.value, action } }
    sessionStorage.setItem('wenyuan-task-command',JSON.stringify(pendingTaskCommand))
    let result = await controlSkillTask(task.id,pendingTaskCommand.payload)
    for (let count=0; result.status === 'pending' && count<90; count++) {
      await new Promise(resolve => setTimeout(resolve,1000))
      if (session.value?.id !== sourceSession) return
      result = await getSkillCommand(result.command_id)
      await refreshSkillTask()
    }
    if (result.status === 'failed') { pendingTaskCommand=null;sessionStorage.removeItem('wenyuan-task-command');throw new Error('任务操作未完成：'+(result.error_code || '请刷新后重试')) }
    if (result.status !== 'completed') throw new Error('任务操作尚未完成，请刷新查看保存状态。')
    if (action === 'resume' || action === 'transfer_to_new_session') {
      plainConsult.value = false; skillSelection.value = 'default'
      if (result.target_session_id) {
        await router.push('/chat/'+result.target_session_id)
        await nextTick()
        while (loading.value && route.params.id === result.target_session_id) await new Promise(resolve => setTimeout(resolve,50))
      }
      await refreshSkillTask()
      question.value = taskDrafts.get(task.id) || ''
      if (result.task && !result.task.interaction) {
        for (let count=0;result.resume_status==='pending' && count<15;count++) {
          await new Promise(resolve=>setTimeout(resolve,500));result=await getSkillCommand(result.command_id)
          if (session.value?.id!==result.task?.session_id) return
        }
        if (result.resume_status==='blocked') {
          pendingTaskCommand=null; sessionStorage.removeItem('wenyuan-task-command')
          throw new Error('任务已保存，自动续接受阻：'+(result.error_code || '请检查配置后重试'))
        }
        if (!result.task) throw new Error('当前任务已不可访问，请刷新任务列表。')
        const messages = await getMessages(result.task.session_id)
        for (const message of messages.items) { mergeMessage(message); if (isActive(message)) subscribe(message) }
      }
    }
    await refreshSkillTask(); await refreshSessions()
    pendingTaskCommand = null; sessionStorage.removeItem('wenyuan-task-command')
  } catch (e) {
    if (e instanceof ApiError && e.status>=400 && e.status<500) { pendingTaskCommand=null;sessionStorage.removeItem('wenyuan-task-command') }
    skillTaskError.value = e instanceof Error ? e.message : '任务操作失败，请重试。'
  }
  finally { taskControlBusy.value = false }
}
const skillSteps = ref<Record<string, any[]>>({})
function skillResult(item: ChatMessage): { skill?: { name?: string }; external_sources?: Record<string, any>[]; agent_steps?: Record<string, any>[]; task_transfer?: { task_id: string; target_session_id: string; source_session_id: string } } { return item.result_context || {} }
async function openTransferredTask(item: ChatMessage) {
  const transfer=skillResult(item).task_transfer
  if (!transfer) return
  try { const current=await getSkillTask(transfer.task_id); await router.push('/chat/'+current.session_id) }
  catch (e) { skillTaskError.value=e instanceof Error ? e.message : '读取任务当前位置失败，请重试。' }
}
const selectedSkill = computed(() => skills.value.find(item => item.id === skillId.value))
function changeSkill(value: string) {
  if (!value) { consultNormally(); skillSelection.value = 'explicit'; return }
  plainConsult.value = false
  skillId.value = value
  skillSelection.value = 'explicit'
  if (session.value) sessionStorage.setItem('wenyuan-skill-' + session.value.id, value)
}
async function openExternal(messageId: string, key: string) {
  const target = document.getElementById('source-' + messageId + '-' + key)
  if (target instanceof HTMLElement) {
    const disclosure = target.closest('details')
    if (disclosure) disclosure.open = true
    followStream.value = false
    await nextTick()
    target.scrollIntoView({ block: 'nearest', behavior: 'auto' })
    target.focus({ preventScroll: true })
  }
}
const session = ref<ChatSession | null>(null), kbIds = ref<string[]>([]), question = ref(''), error = ref(''), connection = ref('')
const sessionCursor = ref<string | null>(null), messageCursor = ref<string | null>(null)
const historyBusy = ref(false), historyError = ref(''), olderBusy = ref(false)
const sending = ref(false), loading = ref(false), body = ref<HTMLElement>()
type Overlay = 'none' | 'evidence' | 'context' | 'history' | 'navigation'
const overlay = ref<Overlay>('none')
const evidenceVisible = ref(false)
const selection = ref<EvidenceSelection | null>(null), origin = ref<EvidenceOrigin | null>(null)
const contextFocusRefNo = ref<number | null>(null)
const followStream = ref(true)
const evidenceAnnouncement = ref('')
const STICK_THRESHOLD = 120
let contextTrigger: HTMLElement | null = null, historyTrigger: HTMLElement | null = null
const inlineEntryRefs = new Map<string, { entry: ReturnTargetEntry; element: HTMLElement }>()
let source: EventSource | undefined, epoch = 0, pending: { id: string; question: string; kb: string; attachments: string; session: string; continuation: string; skill: string } | null = null
const continuation = ref<Continuation | null>(null)
const composer = ref<InstanceType<typeof ChatComposer>>()
const evidenceRail = ref<InstanceType<typeof CitationEvidenceRail>>()
const offered = ref<{ runId: string; item: RelatedQuestion } | null>(null)
const memoryNotified = new Set<string>()
const memoryDetails = ref(new Map<string, MemoryRunDetail>())
const memoryOpen = ref(new Set<string>()), memoryLoading = ref(new Set<string>()), memoryErrors = ref(new Map<string, string>())
function chooseRelated(runId: string, item: RelatedQuestion, replace = false) {
  const choice = offerQuestion(question.value, item, replace)
  if (choice.needsConfirmation) { offered.value = { runId, item }; return }
  question.value = choice.draft; offered.value = null
  continuation.value = { suggestion_of: { run_id: runId, suggestion_id: item.id } }
  void nextTick(() => composer.value?.focus())
}
function clarify(item: ChatMessage) {
  const chosen = skills.value.find(skill => skill.name === skillResult(item).skill?.name)
  if (chosen) changeSkill(chosen.id)
  continuation.value = activeSkillTask.value?.last_run_id === item.id ? null : { clarification_of: item.id }
  offered.value = null
}
let historyEpoch = 0
let streamWatch: ReturnType<typeof setInterval> | undefined, reconnectTimer: ReturnType<typeof setTimeout> | undefined
const contextRunId = ref('')
type CompactionEvent = { status?: string; rounds?: number; covered_rounds?: number; generation?: number; reason?: string; rebuilt?: boolean; elapsed_ms?: number; timeout_seconds?: number; capacity_ratio?: number; forced?: boolean }
const compactionProgress = ref<Record<string, CompactionEvent>>({})
const contextMessage = computed(() => items.value.find(item => item.id === contextRunId.value))
const selectedMessage = computed(() => {
  const value = selection.value
  return value ? items.value.find(item => item.id === value.messageId && item.role === 'assistant') : undefined
})
const selectedReferences = computed(() => selectedMessage.value ? messageReferences(selectedMessage.value) : [])
const selectedEvidence = computed(() => {
  const value = selection.value
  return value ? selectedReferences.value.find(reference => reference.ref_no === value.refNo) : undefined
})
const selectionIsValid = computed(() => !selection.value || selectionValid(selectedReferences.value, selection.value))
const isSelected = (messageId: string, refNo: number) =>
  selection.value?.messageId === messageId && selection.value.refNo === refNo
function applyContext(runId: string, seq: number, value: Record<string, unknown>) {
  const message = items.value.find(item => item.id === runId)
  if (!message || message.last_seq !== seq || value.run_id !== runId || messageContext(message)?.state === 'frozen') return
  message.turn_context = value
}
const actionBusy = ref(''), recoveryRun = ref(''), expandedAttempts = ref(new Set<string>())
const retryRequests = new Map<string, string>()
const isActive = (item: ChatMessage) => ['queued', 'running', 'stopping'].includes(item.run_state || '')
const latestAttempts = computed(() => {
  const latest = new Map<string, ChatMessage>()
  for (const item of items.value) if (item.role === 'assistant' && item.user_message_id) {
    const old = latest.get(item.user_message_id)
    if (!old || old.attempt_no < item.attempt_no) latest.set(item.user_message_id, item)
  }
  return latest
})
const visibleItems = computed(() => {
  const output: ChatMessage[] = [], emitted = new Set<string>()
  const append = (item: ChatMessage) => { if (!emitted.has(item.id)) { output.push(item); emitted.add(item.id) } }
  for (const item of items.value) {
    if (item.role === 'user') {
      append(item)
      const attempts = items.value.filter(row => row.role === 'assistant' && row.user_message_id === item.id).sort((a, b) => a.attempt_no - b.attempt_no)
      for (const answer of attempts) if (latestAttempts.value.get(item.id)?.id === answer.id || expandedAttempts.value.has(item.id)) append(answer)
    } else if (!item.user_message_id || !items.value.some(row => row.id === item.user_message_id)) {
      if (!item.user_message_id || latestAttempts.value.get(item.user_message_id)?.id === item.id || expandedAttempts.value.has(item.user_message_id)) append(item)
    }
  }
  return output
})
const hasOlderAttempts = (item: ChatMessage) => !!item.user_message_id && item.attempt_no > 1 && latestAttempts.value.get(item.user_message_id)?.id === item.id
const isLatest = (item: ChatMessage) => !item.user_message_id || latestAttempts.value.get(item.user_message_id)?.id === item.id
function toggleAttempts(item: ChatMessage) {
  const id = item.user_message_id!
  if (expandedAttempts.value.has(id)) expandedAttempts.value.delete(id); else expandedAttempts.value.add(id)
}
function mergePage(page: { items: ChatMessage[]; related_items?: ChatMessage[] }, previous: ChatMessage[] = []) {
  const all = new Map(previous.map(item => [item.id, item]))
  for (const item of [...page.items, ...(page.related_items || [])]) {
    if (!all.has(item.id) || item.last_seq >= all.get(item.id)!.last_seq) all.set(item.id, item)
  }
  return [...all.values()].sort((a, b) => (a.created_at || '').localeCompare(b.created_at || '') || (a.created_at ? a.id.localeCompare(b.id) : 0))
}
function mergeMessage(message: ChatMessage) {
  const index = items.value.findIndex(item => item.id === message.id)
  if (index < 0) items.value.push(message)
  else if (message.last_seq >= items.value[index]!.last_seq) items.value[index] = message
}
async function stopAnswer(item: ChatMessage) {
  if (actionBusy.value) return
  const version = epoch
  actionBusy.value = item.id; error.value = ''
  try {
    const message = await stopRun(item.id)
    if (version !== epoch) return
    mergeMessage(message)
    if (!isActive(message)) { disconnect(); connection.value = ''; recoveryRun.value = ''; await refreshSessions() }
  } catch (e) { if (version === epoch) error.value = e instanceof Error ? e.message : '停止失败，请重试' }
  finally { if (version === epoch) actionBusy.value = '' }
}
async function retryAnswer(item: ChatMessage) {
  if (actionBusy.value || active.value) return
  const version = epoch
  actionBusy.value = item.id; error.value = ''
  if (!retryRequests.has(item.id)) retryRequests.set(item.id, crypto.randomUUID())
  try {
    const result = await retryRun(item.id, retryRequests.get(item.id)!)
    if (version !== epoch) return
    mergeMessage(result.user_message); mergeMessage(result.assistant_message)
    retryRequests.delete(item.id)
    if (item.user_message_id) expandedAttempts.value.delete(item.user_message_id)
    if (isActive(result.assistant_message)) subscribe(result.assistant_message)
    await refreshSessions()
  } catch (e) { if (version === epoch) error.value = e instanceof Error ? e.message : '重试失败，请再次操作' }
  finally { if (version === epoch) actionBusy.value = '' }
}
const uploads = useChatUploadAttachments(() => session.value?.id)
const { drafts, notice: attachmentNotice, now: attachmentNow } = uploads
const welcome = computed(() => !items.value.length && !loading.value && !activeSkillTask.value && (!route.params.id || !!session.value))
const { status, refreshStatus } = useServiceReadiness()
watch(welcome, visible => { if (visible && isAdmin.value) void refreshStatus() }, { immediate: true })
const hour = new Date().getHours()
const greeting = hour < 6 || hour >= 18 ? '晚上好' : hour < 12 ? '早上好' : hour < 14 ? '中午好' : '下午好'
function startQuestion(text: string, skill: string) {
  if (sending.value || loading.value || !welcome.value) return
  if (skill && (drafts.value.length || !skills.value.some(item => item.id === skill && item.executable))) return
  if (skill && skill !== skillId.value) changeSkill(skill)
  question.value = text
  void nextTick(() => composer.value?.focus())
}
const canSend = computed(() => !!question.value.trim() && !missingKbIds.value.length && !uploads.blocked.value && (!skillId.value || !!selectedSkill.value?.executable && !drafts.value.length) && !active.value && !sending.value && !loading.value)
function messageAttachments(item: ChatMessage): DraftAttachment[] {
  return (item.attachments || []).map((value, index) => {
    const id = typeof value.attachment_id === 'string' ? value.attachment_id : typeof value.id === 'string' ? value.id : ''
    const current = uploads.library.value[id]
    return { clientId: id || `${item.id}-${index}`, attachmentId: id, filename: current?.filename || String(value.filename || '历史附件'), attachment: current }
  })
}
function attachmentProgress(item: ChatMessage) {
  const progress = item.diagnostics.attachment_parsing as { ready_ids?: unknown[]; skipped?: { message?: string }[]; waiting?: boolean; timeout_seconds?: number } | undefined
  if (progress) return `${progress.waiting ? `正在等待附件解析（最多 ${progress.timeout_seconds ?? 60} 秒）` : '本轮附件等待已结束'} · 已就绪 ${progress.ready_ids?.length || 0} 项 · 跳过 ${progress.skipped?.length || 0} 项${progress.skipped?.length ? '：' + progress.skipped.map(row => row.message || '附件未就绪').join('；') : ''}`
  const context = item.turn_context
  if (context?.selected_attachment_ids instanceof Array && context.selected_attachment_ids.length) return context.state === 'frozen' ? `本轮附件上下文已固定 · 跳过 ${Array.isArray(context.skipped) ? context.skipped.length : 0} 项` : '正在准备本轮附件内容…'
  return ''
}
const kbName = (id: string) => kbs.value.find(kb => kb.id === id)?.name || '已删除或不可用的知识库'
const missingKbIds = computed(() => kbIds.value.filter(id => !kbs.value.some(kb => kb.id === id)))

const active = computed(() => items.value.some(item => ['queued', 'running', 'stopping'].includes(item.run_state || '')))
const title = computed(() => session.value?.title || '新对话')
const labels: Record<string, string> = { queued: '排队中', running: '回答中', stopping: '正在停止', succeeded: '已完成', failed: '失败', cancelled: '已停止', interrupted: '已中断' }
function skillIncomplete(item: ChatMessage) {
  return item.run_state === 'succeeded' && taskResults(item.result_context).some(task =>
    task.actual_route === 'skill_execution' && task.outcome === 'capability_gap' && task.error)
}
function needsUserInput(item: ChatMessage) {
  return item.run_state === 'succeeded' && taskResults(item.result_context).some(task =>
    task.outcome === 'needs_clarification')
}
const stages: Record<string, string> = { plan_request: '识别本轮任务', check_answer_budget: '核算完整回答预算', supplement_evidence: '补充当前范围资料', validate_scope: '核对检索范围', load_history: '读取历史', compact_history: '整理更早的对话', compaction_reply: '压缩更早的对话', prepare_query: '整理问题', retrieve: '检索资料', fuse_and_check: '核验分块资格', rerank: '重排候选', build_context: '构建上下文', freeze_evidence: '固定本轮证据', generate_answer: '生成回答', validate_citations: '校验引用', finished: '处理完成' }
const compactionFailures: Record<string, string> = { run_deadline: '处理时间不足', input_too_large: '历史内容过长', chat_token_count_unverified: '未完成精确计数核验', concurrent_update: '对话已被另一轮更新', empty_summary: '摘要结果为空', summary_too_long: '摘要结果过长', TimeoutError: '摘要服务超时', source_changed: '更早的消息已变化' }
function compactionTextFor(value?: CompactionEvent) {
  if (!value) return ''
  if (value.status === 'started') {
    const lead = value.forced ? '正在按你的要求压缩更早的对话'
      : value.capacity_ratio && value.capacity_ratio >= 0.8 ? `上下文已占用约 ${Math.round(value.capacity_ratio * 100)}%，正在压缩更早的对话`
      : '正在压缩更早的对话'
    return `${lead}（${value.rounds || 0} 轮），最多约 ${Math.ceil(value.timeout_seconds || 20)} 秒；本轮回答仍在进行。`
  }
  if (value.status === 'updated') return `已压缩 ${value.covered_rounds || 0} 轮更早对话，继续处理本轮问题。`
  if (value.status === 'failed') return `更早对话压缩未完成（${compactionFailures[String(value.reason)] || '模型暂不可用'}），本轮按保留的原文历史继续。`
  return ''
}
function compactionText(id: string) {
  return compactionTextFor(compactionProgress.value[id])
}
function clearCompaction(id: string) {
  if (!compactionProgress.value[id]) return
  const next = { ...compactionProgress.value }
  delete next[id]
  compactionProgress.value = next
}
type ActivityItem = { group: string; key: string; text: string; status: 'busy' | 'done' | 'warn'; at: number; duration?: number }
const activities = ref<Record<string, ActivityItem[]>>({})
const activityExpanded = ref<Record<string, boolean>>({})
const activityNow = ref(Date.now())
const feedRefs = new Map<string, HTMLElement>()
let activityTick: ReturnType<typeof setInterval> | undefined
let activitySerial = 0
const ACTIVITY_STORAGE = 'wenyuan.chat.activity.v1'
const activityList = (id: string) => activities.value[id] || []
function activityOpen(id: string) {
  const explicit = activityExpanded.value[id]
  if (explicit !== undefined) return explicit
  return items.value.some(item => item.id === id && isActive(item))
}
function toggleActivity(id: string) {
  const open = !activityOpen(id)
  activityExpanded.value = { ...activityExpanded.value, [id]: open }
  if (open) scrollFeed(id)
}
function collapseActivity(id: string) {
  if (activityExpanded.value[id] === undefined) {
    activityExpanded.value = { ...activityExpanded.value, [id]: false }
  }
}
function persistActivities() {
  try {
    const ids = new Set(items.value.map(item => item.id))
    const current = Object.fromEntries(Object.entries(activities.value).filter(([id]) => ids.has(id)))
    sessionStorage.setItem(ACTIVITY_STORAGE, JSON.stringify(current))
  } catch {}
}
function restoreActivities() {
  try {
    const saved = JSON.parse(sessionStorage.getItem(ACTIVITY_STORAGE) || '{}')
    if (!saved || typeof saved !== 'object') return
    const ids = new Set(items.value.map(item => item.id))
    const restored = Object.fromEntries(Object.entries(saved).filter(([id, list]) =>
      ids.has(id) && Array.isArray(list) && list.length)) as Record<string, ActivityItem[]>
    const now = Date.now()
    for (const [id, list] of Object.entries(restored)) {
      const message = items.value.find(item => item.id === id)
      const last = list[list.length - 1]
      if (message && !isActive(message) && last?.status === 'busy') {
        list[list.length - 1] = { ...last, status: message.run_state === 'succeeded' ? 'done' : 'warn',
          duration: Math.max(1, now - last.at) }
      }
    }
    activities.value = restored
    if (Object.values(restored).some(list => list.some(item => item.status === 'busy'))) {
      startActivityClock()
    }
  } catch {}
}
function settleActivity(id: string, status: ActivityItem['status']) {
  const list = activityList(id)
  if (!list.length) return
  const now = Date.now()
  activities.value = { ...activities.value, [id]: list.map((item, index) => index === list.length - 1 && item.status === 'busy'
    ? { ...item, status, duration: now - item.at } : item) }
  persistActivities()
}
function activitySummary(id: string) {
  const list = activityList(id)
  if (!list.length) return ''
  const total = list.reduce((sum, item) => sum + (item.duration || 0), 0)
    + (list[list.length - 1].status === 'busy' ? Math.max(0, activityNow.value - list[list.length - 1].at) : 0)
  return `${list.length} 步${total ? ' · ' + Math.max(1, Math.round(total / 1000)) + 's' : ''}`
}
const activityLoading = ref<Record<string, boolean>>({})
const activityErrors = ref<Record<string, string>>({})
function canLoadActivity(item: ChatMessage) {
  if (isActive(item) || !item.run_state || activityList(item.id).length) return false
  const context = messageContext(item), tasks = item.result_context?.task_results
  return !!item.source_references?.length || !!context?.coverage?.evidence_review
    || (Array.isArray(tasks) && tasks.some((task: any) => Array.isArray(task?.evidence_keys) && task.evidence_keys.length > 0))
}
async function loadActivity(item: ChatMessage) {
  if (activityLoading.value[item.id]) return
  activityLoading.value = { ...activityLoading.value, [item.id]: true }
  const errors = { ...activityErrors.value }
  delete errors[item.id]
  activityErrors.value = errors
  try {
    const response = await fetch(`/api/v1/runs/${item.id}/events`, { credentials: 'include' })
    if (!response.ok) throw new Error(`events_${response.status}`)
    const body = await response.text()
    const { rows } = parseRunEvents(body, item.id, item.run_state, stage => stages[stage] || stage, compactionTextFor)
    if (!rows.length) throw new Error('events_empty')
    activities.value = { ...activities.value, [item.id]: rows.slice(-MAX_ACTIVITIES) }
    activityExpanded.value = { ...activityExpanded.value, [item.id]: true }
    persistActivities()
    scrollFeed(item.id)
  } catch {
    activityErrors.value = { ...activityErrors.value, [item.id]: '执行过程读取失败，请稍后重试。' }
  } finally {
    activityLoading.value = { ...activityLoading.value, [item.id]: false }
  }
}
function setFeedRef(id: string, el: unknown) {
  if (el instanceof HTMLElement) feedRefs.set(id, el)
  else feedRefs.delete(id)
}
function scrollFeed(id: string) {
  if (!activityOpen(id)) return
  void nextTick(() => {
    const el = feedRefs.get(id)
    if (el) el.scrollTop = el.scrollHeight
    const messages = body.value
    if (messages && followStream.value && messages.scrollHeight - messages.scrollTop - messages.clientHeight <= STICK_THRESHOLD) {
      messages.scrollTop = messages.scrollHeight
    }
  })
}
function startActivityClock() {
  if (activityTick) return
  activityNow.value = Date.now()
  activityTick = setInterval(() => { activityNow.value = Date.now() }, 1000)
}
function stopActivityClock() {
  if (activityTick) clearInterval(activityTick)
  activityTick = undefined
}
function pushActivity(id: string, group: string, text: string, status: ActivityItem['status'] = 'busy') {
  const list = activityList(id)
  if (list[list.length - 1]?.group === group) return
  const now = Date.now()
  const settled = list.map((item, index) => index === list.length - 1 && item.status === 'busy'
    ? { ...item, status: 'done' as const, duration: now - item.at } : item)
  const item = { group, key: `${group}:${++activitySerial}`, text, status, at: now }
  activities.value = { ...activities.value, [id]: [...settled, item].slice(-MAX_ACTIVITIES) }
  persistActivities()
  startActivityClock()
  scrollFeed(id)
}
function upsertActivity(id: string, group: string, text: string, status: ActivityItem['status']) {
  const list = activityList(id)
  const index = list.map(item => item.group).lastIndexOf(group)
  if (index < 0) { pushActivity(id, group, text, status); return }
  const now = Date.now()
  activities.value = { ...activities.value, [id]: list.map((item, at) => at === index
    ? { ...item, text, status, duration: item.status === 'busy' && status !== 'busy' ? now - item.at : item.duration }
    : item) }
  persistActivities()
  scrollFeed(id)
}
function activityElapsed(item: ActivityItem) {
  if (item.status === 'busy') return `${Math.max(0, Math.floor((activityNow.value - item.at) / 1000))}s`
  return item.duration ? `${Math.max(1, Math.round(item.duration / 1000))}s` : ''
}
const refs = messageReferences
const citationLabel = (value: CitationEvidence) => sourceKind(value) === 'attachment' ? '附件' : '知识库'
const cited = (item: ChatMessage) => citedReferences(item, refs(item), messageContext(item))
const selectedCitedReferences = computed(() => selectedMessage.value ? cited(selectedMessage.value) : [])
// Rail header: show the turn's question; the rail appends the attempt label.
const railOwner = computed(() => {
  const message = selectedMessage.value
  if (!message) return ''
  const userTurn = message.user_message_id ? items.value.find(item => item.id === message.user_message_id && item.role === 'user') : null
  return userTurn?.content || message.content?.slice(0, 60) || '选中回答'
})
// The context drawer is only useful when this turn actually fixed evidence.
const hasInspectableContext = (item: ChatMessage) => refs(item).length > 0
function answerContent(item: ChatMessage) {
  return skillResult(item).skill
    ? item.content.replace(/(\[(?:[EC])?[1-9][0-9]*\])(?=\[(?:[EC])?[1-9][0-9]*\])/g, '$1 ')
    : refs(item).length ? item.content : taskAnswerText(item.content, item.result_context)
}
function answerNotes(item: ChatMessage) {
  return taskAnswerNotes(item.result_context, answerContent(item))
}
function parts(item: ChatMessage) {
  const known = new Set((skillResult(item).external_sources || []).map(source => source.ref))
  const ordinary = citationParts(answerContent(item), cited(item), modelAnswerOffset(answerContent(item), messageContext(item)?.coverage))
  if (!known.size) return ordinary.map(part => ({ ...part, externalRef: undefined as string | undefined }))
  return ordinary.flatMap(part => {
    if (part.ref) return [{ ...part, externalRef: undefined as string | undefined }]
    return part.text.split(/(\[[EC][1-9][0-9]*\])/g).map(text => ({
      text, ref: undefined, externalRef: known.has(text.slice(1, -1)) ? text.slice(1, -1) : undefined,
    }))
  })
}

// Succeeded answers use block Markdown; every other state and every fallback
// answer keeps the existing parts/renderInlineMarkdown presentation.
const answerFallbacks = ref(new Map<string, string>())
const blockEntryRefs = new Map<string, Map<string, HTMLElement>>()
const answerPlans = computed(() => {
  const plans = new Map<string, AnswerMarkdownPlan>()
  for (const item of items.value) {
    if (item.role !== 'assistant' || item.run_state !== 'succeeded') continue
    plans.set(item.id, planAnswerMarkdown(answerContent(item), cited(item), messageContext(item)?.coverage))
  }
  return plans
})
const blockAnswerIds = computed(() => {
  const ids = new Set<string>()
  for (const [id, plan] of answerPlans.value) {
    if (plan.mode === 'block' && !answerFallbacks.value.has(id)) ids.add(id)
  }
  return ids
})
function answerPlan(item: ChatMessage) { return answerPlans.value.get(item.id) }
function usesBlockAnswer(item: ChatMessage) { return blockAnswerIds.value.has(item.id) }
function answerFallbackReason(item: ChatMessage) {
  return answerFallbacks.value.get(item.id) || answerPlans.value.get(item.id)?.reason
}
function syncAnswerEntries(messageId: string, entries: AnswerMarkdownButtonEntry[]) {
  const previous = blockEntryRefs.get(messageId) || new Map<string, HTMLElement>()
  const next = new Map(entries.map(entry => [entry.id, entry.element]))
  for (const [id, element] of previous) {
    if (next.has(id)) continue
    if (inlineEntryRefs.get(id)?.element === element) inlineEntryRefs.delete(id)
  }
  for (const entry of entries) {
    setEntry(entry.id, {
      id: entry.id, messageId, refNo: entry.refNo, kind: 'inline',
      order: entry.occurrence, connected: true,
    }, entry.element)
  }
  blockEntryRefs.set(messageId, next)
}
function fallbackAnswer(messageId: string, reason: string) {
  if (answerFallbacks.value.get(messageId) === reason) return
  const next = new Map(answerFallbacks.value)
  next.set(messageId, reason)
  answerFallbacks.value = next
}

function setEntry(id: string, entry: ReturnTargetEntry, element: unknown) {
  if (element instanceof HTMLElement) inlineEntryRefs.set(id, { entry: { ...entry, connected: true }, element })
  else inlineEntryRefs.delete(id)
}
function inlineEntry(messageId: string, refNo: number, occurrence: number) {
  return (element: unknown) => {
    const id = inlineCitationId(messageId, refNo, occurrence)
    setEntry(id, { id, messageId, refNo, kind: 'inline', order: occurrence, connected: true }, element)
  }
}
function listEntry(messageId: string, refNo: number) {
  return (element: unknown) => {
    const id = answerListCitationId(messageId, refNo)
    setEntry(id, { id, messageId, refNo, kind: 'answer-list', order: 0, connected: true }, element)
  }
}
function contextEntry(messageId: string, refNo: number) {
  return (element: unknown) => {
    const id = contextCitationId(messageId, refNo)
    setEntry(id, { id, messageId, refNo, kind: 'context', order: 0, connected: true }, element)
  }
}
function containerEntry(messageId: string) {
  return (element: unknown) => {
    const id = answerContainerId(messageId)
    setEntry(id, { id, messageId, refNo: 0, kind: 'answer-container', order: 0, connected: true }, element)
  }
}

function announceEvidence(text: string) { evidenceAnnouncement.value = text }
function nearBottom(element: HTMLElement | undefined) {
  return !!element && element.scrollHeight - element.scrollTop - element.clientHeight <= STICK_THRESHOLD
}
function onMessagesScroll() { followStream.value = nearBottom(body.value) }
function scrollToBottom() { if (body.value) body.value.scrollTop = body.value.scrollHeight }

function openEvidence(messageId: string, refNo: number, kind: EvidenceOrigin['kind'], occurrence = 0) {
  const message = items.value.find(item => item.id === messageId && item.role === 'assistant')
  if (!message || !refs(message).some(reference => reference.ref_no === refNo)) return
  const fromContext = overlay.value === 'context' && kind === 'context'
  const elementId = kind === 'inline' ? inlineCitationId(messageId, refNo, occurrence)
    : kind === 'answer-list' ? answerListCitationId(messageId, refNo)
      : kind === 'context' ? contextCitationId(messageId, refNo) : undefined
  selection.value = { messageId, refNo }
  evidenceVisible.value = true
  origin.value = { messageId, refNo, kind, elementId, occurrence }
  // The source used from the context is the return target; changing evidence tabs
  // must not replace that target with the latest selection.
  if (fromContext) contextFocusRefNo.value = refNo
  followStream.value = false
  if (overlay.value === 'history') overlay.value = 'none'
  // Wide: the persistent rail presents the selection as a non-modal region;
  // keep focus on the clicked citation (the rail is not a dialog/trap). Narrow:
  // open the full-screen evidence layer.
  if (isWide.value) {
    if (fromContext) {
      contextRunId.value = ''
      contextFocusRefNo.value = null
      contextTrigger = null
    }
    if (overlay.value === 'context' || overlay.value === 'evidence') overlay.value = 'none'
    announceEvidence('已选中引用 ' + formatRefNo(refNo) + ' 的证据。')
    // P3-A04: selecting a source from the closed context modal in wide mode
    // closes the modal and moves focus to the rail's active tab (the rail is not
    // a dialog, so only the parent maps focus after the modal releases inert).
    if (fromContext) void nextTick(() => evidenceRail.value?.focusTab(refNo))
    return
  }
  overlay.value = 'evidence'
  announceEvidence('已打开引用 ' + formatRefNo(refNo) + ' 的证据。')
}
function selectReference(refNo: number) {
  if (!selection.value) return
  if (!selectedReferences.value.some(reference => reference.ref_no === refNo)) return
  selection.value = { ...selection.value, refNo }
}
function focusContextReference() {
  const message = contextMessage.value, refNo = contextFocusRefNo.value
  if (!message || refNo == null) return
  document.getElementById(contextCitationId(message.id, refNo))?.focus({ preventScroll: true })
}
async function focusAnswerTarget() {
  const value = selection.value
  if (!value) return
  const message = items.value.find(item => item.id === value.messageId)
  if (!message) {
    selection.value = null; origin.value = null; overlay.value = 'none'
    announceEvidence('该轮来源已不可见，无法返回原回答位置。')
    document.getElementById('chat-title')?.focus({ preventScroll: true })
    return
  }
  if (!visibleItems.value.some(item => item.id === message.id) && message.user_message_id) {
    expandedAttempts.value.add(message.user_message_id)
    await nextTick()
  }
  const entries = [...inlineEntryRefs.values()]
    .filter(value => value.element.isConnected)
    .map(value => ({ ...value.entry, connected: true }))
  const target = pickReturnTarget(entries, value, origin.value)
  if (!target) {
    overlay.value = 'none'
    announceEvidence('原引用入口已被移除，请重新从回答中选择来源。')
    document.getElementById('chat-title')?.focus({ preventScroll: true })
    return
  }
  const element = inlineEntryRefs.get(target.id)?.element
  if (!element) return
  element.focus({ preventScroll: true })
  const container = body.value
  if (container) {
    const box = container.getBoundingClientRect(), rect = element.getBoundingClientRect()
    if (rect.top < box.top + 8 || rect.bottom > box.bottom - 8) {
      container.scrollTop += rect.top - box.top - Math.max(24, Math.min(box.height / 4, 120))
    }
  }
}
function closeEvidence() {
  evidenceVisible.value = false
  if (origin.value?.kind === 'context' && contextMessage.value) {
    overlay.value = 'context'
    void nextTick(focusContextReference)
    return
  }
  overlay.value = 'none'
  // Focus only after the modal unmounts and releases #app from inert.
  void nextTick().then(focusAnswerTarget)
}
function returnToAnswer() {
  evidenceVisible.value = false
  const hadContext = !!contextRunId.value
  overlay.value = 'none'
  contextRunId.value = ''; contextFocusRefNo.value = null; contextTrigger = null
  followStream.value = false
  if (hadContext) announceEvidence('已结束上下文查看，返回回答。')
  void nextTick().then(focusAnswerTarget)
}
function openContext(item: ChatMessage, event?: MouseEvent) {
  if (!hasInspectableContext(item)) return
  contextRunId.value = item.id
  contextFocusRefNo.value = selection.value?.messageId === item.id ? selection.value.refNo : null
  contextTrigger = event?.currentTarget instanceof HTMLElement ? event.currentTarget : null
  overlay.value = 'context'
}
function closeContext() {
  const trigger = contextTrigger
  contextRunId.value = ''; contextFocusRefNo.value = null; contextTrigger = null
  overlay.value = 'none'
  if (trigger?.isConnected) void nextTick(() => trigger.focus({ preventScroll: true }))
}
function openHistory(event?: MouseEvent) {
  historyTrigger = event?.currentTarget instanceof HTMLElement ? event.currentTarget : null
  overlay.value = 'history'
}
function closeHistory() {
  const trigger = historyTrigger
  historyTrigger = null
  overlay.value = 'none'
  if (trigger?.isConnected) void nextTick(() => trigger.focus({ preventScroll: true }))
}
// Mobile navigation drawer (chat page, <1180px). Owning the state here keeps
// navigation/context/evidence/history under a single overlay; toggling never
// clears the draft or attachments.
function openNavigation() {
  if (overlay.value === 'history') overlay.value = 'none'
  overlay.value = 'navigation'
}
function closeNavigation() {
  const back = document.getElementById('chat-nav-toggle')
  if (overlay.value === 'navigation' && back?.isConnected) {
    // Focus strictly after ModalSurface's inert release and Teleport teardown,
    // but never toward a trigger that unmounted on the routed-away view.
    void nextTick().then(() => requestAnimationFrame(() => {
      if (document.getElementById('chat-nav-toggle') === back && back.isConnected) back.focus({ preventScroll: true })
    }))
  }
  overlay.value = 'none'
}
function navigateTo(page: string) {
  if (overlay.value === 'navigation') overlay.value = 'none'
  navigate(page)
  // Route change reloads the page; do not force focus back to a button about to unmount.
}
function reopenEvidence() {
  if (!selection.value || !selectedEvidence.value) return
  evidenceVisible.value = true
  if (!isWide.value) overlay.value = 'evidence'
  else void nextTick(() => evidenceRail.value?.focusTab(selection.value!.refNo))
}
function toggleNavigation() {
  if (overlay.value === 'navigation') closeNavigation()
  else openNavigation()
}
function resetEvidenceState() {
  evidenceVisible.value = false
  selection.value = null; origin.value = null; overlay.value = 'none'
  contextRunId.value = ''; contextFocusRefNo.value = null
  contextTrigger = null; historyTrigger = null
  inlineEntryRefs.clear()
  blockEntryRefs.clear()
  answerFallbacks.value = new Map()
  followStream.value = true
  evidenceAnnouncement.value = ''
}
watch(selectionIsValid, valid => {
  if (valid || !selection.value) return
  evidenceVisible.value = false
  const hadEvidence = overlay.value === 'evidence'
  selection.value = null; origin.value = null
  if (hadEvidence) {
    overlay.value = 'none'
    announceEvidence('该轮来源已不可见，已关闭证据；不会自动改用其他轮同号来源。')
    void nextTick(() => document.getElementById('chat-title')?.focus({ preventScroll: true }))
  }
})
watch(contextMessage, message => {
  if (!message && contextRunId.value) {
    contextRunId.value = ''; contextFocusRefNo.value = null; contextTrigger = null
    if (overlay.value === 'context') overlay.value = 'none'
  }
})
// Inline only: block wrappers would separate the citation buttons from their sentence.
function answerProse(text: string) { return renderInlineMarkdown(text) }
function navigate(page: string) { void router.push(page === 'chat' || page === 'new-chat' ? '/chat' : page === 'models' ? '/services' : page === 'tasks' ? '/tasks' : '/') }
async function refreshSessions(more = false) {
  if (more && (historyBusy.value || !sessionCursor.value)) return
  const version = ++historyEpoch
  historyBusy.value = true; historyError.value = ''
  try {
    const page = await listSessions(more ? sessionCursor.value! : undefined)
    if (version !== historyEpoch) return
    sessions.value = more ? [...new Map([...sessions.value, ...page.items].map(item => [item.id, item])).values()] : page.items
    sessionCursor.value = page.next_cursor
  } catch (e) { if (version === historyEpoch) historyError.value = e instanceof Error ? e.message : '读取历史失败' }
  finally { if (version === historyEpoch) historyBusy.value = false }
}
function openSession(id: string) { historyTrigger = null; overlay.value = 'none'; void router.push('/chat/' + id) }
async function loadOlder() {
  if (olderBusy.value || !messageCursor.value || !session.value) return
  const version = epoch, sid = session.value.id, height = body.value?.scrollHeight || 0, top = body.value?.scrollTop || 0
  olderBusy.value = true
  try {
    const page = await getMessages(sid, messageCursor.value)
    if (version !== epoch) return
    items.value = mergePage(page, items.value)
    messageCursor.value = page.next_cursor
    if (page.items.some(item => item.attachments?.length)) void uploads.refresh()
    await nextTick()
    if (body.value) body.value.scrollTop = top + body.value.scrollHeight - height
  } catch (e) { if (version === epoch) error.value = e instanceof Error ? e.message : '读取较早消息失败，请重试' }
  finally { if (version === epoch) olderBusy.value = false }
}
function disconnect() {
  source?.close(); source = undefined
  if (streamWatch) clearInterval(streamWatch)
  if (reconnectTimer) clearTimeout(reconnectTimer)
  streamWatch = undefined; reconnectTimer = undefined
  stopActivityClock()
}
async function reloadRun(id: string) {
  const version = epoch
  const message = await getRun(id)
  if (version !== epoch) return
  const index = items.value.findIndex(item => item.id === id)
  if (index >= 0) mergeMessage(message)
}
async function syncTerminal(id: string) {
  const version = epoch, sid = session.value?.id
  try {
    const [message, current] = await Promise.all([getRun(id), sid ? getSession(sid) : Promise.resolve(null)])
    if (version !== epoch) return
    const index = items.value.findIndex(item => item.id === id)
    if (index >= 0) mergeMessage(message)
    if (current) session.value = current
    await refreshSkillTask()
    await refreshSessions()
  } catch {
    if (version === epoch) connection.value = '回答已结束，读取最终详情失败；刷新页面可重新读取。'
  }
}
async function recoverSubscription(id: string, expected?: EventSource) {
  const version = epoch
  if (expected && source !== expected) return
  disconnect(); recoveryRun.value = id; connection.value = '正在读取已保存的回答…'
  try {
    const latest = await getRun(id)
    if (version !== epoch || source) return
    mergeMessage(latest); recoveryRun.value = ''; connection.value = ''
    const current = items.value.find(item => item.id === id) || latest
    if (isActive(current)) subscribe(current); else await syncTerminal(id)
  } catch {
    if (version === epoch && !source) connection.value = '恢复连接失败，回答仍在后台执行；请点击恢复连接或刷新页面。'
  }
}
function subscribe(message: ChatMessage) {
  disconnect(); connection.value = ''; recoveryRun.value = ''
  const version = epoch
  let seq = message.last_seq
  const stream = new EventSource(`/api/v1/runs/${message.id}/events?after=${message.id}:${seq}`)
  source = stream
  let lastEventAt = Date.now()
  streamWatch = setInterval(() => {
    if (source === stream && version === epoch && Date.now() - lastEventAt >= 15000) void recoverSubscription(message.id, stream)
  }, 1000)
  stream.onopen = () => { if (source === stream && version === epoch) connection.value = '' }
  stream.onerror = () => {
    if (source !== stream || version !== epoch) return
    connection.value = '连接中断，正在恢复；回答仍在后台执行。'
    recoveryRun.value = message.id
    // A terminal run can finish while disconnected; a fresh snapshot also closes the stream.
    if (!reconnectTimer) reconnectTimer = setTimeout(() => { reconnectTimer = undefined; void recoverSubscription(message.id, stream) }, 1000)
  }
  for (const kind of ['run_started', 'stage_changed', 'answer_delta', 'references', 'run_finished', 'snapshot', 'attachment_parsing', 'context', 'task_result', 'history_compaction', 'activity', 'agent_step']) {
    stream.addEventListener(kind, raw => {
      if (source !== stream || version !== epoch) return
      let envelope: any
      try { envelope = JSON.parse((raw as MessageEvent).data) }
      catch { void recoverSubscription(message.id, stream); return }
      if (envelope.version !== 1 || envelope.run_id !== message.id || !Number.isSafeInteger(envelope.seq) || envelope.seq < 0) return
      lastEventAt = Date.now()
      if (envelope.seq <= seq && kind !== 'snapshot' || kind === 'snapshot' && envelope.seq < seq) return
      const current = items.value.find(item => item.id === message.id)
      if (!current || envelope.seq < current.last_seq || kind !== 'snapshot' && envelope.seq === current.last_seq) return
      if (kind === 'snapshot') {
        const snapshot = envelope.data?.message
        if (!snapshot || snapshot.id !== message.id || snapshot.last_seq !== envelope.seq) { void recoverSubscription(message.id, stream); return }
        Object.assign(current, snapshot)
      } else if (envelope.seq !== seq + 1) {
        void recoverSubscription(message.id, stream); return
      } else if (kind === 'answer_delta') { current.content += envelope.data.delta; clearCompaction(message.id); collapseActivity(message.id) }
      else if (kind === 'history_compaction') {
        compactionProgress.value = { ...compactionProgress.value, [message.id]: envelope.data }
        const status = envelope.data.status === 'failed' ? 'warn' : envelope.data.status === 'updated' ? 'done' : 'busy'
        upsertActivity(message.id, 'compaction', compactionText(message.id), status)
      }
      else if (kind === 'activity') pushActivity(message.id, `activity:${envelope.seq}`, String(envelope.data?.text || '正在处理'))
      else if (kind === 'references') {
        if (Array.isArray(envelope.data.sources)) current.source_references = envelope.data.sources
        else if (Array.isArray(envelope.data.source_references)) current.source_references = envelope.data.source_references
        if (Array.isArray(envelope.data.references)) current.knowledge_references = envelope.data.references
        else if (Array.isArray(envelope.data.knowledge_references)) current.knowledge_references = envelope.data.knowledge_references
      }
      else if (kind === 'attachment_parsing') current.diagnostics = { ...current.diagnostics, attachment_parsing: envelope.data }
      else if (kind === 'context' && envelope.data?.version === 2 && envelope.data.run_id === current.id) current.turn_context = envelope.data
      else if (kind === 'agent_step' && typeof envelope.data?.step_id === 'string') {
        const rows = skillSteps.value[current.id] || []
        skillSteps.value[current.id] = [...rows.filter(row => row.step_id !== envelope.data.step_id), envelope.data]
      }
      else if (kind === 'task_result' && envelope.data?.result_context?.version === 1) current.result_context = envelope.data.result_context
      else if (kind === 'stage_changed') {
        current.stage = envelope.data.stage
        const stage = String(envelope.data.stage || '')
        pushActivity(message.id, `stage:${stage}`, stages[stage] || stage)
      }
      else if (kind === 'run_started') current.run_state = 'running'
      else if (kind === 'run_finished') {
        current.run_state = envelope.data.run_state; current.error = envelope.data.error; current.stage = 'finished'
        clearCompaction(message.id)
        settleActivity(message.id, envelope.data.run_state === 'succeeded' ? 'done' : 'warn')
        collapseActivity(message.id)
      }
      seq = envelope.seq; current.last_seq = seq
      if (kind === 'run_finished' || kind === 'snapshot' && !isActive(current)) {
        disconnect(); connection.value = ''; recoveryRun.value = ''; void syncTerminal(message.id)
      }
    })
  }
}
async function load() {
  const version = ++epoch; disconnect(); loading.value = true; error.value = ''; connection.value = ''; resetEvidenceState(); pending = null
  actionBusy.value = ''; recoveryRun.value = ''; expandedAttempts.value.clear(); retryRequests.clear()
  items.value = []; skillSteps.value = {}; skillId.value = ''; compactionProgress.value = {}; activities.value = {}; activityExpanded.value = {}; session.value = null; messageCursor.value = null; olderBusy.value = false; uploads.reset(); question.value = ''
  continuation.value = null; offered.value = null
  activeSkillTask.value = null; skillTasks.value = []; plainConsult.value = false; skillTaskError.value = ''; skillSelection.value = 'default'
  memoryDetails.value = new Map(); memoryOpen.value = new Set()
  memoryLoading.value = new Set(); memoryErrors.value = new Map()
  try {
    const id = String(route.params.id || '')
    if (!id) { kbIds.value = []; return }
    const [current, page] = await Promise.all([getSession(id), getMessages(id)])
    if (version !== epoch) return
    session.value = current; skillId.value = sessionStorage.getItem('wenyuan-skill-' + current.id) || String(current.last_request_state.skill_id || ''); items.value = mergePage(page); messageCursor.value = page.next_cursor
    skillSelection.value = 'default'; activeSkillTask.value = null; await refreshSkillTask()
    for (const row of page.items) if (row.role === 'user' && row.memory_receipt?.status === 'saving') void pollReceipt(row.memory_receipt as unknown as MemoryReceipt, version)
    restoreActivities()
    kbIds.value = [...((current.last_request_state.knowledge_base_ids as string[] | undefined) || [])]
    const running = page.items.find(item => ['queued', 'running', 'stopping'].includes(item.run_state || ''))
    if (running) subscribe(running)
    if (page.items.some(item => item.attachments?.length)) void uploads.refresh()
  } catch (e) { if (version === epoch) error.value = e instanceof Error ? e.message : '读取对话失败' }
  finally { if (version === epoch) loading.value = false }
}
async function pollReceipt(initial: MemoryReceipt, version: number) {
  let receipt = initial
  for (let attempt = 0; attempt < 20 && receipt.status === 'saving'; attempt++) {
    await new Promise(resolve => setTimeout(resolve, 800))
    if (version !== epoch) return
    try { receipt = await getMemoryReceipt(receipt.id) } catch {
      if (version === epoch) notifyMemoryReceipt(receipt, '暂时无法确认长期记忆保存结果，可稍后在个人记忆页查看。')
      return
    }
    if (version !== epoch) return
  }
  if (version === epoch) notifyMemoryReceipt(receipt, receipt.status === 'saving'
    ? '长期记忆仍在处理中，可稍后在个人记忆页查看。' : undefined)
}
function notifyMemoryReceipt(receipt: MemoryReceipt, pendingNotice?: string) {
  const message = pendingNotice || (['failed', 'not_enabled', 'sensitive_rejected'].includes(receipt.status) ? receipt.message : '')
  if (!message || memoryNotified.has(receipt.id)) return
  memoryNotified.add(receipt.id)
  void MessagePlugin.warning({ content: () => h('span', [message, ' ',
    h('a', { href: '/memory' }, '查看个人记忆')]), duration: 8000, closeBtn: true })
}
function memoryMeta(item: ChatMessage) {
  const meta = (messageContext(item)?.coverage as Record<string, unknown> | undefined)?.memory
  return meta && typeof meta === 'object' ? meta as Record<string, unknown> : null
}
function memoryLabel(item: ChatMessage) {
  const meta = memoryMeta(item)
  if (!meta) return ''
  if (meta.status === 'degraded') return '记忆范围需澄清'
  if (meta.provided === 'not_sent') return ''
  const count = Number(meta.item_count || 0)
  return count ? `本轮使用 ${count} 条记忆` : ''
}
async function toggleMemory(item: ChatMessage) {
  const id = item.id
  if (memoryOpen.value.has(id)) { memoryOpen.value.delete(id); return }
  memoryOpen.value.add(id)
  if (memoryDetails.value.has(id) || memoryLoading.value.has(id)) return
  const version = epoch
  memoryLoading.value.add(id); memoryErrors.value.delete(id)
  try {
    const detail = await getRunMemory(id)
    if (version !== epoch) return
    memoryDetails.value.set(id, detail)
  } catch (e) {
    if (version === epoch) memoryErrors.value.set(id, e instanceof Error ? e.message : '读取记忆明细失败')
  } finally {
    memoryLoading.value.delete(id)
  }
}
function memoryValue(entry: { value: Record<string, unknown> | null }) {
  const value = entry.value
  if (!value) return ''
  if (Array.isArray(value.values)) return (value.values as unknown[]).map(String).join('、')
  for (const key of ['text', 'summary', 'method', 'rule']) {
    if (typeof value[key] === 'string' && value[key]) return String(value[key])
  }
  return Object.values(value).map(value => typeof value === 'string' ? value : '').filter(Boolean).join('；')
}
async function send() {
  const text = question.value.trim()
  if (!canSend.value) return
  sending.value = true; error.value = ''
  const selectedKb = [...new Set(kbIds.value)].sort()
  const selectedDrafts = [...drafts.value]
  const version = epoch
  try {
    if (!session.value) {
      const created = await createSession()
      if (version !== epoch) return
      session.value = created
      // The route watcher recognises this adopted session and does not reset the draft.
      await router.push(`/chat/${created.id}`)
      if (version !== epoch) return
      void refreshSessions()
    }
    const sid = session.value.id
    await uploads.flush()
    if (version !== epoch) return
    if (selectedDrafts.some(item => !item.attachment || attachmentBlocked(item))) {
      error.value = '附件尚不可用，请重试或移除失败项后继续；问题草稿和成功项已保留。'
      return
    }
    const selectedAttachments = [...new Set(selectedDrafts.map(item => item.attachment!.id))].sort()
    const key = selectedKb.join(','), attachmentKey = selectedAttachments.join(',')
    const origin = continuation.value, originKey = continuationKey(origin)
    const taskTurn = !plainConsult.value && activeSkillTask.value && !origin && (skillSelection.value === 'default' || !skillId.value || skillId.value === activeSkillTask.value.skill_id) ? {
      task_id: activeSkillTask.value.id, expected_version: activeSkillTask.value.version,
      action: skillSelection.value === 'explicit' && !skillId.value ? 'exit' as const : 'auto' as const,
    } : null
    const requestedSkillId = plainConsult.value ? null : skillId.value || null
    const requestedSkillSelection = plainConsult.value ? 'explicit' : skillSelection.value
    const skillKey = JSON.stringify([requestedSkillId, requestedSkillSelection, taskTurn])
    if (!pending || pending.skill !== skillKey || pending.question !== text || pending.kb !== key || pending.attachments !== attachmentKey || pending.session !== sid || pending.continuation !== originKey) pending = { id: crypto.randomUUID(), question: text, kb: key, attachments: attachmentKey, session: sid, continuation: originKey, skill: skillKey }
    const result = await askQuestion(sid, pending.id, text, selectedKb, selectedAttachments, origin || {}, {}, requestedSkillId, taskTurn, requestedSkillSelection)
    if (version !== epoch) return
    for (const item of [result.user_message, result.assistant_message]) mergeMessage(item)
    skillSelection.value = 'default'
    if (result.memory_receipt) {
      void pollReceipt(result.memory_receipt, version)
    }
    if (session.value) sessionStorage.setItem('wenyuan-skill-' + session.value.id, skillId.value)
    followStream.value = true
    await nextTick()
    scrollToBottom()
    if (question.value.trim() === text) question.value = ''
    uploads.clearSent(selectedDrafts); pending = null
    if (continuationKey(continuation.value) === originKey) continuation.value = null
    offered.value = null
    if (isActive(result.assistant_message)) subscribe(result.assistant_message)
    else await reloadRun(result.assistant_message.id)
    try {
      const refreshed = await getSession(sid)
      if (version === epoch) session.value = refreshed
    } catch { /* The answer stays usable; session metadata refreshes on the next load. */ }
    await refreshSessions()
  } catch (e) { if (version === epoch) error.value = attachmentError(e) }
  finally { if (version === epoch) sending.value = false }
}
// A Skill offer resends its stored question with the user's choice. Choosing the
// Skill equals selecting it in the composer; the server checks the offer itself.
let suggestionPending: { key: string; id: string } | null = null
function suggestionUnavailable(entryId: string) {
  const option = skills.value.find(skill => skill.id === entryId)
  return !option || !option.executable
}
async function chooseSkillSuggestion(item: ChatMessage, offer: SkillSuggestion, entryId: string | null) {
  if (!session.value || active.value || sending.value) return
  if (entryId && suggestionUnavailable(entryId)) { error.value = '该 Skill 当前不可用，请在能力中心确认授权和状态。'; return }
  sending.value = true; error.value = ''
  const version = epoch, sid = session.value.id
  const scope = messageContext(item)
  const kb = [...new Set((scope?.selected_knowledge_base_ids || []).map(String))].sort()
  const attachments = entryId ? [] : [...new Set((scope?.selected_attachment_ids || []).map(String))].sort()
  const key = JSON.stringify([sid, item.id, offer.task_id, entryId])
  if (!suggestionPending || suggestionPending.key !== key) suggestionPending = { key, id: crypto.randomUUID() }
  try {
    const result = await askQuestion(sid, suggestionPending.id, offer.suggested_question, kb, attachments,
      { skill_suggestion_of: { run_id: item.id, task_id: offer.task_id, choice: entryId ? 'skill' : 'plain' } }, {}, entryId, null, 'explicit')
    if (version !== epoch) return
    suggestionPending = null
    for (const message of [result.user_message, result.assistant_message]) mergeMessage(message)
    if (entryId) {
      plainConsult.value = false; skillId.value = entryId; skillSelection.value = 'default'
      sessionStorage.setItem('wenyuan-skill-' + sid, entryId)
    }
    followStream.value = true
    await nextTick()
    scrollToBottom()
    if (isActive(result.assistant_message)) subscribe(result.assistant_message)
    else await reloadRun(result.assistant_message.id)
    try {
      const refreshed = await getSession(sid)
      if (version === epoch) session.value = refreshed
    } catch { /* The answer stays usable; session metadata refreshes on the next load. */ }
    await refreshSessions()
  } catch (e) { if (version === epoch) error.value = e instanceof Error ? e.message : '发送失败，请重试。' }
  finally { if (version === epoch) sending.value = false }
}
watch(() => route.fullPath, () => {
  if (session.value && route.params.id === session.value.id) return
  sending.value = false
  void load()
}, { immediate: true })
watch([() => items.value.map(item => item.content).join(''), activeSkillTask], async () => {
  await nextTick()
  if (!followStream.value || overlay.value !== 'none' || olderBusy.value) return
  scrollToBottom()
})
// Cross-breakpoint evidence migration: keep one active selection, move it between
// the modal drawer (<1180px) and the persistent rail (≥1180px). Only the modal
// shell's overlay changes; selection survives and context/history keep their own
// locks (P3-A05/A06/A07).
watch(isWide, async (wide, wasWide) => {
  if (wide === wasWide) return
  if (wide) {
    // narrow → wide: evidence transfers to the rail; navigation ends because the
    // desktop sidebar replaces its entry. Other modal paths keep their own locks.
    const navigationWasActive = overlay.value === 'navigation'
    if (navigationWasActive || overlay.value === 'evidence') {
      overlay.value = 'none'
      await nextTick()
      if (navigationWasActive) {
        document.querySelector<HTMLElement>('.sidebar .main-nav button')?.focus({ preventScroll: true })
      } else if (selection.value) {
        evidenceRail.value?.focusTab(selection.value.refNo)
      }
    }
  } else {
    // wide → narrow: if focus is inside the rail (or evidence was active), open the
    // full-screen layer and map focus to the equivalent tab; otherwise keep the
    // selection and let the "证据 01" reopen affordance remain.
    const railActive = document.activeElement?.closest('.evidence-rail')
    if (railActive && selection.value) {
      overlay.value = 'evidence'
      void nextTick().then(() => {
        const el = document.querySelector<HTMLElement>('.citation-drawer [data-modal-initial-focus]')
        el?.focus({ preventScroll: true })
      })
    }
  }
}, { immediate: false })
onMounted(() => { taskTimer = setInterval(() => { if (session.value && !taskControlBusy.value) void refreshSkillTask() },5000) })
onBeforeUnmount(() => { if (taskTimer) clearInterval(taskTimer) })
async function refreshSkillCatalog() {
  if (skillCatalogLoading.value) return
  skillCatalogLoading.value = true
  skillCatalogError.value = ''
  try { skills.value = (await listSkills()).items }
  catch (cause) { skillCatalogError.value = cause instanceof Error ? cause.message : '读取技能列表失败' }
  finally { skillCatalogLoading.value = false }
}
onMounted(() => {
  void refreshSkillCatalog()
  window.addEventListener('focus', refreshSkillCatalog)
  void Promise.all([listKnowledgeBases(), refreshSessions()]).then(([libraries]) => { kbs.value = libraries })
    .catch(cause => { error.value = cause instanceof Error ? cause.message : '读取列表失败' })
})
onBeforeUnmount(() => window.removeEventListener('focus', refreshSkillCatalog))
onBeforeUnmount(() => { epoch++; historyEpoch++; disconnect(); resetEvidenceState() })
</script>

<template>
  <SkillTaskDock :tasks="skillTasks" :active-id="activeSkillTask?.id" :busy="taskControlBusy" :error="skillTaskError" @command="taskCommand" @plain="consultNormally" />

  <WorkspaceShell page="chat" live ui2 mobile-navigation="drawer" :active-id="session?.id" :nav-open="overlay === 'navigation'"
    @navigate="navigateTo" @nav-toggle="toggleNavigation">
    <template #history><ChatHistory :sessions="sessions" :active-id="session?.id" :more="!!sessionCursor" :busy="historyBusy" :error="historyError" @open="openSession" @load-more="refreshSessions(true)" @refresh="refreshSessions()"/></template>
    <div class="chat-content">
    <WorkspaceTopbar v-if="welcome && isWide" class="start-topbar" crumb="新对话" home-to="/chat" :status="status" />
    <div class="chat-layout reading-ui1"><main class="chat-page live-chat"><section class="chat-workspace" :class="{ 'chat-upload-empty': !items.length, 'chat-start': welcome }">
      <h2 id="chat-title" class="visually-hidden" tabindex="-1">{{ title }}</h2>
      <button v-if="selection && (isWide ? !evidenceVisible : overlay !== 'evidence')" type="button" class="text-button evidence-reopen" @click="reopenEvidence">查看证据 {{ formatRefNo(selection.refNo) }}</button>
      <div v-if="missingKbIds.length" role="alert" class="live-chat-notice error">当前范围含不可用知识库，请重新选择；历史引用保持原样。</div>
      <div v-if="error" role="alert" class="live-chat-notice error">{{ error }}</div><div v-if="connection" role="status" class="live-chat-notice">{{ connection }} <button v-if="recoveryRun" class="text-button" aria-label="恢复连接" @click="recoverSubscription(recoveryRun)">恢复连接</button></div>
      <div ref="body" class="chat-messages" :aria-busy="loading" @scroll.passive="onMessagesScroll"><p class="visually-hidden" aria-live="polite">{{ evidenceAnnouncement }}</p><p v-if="loading">正在读取对话…</p>
        <button v-if="messageCursor" class="older-messages text-button" :disabled="olderBusy" @click="loadOlder">{{ olderBusy ? '正在读取…' : '加载较早消息' }}</button>
        <div v-else-if="welcome" class="start-heading">
          <h1><AppIcon name="spark" :size="34" />{{ greeting }}，今天想了解什么？</h1>
          <p>直接聊聊，或结合知识库和文件提问。</p>
          <svg class="start-wave" viewBox="0 0 360 100" fill="none" aria-hidden="true">
            <path v-for="line in 13" :key="line" class="wave-line" :style="{ '--line': line }"
              :d="`M0 ${44 + line * 2} C75 ${100 - line * 3}, 95 ${10 + line * 6}, 170 ${50 + line * 2} S270 ${-49 + line * 7}, 360 ${38 + line * 3}`" />
            <path class="wave-glint" pathLength="100" d="M0 50 C75 91 95 28 170 56 S270 -28 360 47" />
            <path class="wave-star" d="M263 11q1.5 13 13 14-11.5 1-13 14-1.5-13-13-14 11.5-1 13-14Z" />
            <path class="wave-star small" d="M127 33q1 7 7 8-6 1-7 8-1-7-7-8 6-1 7-8Z" />
          </svg>
        </div>
        <article v-for="item in visibleItems" :key="item.id" class="chat-turn" :class="`chat-turn-${item.role}`">
          <div v-if="item.role === 'user'" class="user-message"><span>{{ item.content }}</span><div v-if="item.attachments?.length" class="chat-upload-history"><p>本轮文件 · 当前可用状态不代表本轮已采用</p><AttachmentTray :items="messageAttachments(item)" :now="attachmentNow" history :disabled="sending" @reuse="uploads.reuse"/></div></div>
          <div v-else class="assistant-message"><span class="assistant-avatar"><AppIcon name="spark" :size="20"/></span><div :id="answerContainerId(item.id)" :ref="containerEntry(item.id)" class="answer-content" tabindex="-1"><div class="answer-meta"><strong>问源</strong><span class="status-pill" :class="skillIncomplete(item) || needsUserInput(item) || item.run_state === 'failed' ? 'amber' : item.run_state === 'succeeded' ? 'good' : 'blue'">{{ needsUserInput(item) ? '等待补充或确认' : skillIncomplete(item) ? '本次未完成' : labels[item.run_state || ''] || item.run_state }}</span></div><div v-if="item.attempt_no > 1" class="run-stage">第 {{ item.attempt_no }} 次尝试</div>
            <div v-if="activityList(item.id).length" class="activity-panel" :class="{ open: activityOpen(item.id), busy: isActive(item) }">
              <button type="button" class="activity-toggle" :aria-expanded="activityOpen(item.id)" :aria-controls="`activity-feed-${item.id}`" @click="toggleActivity(item.id)">
                <span class="activity-state-dot" aria-hidden="true"/>
                <span class="activity-title">执行过程</span>
                <span v-if="isActive(item)" class="activity-live">进行中</span>
                <span class="activity-meta">{{ activitySummary(item.id) }}</span>
                <AppIcon class="activity-chevron" name="down" :size="14"/>
              </button>
              <div v-show="activityOpen(item.id)" :id="`activity-feed-${item.id}`" :ref="el => setFeedRef(item.id, el)" class="activity-feed" role="status" aria-live="polite">
                <div v-for="(step, index) in activityList(item.id)" :key="step.key" class="activity-row" :class="[step.status, { latest: index === activityList(item.id).length - 1 && isActive(item) }]"><span class="activity-dot" aria-hidden="true"/><span class="activity-text">{{ step.text }}</span><span class="activity-time">{{ activityElapsed(step) }}</span></div>
              </div>
            </div>
            <div v-else class="run-stage">
              <span>{{ stages[item.stage || ''] || item.stage }}</span>
              <button v-if="canLoadActivity(item)" type="button" class="text-button activity-load" :disabled="activityLoading[item.id]" @click="loadActivity(item)">{{ activityLoading[item.id] ? '正在读取…' : '查看执行过程' }}</button>
              <span v-if="activityErrors[item.id]" class="activity-load-error">{{ activityErrors[item.id] }}</span>
            </div>
            <div v-if="hasOlderAttempts(item)" class="attempt-actions"><button class="text-button" :aria-label="expandedAttempts.has(item.user_message_id!) ? '收起旧尝试' : '展开旧尝试'" @click="toggleAttempts(item)">{{ expandedAttempts.has(item.user_message_id!) ? '收起旧尝试' : '查看之前的尝试' }}</button></div>
            <p v-if="attachmentProgress(item)" role="status" class="chat-upload-progress">{{ attachmentProgress(item) }}</p><div class="answer-text" :data-answer-render="usesBlockAnswer(item) ? 'block' : 'inline'" :data-answer-fallback="answerFallbackReason(item) || undefined"><AnswerMarkdown :external-sources="skillResult(item).external_sources || []" @external="openExternal(item.id, $event)" v-if="usesBlockAnswer(item)" :plan="answerPlan(item)!" :references="cited(item)" :message-id="item.id" :selected-ref-no="selection?.messageId === item.id ? selection.refNo : null" :sync-entries="entries => syncAnswerEntries(item.id, entries)" @open="openEvidence(item.id, $event.refNo, 'inline', $event.occurrence)" @fallback="fallbackAnswer(item.id, $event)"/><template v-else><template v-for="(part, i) in parts(item)" :key="i"><button v-if="part.ref && item.run_state === 'succeeded'" class="inline-citation" type="button" :id="inlineCitationId(item.id, part.ref.ref_no, i)" :ref="inlineEntry(item.id, part.ref.ref_no, i)" :aria-current="isSelected(item.id, part.ref.ref_no) ? 'true' : undefined" :aria-label="'引用 ' + formatRefNo(part.ref.ref_no) + '，' + citationLabel(part.ref) + '，' + sourceName(part.ref)" @click="openEvidence(item.id, part.ref.ref_no, 'inline', i)">{{ formatRefNo(part.ref.ref_no) }}</button><button v-else-if="part.externalRef && item.run_state === 'succeeded'" class="inline-citation" type="button" :aria-label="'查看来源 ' + part.externalRef" @click="openExternal(item.id, part.externalRef)">{{ part.text }}</button><span v-else v-html="answerProse(part.text)"></span></template></template><span v-if="!item.content && ['queued', 'running'].includes(item.run_state || '')">正在处理本轮问题…</span></div>
            <div class="attempt-actions"><button v-if="isActive(item)" class="text-button" aria-label="停止生成" :disabled="!!actionBusy" @click="stopAnswer(item)">{{ actionBusy === item.id ? '正在停止…' : '停止生成' }}</button><button v-else-if="isLatest(item) && ['failed', 'cancelled', 'interrupted'].includes(item.run_state || '')" class="text-button" aria-label="重试回答" :disabled="active || !!actionBusy" @click="retryAnswer(item)">{{ actionBusy === item.id ? '正在重试…' : '重试回答' }}</button></div>
            <p v-if="item.run_state === 'cancelled' || item.run_state === 'interrupted'" class="run-stage">回答未完成，保留的证据不代表正文已经通过完整引用校验。</p>
            <p v-if="item.error.message && !item.content.includes(String(item.error.message))" class="live-chat-notice error">{{ item.error.message }}</p>
            <details v-if="item.error.message && item.error.code" class="run-stage">
              <summary>查看执行错误详情</summary>
              <p>错误代码 {{ item.error.code }}</p>
              <p v-if="item.error.detail">{{ item.error.detail }}</p>
              <p v-if="item.error.exception_type">异常类型 {{ item.error.exception_type }}</p>
              <p v-if="item.error.suggestion">{{ item.error.suggestion }}</p>
              <p>执行记录 {{ item.id }}</p>
            </details>
            <p v-if="item.diagnostics.rerank === 'not_configured'" class="run-stage">未配置 ReRank，本轮使用融合排序。</p><p v-if="item.diagnostics.rerank === 'fallback_rrf'" class="run-stage">重排服务不可用，本轮降级为融合排序。</p>
            <details v-if="!skillResult(item).skill && answerNotes(item).length" class="task-result-details">
              <summary>回答说明</summary>
              <ul><li v-for="note in answerNotes(item)" :key="note">{{ note }}</li></ul>
            </details>
            <div v-if="!isActive(item) && (!activeSkillTask || activeSkillTask.name !== skillResult(item).skill?.name) && item.result_context?.clarification && taskResults(item.result_context).some(task => task.outcome === 'needs_clarification')" class="attempt-actions"><span v-if="clarificationQuestion(item.result_context).trim() !== item.content.trim()">{{ clarificationQuestion(item.result_context) }}</span><button type="button" class="text-button" :disabled="active || sending" @click="clarify(item)">补充本任务条件</button></div>
            <div v-for="offer in (isActive(item) ? [] : skillSuggestions(item.result_context))" :key="offer.task_id" class="skill-suggestion" role="group" :aria-label="'Skill 建议 ' + offer.task_id">
              <p class="skill-suggestion-question">将发送：{{ offer.suggested_question }}</p>
              <div class="skill-suggestion-actions">
                <button v-for="option in offer.skill_options" :key="option.entry_id" type="button" class="skill-suggestion-primary" :disabled="active || sending || suggestionUnavailable(option.entry_id)" :title="suggestionUnavailable(option.entry_id) ? '该 Skill 当前不可用' : ''" @click="chooseSkillSuggestion(item, offer, option.entry_id)">用「{{ option.name }}」处理</button>
                <button type="button" class="text-button" :disabled="active || sending" @click="chooseSkillSuggestion(item, offer, null)">按普通问答回答</button>
              </div>
            </div>
            <SkillSources :message-id="item.id" :active="isActive(item)" :steps="skillSteps[item.id] || skillResult(item).agent_steps || []" :sources="skillResult(item).external_sources || []"/>
            <a v-if="skillResult(item).task_transfer && skillResult(item).task_transfer!.target_session_id !== session?.id" :href="'/chat/'+skillResult(item).task_transfer!.target_session_id" @click.prevent="openTransferredTask(item)">前往接续任务的新会话</a>
            <RelatedQuestions :questions="relatedQuestions(item)" :disabled="active || sending" @choose="chooseRelated(item.id, $event)"/>
            <div v-if="hasInspectableContext(item)" class="attempt-actions"><button type="button" class="text-button context-entry" :aria-label="'查看本轮实际模型上下文 ' + item.id" @click="openContext(item, $event)">查看本轮实际模型上下文</button></div>
            <div v-if="memoryLabel(item)" class="memory-detail">
              <button type="button" class="text-button memory-toggle" :aria-expanded="memoryOpen.has(item.id)" :aria-controls="`memory-detail-${item.id}`" @click="toggleMemory(item)">{{ memoryLabel(item) }}<AppIcon name="down" :size="14"/></button>
              <div v-show="memoryOpen.has(item.id)" :id="`memory-detail-${item.id}`" class="memory-detail-body" role="region" :aria-label="'本轮记忆明细 ' + item.id">
                <p v-if="memoryLoading.has(item.id)" role="status">正在读取记忆明细…</p>
                <p v-else-if="memoryErrors.get(item.id)" role="alert">{{ memoryErrors.get(item.id) }}</p>
                <template v-else-if="memoryDetails.get(item.id)">
                  <p class="memory-status">{{ memoryDetails.get(item.id)!.status === 'not_sent' ? '本轮未向回答模型发送个人记忆。' : memoryDetails.get(item.id)!.notice || '以下为实际提供给本轮回答的记忆引用；正文只来自权威记忆库。' }}</p>
                  <div v-for="entry in memoryDetails.get(item.id)!.provided" :key="entry.revision_id + entry.mode" class="memory-provided">
                    <strong>{{ entry.attribute_name }}</strong><span>{{ entry.topic_name || '个人事实' }}</span>
                    <p v-if="entry.state === 'deleted'">该记忆已删除，正文不再展示。</p>
                    <p v-else-if="entry.state === 'restricted'">该历史摘录未保存发送时的精确范围，无法复原；未使用当前范围代替。</p>
                    <p v-else-if="entry.value">{{ memoryValue(entry) }}</p>
                    <p v-else>正文不可用或已停用。</p>
                    <small v-if="entry.mode === 'historical'">历史版本，不代表当前事实</small>
                    <small v-if="entry.state === 'disabled'">已停用</small>
                    <small v-if="entry.state === 'superseded'">已被后续版本取代</small>
                  </div>
                </template>
              </div>
            </div>
            <div v-if="cited(item).length" class="answer-references"><div class="section-kicker">答案引用</div><button v-for="r in cited(item)" :key="r.ref_no" :id="answerListCitationId(item.id, r.ref_no)" :ref="listEntry(item.id, r.ref_no)" :aria-current="isSelected(item.id, r.ref_no) ? 'true' : undefined" :aria-label="'引用 ' + formatRefNo(r.ref_no) + '，' + citationLabel(r) + '，' + sourceName(r)" @click="openEvidence(item.id, r.ref_no, 'answer-list')"><span class="reference-index">{{ formatRefNo(r.ref_no) }}</span>{{ citationLabel(r) }} · {{ sourceName(r) }}</button></div>
          </div></div>
        </article>
        <SkillTaskPanel v-if="activeSkillTask" :key="activeSkillTask.id" :task="activeSkillTask" :busy="active || sending || loading" :error="skillTaskError" :question-shown="taskQuestionShown" @plain="consultNormally" @reply="replySkillTask" @exit="exitSkillTask" @restart="restartSkillTask"/>
        <p v-else-if="skillTaskError" role="alert">{{ skillTaskError }}</p>
      </div>
      <div v-if="offered" class="live-chat-notice" role="status">当前草稿已保留。是否改用相关问题？<button type="button" class="text-button" @click="chooseRelated(offered.runId, offered.item, true)">替换为此问题</button><button type="button" class="text-button" @click="offered = null">保留草稿</button></div>
      <div v-if="continuation" class="live-chat-notice" role="status">{{ 'clarification_of' in continuation ? '本次发送将补充所选任务条件；主题改变时请取消关联。' : '相关问题草稿；可以编辑、换库，发送时重新核验资料。' }}<button type="button" class="text-button" @click="continuation = null">取消关联，作为新问题</button></div>
      <ChatComposer ref="composer" :welcome="welcome" v-model="question" v-model:kb-ids="kbIds" :knowledge-bases="kbs" :attachments="drafts" :now="attachmentNow" :can-send="canSend" :busy="sending || loading" :active="active" :stopping="!!actionBusy" :notice="attachmentNotice || (uploads.blocked.value ? '请重试或移除不可用附件后发送；解析中的附件可直接提交。' : '')"
        :skill-id="skillId" :skills="skills" :skills-loading="skillCatalogLoading" :skills-error="skillCatalogError" @update:skill-id="changeSkill" @refresh-skills="refreshSkillCatalog"
        @files="uploads.add" @remove="uploads.remove" @retry="uploads.retry" @send="send" @stop="items.find(isActive) && stopAnswer(items.find(isActive)!)">
        <template #notice>
          <p v-if="skillId && selectedSkill?.executable && drafts.length" class="chat-upload-notice" role="status">请移除附件后发送技能任务。</p>
        </template>
      </ChatComposer>
      <ChatStarters v-if="welcome" :skills="skills" :skill-id="skillId" :unavailable="!!skillCatalogError" :loading="skillCatalogLoading"
        :has-files="!!drafts.length" :has-knowledge="!!kbIds.length" :draft="question" :busy="sending" @choose="startQuestion" />
    </section></main>
    <CitationEvidenceRail ref="evidenceRail" v-if="isWide && evidenceVisible && selectedEvidence && selectedMessage" :owner="railOwner" :message="selectedMessage" :evidence="selectedEvidence"
      :references="selectedReferences" :cited-references="selectedCitedReferences" :selected-ref-no="selection?.refNo ?? undefined"
      @select="selectReference" @return-to-answer="returnToAnswer" @close="closeEvidence"/>
    </div></div>
    <TurnContextDrawer v-if="overlay === 'context' && contextMessage" :message="contextMessage"
      :selected-ref-no="selection?.messageId === contextMessage.id ? selection.refNo : null"
      :focus-ref-no="contextFocusRefNo" @close="closeContext"
      @source="openEvidence(contextMessage.id, $event.ref_no, 'context')" @context="applyContext"/>
    <LiveCitationDrawer v-if="overlay === 'evidence' && !isWide && selectedMessage && selectedEvidence" :message-id="selectedMessage.id"
      :evidence="selectedEvidence" :references="selectedReferences" :cited-references="selectedCitedReferences"
      :selected-ref-no="selection?.refNo ?? selectedEvidence.ref_no" @close="closeEvidence"
      @select="selectReference" @return-to-answer="returnToAnswer"/>
    <ModalSurface v-if="overlay === 'history'" label="历史对话" initial-focus="[data-modal-initial-focus]" overlay-class="history-overlay" @close="closeHistory">
      <section class="reference-drawer history-drawer" role="dialog" aria-modal="true" aria-label="历史对话">
        <header><h2 data-modal-initial-focus tabindex="-1">历史对话</h2><button class="icon-button" aria-label="关闭历史对话" @click="closeHistory"><AppIcon name="close"/></button></header>
        <div class="history-drawer-body"><ChatHistory :sessions="sessions" :active-id="session?.id" :more="!!sessionCursor" :busy="historyBusy" :error="historyError" @open="openSession" @load-more="refreshSessions(true)" @refresh="refreshSessions()"/></div>
      </section>
    </ModalSurface>
    <ModalSurface v-if="overlay === 'navigation'" label="导航" initial-focus="[data-modal-initial-focus]" overlay-class="navigation-overlay ui2-navigation-surface" @close="closeNavigation">
      <section class="reference-drawer navigation-drawer" id="chat-navigation-drawer" role="dialog" aria-modal="true" aria-label="导航">
        <header><h2 data-modal-initial-focus tabindex="-1">导航</h2><button class="icon-button" aria-label="关闭导航" @click="closeNavigation"><AppIcon name="close"/></button></header>
        <div class="navigation-drawer-body"><WorkspaceSidebarContent page="chat" :active-id="session?.id" live @navigate="navigateTo">
          <template #history><ChatHistory :sessions="sessions" :active-id="session?.id" :more="!!sessionCursor" :busy="historyBusy" :error="historyError" @open="openSession" @load-more="refreshSessions(true)" @refresh="refreshSessions()"/></template>
        </WorkspaceSidebarContent></div>
      </section>
    </ModalSurface>
  </WorkspaceShell>
</template>

<style scoped>
.live-chat{height:calc(100vh - 64px)}.live-chat .chat-header{height:76px}.live-chat .composer-area{padding-bottom:24px}.live-chat select{max-width:360px;padding:8px;border:1px solid #dce8e0;border-radius:6px;background:white;font:inherit;color:#456b52}.live-chat-notice{padding:10px 20px;background:#f6f9ed;color:#776229;font-size:12px}.live-chat-notice.error{background:#fff3f0;color:#a33d2d}.live-session-link{display:block;width:100%;padding:10px 16px;text-align:left;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;font-size:12px;color:#668773}.live-session-link.active{background:#eaf7ee}.reference-body :deep(.draft-markdown){overflow-wrap:anywhere;font-size:14px;line-height:1.9;color:#385743}.reference-body :deep(pre){white-space:pre-wrap}.reference-body :deep(table){display:block;overflow:auto}.reference-body>a{display:inline-block;margin-top:20px}.chat-scope>label{font-size:12px}@media(max-width:650px){.live-chat .chat-header,.live-chat .chat-scope{padding:12px 16px}.live-chat .chat-messages{padding:16px}.live-chat .composer-area{padding:12px 16px}.chat-scope>small{margin-left:0}.live-chat select{max-width:240px}}
</style>

<style scoped>
:deep(.shell-main) { height: 100dvh; min-height: 0; overflow: hidden; }
/* Navigation-drawer mode (<1180px) has a chat trigger row above the main. */
:deep(.shell.ws-drawer-mode) { height: 100dvh; }
:deep(.shell.ws-drawer-mode .shell-main) { height: calc(100dvh - 64px); }
/* Evidence takes space only after a citation is opened. Each column scrolls
   independently; the composer remains anchored inside the chat column. */
:deep(.shell-main) { flex-direction: column; }
.chat-content { flex: 1 1 0; min-height: 0; display: flex; flex-direction: column; min-width: 0; }
.chat-layout { flex: 1 1 0; min-height: 0; display: flex; flex-direction: column; min-width: 0; }
.chat-layout :deep(.chat-page) { flex: 1 1 0; min-height: 0; }
@media(min-width:1180px) {
  .chat-layout { flex-direction: row; }
  .chat-layout :deep(.chat-page) { flex: 1 1 0; min-width: 0; }
  .chat-layout :deep(.evidence-rail) { flex: 0 0 clamp(320px, 26vw, 380px); width: clamp(320px, 26vw, 380px); height: 100%; }
}
.live-chat { flex: 1; height: auto; min-height: 0; overflow: hidden; }
.live-chat .chat-workspace { position: relative; min-height: 0; overflow: hidden; }
.live-chat .answer-text, .live-chat .user-message { overflow-wrap: anywhere; }
.scope-summary { overflow:hidden; text-overflow:ellipsis; white-space:nowrap; max-width:280px; font-size:11px; }
.live-scope { z-index:25; max-width:calc(100vw - 85px); }
.live-scope p { font-size:11px; line-height:1.7; margin-bottom:8px; color:#5f7e69; }
.scope-options { max-height:min(320px,45dvh); overflow:auto; }
.skill-suggestion { margin-top:10px; padding:12px 14px; border:1px solid #cfe5d8; border-radius:10px; background:#f5fbf7; }
.skill-suggestion-question { margin:0 0 10px; color:#41584b; font-size:13px; overflow-wrap:anywhere; }
.skill-suggestion-actions { display:flex; flex-wrap:wrap; align-items:center; gap:8px 14px; }
.skill-suggestion-primary { padding:6px 14px; border:1px solid #087f46; border-radius:8px; background:#087f46; color:#fff; font:inherit; font-size:13px; cursor:pointer; }
.skill-suggestion-primary:hover:not(:disabled) { background:#06693a; }
.skill-suggestion-primary:disabled { opacity:.5; cursor:not-allowed; }
.scope-options label { overflow-wrap:anywhere; }
.scope-options input { flex-shrink:0; accent-color:#087f46; }
.answer-references button { white-space:normal; overflow-wrap:anywhere; text-align:left; max-width:100%; }.attempt-actions { display:flex;gap:12px;margin:8px 0; }
.scope-actions,.chat-actions { display:flex; gap:14px; justify-content:space-between; }
.chat-header>div:first-child { min-width:0; flex:1; }
.chat-header h2 { overflow:hidden; text-overflow:ellipsis; white-space:nowrap; }
.chat-actions { flex-shrink:0; }
.chat-actions button { white-space:nowrap; }
.older-messages { display:block; margin:0 auto 16px; }
.history-drawer-body { overflow:auto; min-height:0; flex:1; padding:16px; }
.history-drawer { display:flex; flex-direction:column; width:min(540px,100vw); max-width:100vw; height:100vh; height:100dvh; overflow:hidden; background:#fbfdfb; }
.visually-hidden { position:absolute; width:1px; height:1px; padding:0; margin:-1px; overflow:hidden; clip:rect(0,0,0,0); white-space:nowrap; border:0; }
.navigation-drawer { display:flex; flex-direction:column; width:min(320px,90vw); max-width:90vw; height:100vh; height:100dvh; overflow:hidden; background:#f6f8f6; }
.navigation-drawer header { display:flex; align-items:center; justify-content:space-between; gap:8px; padding:16px 18px 10px; background:#fff; border-bottom:1px solid var(--line); flex-shrink:0; }
.navigation-drawer h2 { margin:0; font-size:16px; color:#335441; }
.navigation-drawer-body { overflow:auto; min-height:0; flex:1; padding:8px 8px 16px; }
.navigation-drawer-body .sidebar-content { display:flex; flex-direction:column; min-height:100%; }
.navigation-drawer-body .sidebar-history { margin-top:16px; min-height:0; overflow:auto; }
.evidence-reopen { position:absolute; z-index:2; top:8px; right:16px; padding:6px 10px; border:1px solid var(--line); border-radius:6px; background:#fff; white-space:nowrap; color:#1d6f47; }
.inline-citation { min-width:24px; min-height:24px; display:inline-flex; align-items:center; justify-content:center; margin:0 1px; font-variant-numeric:tabular-nums; }
.inline-citation[aria-current="true"] { background:#c6e9d3; box-shadow:0 0 0 1px #4b9a6b; color:#145f39; }
.answer-references button { min-height:24px; }
.answer-references button[aria-current="true"] { border-color:#4b9a6b; background:#eef9f2; color:#1d6b42; }
.answer-content:focus { outline:none; }
.answer-content:focus-visible { outline:2px solid #2f8a5b; outline-offset:4px; }
:deep(.sidebar-history) { min-height:0; overflow:auto; flex:1; }
.user-message>div { max-width:100%; font-size:11px; margin-top:7px; overflow-wrap:anywhere; }
@media(max-width:640px) { .scope-summary { max-width:210px; } .chat-actions{gap:8px;} }

/* UI1 reading surface: explicit page scope only; other pages keep their current density. */
.reading-ui1 .answer-text { font-size:15px; line-height:1.8; color:#344d3e; }
.reading-ui1 .answer-text button.inline-citation {
  display:inline-flex; align-items:center; justify-content:center;
  min-width:28px; min-height:24px; padding:0 5px;
  font-size:12px; line-height:1.6; color:#145f39; background:#e5efe8;
  border-radius:3px; vertical-align:1px;
}
.reading-ui1 .answer-text button.inline-citation[aria-current="true"] { background:#c6e9d3; box-shadow:0 0 0 1px #4b9a6b; color:#145f39; }
.reading-ui1 .answer-text button.inline-citation:focus-visible { outline:2px solid #0f563a; outline-offset:2px; }
.reading-ui1 .answer-meta { height:auto; min-height:29px; font-size:12px; line-height:1.6; color:#526e5b; gap:8px; }
.reading-ui1 .answer-meta strong { font-size:14px; color:#3c5746; }
.reading-ui1 .answer-meta .status-pill { font-size:12px; line-height:1.6; }
.reading-ui1 .answer-meta .status-pill.good { color:#176b4a; }
.reading-ui1 .answer-meta .status-pill.blue { color:#2f5f8a; }
.reading-ui1 .answer-meta .status-pill.amber { color:#7a4e12; }
.reading-ui1 .answer-meta small { font-size:12px; line-height:1.6; color:#526e5b; }
.reading-ui1 .run-stage { font-size:12px; line-height:1.6; color:#526e5b; }
.reading-ui1 .run-stage .text-button { font-size:12px; color:#176b4a; }
.reading-ui1 .chat-header > div > span { font-size:12px; line-height:1.6; color:#526e5b; }
.reading-ui1 .chat-actions .text-button { font-size:12px; color:#176b4a; }
.reading-ui1 .user-message > div { font-size:12px; line-height:1.6; color:#526e5b; }
.reading-ui1 :deep(.composer-caption) { font-size:12px; line-height:1.6; color:#526e5b; }
.reading-ui1 .answer-references > .section-kicker { font-size:12px; color:#526e5b; }
.reading-ui1 .answer-references > button { font-size:12px; color:#435f4f; }
.reading-ui1 .answer-references .reference-index { font-size:11px; }
.reading-ui1 .answer-content:focus-visible { outline:2px solid #0f563a; outline-offset:2px; }
.memory-detail { margin-top:6px; }
.memory-toggle { display:inline-flex; align-items:center; gap:4px; }
.memory-toggle[aria-expanded="true"] :deep(svg) { transform:rotate(180deg); }
.memory-detail-body { margin-top:6px; padding:9px 12px; border:1px solid #e2eee6; border-radius:6px; background:#fbfdf9; font-size:12px; color:#456b52; }
.memory-detail-body .memory-status { margin:0 0 6px; color:#526e5b; }
.memory-provided { padding:6px 0; border-top:1px dashed #e2eee6; }
.memory-provided:first-of-type { border-top:0; }
.memory-provided strong { margin-right:6px; color:#2f5c40; }
.memory-provided span, .memory-provided small { margin-right:8px; color:#6b8374; }
.memory-provided p { margin:3px 0; white-space:pre-wrap; overflow-wrap:anywhere; }
.task-result-details { margin: 12px 0; color: #536159; font-size: 12px; line-height: 1.7; }
.task-result-details summary { width: fit-content; cursor: pointer; }
.task-result-details summary:focus-visible { outline: 2px solid #176b4a; outline-offset: 3px; }
.task-result-details ul { margin: 4px 0 0; padding-left: 20px; }

.reading-ui1 .chat-header { padding-inline: 32px; }
.reading-ui1 .chat-header > div:first-child { min-width: 0; }
.reading-ui1 .chat-header h2 { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; font-size: 16px; font-weight: 600; color: #344d3e; }
.reading-ui1 .chat-actions { flex-shrink: 0; }
.reading-ui1 .chat-messages { padding: 24px max(24px, calc((100% - 1120px) / 2)) 16px; scrollbar-color: #bdcec3 transparent; scrollbar-width: thin; }
.reading-ui1 .chat-turn { padding: 0 0 24px; }
.reading-ui1 .chat-turn-user { padding-top: 8px; padding-bottom: 20px; }
.reading-ui1 .user-message, .reading-ui1 .assistant-message { margin-bottom: 0; }
.reading-ui1 .user-message > span { padding: 12px 16px; font-size: 15px; line-height: 1.75; color: #344d3e; }
.reading-ui1 .assistant-avatar { flex-shrink: 0; margin-top: 2px; }
.reading-ui1 .answer-content { flex: 1; min-width: 0; }
.reading-ui1 .answer-meta { margin-bottom: 8px; }
.reading-ui1 :deep(.chat-upload-composer) { padding: 8px max(24px, calc((100% - 1120px) / 2)) 12px; }
.reading-ui1 :deep(.composer) { padding: 14px 16px 12px; border-color: #cbded2; box-shadow: none; }
.reading-ui1 :deep(.composer:focus-within) { border-color: #176b4a; }
.reading-ui1 :deep(.composer textarea) { display: block; field-sizing: content; min-height: 44px; max-height: 180px; overflow-y: auto; border-radius: 0; font-size: 15px; line-height: 1.75; color: #344d3e; caret-color: #176b4a; }
.reading-ui1 :deep(.composer textarea:focus-visible) { outline: none; }
.reading-ui1 :deep(.composer textarea::placeholder) { color: #687d6f; opacity: 1; }
.reading-ui1 :deep(.chat-upload-tools) { align-items: flex-end; gap: 12px; margin-top: 12px; }
.reading-ui1 :deep(.chat-upload-controls) { gap: 8px; align-items: center; }
.reading-ui1 :deep(.chat-upload-tool) { min-height: 36px; color: #435f4f; }
.reading-ui1 :deep(.send-button) { width: 36px; height: 36px; background: #176b4a; }
.reading-ui1 :deep(.send-button:disabled) { background: #e5eee8; color: #718779; }
.reading-ui1 ::selection { background: #d6e9dd; color: #163e2c; }
@media (max-width: 640px) {
  .reading-ui1 .chat-header { padding-inline: 16px; gap: 10px; }
  .reading-ui1 .chat-header h2 { font-size: 14px; }
  .reading-ui1 .chat-header > div > span { font-size: 11px; }
  .reading-ui1 .chat-actions { gap: 10px; }
  .reading-ui1 .chat-messages { padding: 16px; }
  .reading-ui1 .user-message > span { max-width: 92%; font-size: 14px; }
  .reading-ui1 :deep(.chat-upload-composer) { padding: 8px 12px 12px; }
  .reading-ui1 :deep(.composer) { padding: 12px; }
}
.chat-content .start-topbar { min-height:64px; height:64px; padding:0 40px; background:#fffdf7; border-bottom:1px solid #d8ded8; }
.start-topbar :deep(.breadcrumbs) { font-size:13px; color:#536159; }
.live-chat .chat-workspace.chat-start {
  --start-width: min(900px, 100% - 80px);
  overflow-y:auto; overflow-x:hidden; scrollbar-width:thin; scrollbar-color:#b6ccbe transparent;
  background:#f7f8f3; padding:clamp(32px, 7vh, 100px) 0 clamp(42px, 12vh, 172px);
}
.reading-ui1 .chat-start .chat-messages { flex:none; width:var(--start-width); margin: auto auto 0; padding:0 0 26px; }
.start-heading { position:relative; }
.start-heading h1 { display:flex; align-items:center; gap:13px; margin:0; color:#18392b; font-size:clamp(28px,2.25vw,38px); line-height:1.4; font-weight:600; letter-spacing:-.025em; }
.start-heading h1 svg { color:#148258; fill:#d9efe2; flex:none; }
.start-wave { position:absolute; right:0; bottom:-10px; width:40%; pointer-events:none; mask-image:linear-gradient(to right,transparent,#000 30%,#000 80%,transparent); }
.start-wave path { stroke:#368b64; stroke-opacity:.32; stroke-width:.9; }
.start-wave .wave-glint { stroke:#16915f; stroke-width:1.6; stroke-linecap:round; stroke-dasharray:15 110; stroke-dashoffset:16; stroke-opacity:.8; }
.start-wave .wave-star { fill:#2a9167; stroke:none; }
.start-wave .small { fill:#70ac89; }
@media (max-width:840px) { .start-wave { display:none; } }
.start-heading p { margin:10px 0 0; color:#53685d; font-size:15px; line-height:1.7; }
.reading-ui1 .chat-start :deep(.chat-upload-composer) { width:var(--start-width); margin:0 auto; padding:0; background:transparent; }
.reading-ui1 .chat-start:not(:has(.chat-starters)) :deep(.chat-upload-composer) { margin-bottom:auto; }
.reading-ui1 .chat-start :deep(.composer) { padding:20px 20px 16px; border-radius:16px; background:white; border-color:#c2d4c8; box-shadow:0 6px 20px #244a3510; }
.reading-ui1 .chat-start :deep(.composer:focus-within) { border-color:#378463; box-shadow:0 7px 22px #17472b16; }
.reading-ui1 .chat-start :deep(.composer textarea) { min-height:78px; font-size:16px; }
.reading-ui1 .chat-start :deep(.composer textarea::placeholder) { color:#63766b; }
.reading-ui1 .chat-start :deep(.send-button) { width:40px; height:40px; border-radius:11px; }
.reading-ui1 .chat-start :deep(.send-button:enabled:hover) { background:#0f563a; }
.reading-ui1 .chat-start :deep(.chat-upload-tools) { align-items:flex-end; }
.reading-ui1 .chat-start :deep(.chat-upload-controls) { flex-direction:column-reverse; align-items:flex-start; }
.reading-ui1 .chat-start :deep(.composer-tags) { flex:auto; max-width:100%; }
.chat-start .live-chat-notice { width:var(--start-width); margin:0 auto 12px; flex:none; border-radius:8px; }
@media (max-width:640px) {
  .live-chat .chat-workspace.chat-start { --start-width:calc(100% - 32px); padding:28px 0 36px; }
  .reading-ui1 .chat-start .chat-messages { padding-bottom:20px; }
  .start-heading h1 { font-size:clamp(20px, 6vw, 26px); gap:7px; }
  .start-heading svg { width:25px; height:25px; }
  .start-heading p { font-size:13px; margin-top:8px; }
  .reading-ui1 .chat-start :deep(.composer) { padding:14px 12px 12px; }
  .reading-ui1 .chat-start :deep(.composer textarea) { min-height:72px; }
  .reading-ui1 .chat-start :deep(.chat-upload-tools) { gap:4px; }
}
@media (prefers-reduced-motion:no-preference) {
  .chat-start :deep(.composer) { transition:border-color .16s, box-shadow .16s; }
  .start-heading h1 svg { animation:start-spark .42s ease-out; }
  @keyframes start-spark { from { transform:rotate(-18deg) scale(.8); opacity:.55; } }
  .start-wave .wave-line {
    transform-origin:50% 56%;
    animation:wave-arrival 2400ms cubic-bezier(.36,0,.22,1) calc(var(--line) * 45ms) both;
  }
  @keyframes wave-arrival {
    from { transform:translate(-12px, 6px) scaleY(.48); opacity:.45; }
    42% { transform:translate(5px, -3px) scaleY(1.22); opacity:1; }
    72% { transform:translate(-2px, 1px) scaleY(.94); }
    to { transform:none; }
  }
  .start-wave .wave-star { transform-box:fill-box; transform-origin:center; animation:wave-twinkle 940ms ease-out 640ms; }
  .start-wave .wave-star.small { animation-delay:310ms; }
  @keyframes wave-twinkle {
    25% { transform:scale(.7) rotate(-12deg); opacity:.65; }
    55% { transform:scale(1.16) rotate(6deg); }
  }
  .chat-start:has(textarea:focus) .wave-glint { animation:wave-trace 1150ms cubic-bezier(.2,.55,.4,1); }
  @keyframes wave-trace { to { stroke-dashoffset:-101; } }
  .chat-start :deep(.send-button) { transition:background-color .16s, color .16s, transform .12s; }
  .chat-start :deep(.send-button:enabled:active) { transform:scale(.93); }
  .chat-start :deep(.send-button:enabled svg) { animation:send-ready 220ms ease-out; }
  @keyframes send-ready { from { transform:translate(-3px, 2px) scale(.84); } }
  .chat-start :deep(.composer-tag) { animation:select-source 170ms ease-out; transform-origin:left center; }
  @keyframes select-source { from { opacity:.55; transform:translateY(3px) scale(.97); } }
}
@media (prefers-reduced-motion:reduce) {
  .chat-start :deep(*), .chat-start :deep(*::before), .chat-start :deep(*::after) { transition:none !important; animation:none !important; }
}
</style>
