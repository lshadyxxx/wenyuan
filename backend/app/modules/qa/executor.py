"""Supervised, lease-fenced LangGraph execution, independent of SSE subscribers."""
from app.modules.qa.citations import citation_numbers
from app.modules.qa.query import rewrite_query
from app.modules.attachments.contracts import read_execution_context
from app.modules.conversations.service import get_session
import asyncio
import contextlib
import logging
import re
import time
import traceback
from datetime import timedelta
from typing import Any, TypedDict
from uuid import UUID, uuid4

from langgraph.graph import StateGraph, START, END
from sqlalchemy import select, and_, or_, delete
from sqlalchemy.orm import aliased
from sqlalchemy.exc import DBAPIError

from app.modules.conversations.models import Message, QASession
from app.core.errors import ApiError
from app.modules.qa import retrieval, attachment_context, turn_context
from app.integrations.models.chat import Models
from app.integrations.models.chat_budget import prompt_cost, text_cost, tokenizer_context_available
from app.core.qa_errors import QAFailure
from app.modules.qa.models import RunEvent
from app.modules.telemetry.context import TraceScope, labeled_stream, span_purpose, trace_scope
from app.modules.telemetry.sink import AsyncSpanSink, content_store
from app.modules.qa.service import ACTIVE, TERMINAL, config_hash, event, get_run, now

log = logging.getLogger(__name__)

# Routes that retrieve and reason over evidence.  Kept in sync with
# planning.EVIDENCE_ROUTES; compare/reasoning are enabled this batch and must
# flow through the same retrieval/citation path as plain evidence_qa.
EVIDENCE_ROUTES = ('evidence_qa', 'dimension_compare', 'evidence_reasoning')


class LostLease(Exception):
    pass


class State(TypedDict, total=False):
    query: str
    question: str
    mode: str
    attachment_ids: list[str]
    kb_ids: list[str]
    history: list
    routes: list
    records: list
    references: list
    diagnostics: dict
    selections: list
    candidates: list
    skipped: list
    retrieved: list
    prompt_messages: list
    deterministic_answer: str
    deadline: float
    session_id: str
    notices: list
    planning_history: list
    execution_version: int
    history_has_sources: bool
    history_summary: dict
    route: str
    plan_task: dict
    answer_mode: str
    answer_budget: dict
    request_facts: Any
    validated_plan: Any
    plan_results: dict
    review_result: dict
    task_states: list
    task_prelude: str
    prepared_result: dict
    safe_task_ids: list
    skill: dict
    skill_result: dict
    retrieval_pack: dict
    reviewed_answer: str
    skill_handled: bool


class Execution:
    def __init__(self, factory, settings, run_id, owner, epoch, models=None, search=None):
        self.factory, self.settings, self.id = factory, settings, run_id
        self.owner, self.epoch = owner, epoch
        self.output_buffer = ''
        self.model_citations = set()
        self.models = models
        self.search = search or retrieval.search
        self.run_deadline = time.monotonic() + settings.qa_total_timeout_seconds
        self.review_session = None
        self.review_result = None
        self.verification_result = None
        self.retrieval_batches = 0
        self.task_retrieval_batches = {}
        self.supplement_state = {}
        self.memory_checked = False
        self.memory_packet = None
        self.memory_owner_id = None
        self.memory_prompt_active = False
        self.memory_dropped_for_budget = False
        self.memory_budget_excluded = False
        self.memory_admitted = False
        self.memory_admission_rejected = False
        self.memory_stream_started = False
        self.memory_stream_completed = False
        self.trace = None

    async def ensure_memory(self, state):
        """Compile one frozen, owner-scoped packet per run.

        Memory is optional context: failures never fail the answer.  The
        compiled prompt is cached in-process; no plaintext is persisted in
        turn_context or the manifest.
        """
        if self.memory_checked:
            return self.memory_packet
        self.memory_checked = True
        if not self.settings.memory_enabled:
            return None
        try:
            from app.modules.memory.contracts import MemoryPacket
            from app.modules.memory.compiler import compile_packet
            from app.modules.memory.models import MemoryTopic
            from app.modules.qa.service import get_run
            from app.modules.attachments.contracts import read_execution_context
            async with self.factory() as db:
                run = await get_run(db, self.id)
                context = read_execution_context(run.execution_context)
                session_row = await db.get(QASession, run.session_id)
                principal = session_row.principal_id if session_row else None
                if principal is None:
                    return None
                self.memory_owner_id = principal
                topic_id = context.get('memory_topic_id')
                topic = None
                if topic_id:
                    try:
                        topic = await db.get(MemoryTopic, UUID(str(topic_id)))
                    except (ValueError, TypeError):
                        topic = None
                    if topic is None or topic.owner_id != principal or topic.status == 'deleted':
                        packet = MemoryPacket(owner_id=principal, status='unavailable',
                            reason='topic_deleted', notice='所选记忆主题已删除，本轮不使用该主题的记忆。')
                        self.memory_packet = packet
                        return packet
                packet = await compile_packet(db, self.settings, owner_id=principal,
                    run_id=self.id, question=context.get('question') or '',
                    topic=topic, topic_unresolved=bool(context.get('memory_topic_unresolved')),
                    read_scope=context.get('memory_read_scope'))
                await db.commit()
                self.memory_packet = packet
                return packet
        except Exception as error:
            log.warning('Memory preparation unavailable run_id=%s error_type=%s detail=%r', self.id, type(error).__name__, error)
            try:
                from app.modules.memory.contracts import MemoryPacket
                self.memory_packet = MemoryPacket(status='unavailable', reason='prepare_failed',
                    notice='个人记忆暂时不可用，本轮未使用。')
            except Exception:
                self.memory_packet = None
            return self.memory_packet

    def memory_messages(self):
        packet = self.memory_packet
        if packet is None or self.memory_budget_excluded:
            return []
        if packet.prompt_message:
            return [dict(packet.prompt_message)]
        if packet.status == 'degraded' and packet.reason == 'scope_unresolved' and packet.notice:
            return [{'role': 'system', 'content': '【个人记忆范围提示】' + packet.notice}]
        if packet.status == 'unavailable' and packet.reason == 'topic_deleted' and packet.notice:
            return [{'role': 'system', 'content': '【个人记忆范围提示】' + packet.notice}]
        return []

    def memory_reserve_cost(self):
        return sum(text_cost(self.settings, message['content']) + 64 for message in self.memory_messages())

    def inject_memory(self, messages):
        extra = self.memory_messages()
        if not messages or not extra:
            return list(messages)
        self.memory_prompt_active = True
        return extra + list(messages)

    def sanitized_messages(self, messages):
        private = {message['content'] for message in self.memory_messages()
                   if message.get('content', '').startswith('【个人长期记忆')}
        return [dict(message) for message in messages if message.get('content') not in private]

    def memory_coverage(self, active: bool):
        packet = self.memory_packet
        if packet is None:
            return None
        value = dict(status=packet.status, reason=packet.reason,
            manifest_id=str(packet.manifest_id) if packet.manifest_id else None,
            call_id=str(packet.call_id) if packet.call_id else None,
            item_count=len([ref for ref in packet.refs
                            if ref.get('mode') != 'source_excerpt']),
            candidate_count=len(packet.candidate_refs),
            input_bytes=packet.input_bytes,
            provided=('compiled' if active and packet.manifest_id else
                      'not_sent' if packet.manifest_id else 'none'))
        if self.memory_dropped_for_budget:
            value['provided'] = 'not_sent'
            value['reason'] = 'budget'
        return value

    async def dispatch_memory(self, prompt_messages, options):
        """Start one private stream, releasing the guard after body writes.

        The transport reports the write boundary while ``start`` awaits the
        first content. Response latency therefore holds no memory row locks.
        """
        packet = self.memory_packet
        if packet is None or not packet.manifest_id or not self.memory_prompt_active:
            return None
        from app.modules.memory import service as memory_service
        from app.modules.qa import turn_context

        async def start():
            iterator = labeled_stream('answer', lambda: self.models.stream(
                turn_context.model_messages(prompt_messages), **options))
            try:
                first_part = await anext(iterator)
            except StopAsyncIteration:
                return iterator, None, True
            return iterator, first_part, False

        try:
            async with self.factory() as db:
                result = await memory_service.dispatch_send(
                    db, self.memory_owner_id, packet.manifest_id, start,
                    factory=self.factory, settings=self.settings)
        except Exception:
            # The provider may already have started; do not silently retry a
            # second stream that could duplicate the old frozen body.
            raise
        if result.get('status') == 'dispatching':
            self.memory_admitted = True
            self.memory_stream_started = True
            return result
        if result.get('status') == 'unknown':
            self.memory_admitted = True
            self.memory_stream_started = False
            return result
        self.memory_admission_rejected = True
        self.memory_prompt_active = False
        return result

    async def finalize_memory(self):
        packet = self.memory_packet
        if packet is None or not packet.manifest_id:
            return
        from app.modules.memory import service as memory_service
        from app.modules.memory.models import MemorySubject
        try:
            async with self.factory() as db:
                if self.memory_admitted:
                    if self.memory_stream_started:
                        epoch = await db.scalar(select(MemorySubject.revocation_epoch).where(
                            MemorySubject.owner_id == self.memory_owner_id))
                        await memory_service.complete_send(db, self.memory_owner_id, packet.manifest_id,
                            delivered=self.memory_stream_completed, epoch=epoch)
                    else:
                        await memory_service.mark_manifest(db, self.memory_owner_id, packet.manifest_id,
                            'not_sent', '本轮未调用回答模型，记忆未发送。')
                elif not self.memory_admission_rejected:
                    await memory_service.mark_manifest(db, self.memory_owner_id, packet.manifest_id,
                        'not_sent', '本轮未获准发送个人记忆。')
        except Exception as error:
            log.warning('Memory finalization failed run_id=%s error_type=%s', self.id, type(error).__name__)

    async def locked(self, db):
        from app.modules.accounts.models import Account
        principal = await db.scalar(select(QASession.principal_id).join(Message, Message.session_id == QASession.id).where(Message.id == self.id))
        if principal is not None:
            account = await db.scalar(select(Account).where(Account.id == principal).with_for_update(read=True).execution_options(populate_existing=True))
            if not account or not account.enabled or account.must_change_password:
                raise LostLease()
        message = await get_run(db, self.id, lock=True)
        until = message.lease_until
        if until and until.tzinfo is None:
            from datetime import UTC
            until = until.replace(tzinfo=UTC)
        if message.owner != self.owner or message.lease_epoch != self.epoch or message.run_state != 'running' or not until or until <= now():
            raise LostLease()
        return message

    async def write(self, kind, data, *, consume_buffer=False, **values):
        # Finish a short DB commit before propagating cancellation; never replay a committed buffer.
        async def commit():
            tail = self.output_buffer if kind == 'run_finished' else ''
            async with self.factory() as db, db.begin():
                message = await self.locked(db)
                if tail:
                    message.content += tail
                    event(db, message, 'answer_delta', {'delta': tail})
                for key, value in values.items():
                    setattr(message, key, value)
                if kind == 'answer_delta':
                    message.content += data['delta']
                if kind == 'run_finished' and 'result_context' in values:
                    event(db, message, 'task_result', {'result_context': values['result_context']})
                if kind == 'run_finished':
                    from app.modules.skill_runtime.tasks import release_run
                    await release_run(db, message)
                event(db, message, kind, data)
            if tail:
                self.output_buffer = ''
            elif consume_buffer:
                self.output_buffer = self.output_buffer[len(data['delta']):]
        transaction = asyncio.create_task(commit())
        try:
            await asyncio.shield(transaction)
        except asyncio.CancelledError:
            await transaction
            raise

    async def stage(self, name):
        await self.write('stage_changed', {'stage': name}, stage=name)

    async def activity(self, text):
        """A short, user-visible progress line inside the current stage."""
        await self.write('activity', {'text': text})

    async def heartbeat(self):
        while True:
            await asyncio.sleep(self.settings.qa_heartbeat_seconds)
            async with self.factory() as db, db.begin():
                message = await self.locked(db)
                message.lease_until = now() + timedelta(seconds=self.settings.qa_lease_seconds)

    async def validate_scope(self, state):
        await self.stage('validate_scope')
        async with self.factory() as db:
            run = await get_run(db, self.id)
            await get_session(db, run.session_id)
            context = read_execution_context(run.execution_context)
            if self.trace is not None and context.get('principal_id'):
                self.trace.account_id = UUID(context['principal_id'])
            self.skill_context = context.get('skill')
            if context['attachment_ids'] and not self.settings.attachment_enabled:
                raise QAFailure('attachments_not_ready', '会话附件问答尚未启用。')
            from app.modules.qa.planning_context import base_config_hash
            changed = (context.get('base_config_hash') != base_config_hash(self.settings) if context.get('version') == 3
                else context.get('config_hash') != config_hash(self.settings, context['mode']))
            if changed:
                raise QAFailure('qa_configuration_changed', '服务配置已变化，请重新发起问题。')
            ids = context['knowledge_base_ids']
            from app.modules.qa.service import validate_scope
            try:
                await validate_scope(db, ids)
            except ApiError:
                raise QAFailure('knowledge_base_unavailable', '所选知识库已删除或不可用。')
            return {'execution_version': context.get('version', 1), 'question': context['question'], 'query': context['question'], 'kb_ids': ids,
                    'attachment_ids': context['attachment_ids'], 'mode': context['mode'], 'diagnostics': {},
                    'selections': context.get('attachment_selections', []), 'session_id': str(run.session_id),
                    'deadline': time.monotonic() + min(60, self.settings.attachment_wait_timeout_seconds)}

    async def load_history(self, state):
        await self.stage('load_history')
        async with self.factory() as db:
            run = await get_run(db, self.id)
            original = await db.get(Message, run.user_message_id)
            question = aliased(Message)
            rows = (await db.execute(select(question, Message).join(Message, Message.user_message_id == question.id)
                .where(question.session_id == run.session_id, question.role == 'user', Message.role == 'assistant',
                    Message.run_state == 'succeeded',
                    or_(question.created_at < original.created_at,
                        and_(question.created_at == original.created_at, question.id < original.id)))
                .order_by(question.created_at.desc(), question.id.desc(), Message.attempt_no.desc()))).all()
            history, planning_history, seen, history_has_sources = [], [], set(), False
            for user, answer in rows:
                if user.id not in seen:
                    seen.add(user.id)
                    historical_sources = answer.source_references or []
                    history_has_sources = history_has_sources or bool(historical_sources or answer.attachments)
                    saved = '\n'.join(ref.get('actual_text', '') for ref in historical_sources)[:4096]
                    content = answer.content + ('\n【历史已采用片段，仅辅助理解指代；未重新读取原件，不能视为本轮完整资料】\n' + saved if saved else '')
                    history.append((user.content, content))
                    planning_history.append(dict(user_id=str(user.id), answer_id=str(answer.id),
                        question=user.content, answer=answer.content))
                    if len(history) == 12:
                        break
            history.reverse()
            planning_history.reverse()
        while history and sum(len((q + a).encode()) for q, a in history) > 16384:
            history.pop(0)
        planning_history = planning_history[-len(history):] if history else []
        await self.activity(f'读取最近 {len(history)} 轮对话')
        return {'history': history, 'planning_history': planning_history, 'history_has_sources': history_has_sources}

    async def _active_summary(self, db, sid):
        from app.modules.qa.models import ConversationSummary
        row = await db.scalar(select(ConversationSummary).where(
            ConversationSummary.session_id == sid, ConversationSummary.status == 'active'))
        if row is None:
            return None
        return dict(id=row.id, session_id=row.session_id, status=row.status, generation=row.generation,
            origin_user_id=row.origin_user_id, origin_answer_id=row.origin_answer_id,
            covered_rounds=list(row.covered_rounds or []), covered_hash=row.covered_hash,
            covered_count=row.covered_count, summary=row.summary)

    async def _summary_valid(self, db, active):
        from app.modules.qa import compaction
        entries = active.get('covered_rounds') or []
        if not entries:
            return False
        ids = {UUID(item['user_id']) for item in entries} | {UUID(item['answer_id']) for item in entries}
        values = list(ids)
        found = {}
        for start in range(0, len(values), 400):
            for row in await db.scalars(select(Message).where(Message.id.in_(values[start:start + 400]))):
                found[row.id] = row
        for item in entries:
            user, answer = found.get(UUID(item['user_id'])), found.get(UUID(item['answer_id']))
            if (user is None or answer is None or user.role != 'user' or answer.role != 'assistant'
                    or user.session_id != active['session_id'] or answer.session_id != active['session_id']
                    or compaction.round_sha256(user.id, answer.id, user.content, answer.content) != item['sha256']):
                return False
        return True

    async def _invalidate_summary(self, summary_id, reason):
        from app.modules.qa.models import ConversationSummary
        async with self.factory() as db, db.begin():
            await self.locked(db)
            row = await db.get(ConversationSummary, UUID(str(summary_id)))
            if row is not None and row.status == 'active':
                row.status = 'invalidated'
                row.invalidated_at = now()
                row.invalidation_reason = reason

    async def _write_summary(self, active, record):
        from app.modules.qa.models import ConversationSummary
        async with self.factory() as db, db.begin():
            await self.locked(db)
            current = await db.scalar(select(ConversationSummary).where(
                ConversationSummary.session_id == record['session_id'],
                ConversationSummary.status == 'active').with_for_update())
            if active is None:
                if current is not None:
                    return False
            elif (current is None or current.id != active['id']
                    or current.covered_hash != active['covered_hash']):
                return False
            else:
                current.status = 'superseded'
                current.superseded_at = now()
            db.add(ConversationSummary(**record))
        return True

    async def _pending_rounds(self, db, sid, boundary_created, boundary_id, after_created=None, after_id=None):
        question = aliased(Message)
        bounds = [question.session_id == sid, question.role == 'user', Message.role == 'assistant',
            Message.run_state == 'succeeded', Message.user_message_id == question.id,
            or_(question.created_at < boundary_created,
                and_(question.created_at == boundary_created, question.id < boundary_id))]
        if after_id is not None:
            bounds.append(or_(question.created_at > after_created,
                and_(question.created_at == after_created, question.id > after_id)))
        rows = (await db.execute(select(question, Message).join(Message, Message.user_message_id == question.id)
            .where(*bounds)
            .order_by(question.created_at.asc(), question.id.asc(), Message.attempt_no.desc())
            .limit(self.settings.qa_compaction_scan_rounds))).all()
        rounds, seen = [], set()
        for user, answer in rows:
            if user.id in seen:
                continue
            seen.add(user.id)
            rounds.append(dict(user_id=user.id, answer_id=answer.id, question=user.content,
                answer=answer.content, created_at=user.created_at))
        return rounds

    async def _compaction_event(self, status, **data):
        await self.write('history_compaction', dict(status=status, **data))

    async def _window_rounds(self, db, state):
        entries = state.get('planning_history') or []
        if not entries:
            return []
        ids = [UUID(item['user_id']) for item in entries]
        stamps = {row.id: row.created_at for row in await db.scalars(
            select(Message).where(Message.id.in_(ids)))}
        return [dict(user_id=UUID(item['user_id']), answer_id=UUID(item['answer_id']),
            question=item['question'], answer=item['answer'],
            created_at=stamps.get(UUID(item['user_id']))) for item in entries]

    def _pressure(self, state, window, summary, *, summary_reserve=0):
        pairs = [(item['question'], item['answer']) for item in window]
        messages = retrieval.prompt(state['question'], pairs, [], mode=state.get('mode', 'plain'),
            summary=summary or None)
        used = prompt_cost(self.settings, messages, message_overhead_only=True) + summary_reserve
        used += self.settings.qa_output_max_tokens + self.settings.qa_safety_tokens
        return used / max(1, self.settings.qa_model_context_tokens)

    async def compact_history(self, state):
        """Summarize old rounds and shrink the window under context pressure."""
        await self.stage('compact_history')
        from app.modules.qa import compaction
        from app.integrations.models.chat_budget import inspect_budget, require_budget
        question = state['question']
        forced = compaction.wants_compaction(question)
        only = forced and compaction.compaction_only(question)
        audit = dict(status='skipped', calls=0, reason='no_pending')
        if not self.settings.qa_compaction_enabled:
            if only:
                return {'compaction_only': True, 'deterministic_answer': '会话压缩当前未启用。'}
            return {}
        window_state = state.get('planning_history') or []
        if not window_state:
            if only:
                return {'compaction_only': True,
                    'deterministic_answer': '当前对话还没有需要压缩的更早内容。'}
            return {}
        sid = UUID(state['session_id'])
        async with self.factory() as db:
            window = await self._window_rounds(db, state)
            active = await self._active_summary(db, sid)
            valid = active is not None and await self._summary_valid(db, active)
        if active is not None and not valid:
            await self._invalidate_summary(active['id'], 'source_changed')
            audit['invalidated'] = 'source_changed'
            active = None
        # A valid summary may already cover a prefix of the recent window after
        # an earlier capacity/forced pass; never send those rounds twice.
        covered = {entry['answer_id'] for entry in active['covered_rounds']} if active else set()
        cut = 0
        while cut < len(window) and str(window[cut]['answer_id']) in covered:
            cut += 1
        pairs = (state.get('history') or [])[cut:]
        planning = window_state[cut:]
        window = window[cut:]
        if not window:
            result = {'history': [], 'planning_history': [],
                'diagnostics': {**(state.get('diagnostics') or {}), 'history_compaction': audit}}
            if active is not None:
                result['history_summary'] = compaction.view(active)
            if only:
                result.update(compaction_only=True,
                    deterministic_answer='更早的对话已全部压缩，最近没有需要保留的原文轮次。')
            return result
        summary_text = active['summary'] if active is not None else ''
        capacity = self._pressure(state, window, summary_text)
        capacity_hit = capacity >= self.settings.qa_compaction_capacity_ratio
        keep = len(window)
        if forced:
            keep = min(len(window), max(1, self.settings.qa_compaction_force_keep_rounds))
        elif capacity_hit:
            # Project a full-size replacement summary, then drop the oldest
            # window rounds until the prompt falls under the target ratio.
            projected = 'x' * (self.settings.qa_compaction_output_max_tokens * 4)
            summary_reserve = 0
            if tokenizer_context_available(self.settings):
                # Include the summary's prompt framing, then reserve actual output tokens.
                projected = ' '
                summary_reserve = self.settings.qa_compaction_output_max_tokens
            while keep > 1 and self._pressure(state, window[len(window) - keep:], projected,
                    summary_reserve=summary_reserve) \
                    > self.settings.qa_compaction_target_ratio:
                keep -= 1
        kept = window[len(window) - keep:]
        boundary = await self._message_row(UUID(str(kept[0]['user_id'])))
        if boundary is None:
            return {}
        after_created, after_id = None, None
        if active is not None:
            pointer = await self._message_row(UUID(active['covered_rounds'][-1]['user_id']))
            if pointer is None:
                await self._invalidate_summary(active['id'], 'source_changed')
                active = None
            else:
                after_created, after_id = pointer.created_at, pointer.id
        capacity_triggered = capacity_hit or forced
        calls, reason = 0, 'no_pending'
        while calls < self.settings.qa_compaction_max_calls_per_run:
            async with self.factory() as db:
                rounds = await self._pending_rounds(db, sid, boundary.created_at, boundary.id,
                    after_created, after_id)
            rounds = compaction.select_rounds(rounds, self.settings.qa_compaction_max_input_bytes,
                active['summary'] if active is not None else '')
            if not rounds:
                reason = 'no_pending'
                break
            if active is not None and active['generation'] >= self.settings.qa_compaction_max_generation:
                # Bounded rebuild from the earliest covered round; the pointer may
                # move back, but no original content is discarded.  Only rebuild
                # when new pending rounds actually exist.
                await self._invalidate_summary(active['id'], 'generation_limit')
                audit['rebuilt'] = 'generation_limit'
                active, after_created, after_id = None, None, None
                async with self.factory() as db:
                    rounds = await self._pending_rounds(db, sid, boundary.created_at, boundary.id)
                rounds = compaction.select_rounds(rounds, self.settings.qa_compaction_max_input_bytes)
                if not rounds:
                    reason = 'no_pending'
                    break
            pending_bytes = sum(len(item['question'].encode('utf-8'))
                + len(item['answer'].encode('utf-8')) + 64 for item in rounds)
            if (not capacity_triggered and len(rounds) < self.settings.qa_compaction_trigger_rounds
                    and pending_bytes < self.settings.qa_compaction_max_input_bytes):
                reason = 'below_trigger'
                break
            messages = compaction.prompt(active['summary'] if active is not None else '', rounds)
            if compaction.estimated_bytes(messages) > self.settings.qa_compaction_max_input_bytes:
                reason = 'input_too_large'
                break
            remaining = self.run_deadline - time.monotonic()
            if remaining <= 0:
                reason = 'run_deadline'
                break
            timeout = min(self.settings.qa_compaction_timeout_seconds, remaining)
            started_at, started = time.monotonic(), False
            try:
                report = await inspect_budget(self.models, self.settings, messages, purpose='compaction')
                require_budget(report)
                # Let the page show why the answer is waiting; this is a visible
                # pre-generation step, not a silent stall.
                await self._compaction_event('started', rounds=len(rounds),
                    generation=(active['generation'] + 1) if active is not None else 1,
                    rebuilt=bool(audit.get('rebuilt')), timeout_seconds=round(timeout, 1),
                    capacity_ratio=round(capacity, 3), forced=forced)
                started = True
                with span_purpose('compaction'):
                    response = await asyncio.wait_for(
                        self.models.invoke(messages, max_output_tokens=report['output_reserved']),
                        timeout)
            except LostLease:
                raise
            except Exception as error:
                reason = str(getattr(error, 'code', type(error).__name__))[:64]
                if started:
                    await self._compaction_event('failed', rounds=len(rounds), reason=reason,
                        elapsed_ms=int((time.monotonic() - started_at) * 1000))
                break
            text = getattr(response, 'content', response)
            if not isinstance(text, str) or not text.strip():
                reason = 'empty_summary'
                await self._compaction_event('failed', rounds=len(rounds), reason=reason,
                    elapsed_ms=int((time.monotonic() - started_at) * 1000))
                break
            text = text.strip()
            if len(text) > compaction.MAX_SUMMARY_CHARS:
                reason = 'summary_too_long'
                await self._compaction_event('failed', rounds=len(rounds), reason=reason,
                    elapsed_ms=int((time.monotonic() - started_at) * 1000))
                break
            record = compaction.build_record(sid, active, rounds, text,
                self.settings.chat_model_name, compaction.estimated_bytes(messages))
            record['id'] = uuid4()
            if not await self._write_summary(active, record):
                reason = 'concurrent_update'
                await self._compaction_event('failed', rounds=len(rounds), reason=reason,
                    elapsed_ms=int((time.monotonic() - started_at) * 1000))
                break
            await self._compaction_event('updated', rounds=len(rounds),
                covered_rounds=record['covered_count'], generation=record['generation'],
                elapsed_ms=int((time.monotonic() - started_at) * 1000))
            active = record
            after_created, after_id = rounds[-1]['created_at'], UUID(str(rounds[-1]['user_id']))
            calls += 1
        # Only rounds not covered by the final summary stay in the prompt.
        final_covered = {entry['answer_id'] for entry in active['covered_rounds']} if active else set()
        index = 0
        while index < len(window) and str(window[index]['answer_id']) in final_covered:
            index += 1
        kept_pairs = pairs[index:]
        kept_planning = planning[index:]
        audit.update(calls=calls, reason=reason, capacity=round(capacity, 3),
            capacity_hit=capacity_hit, forced=forced,
            status='updated' if calls else ('failed' if reason not in ('no_pending', 'below_trigger') else 'skipped'))
        result = {'history': kept_pairs, 'planning_history': kept_planning,
            'diagnostics': {**(state.get('diagnostics') or {}), 'history_compaction': audit}}
        if active is not None:
            result['history_summary'] = compaction.view(active)
        if forced:
            kept_count = len(kept_pairs)
            if calls:
                text = ('已压缩更早的对话：共覆盖 %d 轮，保留最近 %d 轮原文。'
                    % (active['covered_count'], kept_count))
            elif reason in ('no_pending', 'below_trigger'):
                text = '当前对话没有需要压缩的更早内容，保留最近 %d 轮原文。' % kept_count
            else:
                text = ('压缩未完成（%s），本轮保留原文历史。'
                    % compaction.reason_text(reason))
            result['compaction_reply'] = text
            if only:
                result['compaction_only'] = True
                result['deterministic_answer'] = text
        return result

    async def _message_row(self, message_id):
        async with self.factory() as db:
            return await db.get(Message, message_id)

    async def compaction_reply(self, state):
        await self.stage('compaction_reply')
        await self.write('answer_delta', {'delta': state.get('deterministic_answer')
            or '当前对话没有需要压缩的内容。'})
        return {}

    async def plan_request(self, state):
        from app.modules.qa import planning, planning_context
        await self.stage('plan_request')
        # The provider wait happens after leaving the read transaction.
        async with self.factory() as db:
            run = await get_run(db, self.id)
            try:
                facts = await planning_context.request_facts(db, run, state['planning_history'], self.settings,
                    history_summary=state.get('history_summary'))
            except ValueError:
                raise QAFailure('planning_facts_invalid', '本轮规划目录或历史超出约束，请缩小范围。') from None
        try:
            plan = await planning.plan_request(facts, self.models, settings=self.settings)
        except planning.PlanningFailure as error:
            async with self.factory() as db, db.begin():
                message = await self.locked(db)
                message.planning_context = planning_context.append_revision(message.planning_context, facts,
                    calls=error.calls, error=error.code)
            if error.code in ('chat_context_budget_exceeded', 'planning_input_limit'):
                return await self.budget_coverage_gap(state, error, stage='plan_request')
            raise
        paths = {task.route: planning_context.path_config_hash(self.settings, task.route) for task in plan.tasks}
        async with self.factory() as db, db.begin():
            message = await self.locked(db)
            message.planning_context = planning_context.append_revision(message.planning_context, facts, plan, calls=plan.calls)
            message.execution_context = {**message.execution_context, 'path_config_hashes': paths}
        common = dict(request_facts=facts, validated_plan=plan)
        from app.modules.qa.task_results import result_context
        if len(plan.tasks) > 1:
            pending, prepared = list(plan.tasks), []
            while pending:
                task = next(item for item in pending if all(dep in {row['plan_task']['task_id'] for row in prepared} for dep in item.depends_on))
                pending.remove(task)
                child = {**state, **common, **self.task_scope({**state, **common}, facts, task), 'plan_task': task.model_dump(mode='json')}
                if task.next_step == 'execute':
                    if child['route'] in EVIDENCE_ROUTES and child['kb_ids']:
                        child.update(await self.prepare_query(child))
                        child.update(await self.retrieve(child))
                        child.update(await self.fuse_and_check(child))
                        child.update(await self.rerank(child))
                    child.update(await self.build_context(child))
                else:
                    child.update(records=[], candidates=[], skipped=[])
                prepared.append(child)
            return {**common, 'route': 'batch', 'task_states': prepared}
        if any(task.next_step != 'execute' for task in plan.tasks):
            return {**common, 'route': 'direct_response', 'plan_results': result_context(plan)}
        task = plan.tasks[0]
        return {**common, **self.task_scope({**state, **common}, facts, task)}

    def task_scope(self, state, facts, task):
        from app.modules.qa.task_results import result_context
        attachment_input = (task.route == 'input_processing' and bool(task.bound_inputs)
            and task.evidence.coverage in ('focused', 'full_document', 'named_sections')
            and all(facts.source_catalog[ref].kind == 'selected_attachment' for ref in task.bound_inputs))
        message_input = (task.route == 'input_processing' and task.action in ('transform', 'extract', 'summarize')
            and task.evidence.coverage == 'focused' and bool(task.bound_inputs)
            and all(facts.source_catalog[ref].kind == 'current_message' for ref in task.bound_inputs))
        if task.route not in ('direct_response',) + EVIDENCE_ROUTES and not (attachment_input or message_input):
            return {'route': 'direct_response', 'plan_results': result_context(
                state['validated_plan'].model_copy(update={'tasks': [task]}))}
        route_mode = {'direct_response': 'plain', 'dimension_compare': 'compare',
            'evidence_reasoning': 'reasoning'}.get(task.route, state['mode'])
        result = {'route': task.route, 'plan_task': task.model_dump(mode='json'),
            'question': task.standalone_question, 'query': task.standalone_question,
            'answer_mode': route_mode}
        if attachment_input:
            bound_ids = {str(facts.source_catalog[ref].resource_id) for ref in task.bound_inputs}
            result.update(attachment_ids=[key for key in state['attachment_ids'] if key in bound_ids],
                selections=[item for item in state['selections'] if item['attachment_id'] in bound_ids],
                kb_ids=[], history=[], answer_mode='attachment')
        elif message_input:
            # Preserve the user's actual text, never the model's standalone rewrite.
            result.update(question=facts.original_question, query=facts.original_question,
                attachment_ids=[], selections=[], kb_ids=[], history=[], answer_mode='plain')
        elif task.route == 'direct_response':
            result.update(attachment_ids=[], selections=[], kb_ids=[])
            if len(state['validated_plan'].tasks) == 1:
                result.update(question=facts.original_question, query=facts.original_question)
        elif task.route in EVIDENCE_ROUTES:
            kb_ids = {str(facts.source_catalog[ref].resource_id) for ref in task.bound_inputs
                if facts.source_catalog[ref].kind == 'selected_knowledge_base'}
            attachment_ids = {str(facts.source_catalog[ref].resource_id) for ref in task.bound_inputs
                if facts.source_catalog[ref].kind == 'selected_attachment'}
            result.update(kb_ids=[key for key in state['kb_ids'] if key in kb_ids],
                attachment_ids=[key for key in state['attachment_ids'] if key in attachment_ids],
                selections=[item for item in state['selections'] if item['attachment_id'] in attachment_ids])
        return result

    async def prepare_query(self, state):
        await self.stage('prepare_query')
        diagnostics = dict(state['diagnostics'])
        foundation = state.get('execution_version') == 3
        try:
            # New-path model input must pass the same public adapter contract.
            if foundation and state.get('plan_task'):
                return {'query': state['plan_task']['standalone_question'], 'diagnostics': diagnostics}
            rewrite = None if foundation else getattr(self.models, 'rewrite', None)
            summary = (state.get('history_summary') or {}).get('text')
            operation = rewrite(state['question'], state['history']) if rewrite else rewrite_query(
                self.models, state['question'], state['history'],
                settings=self.settings if foundation else None, diagnostics=diagnostics, summary=summary)
            query = await asyncio.wait_for(operation, self.settings.qa_rewrite_timeout_seconds)
            return {'query': query, 'diagnostics': diagnostics}
        except QAFailure:
            await self.write('stage_changed', {'stage': 'check_rewrite_budget'}, diagnostics=diagnostics)
            raise
        except Exception:
            return {'diagnostics': {**diagnostics, 'rewrite': 'fallback_original'}}

    async def retrieve(self, state):
        await self.stage('retrieve')
        try:
            if self.settings.retrieval_agent_enabled:
                from app.modules.retrieval_agent.contracts import RetrievalRequest, RetrievalDeps
                from app.modules.retrieval_agent.graph import run_retrieval
                pack = await run_retrieval(RetrievalRequest(question=state['question'],
                    standalone_question=state.get('query') if self.simple_review_path(state)
                        or state.get('plan_task', {}).get('action') == 'lookup' else None, history=state.get('history', []),
                    defer_refine=self.simple_review_path(state),
                    kb_ids=state['kb_ids'], purpose='kb_qa', run_id=str(self.id), deadline=self.run_deadline),
                    mode='answer', deps=RetrievalDeps(self.settings, self.models, self.factory, self.search))
                await self.activity(f'检索子图选入 {len(pack.items)} 条证据')
                return {'records': pack.records, 'routes': [], 'retrieval_pack': pack.model_dump(),
                    'diagnostics': {**state['diagnostics'], 'retrieval_agent': pack.model_dump(exclude={'items'})}}
            self.take_retrieval_batch(state)
            vector = await self.models.embed(state['query'])
            self.candidate_limit = min(150 * len(state['kb_ids']), 500)
            routes = await asyncio.wait_for(asyncio.to_thread(self.search, self.settings, state['query'], vector, state['kb_ids'], self.candidate_limit),
                self.settings.qa_retrieval_timeout_seconds)
            self.vector = vector
            await self.activity(f'已召回 {sum(len(route) for route in routes)} 个候选分块')
            return {'routes': routes}
        except QAFailure:
            raise
        except Exception:
            raise QAFailure('retrieval_unavailable', '检索服务暂时不可用，请检查 Embedding 和 Milvus 后重试。') from None

    async def fuse_and_check(self, state):
        if state.get('retrieval_pack'):
            return {}
        await self.stage('fuse_and_check')
        async with self.factory() as db:
            records = await retrieval.qualify(db, retrieval.fuse(state['routes']), state['kb_ids'], self.settings)
        supplemented = False
        if len(records) < 30 and self.candidate_limit < 500 and any(len(route) >= self.candidate_limit for route in state['routes']):
            supplemented = True
            self.take_retrieval_batch(state)
            await self.activity('候选不足，正在扩大检索范围')
            try:
                routes = await asyncio.wait_for(asyncio.to_thread(self.search, self.settings, state['query'], self.vector, state['kb_ids'], 500),
                    self.settings.qa_retrieval_timeout_seconds)
                async with self.factory() as db:
                    records = await retrieval.qualify(db, retrieval.fuse(routes), state['kb_ids'], self.settings)
            except Exception:
                raise QAFailure('retrieval_unavailable', '补充检索失败，请稍后重试。') from None
        await self.activity(f'已筛选 {len(records[:30])} 条候选资料')
        return {'records': records[:30], 'diagnostics': {**state['diagnostics'], 'supplemented': supplemented, 'qualified_candidates': len(records)}}

    async def rerank(self, state):
        if state.get('retrieval_pack'):
            return {}
        await self.stage('rerank')
        configured = all((self.settings.rerank_model_base_url, self.settings.rerank_model_name, self.settings.rerank_model_api_key))
        if not state['records'] or not configured:
            return {'diagnostics': {**state['diagnostics'], 'rerank': 'not_configured' if not configured else 'no_candidates'}}
        try:
            records = await asyncio.wait_for(self.models.rerank(state['query'], state['records']), self.settings.qa_rerank_timeout_seconds)
            return {'records': records, 'diagnostics': {**state['diagnostics'], 'rerank': 'applied'}}
        except Exception:
            return {'diagnostics': {**state['diagnostics'], 'rerank': 'fallback_rrf'}}

    async def build_context(self, state):
        await self.stage('build_context')
        if state.get('plan_results') or state.get('task_states'):
            return {'records': [], 'candidates': [], 'skipped': []}
        expanded = state['records'] if state.get('retrieval_pack') else []
        if not state.get('retrieval_pack') and state.get('route') in (None,) + EVIDENCE_ROUTES and state['kb_ids']:
            async with self.factory() as db:
                expanded = await retrieval.expand(db, state['records'], state['kb_ids'], self.settings)
        candidates, skipped = [], []
        if state['attachment_ids']:
            from app.modules.attachments.service import collect_attachment_context
            if {item['attachment_id'] for item in state['selections']} != set(state['attachment_ids']):
                raise QAFailure('attachment_identity_changed', '提交时附件身份缺失，请重新发起问题。')
            async def cancel_check():
                async with self.factory() as db:
                    message = await self.locked(db)
                    if message.cancel_requested_at:
                        raise LostLease()
                return False
            async def progress(value):
                data = value.model_dump(mode='json')
                async with self.factory() as db, db.begin():
                    message = await self.locked(db)
                    message.diagnostics = {**(message.diagnostics or {}), 'attachment_parsing': data}
                    event(db, message, 'attachment_parsing', data)
            try:
                collection = await collect_attachment_context(factory=self.factory, settings=self.settings,
                    sid=UUID(state['session_id']), attachment_ids=[UUID(value) for value in state['attachment_ids']],
                    deadline=state['deadline'], cancel_check=cancel_check, on_progress=progress,
                    expected_attempt_ids={UUID(item['attachment_id']): UUID(item['attempt_id']) for item in state['selections']})
            except ApiError as error:
                raise QAFailure(error.code, error.message) from None
            attachment_context.verify_collection(collection, state['selections'])
            candidates = collection.candidates
            skipped = [dict(source_kind='attachment', **item.model_dump(mode='json')) for item in collection.skipped]
        return {'records': expanded, 'candidates': candidates, 'skipped': skipped}

    async def freeze_evidence(self, state):
        await self.stage('freeze_evidence')
        if state.get('plan_results'):
            from app.modules.qa.task_results import result_text
            context = state['plan_results']
            async with self.factory() as db, db.begin():
                message = await self.locked(db)
                frozen = turn_context.freeze_turn_context(message, retrieved=[], included=[], skipped=[],
                    messages=[], coverage=dict(complete=False, model_call_planned=False))
                message.result_context = context
                event(db, message, 'context', frozen)
                event(db, message, 'task_result', {'result_context': context})
            return dict(references=[], prompt_messages=[], notices=[], deterministic_answer=result_text(context))
        for attempt in range(3):
            try:
                return await self.freeze_snapshot(state)
            except QAFailure as error:
                if state.get('execution_version') != 3 or error.code not in (
                        'chat_context_budget_exceeded', 'question_budget_exceeded'):
                    raise
                return await self.budget_coverage_gap(state, error)
            except DBAPIError as error:
                if getattr(error.orig, 'sqlstate', None) != '40001' or attempt == 2:
                    raise
                # A lease renewal invalidated this snapshot; no model generation has started.
                await asyncio.sleep(0)

    async def budget_coverage_gap(self, state, error, *, stage='freeze_evidence'):
        """Explain a resource limit; never reinterpret it as no matching evidence."""
        from app.modules.qa.task_results import result_context
        notice = ('本轮问题、历史与资料超过可用上下文预算，未完成全部证据验证。'
            '这不表示知识库没有相关资料；本轮不生成未经验证的业务结论。'
            '请缩小本次资料范围，或在新会话中分项提问。')
        if state.get('validated_plan'):
            context = result_context(state['validated_plan'])
        else:
            from app.modules.qa.planning_contracts import ResultContext, TaskResult
            context = ResultContext(task_results=[TaskResult(task_id='t1', outcome='coverage_gap',
                actual_route='evidence_qa' if state.get('kb_ids') else 'direct_response')]).model_dump(mode='json')
        for item in context['task_results']:
            item.update(outcome='coverage_gap', error=None, evidence_keys=[], limitations=[notice])
            item['coverage'].update(complete=False, model_call_planned=False,
                semantic_verified=False, generation_authorized=False)
        context['clarification'] = None
        audit = dict(reason=error.code, selected_knowledge_base_ids=list(state.get('kb_ids', [])),
            stage=stage, plan_completed=bool(state.get('validated_plan')), generation_authorized=False)
        async with self.factory() as db, db.begin():
            message = await self.locked(db)
            message.result_context = context
            message.source_references = []
            message.knowledge_references = []
            message.diagnostics = {**(message.diagnostics or {}), 'budget_degradation': audit}
            frozen = turn_context.freeze_turn_context(message, retrieved=[], included=[], skipped=[],
                messages=[], coverage=dict(complete=False, model_call_planned=False,
                    budget_degradation=audit, limitation=notice))
            event(db, message, 'task_result', {'result_context': context})
            event(db, message, 'context', frozen)
        return dict(references=[], prompt_messages=[], notices=[], deterministic_answer=notice)

    def simple_review_path(self, state):
        task = state.get('plan_task', {})
        plan = state.get('validated_plan')
        return bool(self.settings.retrieval_agent_enabled and state.get('execution_version') == 3
            and plan and len(plan.tasks) == 1 and not state.get('task_states')
            and task.get('route') == 'evidence_qa' and task.get('action') in ('lookup', 'explain', 'extract')
            and task.get('evidence', {}).get('coverage') == 'focused'
            and len(state.get('query', state['question'])) <= 80
            and not state.get('attachment_ids') and not state.get('history')
            and not self.memory_prompt_active)

    async def read_review_snapshot(self, state):
        # Lease heartbeats can invalidate a repeatable-read transaction. Retry
        # only the database read, keeping the same model-call allowance/deadline.
        for attempt in range(3):
            try:
                return await self.snapshot_phase(state, prepare_only=True)
            except DBAPIError as error:
                if getattr(error.orig, 'sqlstate', None) != '40001' or attempt == 2:
                    raise
                await asyncio.sleep(0)

    async def freeze_snapshot(self, state):
        from app.integrations.models.chat_budget import inspect_budget, require_budget
        if state.get('execution_version') == 3:
            state = {**state, **self.supplement_state}
            from app.modules.qa.evidence_review import (ReviewSession, ReviewFailure, VerifyFailure,
                prepare_review, review_current_evidence, verify_current_evidence)
            if self.review_session is None:
                self.review_session = ReviewSession.start(self.settings, self.run_deadline)
            async def reader():
                value = await self.read_review_snapshot(state)
                return prepare_review(state['request_facts'], state['validated_plan'], value['review_references'])
            try:
                if self.review_result is None:
                    await self.activity('正在复核证据与结论是否一致')
                    self.review_result = await review_current_evidence(reader, self.models,
                        settings=self.settings, deadline=self.run_deadline, session=self.review_session,
                        compact=self.settings.retrieval_agent_enabled or self.settings.qa_review_protocol == 'compact')
                    requests = [(task['task_id'], item) for task in (self.review_result.get('review') or {}).get('tasks', [])
                        for item in task['needs_supplement']]
                    target = next((child for child in state.get('task_states', [])
                        if requests and child['plan_task']['task_id'] == requests[0][0]), state)
                    task_id = target.get('plan_task', {}).get('task_id')
                    if requests and target.get('kb_ids') and self.retrieval_batches < 8 and self.task_retrieval_batches.get(task_id, 0) < 2 and len(self.review_session.calls) < 2:
                        before = self.review_result['source_manifest_sha256']
                        await self.supplement_evidence(target, requests[0][1])
                        if state.get('task_states'):
                            self.supplement_state = {'task_states': state['task_states']}
                        if (await reader()).manifest_sha256 != before:
                            self.review_result = await review_current_evidence(reader, self.models,
                                settings=self.settings, deadline=self.run_deadline, session=self.review_session,
                                compact=self.settings.retrieval_agent_enabled or self.settings.qa_review_protocol == 'compact')
                        self.review_result['supplement'] = dict(task_id=requests[0][0], request=requests[0][1], batches=self.retrieval_batches)
                prepared = await self.snapshot_phase(state, prepare_only=True)
                current = prepare_review(state['request_facts'], state['validated_plan'], prepared['review_references'])
                if current.manifest_sha256 != self.review_result['source_manifest_sha256']:
                    self.review_result = await review_current_evidence(reader, self.models,
                        settings=self.settings, deadline=self.run_deadline, session=self.review_session,
                        compact=self.settings.retrieval_agent_enabled or self.settings.qa_review_protocol == 'compact')
                    prepared = await self.snapshot_phase(state, prepare_only=True)
                    current = prepare_review(state['request_facts'], state['validated_plan'], prepared['review_references'])
                    if current.manifest_sha256 != self.review_result['source_manifest_sha256']:
                        raise QAFailure('evidence_changed', '复核清单与最终资料不一致，未冻结或生成回答。')
                state = {**state, 'review_result': self.review_result}
                if self.verification_result is not self.review_result:
                    self.review_result = await verify_current_evidence(reader, self.review_result, self.models,
                        settings=self.settings, deadline=self.run_deadline)
                    self.verification_result = self.review_result
                    # Verification can make an evidence task answerable, which changes
                    # the batch answer prompt; rebuild it before counting that prompt.
                    if self.review_result.get('verified_task_ids'):
                        state = {**state, 'review_result': self.review_result}
                        prepared = await self.snapshot_phase(state, prepare_only=True)
                        current = prepare_review(state['request_facts'], state['validated_plan'],
                            prepared['review_references'])
                        if current.manifest_sha256 != self.review_result['source_manifest_sha256']:
                            raise QAFailure('evidence_changed', '语义复核清单与最终资料不一致，未冻结或生成回答。')
                state = {**state, 'review_result': self.review_result}
                if self.simple_review_path(state):
                    from app.modules.qa.evidence_review import reviewed_answer
                    answer = reviewed_answer(state['request_facts'], state['validated_plan'],
                        prepared['review_references'], self.review_result)
                    if answer:
                        state = {**state, 'reviewed_answer': answer}
                if not state.get('reviewed_answer') and prepared['budget_input'] and (state.get('task_states') or all(item['status'] in ('not_required', 'verified')
                        for item in self.review_result['task_assessments'])):
                    report = await inspect_budget(self.models, self.settings, prepared['budget_input'], purpose='answer', stream=True)
                    await self.write('stage_changed', {'stage': 'check_answer_budget'},
                        diagnostics={**state['diagnostics'], 'chat_budget': report})
                    require_budget(report)
                else:
                    report = None
                return await self.snapshot_phase(state, checked=(prepared['snapshot_hash'], report))
            except QAFailure as error:
                calls = (error.calls if isinstance(error, (ReviewFailure, VerifyFailure))
                    else self.review_session.calls)
                async with self.factory() as db, db.begin():
                    message = await self.locked(db)
                    message.planning_context = {**message.planning_context, 'evidence_review': dict(
                        status='failed', calls=calls, error=error.code, semantic_verified=False, generation_authorized=False)}
                raise
        prepared = await self.snapshot_phase(state)
        if 'budget_input' not in prepared:
            return prepared
        # snapshot_phase has closed its DB session before any counter wait.
        report = await inspect_budget(self.models, self.settings, prepared['budget_input'], purpose='answer', stream=True)
        await self.write('stage_changed', {'stage': 'check_answer_budget'},
            diagnostics={**state['diagnostics'], 'chat_budget': report})
        require_budget(report)
        return await self.snapshot_phase(state, checked=(prepared['snapshot_hash'], report))

    async def supplement_evidence(self, state, request):
        """One in-scope supplement shares both retrieval and review-run allowances."""
        await self.stage('supplement_evidence')
        remaining = min(self.run_deadline, self.review_session.expires) - time.monotonic()
        if remaining <= 0:
            raise QAFailure('review_timeout', '补充取证期限已到，未授权生成。')
        await self.activity('正在补充检索当前任务所需资料')
        self.take_retrieval_batch(state)
        query = state['question'] + '\nSupplement for current task: ' + request['query']
        try:
            async with asyncio.timeout(remaining):
                vector = await self.models.embed(query)
                routes = await asyncio.wait_for(asyncio.to_thread(self.search, self.settings,
                    query, vector, state['kb_ids'], 500), self.settings.qa_retrieval_timeout_seconds)
                async with self.factory() as db:
                    records = await retrieval.qualify(db, retrieval.fuse([*state['routes'], *routes]),
                        state['kb_ids'], self.settings)
                configured = all((self.settings.rerank_model_base_url, self.settings.rerank_model_name,
                    self.settings.rerank_model_api_key))
                if records and configured:
                    try:
                        records = await asyncio.wait_for(self.models.rerank(state['question'], records),
                            self.settings.qa_rerank_timeout_seconds)
                    except Exception:
                        state['diagnostics'] = {**state['diagnostics'], 'supplement_rerank': 'fallback_rrf'}
                async with self.factory() as db:
                    state['records'] = await retrieval.expand(db, records[:30], state['kb_ids'], self.settings)
                self.supplement_state = dict(records=state['records'], diagnostics=state['diagnostics'])
        except TimeoutError:
            raise QAFailure('review_timeout', '补充取证超时，未授权生成。') from None
        except QAFailure:
            raise
        except Exception:
            raise QAFailure('retrieval_unavailable', '补充取证失败，未授权生成。') from None

    def take_retrieval_batch(self, state):
        key = state.get('plan_task', {}).get('task_id', 'legacy')
        if state.get('execution_version') == 3 and (self.retrieval_batches >= 8 or self.task_retrieval_batches.get(key, 0) >= 2):
            raise QAFailure('retrieval_batch_limit', '本轮取证批次已用尽，未处理范围不代表没有资料。')
        self.retrieval_batches += 1
        self.task_retrieval_batches[key] = self.task_retrieval_batches.get(key, 0) + 1

    async def batch_snapshot(self, state, *, checked=None, prepare_only=False):
        await self.ensure_memory(state)
        from app.integrations.models.chat_budget import digest
        from app.modules.qa.evidence_review import prepare_review
        from app.modules.qa.task_results import result_context, result_text
        plan = state['validated_plan']
        clock = getattr(state.get('request_facts'), 'request_clock', None)
        async with self.factory() as db:
            if db.bind.dialect.name == 'postgresql':
                await db.connection(execution_options={'isolation_level': 'REPEATABLE READ'})
            message = await self.locked(db)
            rows = []
            for child in state['task_states']:
                task = next(item for item in plan.tasks if item.task_id == child['plan_task']['task_id'])
                if task.next_step != 'execute' or child.get('plan_results'):
                    rows.append(dict(review_references=[], retrieved=[], skipped=[], coverage=dict(
                        complete=False, model_call_planned=False), deterministic_answer=''))
                else:
                    rows.append(await self.snapshot_phase(child, prepare_only=True, snapshot_db=db))
            # Round-robin whole groups: preserve each task's ranking, charge shared text once.
            def key(ref):
                return digest({name: value for name, value in ref.items()
                    if name not in ('ref_no', 'verified_at', 'task_ids', 'rrf_rank', 'rrf_score',
                        'rerank_rank', 'rerank_score', 'selection_reason', 'seed_index_ids')})
            shared, ordered = {}, []
            for offset in range(max((len(row['review_references']) for row in rows), default=0)):
                for child, row in zip(state['task_states'], rows):
                    if offset >= len(row['review_references']):
                        continue
                    ref = row['review_references'][offset]
                    identifier, task_id = key(ref), child['plan_task']['task_id']
                    if identifier not in shared:
                        shared[identifier] = {**ref, 'task_ids': []}
                        ordered.append(shared[identifier])
                    shared[identifier]['task_ids'].append(task_id)
            included, _, excluded = retrieval.joint_budget(ordered, [], state['question'],
                self.settings, mode='combined', clock=clock,
                reserved_cost=self.memory_reserve_cost())
            coverages = {}
            for child, row in zip(state['task_states'], rows):
                task_id = child['plan_task']['task_id']
                actual = [ref for ref in included if task_id in ref['task_ids']]
                section_scope = None
                evidence = child['plan_task']['evidence']
                if evidence['coverage'] == 'named_sections' and child.get('candidates'):
                    _, section_scope = attachment_context.select_named_sections(child['candidates'],
                        child['selections'], evidence['sections'])
                coverage, _, _ = attachment_context.coverage_result(question=child['question'],
                    selections=child['selections'], candidates=child.get('candidates', []), included=actual,
                    skipped=[*row['skipped'], *excluded], kb_ids=child['kb_ids'], section_scope=section_scope,
                    full_document=evidence['coverage'] == 'full_document')
                if row['deterministic_answer'] or (row['review_references'] and not actual):
                    coverage.update(complete=False, model_call_planned=False)
                else:
                    coverage['model_call_planned'] = True
                coverages[task_id] = coverage
            prepared = prepare_review(state['request_facts'], plan, included)
            identity = digest(dict(manifest=prepared.manifest_sha256, coverage=coverages))
            review = state.get('review_result')
            verified_ids = set(review.get('verified_task_ids') or []) if review else set()
            safe_ids = {task.task_id for task in plan.tasks if task.next_step == 'execute' and not task.depends_on
                and (task.route == 'direct_response' or (task.route == 'input_processing' and task.action in ('transform', 'extract', 'summarize')
                    and task.evidence.coverage == 'focused' and task.bound_inputs
                    and all(state['request_facts'].source_catalog[ref].kind == 'current_message' for ref in task.bound_inputs)))} | verified_ids
            safe_tasks = [task for task in plan.tasks if task.task_id in safe_ids]
            authorized_refs = []
            if verified_ids:
                authorized_refs = [{**ref, 'ref_no': index} for index, ref in enumerate(
                    (ref for ref in included if set(ref.get('task_ids', [])) & verified_ids), 1)]
            prompt = []
            if safe_tasks:
                import json
                question = json.dumps([dict(task_id=task.task_id,
                    question=state['request_facts'].original_question if task.route == 'input_processing'
                    else task.standalone_question)
                    for task in safe_tasks], ensure_ascii=False)
                if authorized_refs:
                    prompt = turn_context.logical_messages(retrieval.prompt(
                        '请按任务分段输出 Markdown 正文，不要回显任务 JSON 或数组；有资料依据的结论必须使用本轮证据编号：' + question,
                        [], authorized_refs, mode='knowledge_base', clock=clock))
                else:
                    prompt = turn_context.logical_messages(retrieval.prompt(
                        '仅处理下列普通交流或当前文本转换任务，不回答其他资料任务；'
                        '原始消息中的其他请求由应用另行答复，本回答不得提及、评论、解释或代答它们，也不索要资料：'
                        + question, [], [], mode='plain', clock=clock))
                prompt.append(dict(role='user', content='本轮用户原始消息（用于理解称呼、语言与表达要求，'
                    '业务回答仅限上述获准任务）：' + state['request_facts'].original_question))
            if prompt:
                prompt = self.inject_memory(prompt)
            else:
                self.memory_prompt_active = False
            if prepare_only or checked is None:
                return dict(budget_input=prompt, snapshot_hash=identity, review_references=included)
            if identity != checked[0] or prepared.manifest_sha256 != review['source_manifest_sha256']:
                raise QAFailure('evidence_changed', '多任务复核与最终快照不同，未冻结或生成回答。')
            if review['calls'] and time.monotonic() >= self.review_session.expires:
                raise QAFailure('review_timeout', '证据复核统一期限已到，未授权生成。')
            context = result_context(plan, review=review, task_coverages=coverages)
            # Only independent non-evidence tasks can generate before semantic acceptance.
            for task in plan.tasks:
                if task.depends_on and task.next_step != 'suggest_skill':
                    safe_ids.discard(task.task_id)
                    result = next(item for item in context['task_results'] if item['task_id'] == task.task_id)
                    result.update(outcome='needs_source', limitations=[*result['limitations'], '依赖任务结果尚未获准作为下游输入。'])
            if checked[1] is not None:
                from app.integrations.models.chat_budget import require_budget
                require_budget(checked[1])
                if digest(prompt) != checked[1]['input_hash']:
                    raise QAFailure('evidence_changed', '多任务最终提示与计数输入不一致。')
            public_coverage = dict(complete=False, model_call_planned=bool(prompt), task_coverages=coverages,
                evidence_review={name: review[name] for name in ('status', 'source_manifest_sha256',
                    'semantic_verified', 'generation_authorized')})
            memory_meta = self.memory_coverage(self.memory_prompt_active)
            if memory_meta:
                public_coverage['memory'] = memory_meta
            if checked[1] is not None:
                public_coverage['chat_budget'] = checked[1]
            message.planning_context = {**message.planning_context, 'evidence_review': review}
            pending_context = {**context, 'task_results': [item for item in context['task_results'] if item['task_id'] not in safe_ids]}
            message.result_context = pending_context
            authorized_keys = {key(ref) for ref in authorized_refs}
            skipped = [*excluded, *(item for row in rows for item in row['skipped']),
                *({**ref, 'reason': 'generation_not_authorized', 'message': '仅复核出处，未发送给回答模型。'}
                  for ref in included if key(ref) not in authorized_keys)]
            frozen = turn_context.freeze_turn_context(message,
                retrieved=[item for row in rows for item in row['retrieved']], included=authorized_refs,
                skipped=skipped, messages=self.sanitized_messages(prompt), coverage=public_coverage)
            message.source_references = authorized_refs
            message.knowledge_references = [ref for ref in authorized_refs
                if ref['source_kind'] == 'knowledge_base']
            event(db, message, 'task_result', {'result_context': pending_context})
            if authorized_refs:
                event(db, message, 'references', {
                    'references': message.knowledge_references, 'sources': authorized_refs})
            event(db, message, 'context', frozen)
            await db.commit()
        prelude_context = {**context, 'task_results': [item for item in context['task_results'] if item['task_id'] not in safe_ids]}
        prelude = result_text(prelude_context)
        return dict(references=authorized_refs, prompt_messages=prompt,
            deterministic_answer='' if prompt else result_text(context),
            notices=[], task_prelude=prelude if prompt else '', review_result=review,
            answer_mode='knowledge_base' if authorized_refs else 'plain',
            answer_budget=checked[1] or {}, prepared_result=context, safe_task_ids=list(safe_ids))

    async def snapshot_phase(self, state, checked=None, prepare_only=False, snapshot_db=None):
        await self.ensure_memory(state)
        clock = getattr(state.get('request_facts'), 'request_clock', None)
        if state.get('task_states'):
            return await self.batch_snapshot(state, checked=checked, prepare_only=prepare_only)
        async with contextlib.AsyncExitStack() as stack:
            db = snapshot_db or await stack.enter_async_context(self.factory())
            if snapshot_db is None and db.bind.dialect.name == 'postgresql':
                await db.connection(execution_options={'isolation_level': 'REPEATABLE READ'})
            message = await self.locked(db)
            if state.get('execution_version') == 3:
                from app.modules.qa.planning_context import base_config_hash, path_config_hash
                if message.execution_context.get('base_config_hash') != base_config_hash(self.settings):
                    raise QAFailure('qa_configuration_changed', '服务配置已变化，请重新发起问题。')
                if any(path_config_hash(self.settings, route) != value for route, value in
                        message.execution_context.get('path_config_hashes', {}).items()):
                    raise QAFailure('qa_configuration_changed', '任务路径配置已变化，请重新发起问题。')
            from app.modules.qa.service import validate_scope
            try:
                await validate_scope(db, state['kb_ids'])
            except ApiError:
                raise QAFailure('knowledge_base_unavailable', '所选知识库已删除或不可用，请重新选择。')
            if state.get('execution_version') == 3:
                await attachment_context.revalidate_candidates(db, self.settings, state['session_id'], state.get('candidates', []))
            elif checked is not None and state.get('candidates'):
                from app.modules.attachments.service import attachment
                try:
                    for candidate in state['candidates']:
                        await attachment(db, UUID(state['session_id']), candidate.attachment_id)
                except ApiError:
                    raise QAFailure('evidence_changed', '计数期间附件已过期、删除或失效，请重新选择资料。') from None
            kb_refs = []
            scope_kb_ids = state['kb_ids'] if state.get('route') in (None,) + EVIDENCE_ROUTES else []
            if scope_kb_ids:
                kb_refs = retrieval.group_references(await retrieval.freeze(db, state['records'], scope_kb_ids, self.settings), state['records'])
                focus = {item['id']: item.get('strips', []) for item in state.get('retrieval_pack', {}).get('items', [])}
                for reference in kb_refs:
                    reference['retrieval_strips'] = [strip for strip in focus.get(reference['index_id'], [])
                        if strip in reference['actual_text']]
            full_document = state.get('plan_task', {}).get('evidence', {}).get('coverage') == 'full_document'
            section_scope = None
            if state.get('plan_task', {}).get('evidence', {}).get('coverage') == 'named_sections':
                refs, section_scope = attachment_context.select_named_sections(
                    state.get('candidates', []), state['selections'], state['plan_task']['evidence']['sections'])
            else:
                refs = kb_refs + [ref for candidate in state.get('candidates', [])
                    for ref in attachment_context.candidate_spans(candidate, state['question'], full_document=full_document)]
            retrieved = [attachment_context.describe_source(ref) for ref in refs]
            skipped = list(state.get('skipped', []))
            # Reserve coverage messages before selecting evidence, then fit final exact prompt.
            _, notices, _ = attachment_context.coverage_result(question=state['question'],
                selections=state['selections'], candidates=state.get('candidates', []), included=[], skipped=skipped, kb_ids=scope_kb_ids, section_scope=section_scope, full_document=full_document)
            answer_mode = state.get('answer_mode', state['mode'])
            # Pure input transforms clear history deliberately; do not attach the
            # earlier conversation summary where recent context is not used.
            summary = ((state.get('history_summary') or {}).get('text')
                if state.get('history') else None)
            if summary and state.get('history_summary'):
                coverage_summary = {key: state['history_summary'][key] for key in (
                    'summary_id', 'sha256', 'generation', 'covered_rounds', 'covered_through')}
            else:
                coverage_summary = None
            memory_reserved = self.memory_reserve_cost()
            included, history, budget_skipped = retrieval.joint_budget(refs, state['history'], state['question'],
                self.settings, mode=answer_mode, notices=notices, clock=clock, summary=summary,
                reserved_cost=memory_reserved)
            skipped += budget_skipped
            coverage, notices, answer = attachment_context.coverage_result(question=state['question'],
                selections=state['selections'], candidates=state.get('candidates', []), included=included, skipped=skipped, kb_ids=scope_kb_ids, section_scope=section_scope, full_document=full_document)
            retrieval_notices = state.get('retrieval_pack', {}).get('notices', [])
            if retrieval_notices:
                notices = [*notices, '本轮检索限制 ' + '、'.join(retrieval_notices)]
            # Notices can grow when candidates are omitted; always enforce the final cost.
            ceiling = self.settings.qa_model_context_tokens - self.settings.qa_output_max_tokens - self.settings.qa_safety_tokens
            while True:
                estimate = prompt_cost(self.settings, retrieval.prompt(
                    state['question'], history, included, mode=answer_mode, notices=notices, clock=clock, summary=summary))
                remaining_memory = self.memory_reserve_cost() if not answer else 0
                estimate += remaining_memory
                if estimate <= ceiling:
                    break
                if history:
                    history.pop(0)
                elif included:
                    skipped.append({**included.pop(), 'reason': 'context_budget', 'message': '最终提示预算不足。'})
                    coverage, notices, answer = attachment_context.coverage_result(question=state['question'],
                        selections=state['selections'], candidates=state.get('candidates', []), included=included, skipped=skipped, kb_ids=scope_kb_ids, section_scope=section_scope, full_document=full_document)
                elif remaining_memory:
                    self.memory_dropped_for_budget = True
                    self.memory_budget_excluded = True
                    self.memory_prompt_active = False
                else:
                    raise QAFailure('question_budget_exceeded', '问题及覆盖说明超出上下文预算，请缩小范围。')
            if answer_mode == 'plain' and state.get('history_has_sources'):
                coverage['historical_sources_only'] = True
                if attachment_context.task_kind(state['question']) != 'focused' or re.search(r'原文件|原件|重新读|第[一二三四五六七八九十0-9]+页', state['question']):
                    answer = '本轮未重新读取原文件。历史采用片段仍可回看，但不足以完成本次资料分析；请重新选择有效附件或重新上传。'
            logical = [] if answer else turn_context.logical_messages(retrieval.prompt(
                state['question'], history, included, mode=answer_mode, notices=notices, clock=clock, summary=summary))
            if logical:
                logical = self.inject_memory(logical)
            if coverage is not None:
                memory_meta = self.memory_coverage(self.memory_prompt_active)
                if memory_meta:
                    coverage['memory'] = memory_meta
            if coverage_summary:
                coverage['history_summary'] = coverage_summary
            # A deterministic response makes no model call; no evidence was sent.
            if answer:
                coverage['complete'] = False
                coverage['model_call_planned'] = False
                for detail in coverage.get('attachments', []):
                    detail['included_spans'] = []
                    detail['complete'] = False
                skipped.extend({**ref, 'reason': 'coverage_insufficient', 'message': '覆盖不足，未发送给模型。'} for ref in included)
                included = []
                if section_scope is not None:
                    coverage['sections'] = attachment_context.section_coverage(section_scope, included)
                    coverage['requested_scope_complete'] = False
            else:
                coverage['model_call_planned'] = True
            if state.get('execution_version') == 3:
                from app.integrations.models.chat_budget import digest
                def stable(value):
                    if isinstance(value, dict):
                        return {key: stable(item) for key, item in value.items() if key != 'verified_at'}
                    if isinstance(value, list):
                        return [stable(item) for item in value]
                    return value
                identity = digest(stable(dict(messages=logical, included=included,
                    coverage=coverage, skipped=skipped)))
                if prepare_only or checked is None:
                    return {'budget_input': logical, 'snapshot_hash': identity, 'review_references': included,
                        'retrieved': retrieved, 'skipped': skipped, 'coverage': coverage, 'history': history,
                        'notices': notices, 'deterministic_answer': answer}
                if identity != checked[0]:
                    raise QAFailure('evidence_changed', '计数期间资料或最终输入发生变化，请重新发起问题。')
                if checked[1] is not None:
                    coverage['chat_budget'] = checked[1]
                review = state['review_result']
                if review['calls'] and time.monotonic() >= self.review_session.expires:
                    raise QAFailure('review_timeout', '证据复核统一期限已到，未授权生成。')
                from app.modules.qa.evidence_review import prepare_review
                current = prepare_review(state['request_facts'], state['validated_plan'], included)
                if current.manifest_sha256 != review['source_manifest_sha256']:
                    raise QAFailure('evidence_changed', '复核证据与最终快照不一致，未授权生成。')
                message.planning_context = {**message.planning_context, 'evidence_review': review}
                coverage['evidence_review'] = {key: review[key] for key in (
                    'status', 'source_manifest_sha256', 'semantic_verified', 'generation_authorized')}
                if state.get('reviewed_answer'):
                    coverage.update(model_call_planned=False, answer_from_verified_review=True)
                    logical = []
                if not all(item['status'] in ('not_required', 'verified')
                        for item in review['task_assessments']) or answer:
                    from app.modules.qa.task_results import result_context, result_text
                    context = result_context(state['validated_plan'], review=review, coverage=coverage)
                    for task in context['task_results']:
                        task['coverage'].update(model_call_planned=False, complete=False)
                    message.result_context = context
                    event(db, message, 'task_result', {'result_context': context})
                    answer = answer or result_text(context)
                    skipped.extend({**ref, 'reason': 'generation_not_authorized',
                        'message': '复核未授权生成，正文未发送给回答模型。'} for ref in included)
                    included, logical = [], []
                    coverage['complete'] = False
                    coverage['model_call_planned'] = False
                    for detail in coverage.get('attachments', []):
                        detail['included_spans'] = []
                        detail['complete'] = False
                    if section_scope is not None:
                        coverage['sections'] = attachment_context.section_coverage(section_scope, [])
                        coverage['requested_scope_complete'] = False
            frozen = turn_context.freeze_turn_context(message, retrieved=retrieved, included=included,
                skipped=skipped, messages=self.sanitized_messages(logical), coverage=coverage)
            message.source_references = included
            message.knowledge_references = [ref for ref in included if ref['source_kind'] == 'knowledge_base']
            message.diagnostics = {**(message.diagnostics or {}), **state['diagnostics'], 'coverage': coverage,
                'budget_skipped': len(budget_skipped)}
            event(db, message, 'references', {'references': message.knowledge_references, 'sources': included})
            event(db, message, 'context', frozen)
            await db.commit()
        return {'references': included, 'prompt_messages': logical, 'history': history, "deterministic_answer": answer, 'notices': notices,
            'reviewed_answer': state.get('reviewed_answer', ''),
            'answer_budget': checked[1] if checked is not None else {},
            'review_result': state.get('review_result', {})}

    async def generate_answer(self, state):
        await self.stage('generate_answer')
        if state.get('reviewed_answer'):
            self.model_citations = citation_numbers(state['reviewed_answer'])
            if state.get('notices'):
                await self.write('answer_delta', {'delta': '本轮资料限制：' + chr(10) + chr(10).join(state['notices']) + chr(10)*2})
            await self.write('answer_delta', {'delta': state['reviewed_answer']})
            return {}
        if state.get('deterministic_answer'):
            await self.write('answer_delta', {'delta': state['deterministic_answer']})
            return {}
        if state.get('task_prelude'):
            await self.write('answer_delta', {'delta': state['task_prelude'] + chr(10)*2})
        if state.get('notices'):
            await self.write('answer_delta', {'delta': '本轮资料限制：' + chr(10) + chr(10).join(state['notices']) + chr(10)*2})
        prompt_messages = list(state['prompt_messages'])
        options = {}
        if state.get('execution_version') == 3:
            options['max_output_tokens'] = state['answer_budget']['output_reserved']
        iterator = None
        preload = object()
        first_part = preload
        first_empty = False
        if self.memory_packet is not None and self.memory_packet.manifest_id:
            dispatch = await self.dispatch_memory(prompt_messages, options) \
                if self.memory_prompt_active else None
            if dispatch is not None and dispatch.get('status') == 'dispatching':
                iterator = dispatch['iterator']
                first_part = dispatch.get('first_part')
                first_empty = bool(dispatch.get('empty'))
            elif dispatch is not None and dispatch.get('status') == 'unknown':
                if dispatch.get('error') is not None:
                    raise dispatch['error']
                raise QAFailure('answer_unavailable', '回答服务暂时不可用，请检查模型服务后重试。')
            else:
                prompt_messages = self.sanitized_messages(prompt_messages)
                self.memory_prompt_active = False
                if self.memory_admission_rejected:
                    await self.activity('个人记忆已在发送前撤销或关闭，本轮未使用记忆上下文。')
        if iterator is None:
            iterator = labeled_stream('answer', lambda: self.models.stream(
                turn_context.model_messages(prompt_messages), **options))
        else:
            preloaded_iterator = iterator

            async def _with_preloaded():
                if not first_empty:
                    yield first_part
                async for part in preloaded_iterator:
                    yield part
            iterator = _with_preloaded().__aiter__()
        first = True
        model_parts = []
        pending = None
        loop = asyncio.get_running_loop()
        first_deadline = loop.time() + self.settings.qa_first_token_timeout_seconds
        flush_at = loop.time() + 0.1
        try:
            while True:
                if pending is None:
                    pending = asyncio.create_task(anext(iterator))
                timeout = max(0, first_deadline - loop.time()) if first else self.settings.qa_total_timeout_seconds
                if self.output_buffer:
                    timeout = min(timeout, max(0, flush_at - loop.time()))
                done, _ = await asyncio.wait((pending,), timeout=timeout)
                if not done:
                    if first:
                        raise TimeoutError()
                    if self.output_buffer:
                        await self.write('answer_delta', {'delta': self.output_buffer}, consume_buffer=True)
                        flush_at = loop.time() + 0.1
                        continue
                    raise TimeoutError()
                try:
                    part = pending.result()
                except StopAsyncIteration:
                    break
                finally:
                    pending = None
                if not part:
                    continue
                first = False
                model_parts.append(part)
                if not self.output_buffer:
                    flush_at = loop.time() + 0.1
                self.output_buffer += part
                while len(self.output_buffer) >= 512:
                    await self.write('answer_delta', {'delta': self.output_buffer[:512]}, consume_buffer=True)
                    flush_at = loop.time() + 0.1
                if self.output_buffer and loop.time() >= flush_at:
                    await self.write('answer_delta', {'delta': self.output_buffer}, consume_buffer=True)
                    flush_at = loop.time() + 0.1
        finally:
            if pending is not None:
                pending.cancel()
                await asyncio.gather(pending, return_exceptions=True)
            if hasattr(iterator, 'aclose'):
                await iterator.aclose()
        if first:
            if state.get('execution_version') == 3:
                from app.modules.qa.evidence_review import reviewed_answer
                answer = reviewed_answer(state['request_facts'], state['validated_plan'],
                    state['references'], state['review_result'])
                if answer:
                    self.model_citations = citation_numbers(answer)
                    async with self.factory() as db, db.begin():
                        message = await self.locked(db)
                        message.diagnostics = {**(message.diagnostics or {}),
                            'answer_fallback': 'verified_claims_after_empty_output'}
                    await self.write('answer_delta', {'delta': answer})
                    return {}
            raise QAFailure('empty_answer', '模型未返回回答正文，请稍后重试。')
        self.memory_stream_completed = True
        # Scan only complete model output: notices and chunk boundaries are not syntax.
        self.model_citations = citation_numbers(''.join(model_parts))
        return {}

    async def validate_citations(self, state):
        await self.stage('validate_citations')
        # Plain text may contain [2026] or array notation; there is no evidence
        # numbering scheme in this mode and no new structured source references.
        if state.get('answer_mode', state['mode']) == 'plain' or state.get('deterministic_answer'):
            return {}
        numbers = self.model_citations
        known = {r['ref_no'] for r in state['references']}
        unknown = sorted(numbers - known)
        if unknown:
            raise QAFailure('invalid_citations', '模型返回了不属于本轮证据的引用编号，回答未通过引用校验。')
        if state['references'] and not numbers:
            raise QAFailure('missing_citations', '模型回答缺少证据引用，回答未通过引用校验。')
        async with self.factory() as db, db.begin():
            message = await self.locked(db)
            frozen = turn_context.append_citations(message, numbers)
            event(db, message, 'context', frozen)
        return {}

    async def finish(self, state):
        context = state.get('skill_result')
        if context is None and state.get('execution_version') == 3:
            from app.modules.qa.task_results import result_context
            if state.get('deterministic_answer'):
                async with self.factory() as db:
                    message = await self.locked(db)
                    context = message.result_context
            elif state.get('prepared_result'):
                context = state['prepared_result']
                for task in context['task_results']:
                    if task['task_id'] in state['safe_task_ids']:
                        task.update(outcome='ready', limitations=[], error=None)
                        task['coverage'].update(generation_authorized=True, model_call_planned=True)
            else:
                context = result_context(state['validated_plan'], review=state['review_result'], completed=True,
                    coverage={'model_call_planned': False, 'answer_from_verified_review': True}
                        if state.get('reviewed_answer') else None)
        failure = next((task for task in (context or {}).get('task_results', [])
            if task['outcome'] == 'technical_error'), None)
        error = (failure['error'] or dict(code='task_execution_failed',
            message='必需任务执行失败，独立已完成内容与任务结果已保留。')) if failure else {}
        await self.terminal('failed' if failure else 'succeeded', error, result=context)
        return {}

    async def terminal(self, status, error, *, result=None):
        await self.finalize_memory()
        if status == 'failed' and result is None:
            from app.modules.qa.planning_contracts import ValidatedPlan
            from app.modules.qa.task_results import result_context
            async with self.factory() as db:
                message = await self.locked(db)
                revisions = (message.planning_context or {}).get('revisions', [])
                if message.execution_context.get('version') == 3 and revisions:
                    result = result_context(ValidatedPlan.model_validate(revisions[-1]), error=error)
        values = {'result_context': result} if result is not None else {}
        await self.write('run_finished', {'run_state': status, 'error': error}, run_state=status,
            error=error, stage='finished', lease_until=None, **values)

    async def skill_execute(self, state):
        from app.modules.skill_runtime.graph import execute_skill
        result = await execute_skill(self, state)
        return {'skill_result': result}

    async def resolve_skill_turn(self, state):
        from app.modules.skill_runtime.routing import resolve_turn
        return await resolve_turn(self, state)

    def graph(self):
        names = ('validate_scope', 'load_history', 'prepare_query', 'retrieve', 'fuse_and_check', 'rerank',
                 'build_context', 'freeze_evidence', 'generate_answer', 'validate_citations', 'finish')
        graph = StateGraph(State)
        for name in names:
            graph.add_node(name, getattr(self, name))
        graph.add_node('plan_request', self.plan_request)
        graph.add_node('skill_execute', self.skill_execute)
        graph.add_node('resolve_skill_turn', self.resolve_skill_turn)
        graph.add_conditional_edges('resolve_skill_turn', lambda state: 'finish' if state.get('skill_handled')
            else 'skill_execute' if self.skill_context else 'plan_request')
        graph.add_edge('skill_execute', 'finish')
        graph.add_node('compact_history', self.compact_history)
        graph.add_node('compaction_reply', self.compaction_reply)
        graph.add_conditional_edges('plan_request',
            lambda state: 'generate_answer' if state.get('deterministic_answer')
            else 'build_context' if state.get('route') in ('direct_response', 'input_processing', 'batch')
            else 'prepare_query' if state.get('route') in EVIDENCE_ROUTES and state['kb_ids']
            else 'build_context' if state.get('route') in EVIDENCE_ROUTES else END)
        graph.add_edge(START, 'validate_scope')
        graph.add_edge('validate_scope', 'load_history')
        # Empty scope bypasses rewriting, embedding, vector search and rerank.
        graph.add_conditional_edges('load_history',
            lambda state: 'compact_history' if self.settings.qa_compaction_enabled
            else 'resolve_skill_turn' if getattr(self, 'skill_context', None) else 'plan_request' if state['execution_version'] == 3 else 'prepare_query' if state['kb_ids'] else 'build_context')
        graph.add_conditional_edges('compact_history',
            lambda state: 'compaction_reply' if state.get('compaction_only')
            else 'resolve_skill_turn' if getattr(self, 'skill_context', None)
            else 'plan_request' if state['execution_version'] == 3
            else 'prepare_query' if state['kb_ids'] else 'build_context')
        graph.add_edge('compaction_reply', 'finish')
        for first, second in zip(names[2:], names[3:]):
            graph.add_edge(first, second)
        graph.add_edge('finish', END)
        return graph.compile()

    async def run(self):
        # Bind before creating child tasks so they copy the scope; validate_scope fills the account.
        self.trace = TraceScope(trace_id=self.id, account_id=None,
            sink=AsyncSpanSink(self.factory, content_store(self.settings), self.settings))
        trace_token = trace_scope.set(self.trace)
        heartbeat = asyncio.create_task(self.heartbeat())
        graph_task = asyncio.create_task(self.graph().ainvoke({}))
        try:
            if self.models is None:
                self.models = Models(self.settings)
            done, _ = await asyncio.wait((heartbeat, graph_task), timeout=self.settings.qa_total_timeout_seconds, return_when=asyncio.FIRST_COMPLETED)
            if not done:
                raise TimeoutError()
            if heartbeat in done:
                await heartbeat
                raise LostLease()
            await graph_task
        except LostLease:
            pass
        except asyncio.CancelledError:
            graph_task.cancel()
            await asyncio.gather(graph_task, return_exceptions=True)
            with contextlib.suppress(LostLease):
                await self.terminal('interrupted', {'code': 'service_interrupted', 'message': '服务停止导致回答中断，请重新发起问题。'})
            raise
        except Exception as error:
            graph_task.cancel()
            await asyncio.gather(graph_task, return_exceptions=True)
            from app.core.qa_errors import execution_error
            failure = execution_error(error)
            frames = [f'{frame.filename}:{frame.lineno}:{frame.name}'
                for frame in traceback.extract_tb(error.__traceback__)[-8:]]
            log.warning('QA failed run_id=%s error_type=%s code=%s frames=%s',
                self.id, type(error).__name__, failure['code'], frames)
            with contextlib.suppress(LostLease):
                await self.terminal('failed', failure)
        finally:
            heartbeat.cancel(); graph_task.cancel()
            await asyncio.gather(heartbeat, graph_task, return_exceptions=True)
            close = getattr(self.models, 'close', None)
            if close:
                with contextlib.suppress(Exception):
                    await close()
            trace_scope.reset(trace_token)


class Executor:
    def __init__(self, factory, settings):
        self.factory, self.settings = factory, settings
        self.owner = str(uuid4())
        self.tasks = set()
        self.stop = asyncio.Event()
        self.next_cleanup = 0.0
        self.next_trace_sweep = 0.0
        self.next_quota_check = 0.0
        self.trace_store = None

    async def check_quota(self):
        clock = asyncio.get_running_loop().time()
        if clock < self.next_quota_check:
            return
        self.next_quota_check = clock + 30
        from app.modules.telemetry.quota import evaluate
        try:
            async with self.factory() as db, db.begin():
                await evaluate(db)
        except Exception as error:
            log.warning('Usage quota check failed error_type=%s', type(error).__name__)

    async def sweep_traces(self):
        clock = asyncio.get_running_loop().time()
        if clock < self.next_trace_sweep:
            return
        self.next_trace_sweep = clock + 30
        from app.modules.telemetry.retention import sweep

        def store():
            if self.trace_store is None:
                from app.integrations.minio import MinioObjectStore
                self.trace_store = MinioObjectStore(self.settings)
            return self.trace_store
        try:
            await sweep(self.factory, self.settings, store)
        except Exception as error:
            log.warning('Trace retention sweep failed error_type=%s', type(error).__name__)

    async def cleanup_events(self):
        clock = asyncio.get_running_loop().time()
        if clock < self.next_cleanup:
            return
        async with self.factory() as db, db.begin():
            expired = select(Message.id).where(Message.run_state.in_(TERMINAL),
                Message.updated_at < now() - timedelta(hours=24),
                select(RunEvent.run_id).where(RunEvent.run_id == Message.id).exists()).order_by(Message.updated_at).limit(500)
            await db.execute(delete(RunEvent).where(RunEvent.run_id.in_(expired)))
        self.next_cleanup = clock + 30

    async def claim(self):
        await self.cleanup_events()
        from app.modules.skill_runtime.commands import dispatch_resumptions
        await dispatch_resumptions(self.factory,self.settings)
        async with self.factory() as db, db.begin():
            expired = (await db.scalars(select(Message).where(Message.run_state.in_(('running', 'stopping')),
                Message.lease_until < now()).with_for_update(skip_locked=True).limit(20))).all()
            for message in expired:
                message.run_state = 'interrupted'; message.stage = 'finished'; message.lease_until = None
                message.error = {'code': 'execution_lost', 'message': '运行租约已过期，回答中断，请重新发起问题。'}
                from app.modules.skill_runtime.tasks import release_run
                await release_run(db, message)
                event(db, message, 'run_finished', {'run_state': 'interrupted', 'error': message.error})
        # Release expired-message locks before taking any Account lock below.
        async with self.factory() as db, db.begin():
            # Discover without locking a Message first. Disable/reset and all
            # executor writes serialize Account -> Message to avoid deadlocks.
            from app.modules.accounts.models import Account
            candidate = (await db.execute(select(Message.id, QASession.principal_id).join(QASession)
                .where(Message.role == 'assistant', Message.run_state == 'queued')
                .order_by(Message.created_at, Message.id).limit(1))).first()
            if candidate is None:
                return None
            if candidate.principal_id is not None:
                account = await db.scalar(select(Account).where(Account.id == candidate.principal_id)
                    .with_for_update(read=True, skip_locked=True).execution_options(populate_existing=True))
                if not account:
                    return None
            else:
                account = None  # Pre-account internal fixtures, never an authenticated HTTP submission.
            message = await db.scalar(select(Message).where(Message.id == candidate.id, Message.run_state == 'queued')
                .with_for_update(skip_locked=True).execution_options(populate_existing=True))
            if not message:
                return None
            if account is not None and (not account.enabled or account.must_change_password):
                from app.modules.accounts.service import cancel
                cancel(message, db, 'account_access_revoked', '账号访问已撤销，请重新登录后提问。')
                return None
            message.owner = self.owner; message.lease_epoch += 1
            message.lease_until = now() + timedelta(seconds=self.settings.qa_lease_seconds)
            message.run_state = 'running'
            event(db, message, 'run_started', {'run_state': 'running'})
            return message.id, message.lease_epoch

    async def loop(self):
        try:
            while not self.stop.is_set():
                self.tasks = {task for task in self.tasks if not task.done()}
                try:
                    await self.cleanup_events()
                    await self.sweep_traces()
                    await self.check_quota()
                    if len(self.tasks) < self.settings.qa_concurrency:
                        claim = await self.claim()
                        if claim:
                            rid, epoch = claim
                            self.tasks.add(asyncio.create_task(Execution(self.factory, self.settings, rid, self.owner, epoch).run()))
                            continue
                except Exception as error:
                    log.warning('QA dispatcher error_type=%s', type(error).__name__)
                with contextlib.suppress(TimeoutError):
                    await asyncio.wait_for(self.stop.wait(), self.settings.qa_poll_seconds)
        finally:
            for task in self.tasks:
                task.cancel()
            await asyncio.gather(*self.tasks, return_exceptions=True)
            if self.trace_store is not None:
                self.trace_store.close()
