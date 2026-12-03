import { citationNumbers, modelAnswerOffset } from './citations.ts'
import type { ChatMessage, CitationEvidence, TurnContext } from '../../api/qa'

/** Selection identity is always the assistant message/run plus its frozen ref number. */
export type EvidenceSelection = { messageId: string; refNo: number }
export type EntryKind = 'inline' | 'answer-list' | 'context' | 'evidence-entry'
export type EvidenceOrigin = { messageId: string; refNo: number; kind: EntryKind; elementId?: string; occurrence?: number }
export type ReturnTargetKind = 'inline' | 'answer-list' | 'answer-container' | 'context'
export type ReturnTargetEntry = {
  id: string; messageId: string; refNo: number; kind: ReturnTargetKind; order: number; connected: boolean
}

/** Display-only two-digit label. The parsed answer text and frozen numbers stay unchanged. */
export function formatRefNo(value: number): string {
  return Number.isSafeInteger(value) && value > 0 ? String(value).padStart(2, '0') : ''
}

/** Keep DOM identifiers stable and safe for attribute lookup without escaping. */
export function domIdPart(value: string): string {
  return value.replace(/[^A-Za-z0-9_-]/g, '_')
}

export const inlineCitationId = (messageId: string, refNo: number, occurrence: number) =>
  `citation-inline-${domIdPart(messageId)}-${refNo}-${occurrence}`
export const answerListCitationId = (messageId: string, refNo: number) =>
  `citation-list-${domIdPart(messageId)}-${refNo}`
export const contextCitationId = (messageId: string, refNo: number) =>
  `citation-context-${domIdPart(messageId)}-${refNo}`
export const answerContainerId = (messageId: string) => `answer-${domIdPart(messageId)}`
export const evidenceTabId = (messageId: string, refNo: number) =>
  `evidence-tab-${domIdPart(messageId)}-${refNo}`
export const evidencePanelId = (messageId: string) => `evidence-panel-${domIdPart(messageId)}`

/**
 * Mirrors the existing answer-reference rule: parsed answer numbers intersect the frozen
 * cited numbers. `references` must come from messageReferences() and `context` from
 * messageContext(); this helper only applies the display classification.
 */
export function citedReferences(
  message: ChatMessage,
  references: CitationEvidence[],
  context: TurnContext | null,
): CitationEvidence[] {
  const numbers = citationNumbers(message.content.slice(modelAnswerOffset(message.content, context?.coverage)))
  return references.filter(value =>
    numbers.has(value.ref_no) && (!context || context.cited_ref_nos.includes(value.ref_no)))
}

/** Source order is the frozen message order; cited and other groups keep the original ref numbers. */
export function referenceGroups(references: CitationEvidence[], cited: CitationEvidence[]) {
  const citedNumbers = new Set(cited.map(value => value.ref_no))
  return { references, cited, other: references.filter(value => !citedNumbers.has(value.ref_no)) }
}

export function selectionValid(references: CitationEvidence[], selection: EvidenceSelection | null): boolean {
  return !!selection && references.some(value => value.ref_no === selection.refNo)
}

/**
 * Return-to-answer priority: the exact inline occurrence used to open this evidence,
 * the first inline citation for this ref in this turn, the answer citation list, then
 * the answer container. Other turns and other ref numbers never participate.
 */
export function pickReturnTarget(
  entries: ReturnTargetEntry[],
  selection: EvidenceSelection,
  origin?: EvidenceOrigin | null,
): ReturnTargetEntry | undefined {
  const own = entries.filter(entry =>
    entry.connected && entry.messageId === selection.messageId)
  if (origin?.kind === 'inline' && origin.elementId) {
    const exact = own.find(entry => entry.id === origin.elementId && entry.kind === 'inline' && entry.refNo === selection.refNo)
    if (exact) return exact
  }
  const inline = own
    .filter(entry => entry.kind === 'inline' && entry.refNo === selection.refNo)
    .sort((left, right) => left.order - right.order)
  if (inline.length) return inline[0]
  const listed = own.find(entry => entry.kind === 'answer-list' && entry.refNo === selection.refNo)
  if (listed) return listed
  return own.find(entry => entry.kind === 'answer-container')
}
