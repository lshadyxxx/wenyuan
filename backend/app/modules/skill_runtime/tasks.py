"""Versioned Skill task lifecycle shared by HTTP submission and fenced execution."""
from datetime import UTC, datetime, timedelta
import hashlib
import json
from uuid import UUID, uuid4
from sqlalchemy import select, update

from app.core.errors import ApiError
from app.modules.conversations.models import Message, QASession
from app.modules.conversations.service import get_session
from app.modules.skill_runtime.models import SkillTask, SkillInteraction
from app.modules.capabilities.registry import fingerprint, granted
from app.modules.capabilities.models import CapabilityEntry
from app.modules.accounts.models import Account
from app.modules.skill_runtime.errors import exhausted_task_budget, task_budget_message


def now():
    return datetime.now(UTC)


def aware(value):
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value


async def get_task(db, task_id, *, require_grant=True):
    task = await db.scalar(select(SkillTask).join(QASession).where(
        SkillTask.id == task_id, QASession.deleted_at.is_(None)))
    if task is None:
        raise ApiError(404, 'skill_task_not_found', '业务任务不存在。')
    await get_session(db, task.session_id)
    if 'principal_id' in db.info and task.principal_id != db.info['principal_id']:
        raise ApiError(404, 'skill_task_not_found', '业务任务不存在。')
    account = await db.get(Account, task.principal_id, populate_existing=True)
    if require_grant and not await granted(db, account, task.skill_id):
        raise ApiError(403, 'capability_not_granted', '当前账号已无权读取此任务。')
    return task


async def task_view(db, task):
    entry = await db.get(CapabilityEntry, task.skill_id)
    saved=(task.runtime or {}).get('package_snapshot',{}).get('package',{}).get('manifest')
    manifest=saved or (entry.manifest if entry else {}) or {}
    waiting = await db.scalar(select(SkillInteraction).where(
        SkillInteraction.task_id == task.id, SkillInteraction.status == 'pending')
        .order_by(SkillInteraction.created_at.desc()).limit(1))
    expired = aware(task.expires_at) <= now()
    interaction = None
    if waiting and not expired and aware(waiting.expires_at) > now() and waiting.task_version == task.version:
        interaction = dict(id=str(waiting.id), kind=waiting.kind, payload=waiting.payload,
            expires_at=aware(waiting.expires_at).isoformat(), task_version=waiting.task_version)
    return dict(id=str(task.id), session_id=str(task.session_id), skill_id=str(task.skill_id),
        name=entry.name if entry else '', display_name=(entry.manifest or {}).get('display_name', entry.name) if entry else '',
        status='expired' if expired else task.status, version=task.version,
        parameters=task.parameters, field_sources=task.field_sources, scope=task.scope,
        input_schema=manifest.get('inputs', {}),
        result_run_id=str(task.result_run_id) if task.result_run_id else None,
        last_run_id=str(task.last_run_id) if task.last_run_id else None,
        expires_at=aware(task.expires_at).isoformat(), interaction=interaction,
        ended_at=aware(task.ended_at).isoformat() if task.ended_at else None,
        outcome=(task.runtime or {}).get('outcome', 'none'),
        permitted_actions=[] if expired or task.status == 'closed' or task.dock_hidden_at else
            (['resume','close','transfer_to_new_session'] if task.status == 'ended' else
             ['pause','resume','close','transfer_to_new_session']))


async def session_tasks(db, sid):
    session = await get_session(db, sid)
    rows = list(await db.scalars(select(SkillTask).where(SkillTask.session_id == sid,
        SkillTask.status.not_in(('closed','expired')), SkillTask.dock_hidden_at.is_(None), SkillTask.expires_at > now())
        .order_by(SkillTask.created_at, SkillTask.id)))
    account = await db.get(Account, session.principal_id)
    views = []
    for task in rows:
        view = await task_view(db, task)
        if not await granted(db, account, task.skill_id):
            view.update(name='', display_name='不可用任务', parameters={}, field_sources={}, scope=[],
                input_schema={}, interaction=None, permitted_actions=['close'])
        views.append(view)
    state = session.last_request_state or {}
    active = next((view for view in views if view['id'] == state.get('skill_task_id')
        and view['status'] not in ('paused','ended','closed','expired')), None)
    return dict(items=views, active_task=active, capacity=5,
        selection_revision=state.get('skill_selection_revision', 0), server_time=now())


async def selected_scope(db, task):
    run = await db.get(Message, task.last_run_id) if task.last_run_id else None
    return (run.execution_context or {}).get('knowledge_base_ids', []) if run else []


async def validate_turn(db, session, turn):
    if turn is None:
        return None
    task = await get_task(db, turn.task_id)
    if task.session_id != session.id:
        raise ApiError(409, 'task_transferred', '任务已转到其他会话，请刷新任务列表。', {'session_id':str(task.session_id)})
    if aware(task.expires_at) <= now():
        raise ApiError(409, 'skill_task_expired', '业务任务已过期，请重新开始。')
    if task.dock_hidden_at:
        raise ApiError(409, 'task_archived', '任务已移出面板，历史结果保留；请新建任务。')
    if task.status in ('closed','expired','pausing','paused') or task.version != turn.expected_version:
        raise ApiError(409, 'skill_task_version_conflict', '业务任务已变化，请刷新后操作。')
    account = await db.get(Account, session.principal_id)
    if not account or not await granted(db, account, task.skill_id):
        raise ApiError(403, 'capability_not_granted', '当前账号已无权继续此任务。')
    if turn.action == 'respond' and turn.response.get('action') == 'cancel':
        return task
    entry = await db.get(CapabilityEntry, task.skill_id)
    from app.modules.skill_runtime.loader import task_package, SkillInvalid
    try:
        package = task_package(entry, task)
    except (SkillInvalid, AttributeError):
        raise ApiError(409, 'skill_changed', 'Skill 已不可用，请重新开始。') from None
    if package['content_sha256'] != task.skill_sha256:
        raise ApiError(409, 'skill_changed', 'Skill 已更新，请重新开始任务并确认条件。')
    return task


async def chat_reply(db, turn, question):
    """Map only an exact, unambiguous chat reply to the frozen interaction."""
    if turn is None or turn.action not in ('auto', 'continue'):
        return turn
    waiting = await db.scalar(select(SkillInteraction).where(SkillInteraction.task_id == turn.task_id,
        SkillInteraction.status == 'pending', SkillInteraction.task_version == turn.expected_version)
        .order_by(SkillInteraction.created_at.desc()).limit(1))
    if waiting is None:
        return turn
    text = question.strip().rstrip('。.!！')
    response = None
    if text in ('取消任务', '取消当前任务', '退出当前任务'):
        response = dict(action='cancel')
    elif waiting.kind == 'confirm' and text in ('确认', '确认并继续', '确认当前条件'):
        response = dict(action='confirm')
    elif waiting.kind == 'select':
        options = waiting.payload.get('options', [])
        matches = [option for option in options if text in (option['id'], option['label'])]
        if len(matches) == 1:
            response = dict(action='select', option_id=matches[0]['id'])
    if response is None:
        return turn
    return turn.model_copy(update=dict(action='respond', interaction_id=waiting.id, response=response))


async def reserve_turn(db, task, turn, run_id, *, charge_intent=True):
    pending_run = await db.get(Message, run_id)
    prior_dispatches = pending_run.execution_context.get('model_dispatches', []) if pending_run and charge_intent else []
    known = {row['id'] for row in (task.runtime or {}).get('model_dispatches', [])}
    added = [row for row in prior_dispatches if row['id'] not in known]
    entry = await db.get(CapabilityEntry, task.skill_id)
    restarting = task.status == 'ended' and turn.action in ('auto', 'continue')
    if charge_intent and not (turn.action == 'respond' and turn.response.get('action') == 'cancel'):
        code = exhausted_task_budget(task.runtime, extra_model_calls=len(added), include_tools=restarting)
        if code:
            raise ApiError(409, code, task_budget_message(code, entry.name, task.parameters))
    expected = task.version
    previous_run_id = task.last_run_id
    restart_reorder_rounds = restarting and entry.name == 'reorder-final-review'
    result = await db.execute(update(SkillTask).where(SkillTask.id == task.id, SkillTask.version == expected)
        .values(version=expected + 1, status='running', ended_at=None, last_run_id=run_id, updated_at=now())
        .execution_options(synchronize_session=False))
    if result.rowcount != 1:
        raise ApiError(409, 'skill_task_version_conflict', '业务任务已变化，请刷新后操作。')
    if turn.action != 'respond':
        await db.execute(update(SkillInteraction).where(SkillInteraction.task_id == task.id,
            SkillInteraction.status == 'pending').values(status='superseded'))
    await db.refresh(task)
    if 'model_dispatches' not in task.runtime and task.runtime.get('model_rounds',0):
        raise ApiError(409,'legacy_model_budget_unknown','旧任务缺少完整模型调用记录，请保留历史并明确新建任务。')
    task.runtime = {**task.runtime, 'model_dispatches':[*task.runtime.get('model_dispatches', []),
        *(row for row in prior_dispatches if row['id'] not in known)]}
    if restart_reorder_rounds:
        # A delivered evaluation starts a fresh tool conversation. Keep the
        # task-wide dispatch, tool-attempt and activity balances across revisions.
        task.runtime = {**task.runtime, 'model_rounds': 0}
    if (task.runtime or {}).get('refresh_required'):
        task.runtime = {**task.runtime,'refresh_revision':task.runtime.get('refresh_revision',0)+1,
            'refresh_required':False,'confirm_refresh':True,'resume_run_id':None,
            'refresh_source_run_id':str(previous_run_id) if previous_run_id else None}
    return dict(id=str(task.id), version=task.version, action=turn.action,
        result_run_id=str(turn.result_run_id) if turn.result_run_id else None)


async def consume_reply(db, task, turn, request_id, run_id, settings):
    from jsonschema import Draft202012Validator
    interaction = await db.scalar(select(SkillInteraction).where(SkillInteraction.id == turn.interaction_id,
        SkillInteraction.task_id == task.id).with_for_update().execution_options(populate_existing=True))
    if (interaction is None or interaction.status != 'pending'
            or interaction.task_version != turn.expected_version or aware(interaction.expires_at) <= now()):
        raise ApiError(409, 'skill_interaction_stale', '待处理请求已变化或过期，请刷新。')
    if turn.response.get('action') != 'cancel' and interaction.fingerprint != await context_fingerprint(db, task, settings):
        raise ApiError(409, 'skill_context_changed', 'Skill、资料范围或工具配置已变化，请重新开始并确认条件。')
    if interaction.checkpoint and turn.response.get('action') != 'cancel':
        source = await db.get(Message,interaction.run_id)
        origin = await db.get(QASession,source.session_id) if source else None
        if not origin or origin.deleted_at is not None:
            raise ApiError(409,'skill_context_changed','原始数据会话已删除，请从任务面板续接以重新读取数据。')
    response = turn.response
    action = response.get('action')
    values = response.get('values') or {}
    if action not in ('confirm', 'submit', 'select', 'multi_select', 'text', 'skip', 'cancel'):
        raise ApiError(422, 'skill_response_invalid', '请选择有效操作。')
    allowed = dict(inputs=('submit','cancel'), confirm=('confirm','submit','cancel'), select=('select','text','cancel'),
        multi_select=('multi_select','text','cancel'), text=('text','cancel'))
    if action == 'skip' and interaction.payload.get('allow_skip'):
        allowed[interaction.kind] = (*allowed[interaction.kind], 'skip')
    if action not in allowed[interaction.kind]:
        raise ApiError(422, 'skill_response_invalid', '该操作不适用于当前请求。')
    if values and action != 'submit':
        raise ApiError(422, 'skill_response_invalid', '仅补充或修改操作可提交参数。')
    if values:
        entry = await db.get(CapabilityEntry, task.skill_id)
        from app.modules.skill_runtime.loader import task_package
        schema = dict(task_package(entry, task, settings.skill_max_bytes)['manifest']['inputs'])
        schema.pop('required', None)
        if list(Draft202012Validator(schema).iter_errors(values)):
            raise ApiError(422, 'skill_response_invalid', '补充参数不符合字段定义。')
    if action == 'text' and (not response.get('text','').strip() or
            interaction.kind != 'text' and not interaction.payload.get('allow_other')):
        raise ApiError(422, 'skill_text_invalid', '请填写允许的说明内容。')
    if action == 'multi_select':
        options = {item['id'] for item in interaction.payload.get('options', [])}
        chosen = response.get('option_ids', [])
        if not chosen or len(set(chosen)) != len(chosen) or not set(chosen) <= options:
            raise ApiError(422, 'skill_option_invalid', '请选择本次提供的有效候选项。')
    if interaction.kind == 'select' and action == 'select':
        options = interaction.payload.get('options', [])
        if not any(option['id'] == response.get('option_id') for option in options):
            raise ApiError(422, 'skill_option_invalid', '请选择本次提供的候选项。')
    claimed = await db.execute(update(SkillInteraction).where(SkillInteraction.id == interaction.id,
        SkillInteraction.status == 'pending').values(status='answered', response_request_id=request_id,
            response_run_id=run_id, response=response, response_digest=fingerprint(response))
        .execution_options(synchronize_session=False))
    if claimed.rowcount != 1:
        raise ApiError(409, 'skill_interaction_stale', '该请求已被回复。')
    changed_scope=interaction.resume_at=='source_scope' and action=='submit' and bool(values)
    return dict(at='collect_inputs' if changed_scope else interaction.resume_at, checkpoint={} if changed_scope else interaction.checkpoint,
        response=response, interaction_id=str(interaction.id), payload=interaction.payload,
        fingerprint=interaction.fingerprint, expires_at=aware(interaction.expires_at).isoformat())


async def new_task(db, run, entry, scope):
    session = await get_session(db, run.session_id, lock=True)
    existing = list(await db.scalars(select(SkillTask).where(SkillTask.session_id == run.session_id,
        SkillTask.status.not_in(('closed','expired')), SkillTask.dock_hidden_at.is_(None),
        SkillTask.expires_at > now()).with_for_update().execution_options(populate_existing=True)))
    if any(previous.status in ('running','pausing') for previous in existing):
        raise ApiError(409, 'session_busy', '请等待当前任务暂停完成。')
    if len(existing) >= 5:
        ended = sorted((previous for previous in existing if previous.status == 'ended'),
            key=lambda previous: (aware(previous.ended_at or previous.updated_at), aware(previous.created_at), str(previous.id)))
        needed = len(existing) - 4
        if len(ended) < needed:
            raise ApiError(409, 'capacity_reached', '本会话已有5个未结束任务，请先关闭一个再开始。')
        for previous in ended[:needed]:
            previous.dock_hidden_at = now()
            previous.version += 1
    for previous in existing:
        if previous.status in ('ready','waiting'):
            await pause_idle(db, previous)
    task = SkillTask(id=uuid4(), session_id=run.session_id,
        principal_id=UUID(run.execution_context['principal_id']), skill_id=entry.id,
        skill_sha256=entry.content_sha256, status='running', version=1,
        parameters={}, field_sources={}, scope=scope, last_run_id=run.id, origin_session_id=run.session_id,
        runtime={'input_revision':0,'tool_calls':0,'model_rounds':0,'active_seconds':0},
        expires_at=now()+timedelta(hours=24))
    db.add(task)
    await db.flush()
    run.execution_context = {**run.execution_context, 'skill_task':dict(id=str(task.id), version=1, action='new')}
    task.runtime = {**task.runtime, 'model_dispatches':list(run.execution_context.get('model_dispatches', []))}
    select_task(session, task)
    return task


async def end_task(db, task, *, outcome=None):
    """Stop foreground execution while retaining this card and historical results."""
    task.status = 'ended'
    task.ended_at = task.updated_at = now()
    if outcome is not None:
        task.runtime = {**(task.runtime or {}), 'outcome':outcome}
    # Foreground reads and default turn admission exclude ended tasks. Do not
    # acquire a session lock here after the run/task locks: commands acquire
    # session first, so writing it here would reverse that order.


async def release_run(db, run):
    """Release only the task still owned by this run after a terminal outcome."""
    identity = (run.execution_context or {}).get('skill_task')
    if not identity:
        return
    task = await db.get(SkillTask, UUID(identity['id']), with_for_update=True)
    if not task or task.last_run_id != run.id or task.version != identity['version']:
        return
    state = dict(task.runtime or {})
    if state.get('active_reservation_run')==str(run.id) and (run.error or {}).get('code')!='execution_lost':
        elapsed=max(0,(now()-datetime.fromisoformat(state['active_reserved_at'])).total_seconds())
        task.runtime={**state,'active_reservation_run':None,
            'active_seconds':min(state['active_seconds'],state['active_before_reservation']+elapsed)}
    if task.status == 'pausing':
        task.status = 'closed' if (task.runtime or {}).get('close_requested') else 'paused'
        task.version += 1
        await rebind_interaction(db, task)
        from app.modules.skill_runtime.commands import complete_pending
        await complete_pending(db, task)
    elif task.status == 'running':
        await end_task(db, task, outcome='blocked')
    if aware(task.expires_at) <= now():
        task.status = 'expired'
    task.updated_at = now()
    if run.result_context and 'skill_task' in run.result_context:
        run.result_context = {**run.result_context,'skill_task':await task_view(db,task)}


async def retry_task(db, previous, answer):
    identity = (previous.execution_context or {}).get('skill_task')
    if not identity:
        return
    task = await get_task(db, UUID(identity['id']))
    if task.dock_hidden_at or task.last_run_id != previous.id or task.version != identity['version'] or task.status in ('closed','paused','pausing','expired') or task.session_id != previous.session_id:
        raise ApiError(409, 'skill_task_version_conflict', '业务任务已有后续版本，请使用当前任务继续。')
    if aware(task.expires_at) <= now():
        raise ApiError(409, 'skill_task_expired', '业务任务已过期，请重新开始。')
    from app.modules.skill_runtime.contracts import SkillTurn
    turn = SkillTurn(task_id=task.id, expected_version=task.version, action='continue')
    reserved = await reserve_turn(db, task, turn, answer.id)
    # A consumed interaction remains attached to the failed run. Its saved reply
    # is reused by a retry, subject to the execution-time freshness checks.
    answer.execution_context = {**answer.execution_context, 'skill_task':{
        **identity, **reserved, 'action':identity['action']}}


async def owned_task(db, run):
    identity = run.execution_context.get('skill_task')
    if not identity:
        return None
    task = await db.scalar(select(SkillTask).where(SkillTask.id == UUID(identity['id']))
        .with_for_update().execution_options(populate_existing=True))
    if (task is None or task.last_run_id != run.id or task.version != identity['version']
            or task.session_id != run.session_id or task.status in ('closed','expired')):
        raise ApiError(409, 'skill_task_version_conflict', '任务执行版本已失效。')
    if aware(task.expires_at) <= now():
        raise ApiError(409, 'skill_task_expired', '业务任务已过期，请重新开始。')
    return task


async def save_inputs(db, task, values, run_id):
    previous = task.parameters
    sources = dict(task.field_sources)
    for key in set(previous)-set(values):
        sources[key] = dict(value=None, status='cleared', source_run_id=str(run_id), version=task.version)
    for key, value in values.items():
        if key not in previous or value != previous[key]:
            sources[key] = dict(value=value, status='explicit', source_run_id=str(run_id), version=task.version)
    if previous != values:
        task.runtime = {**(task.runtime or {}), 'input_revision':(task.runtime or {}).get('input_revision',0)+1,
            'resume_run_id':None, 'input_change_reason':'explicit_business_input'}
    task.parameters, task.field_sources, task.updated_at = values, sources, now()


async def context_fingerprint(db, task, settings):
    from app.modules.capabilities.service import bindings
    from app.modules.skill_runtime.loader import task_package
    from app.modules.qa.planning_context import path_config_hash
    from app.modules.knowledge_bases.models import KnowledgeBase
    entry = await db.get(CapabilityEntry, task.skill_id, populate_existing=True)
    package = task_package(entry, task, settings.skill_max_bytes)
    tools = list(await db.scalars(select(CapabilityEntry).where(CapabilityEntry.name.in_(
        package['manifest']['tools']+package['manifest']['builtins']))))
    libraries = list(await db.scalars(select(KnowledgeBase).where(KnowledgeBase.id.in_([UUID(key) for key in task.scope]))))
    from app.modules.chunks.models import Chunk
    from app.modules.documents.models import Document
    revisions = await db.stream(select(Chunk.id, Chunk.active_revision_id, Chunk.active_index_id,
        Chunk.enabled, Document.deleted_at).join(Document, Document.id == Chunk.document_id).where(
            Document.knowledge_base_id.in_([UUID(key) for key in task.scope]))
        .order_by(Chunk.id).execution_options(yield_per=500))
    digest = hashlib.sha256()
    async for row in revisions:
        digest.update(json.dumps(tuple(str(value) for value in row)).encode())
    return fingerprint(dict(skill=package['content_sha256'], bindings=sorted(map(str, await bindings(db, task.skill_id))),
        scope=task.scope, libraries=sorted((str(kb.id), kb.deleted_at is not None) for kb in libraries),
        revisions=digest.hexdigest(),
        tools=sorted((tool.name, tool.schema_fingerprint, tool.access, tool.status) for tool in tools),
        retrieval=path_config_hash(settings, 'evidence_qa'),
        connectors=settings.mcp_servers))


async def wait_for_user(db, task, run, settings, *, kind, payload, resume_at='collect_inputs', checkpoint=None):
    await db.execute(update(SkillInteraction).where(SkillInteraction.task_id == task.id,
        SkillInteraction.status == 'pending').values(status='superseded'))
    interaction = SkillInteraction(id=uuid4(), task_id=task.id, run_id=run.id,
        task_version=task.version, kind=kind, payload=payload, checkpoint=checkpoint or {},
        resume_at=resume_at, fingerprint=await context_fingerprint(db, task, settings),
        expires_at=min(aware(task.expires_at), now()+timedelta(minutes=15) if resume_at in ('tool_loop','data_refresh','source_scope') else now()+timedelta(hours=24)))
    db.add(interaction)
    task.status = 'waiting'
    await db.flush()
    return interaction


def select_task(session, task=None):
    state = dict(session.last_request_state or {})
    state['skill_selection_revision'] = state.get('skill_selection_revision', 0) + 1
    state.pop('skill_task_id', None)
    state.pop('skill_id', None)
    if task:
        state.update(skill_task_id=str(task.id), skill_id=str(task.skill_id))
    session.last_request_state = state


async def rebind_interaction(db, task):
    await db.execute(update(SkillInteraction).where(SkillInteraction.task_id == task.id,
        SkillInteraction.status == 'pending').values(task_version=task.version))


async def pause_idle(db, task):
    if task.status in ('ready', 'waiting', 'blocked'):
        task.runtime = {**(task.runtime or {}), 'before_pause':task.status}
        task.status = 'paused'
        task.version += 1
        await rebind_interaction(db, task)


async def safe_point(runtime, *, checkpoint=None):
    if not getattr(runtime, 'task_id', None):
        return False
    async with runtime.execution.factory() as db, db.begin():
        run = await runtime.execution.locked(db)
        task = await owned_task(db, run)
        state = dict(task.runtime or {})
        if checkpoint is not None:
            checkpoint['fingerprint'] = await context_fingerprint(db,task,runtime.settings)
            # Payload remains in the owning Run; task stores a reference only.
            run.turn_context = {**(run.turn_context or {}), 'skill_resume':checkpoint}
            state['resume_run_id'] = str(run.id)
        task.runtime = state
        if task.status == 'pausing':
            runtime.paused = True
            runtime.end('task_paused', '任务正在保存暂停位置，可稍后继续。', outcome='needs_clarification')
            runtime.missing_fields = []
            return True
    return False
