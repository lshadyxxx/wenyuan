"""PostgreSQL messages own execution; subscriptions never start a run."""
from sqlalchemy.exc import IntegrityError
from app.modules.conversations.service import get_session
import hashlib
import json
from datetime import UTC, datetime
from uuid import UUID, uuid4
from sqlalchemy import select, or_, and_
from app.modules.conversations.models import QASession, Message
from app.modules.attachments.contracts import (chat_mode, question_digest, question_payload, read_execution_context)
from app.modules.qa.models import QARequest, RunEvent
from app.modules.knowledge_bases.models import KnowledgeBase
from app.core.identity import SHARED_WORKSPACE_ID
from app.core.errors import ApiError
from app.modules.qa.planning_context import (PLANNING_KEYS, REORDER_QUANTITY_REPLY, continuation_payload,
    validate_continuation, v3_context)

ACTIVE = ('queued', 'running', 'stopping')
TERMINAL = ('succeeded', 'failed', 'cancelled', 'interrupted')
def config_hash(settings, mode='knowledge_base'):
    from app.modules.indexing.policy import fingerprint
    values = {key: value for key, value in settings.model_dump().items()
              if key.startswith(('qa_', 'chat_model_', 'rerank_model_'))
              and 'api_key' not in key and key != 'qa_executor_enabled' and key not in PLANNING_KEYS
              and (not key.startswith('qa_tokenizer_') or settings.qa_chat_budget_admission == 'tokenizer')}
    if mode in ('plain', 'attachment'):
        values = {key: value for key, value in values.items() if not key.startswith('rerank_model_')
                  and (mode != 'attachment' or key not in ('qa_rerank_timeout_seconds', 'qa_retrieval_timeout_seconds', 'qa_rewrite_timeout_seconds'))}
    else:
        values['index_fingerprint'] = fingerprint(settings)
    return hashlib.sha256(json.dumps(values, sort_keys=True).encode()).hexdigest()


def now():
    return datetime.now(UTC)


def event(session, message, kind, data):
    message.last_seq += 1
    message.updated_at = now()
    row = RunEvent(run_id=message.id, seq=message.last_seq, event_type=kind, data=data, created_at=message.updated_at)
    session.add(row)
    return row


def envelope(message, row):
    return dict(version=1, session_id=str(message.session_id), run_id=str(message.id),
                seq=row.seq, time=row.created_at.isoformat(), data=row.data)


async def get_run(db, rid, lock=False):
    query = select(Message).join(QASession, QASession.id == Message.session_id).where(
        Message.id == rid, Message.role == 'assistant', QASession.workspace_id == SHARED_WORKSPACE_ID,
        QASession.deleted_at.is_(None))
    if 'principal_id' in db.info:
        query = query.where(QASession.principal_id == db.info['principal_id'])
    item = await db.scalar(query.with_for_update(of=Message).execution_options(populate_existing=True) if lock else query)
    if not item:
        raise ApiError(404, 'run_not_found', '回答执行不存在')
    return item


def check_configuration(settings, mode='knowledge_base'):
    required = ['chat_model_base_url', 'chat_model_name', 'chat_model_api_key']
    if mode in ('knowledge_base', 'combined'):
        required += ['embedding_model_base_url', 'embedding_model_name', 'embedding_model_api_key', 'milvus_uri']
    missing = [key for key in required if not getattr(settings, key)]
    if missing or not settings.qa_executor_enabled:
        raise ApiError(503, 'qa_not_configured', '问答配置尚未就绪，请检查根目录 .env 并重新创建 API 容器。',
                       {'missing': missing, 'executor_enabled': settings.qa_executor_enabled})


async def question(db, sid, payload, settings):
    session = await get_session(db, sid, lock=True)
    body = question_payload(payload.question, payload.knowledge_base_ids, payload.attachment_ids)
    continuation = continuation_payload(payload)
    skill_id = payload.skill_id
    from app.modules.skill_runtime import tasks as skill_tasks
    task = None
    if payload.skill_turn:
        task = await skill_tasks.get_task(db, payload.skill_turn.task_id)
        if task.session_id != sid:
            raise ApiError(404, 'skill_task_not_found', '业务任务不属于本对话。')
        if skill_id is not None and skill_id != task.skill_id:
            raise ApiError(409, 'skill_continuation_mismatch', '续问必须沿用原 Skill。')
        skill_id = task.skill_id
    if payload.clarification_of:
        prior = await db.get(Message, payload.clarification_of)
        prior_skill = (prior.execution_context or {}).get('skill') if prior and prior.session_id == sid else None
        if prior_skill:
            if skill_id is not None and str(skill_id) != prior_skill['entry_id']:
                raise ApiError(409, 'skill_continuation_mismatch', '补充条件必须沿用原 Skill。')
            skill_id = UUID(prior_skill['entry_id'])
    request_skill_id = skill_id
    reorder_turn = None
    selected_task_id = (session.last_request_state or {}).get('skill_task_id')
    from app.modules.skill_runtime.contracts import SkillTurn
    if (payload.skill_turn is None and continuation is None and (payload.skill_selection == 'default' or skill_id is not None)
            and not payload.attachment_ids and selected_task_id and REORDER_QUANTITY_REPLY.fullmatch(payload.question.strip())):
        from app.modules.capabilities.models import CapabilityEntry
        from app.modules.skill_runtime.models import SkillTask
        candidate = await db.scalar(select(SkillTask).join(CapabilityEntry).where(
            SkillTask.id == UUID(selected_task_id), SkillTask.session_id == sid,
            SkillTask.principal_id == session.principal_id, CapabilityEntry.name == 'reorder-final-review',
            SkillTask.status == 'ended', SkillTask.dock_hidden_at.is_(None), SkillTask.expires_at > now(),
            SkillTask.result_run_id == SkillTask.last_run_id))
        if candidate is not None and skill_id in (None, candidate.skill_id):
            latest_run = await db.scalar(select(Message.id).where(Message.session_id == sid, Message.role == 'assistant')
                .order_by(Message.created_at.desc(), Message.id.desc()).limit(1))
            if latest_run == candidate.last_run_id:
                skill_id = candidate.skill_id
                reorder_turn = SkillTurn(task_id=candidate.id, expected_version=candidate.version)
    skill_context = None
    skill_usage = False
    if skill_id is not None:
        if settings.qa_routing_policy != 'foundation_v1':
            raise ApiError(409, 'skill_not_enabled', '当前路由策略尚未启用 Skill。')
        if payload.attachment_ids:
            raise ApiError(422, 'skill_attachment_unsupported', '选择 Skill 时暂不支持会话附件。')
        from app.modules.capabilities import service as capabilities
        from app.modules.capabilities.registry import granted
        from app.modules.accounts.models import Account
        entry = await capabilities.get_entry(db, skill_id, skill_only=True)
        account = await db.get(Account, session.principal_id)
        if not await granted(db, account, skill_id):
            raise ApiError(403, 'capability_not_granted', '当前账号尚未获授权使用此 Skill。')
        skill_context = {'entry_id': str(entry.id), 'name': entry.name,
            'content_sha256': entry.content_sha256,
            'bound_kb_ids': [str(value) for value in await capabilities.bindings(db, entry.id)]}
    suggestion_origin = None
    if payload.skill_suggestion_of is not None:
        suggestion_origin = payload.skill_suggestion_of.model_dump(mode='json')
        await validate_skill_suggestion(db, sid, payload)
    digest = question_digest(payload.question, payload.knowledge_base_ids, payload.attachment_ids,
        continuation=continuation, memory_topic_id=payload.memory_topic_id,
        clear_memory_topic=payload.clear_memory_topic, skill_id=request_skill_id,
        skill_turn=payload.skill_turn.model_dump(mode='json') if payload.skill_turn else None,
        skill_selection=payload.skill_selection, skill_suggestion_of=suggestion_origin)
    mode = chat_mode(body['knowledge_base_ids'], body['attachment_ids'])
    previous = await db.get(QARequest, (sid, payload.request_id))
    if previous:
        if previous.payload_hash != digest:
            raise ApiError(409, 'request_conflict', '相同 request_id 对应不同问题、范围或记忆主题，请使用新请求标识。')
        from app.modules.memory.models import MemoryReceipt
        user_row = await db.get(Message, previous.user_message_id)
        return (user_row, await db.get(Message, previous.assistant_message_id),
                await db.scalar(select(MemoryReceipt).where(MemoryReceipt.message_id == user_row.id)))
    turn_requested = payload.skill_turn
    read_or_close = turn_requested and (turn_requested.action in ('explain', 'exit')
        or turn_requested.action == 'respond' and turn_requested.response.get('action') == 'cancel')
    if skill_id is not None and not read_or_close:
        await capabilities.require_executable_skill(db, entry)
    if continuation and settings.qa_routing_policy == 'legacy':
        raise ApiError(409, 'qa_continuation_not_enabled', '当前流程尚未启用续问关联。')
    await validate_continuation(db, sid, continuation)
    turn = payload.skill_turn or reorder_turn
    if turn is None and payload.clarification_of:
        previous = await db.get(Message, payload.clarification_of)
        identity = (previous.execution_context or {}).get('skill_task') if previous else None
        if identity:
            turn = SkillTurn(task_id=UUID(identity['id']), expected_version=identity['version'], action='continue')
    if turn is None and skill_id and payload.skill_selection == 'default':
        task_id = (session.last_request_state or {}).get('skill_task_id')
        if task_id:
            candidate = await skill_tasks.get_task(db, UUID(task_id))
            if candidate.skill_id == skill_id and not candidate.dock_hidden_at and candidate.status not in ('ended', 'closed', 'expired'):
                turn = SkillTurn(task_id=candidate.id, expected_version=candidate.version)
    if turn:
        turn = await skill_tasks.chat_reply(db, turn, payload.question)
        task = await skill_tasks.validate_turn(db, session, turn)
        if reorder_turn is not None:
            from app.modules.skill_runtime.errors import exhausted_task_budget, task_budget_message
            if code := exhausted_task_budget(task.runtime):
                raise ApiError(409, code, task_budget_message(code, entry, task.parameters))
        skill_context={**skill_context,'content_sha256':task.skill_sha256}
    if skill_usage:
        # Help is a separate answer. Keep the pending task and its reply valid.
        task = None
    from app.modules.memory import repository as memory_repository
    topic_result = {'topic': None, 'unresolved': False}
    if session.principal_id is not None:
        topic_result = await memory_repository.resolve_question_topic(db, session.principal_id, session,
            payload.question, payload.memory_topic_id, payload.clear_memory_topic)
    from app.modules.memory.scope import read_scope
    memory_scope = read_scope(payload.question,
        await memory_repository.topics(db, session.principal_id) if session.principal_id else [],
        topic_result.get('topic'), payload.memory_topic_id, cleared=payload.clear_memory_topic)
    from app.modules.qa.attachment_context import freeze_selection
    selections = await freeze_selection(db, sid, body['attachment_ids'], settings)
    check_configuration(settings, 'plain' if settings.qa_routing_policy == 'foundation_v1' else mode)
    await validate_scope(db, body['knowledge_base_ids'])
    if await db.scalar(select(Message.id).where(Message.session_id == sid, Message.run_state.in_(ACTIVE))):
        raise ApiError(409, 'session_busy', '当前对话仍有回答正在执行，请等待完成。')
    context = {'version': 2, 'workspace_id': str(SHARED_WORKSPACE_ID), 'principal_id': str(session.principal_id) if session.principal_id else None,
               'channel': 'web', 'mode': mode, **body,
               'memory_topic_id': str(topic_result['topic'].id) if topic_result.get('topic') else None,
               'memory_topic_unresolved': bool(topic_result.get('unresolved')),
               'memory_read_scope': memory_scope,
               'model': settings.chat_model_name, 'config_hash': config_hash(settings, mode),
               'model_endpoint_hash': hashlib.sha256(settings.chat_model_base_url.encode()).hexdigest()}
    if settings.qa_routing_policy == 'foundation_v1':
        context = v3_context(context, settings, continuation)
    if skill_context is not None:
        context['skill'] = skill_context
    if suggestion_origin is not None:
        context['skill_suggestion_of'] = suggestion_origin
    if selections:
        context['attachment_selections'] = selections
    user = Message(id=uuid4(), session_id=sid, request_id=payload.request_id, role='user',
                   content=payload.question, execution_context=context)
    user.attachments = selections
    db.add(user)
    await db.flush()
    answer = Message(id=uuid4(), session_id=sid, request_id=payload.request_id, role='assistant',
                     user_message_id=user.id, run_state='queued', stage='queued', execution_context=context,
                     model_id=settings.chat_model_name)
    from app.modules.qa.turn_context import pending
    answer.turn_context = pending(answer.id, context)
    answer.attachments = selections
    db.add(answer)
    await db.flush()
    if task is not None:
        if turn.action == 'respond':
            task_context = await skill_tasks.reserve_turn(db, task, turn, answer.id)
            task_context['resume'] = await skill_tasks.consume_reply(db, task, turn,
                payload.request_id, answer.id, settings)
            context = {**context, 'skill_task':task_context}
        else:
            # Defer the task mutation until the executor claims this turn.
            context = {**context, 'skill_pending_turn': turn.model_dump(mode='json')}
            if reorder_turn is not None:
                context['reorder_quantity_revision'] = True
        user.execution_context = answer.execution_context = context
    db.add(QARequest(workspace_id=SHARED_WORKSPACE_ID, session_id=sid, request_id=payload.request_id,
        payload_hash=digest, user_message_id=user.id, assistant_message_id=answer.id))
    session.last_request_state = {**(session.last_request_state or {}),
        'knowledge_base_ids': body['knowledge_base_ids']}
    if skill_id is not None:
        session.last_request_state = {**session.last_request_state, 'skill_id': str(skill_id)}
    if task is not None:
        session.last_request_state = {**session.last_request_state, 'skill_task_id':str(task.id)}
    if session.title == '新对话':
        session.title = payload.question[:100]
    session.updated_at = now()
    from app.modules.memory.capture import enqueue_question_capture
    receipt = await enqueue_question_capture(db, session, user, settings)
    await db.flush()
    from app.modules.memory.models import MemoryJob, MemorySource
    capture = await db.scalar(select(MemoryJob).join(MemorySource, MemoryJob.source_id == MemorySource.id)
        .where(MemorySource.message_id == user.id, MemoryJob.kind == 'capture'))
    if capture is not None and capture.trace_id is None:
        capture.trace_id = answer.id  # The first answer to this question owns the background extraction.
        await db.flush()
    return user, answer, receipt


async def validate_skill_suggestion(db, sid, payload):
    """A suggestion click must match an offer this session actually received."""
    origin = payload.skill_suggestion_of
    prior = await db.get(Message, origin.run_id)
    results = ((prior.result_context or {}).get('task_results') or []) if (
        prior is not None and prior.session_id == sid and prior.role == 'assistant') else []
    offer = next((item for item in results if item.get('task_id') == origin.task_id
        and item.get('outcome') == 'needs_skill_selection'), None)
    options = {str(item.get('entry_id')) for item in (offer or {}).get('skill_options') or []}
    if (offer is None or offer.get('suggested_question') != payload.question
            or (origin.choice == 'skill' and str(payload.skill_id) not in options)):
        raise ApiError(409, 'skill_suggestion_mismatch', '该 Skill 建议不存在或已失效，请重新提问。')


async def validate_scope(db, ids):
    expected = {UUID(str(value)) for value in ids}
    if not expected:
        return
    actual = set((await db.scalars(select(KnowledgeBase.id).where(KnowledgeBase.id.in_(expected),
        KnowledgeBase.workspace_id == SHARED_WORKSPACE_ID, KnowledgeBase.deleted_at.is_(None)))).all())
    if actual != expected:
        raise ApiError(404, 'knowledge_base_not_found', '所选知识库包含不存在、已删除或不可访问的资料库，请重新选择。')



async def submit_question(sid,payload,settings,db):
    try:
        user, answer, receipt = await question(db, sid, payload, settings)
        await db.commit()
    except IntegrityError:
        await db.rollback()
        # The session lock serializes PG. This also resolves optimistic/SQLite races.
        user, answer, receipt = await question(db, sid, payload, settings)
        await db.commit()
    result = {'user_message': user, 'assistant_message': answer}
    if receipt is not None:
        from app.modules.memory.service import receipt_view
        result['memory_receipt'] = receipt_view(receipt)
    return result


async def validate_subscription(db, rid):
    await get_run(db, rid)
    await db.rollback()  # Release the request transaction before a long-lived subscription.


async def event_page(db, rid, sequence):
    if db.bind.dialect.name == 'postgresql':
        await db.connection(execution_options={'isolation_level': 'REPEATABLE READ'})
    message = await get_run(db, rid)
    rows = (await db.scalars(select(RunEvent).where(RunEvent.run_id == rid, RunEvent.seq > sequence, RunEvent.seq <= message.last_seq)
        .order_by(RunEvent.seq).limit(200))).all()
    return message, rows


async def lock_run_session(db, rid):
    run = await get_run(db, rid)
    session = await get_session(db, run.session_id, lock=True)
    return session, await get_run(db, rid, lock=True)


async def stop_run(db, rid):
    session, message = await lock_run_session(db, rid)
    if message.run_state in ACTIVE:
        message.cancel_requested_at = now()
        message.run_state = 'cancelled'
        message.stage = 'finished'
        message.lease_until = None
        message.lease_epoch += 1
        message.error = {'code': 'user_cancelled', 'message': '回答已停止，已保存内容保留；可手动重试。'}
        event(db, message, 'run_finished', {'run_state': 'cancelled', 'error': message.error})
        from app.modules.skill_runtime.tasks import release_run
        await release_run(db, message)
        session.updated_at = now()
    await db.commit()
    await db.refresh(message)
    return message


async def retry_run(db, rid, request_id, settings):
    session, previous = await lock_run_session(db, rid)
    digest = hashlib.sha256(('retry:' + str(rid)).encode()).hexdigest()
    existing = await db.get(QARequest, (session.id, request_id))
    if existing:
        if existing.payload_hash != digest:
            raise ApiError(409, 'request_conflict', '相同 request_id 对应不同操作，请使用新请求标识。')
        return {'user_message': await db.get(Message, existing.user_message_id),
                'assistant_message': await db.get(Message, existing.assistant_message_id)}
    if previous.run_state not in ('failed', 'cancelled', 'interrupted'):
        raise ApiError(409, 'run_not_retryable', '只有失败、已停止或已中断的回答可以重试。')
    if await db.scalar(select(Message.id).where(Message.session_id == session.id, Message.run_state.in_(ACTIVE))):
        raise ApiError(409, 'session_busy', '当前对话仍有回答正在执行，请等待完成或先停止。')
    latest = await db.scalar(select(Message).where(Message.user_message_id == previous.user_message_id,
        Message.role == 'assistant').order_by(Message.attempt_no.desc()).limit(1))
    if latest.id != previous.id:
        raise ApiError(409, 'retry_superseded', '该回答已有后续尝试，请在最新尝试上操作。')
    original_context = read_execution_context(previous.execution_context)
    continuation = original_context.get('continuation')
    if continuation and settings.qa_routing_policy == 'legacy':
        raise ApiError(409, 'qa_continuation_not_enabled', '当前流程尚未启用续问关联。')
    await validate_continuation(db, session.id, continuation)
    check_configuration(settings, 'plain' if settings.qa_routing_policy == 'foundation_v1' else original_context['mode'])
    ids = original_context['knowledge_base_ids']
    await validate_scope(db, ids)
    if original_context.get('skill'):
        if settings.qa_routing_policy != 'foundation_v1':
            raise ApiError(409, 'skill_not_enabled', '当前路由策略尚未启用 Skill。')
        from app.modules.capabilities.registry import granted
        from app.modules.capabilities import service as capabilities
        from app.modules.accounts.models import Account
        frozen = original_context['skill']
        account = await db.get(Account, session.principal_id)
        if not await granted(db, account, UUID(frozen['entry_id'])):
            raise ApiError(403, 'capability_not_granted', '当前账号尚未获授权使用此 Skill。')
        entry = await capabilities.get_entry(db, UUID(frozen['entry_id']), skill_only=True)
        await capabilities.require_executable_skill(db, entry)
        from app.modules.skill_runtime.loader import task_package, SkillInvalid
        from app.modules.skill_runtime.models import SkillTask
        identity=previous.execution_context.get('skill_task') or {}
        retry_task=await db.get(SkillTask,UUID(identity['id'])) if identity.get('id') else None
        try:
            pinned=task_package(entry,retry_task,settings.skill_max_bytes)
        except SkillInvalid:
            raise ApiError(409, 'skill_changed', 'Skill 当前不可用，请重新选择并提交。') from None
        if pinned['content_sha256']!=frozen['content_sha256']:
            raise ApiError(409, 'skill_changed', 'Skill 已更新，请重新选择并提交。')
    user = await db.get(Message, previous.user_message_id)
    context = {**previous.execution_context, 'model': settings.chat_model_name,
               'config_hash': config_hash(settings, original_context['mode']),
               'model_endpoint_hash': hashlib.sha256(settings.chat_model_base_url.encode()).hexdigest()}
    if settings.qa_routing_policy == 'foundation_v1':
        context = v3_context(context, settings, continuation)
    elif original_context['version'] == 3:
        context = {key: value for key, value in context.items() if key not in ('routing_policy_version','continuation','base_config_hash','path_config_hashes')}
        context['version'] = 2
    answer = Message(id=uuid4(), session_id=session.id, request_id=request_id, role='assistant',
        user_message_id=user.id, retry_of_message_id=previous.id, attempt_no=previous.attempt_no + 1,
        run_state='queued', stage='queued', execution_context=context, model_id=settings.chat_model_name)
    from app.modules.qa.turn_context import pending
    answer.turn_context = pending(answer.id, context)
    answer.attachments = context.get('attachment_selections', [])
    db.add(answer)
    await db.flush()
    from app.modules.skill_runtime.tasks import retry_task
    await retry_task(db, previous, answer)
    db.add(QARequest(workspace_id=SHARED_WORKSPACE_ID, session_id=session.id, request_id=request_id,
        payload_hash=digest, user_message_id=user.id, assistant_message_id=answer.id))
    session.updated_at = now()
    await db.commit()
    await db.refresh(answer)
    return {'user_message': user, 'assistant_message': answer}
