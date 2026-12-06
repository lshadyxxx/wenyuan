"""Account-owned, idempotent task control; external calls never run in this transaction."""
from uuid import UUID, uuid4, uuid5, NAMESPACE_URL
from sqlalchemy import select, update
from app.core.errors import ApiError
from app.modules.conversations.models import QASession, Message
from app.modules.conversations.service import get_session
from app.modules.capabilities.registry import fingerprint
from app.modules.skill_runtime.models import SkillTask, SkillInteraction, SkillCommand
from app.modules.skill_runtime import tasks
from app.modules.skill_runtime.loader import SkillInvalid


async def view(db, command):
    task = await tasks.get_task(db, command.task_id, require_grant=False)
    from app.modules.capabilities.registry import granted
    from app.modules.accounts.models import Account
    allowed = await granted(db, await db.get(Account, task.principal_id), task.skill_id)
    return dict(command_id=command.id, status=command.status,
        task=await tasks.task_view(db, task) if allowed else None,
        target_session_id=command.result.get('target_session_id') if allowed else None,
        resume_request_id=command.result.get('resume_request_id') if allowed else None,
        resume_status=command.result.get('resume_dispatch') if allowed else None,
        resume_run_id=command.result.get('resume_run_id') if allowed else None,
        error_code=(command.result.get('resume_error') or command.result.get('code')) if allowed else None)


async def get_command(db, command_id):
    command = await db.get(SkillCommand, command_id)
    if not command or command.principal_id != db.info.get('principal_id'):
        raise ApiError(404, 'command_not_found', '任务操作不存在。')
    return command


async def finish(db, command, task):
    source = await db.get(QASession, task.session_id, with_for_update=True)
    if not source or source.deleted_at is not None or tasks.aware(task.expires_at) <= tasks.now():
        command.status = 'failed'
        command.result = {'code':'task_expired_or_deleted'}
        return
    if command.action == 'transfer_to_new_session':
        from app.modules.capabilities.registry import granted
        from app.modules.accounts.models import Account
        if not await granted(db, await db.get(Account,task.principal_id,populate_existing=True),task.skill_id):
            command.status='failed'; command.result={'code':'grant_revoked'}
            return
        target = QASession(id=uuid4(), title='继续：'+str(task.parameters.get('sku') or task.parameters.get('item_keyword') or '业务任务'),
            principal_id=task.principal_id, memory_subject_id=task.principal_id)
        db.add(target)
        await db.flush()
        if (source.last_request_state or {}).get('skill_task_id') == str(task.id):
            tasks.select_task(source)
        previous_sid = task.session_id
        task.origin_session_id = task.origin_session_id or previous_sid
        task.session_id = target.id
        task.version += 1
        task.status = 'waiting' if await pending(db, task) else 'ready'
        task.ended_at = None
        tasks.select_task(target, task)
        await tasks.rebind_interaction(db, task)
        for session, content in [(source,'任务已转到新会话继续。'), (target,'已接续原业务任务，输入、原到期时间和累计调用预算保持不变。')]:
            db.add(Message(id=uuid4(), request_id=command.id, session_id=session.id, role='assistant', content=content,
                result_context={'version':1, 'task_results':[], 'task_transfer':dict(task_id=str(task.id),
                    source_session_id=str(previous_sid), target_session_id=str(target.id))}))
        command.result = dict(target_session_id=str(target.id),
            resume_request_id=str(uuid5(NAMESPACE_URL, 'skill-resume:'+str(command.id))))
    elif command.action == 'close':
        task.status = 'closed'
        await db.execute(update(SkillInteraction).where(SkillInteraction.task_id == task.id,
            SkillInteraction.status == 'pending').values(status='superseded'))
        if (source.last_request_state or {}).get('skill_task_id') == str(task.id):
            tasks.select_task(source)
    elif command.action == 'pause':
        task.status = 'paused'
        if (source.last_request_state or {}).get('skill_task_id') == str(task.id):
            tasks.select_task(source)
    command.status = 'completed'
    if command.action == 'transfer_to_new_session':
        command.result = {**command.result,'resume_dispatch':'interaction' if await pending(db,task) else 'pending',
            'resume_version':task.version,'resume_session_id':str(task.session_id)}


async def pending(db, task):
    return await db.scalar(select(SkillInteraction.id).where(SkillInteraction.task_id == task.id,
        SkillInteraction.status == 'pending', SkillInteraction.expires_at > tasks.now()).limit(1))


async def complete_pending(db, task):
    commands = list(await db.scalars(select(SkillCommand).where(SkillCommand.task_id == task.id,
        SkillCommand.status == 'pending').order_by(SkillCommand.created_at)))
    for command in commands:
        await finish(db, command, task)


async def apply(db, task_id, payload, settings):
    existing = await db.get(SkillCommand, payload.command_id)
    digest = fingerprint({'task_id':str(task_id), **payload.model_dump(mode='json')})
    if existing:
        if existing.principal_id != db.info.get('principal_id'):
            raise ApiError(404, 'command_not_found', '任务操作不存在。')
        if existing.payload_hash != digest:
            raise ApiError(409, 'request_conflict', '相同操作编号不能提交不同内容。')
        return existing
    session = await get_session(db, payload.source_session_id, lock=True)
    task = await tasks.get_task(db, task_id, require_grant=payload.action != 'close')
    await db.refresh(task, with_for_update=True)
    if task.session_id != session.id:
        raise ApiError(409, 'task_transferred', '任务已转到其他会话。', {'session_id':str(task.session_id)})
    if task.version != payload.expected_version:
        raise ApiError(409, 'skill_task_version_conflict', '任务已变化，请刷新后操作。')
    if task.dock_hidden_at:
        raise ApiError(409, 'task_archived', '任务已移出面板，历史结果保留；请新建任务。')
    if task.status == 'ended' and payload.action == 'pause':
        raise ApiError(409, 'task_ended', '任务已结束，无需暂停。')
    if tasks.aware(task.expires_at) <= tasks.now() or task.status in ('closed','expired'):
        raise ApiError(409, 'task_expired', '任务已结束或过期，只能查看历史。')
    if (session.last_request_state or {}).get('skill_selection_revision',0) != payload.expected_selection_revision:
        raise ApiError(409, 'selection_conflict', '当前任务选择已变化，请刷新。')
    active = await db.scalar(select(Message).where(Message.session_id == session.id,
        Message.run_state.in_(('queued','running','stopping'))))
    active_identity = (active.execution_context.get('skill_task') or {}).get('id') if active else None
    active_identity = active_identity or ((active.execution_context.get('skill_pending_turn') or {}).get('task_id') if active else None)
    if active and active_identity != str(task.id):
        if payload.action != 'transfer_to_new_session' or task.status != 'paused':
            raise ApiError(409, 'session_busy', '当前会话正在处理其他消息，请等待完成。')
    if task.status == 'pausing':
        raise ApiError(409, 'task_pausing', '任务正在暂停，请等待当前操作完成。')
    command = SkillCommand(id=payload.command_id, principal_id=task.principal_id, task_id=task.id,
        source_session_id=session.id, action=payload.action, payload_hash=digest, result={})
    db.add(command)
    if payload.action in ('resume','transfer_to_new_session'):
        from app.modules.capabilities.service import get_entry, require_executable_skill
        entry = await get_entry(db, task.skill_id, skill_only=True)
        await require_executable_skill(db, entry)
        snapshot = (task.runtime or {}).get('fingerprint')
        try:
            current = await tasks.context_fingerprint(db, task, settings)
        except SkillInvalid:
            raise ApiError(409,'skill_changed','任务固定版本或当前技能授权已不可用，请保留历史并重新选择技能。') from None
        stamp = (task.runtime or {}).get('data_saved_at')
        from datetime import datetime
        stale = bool(stamp and (tasks.now()-datetime.fromisoformat(stamp)).total_seconds() >= 900)
        source_id = (task.runtime or {}).get('resume_run_id') or task.last_run_id
        prior = await db.get(Message,UUID(str(source_id))) if source_id else None
        origin = await db.get(QASession,prior.session_id) if prior else None
        checkpoint = (prior.turn_context or {}).get('skill_resume') if prior else None
        source_deleted = bool(prior and (not origin or origin.deleted_at is not None))
        stale = stale or bool(checkpoint and (tasks.now()-datetime.fromisoformat(checkpoint['saved_at'])).total_seconds()>=900)
        if checkpoint and checkpoint.get('request_date'):
            from zoneinfo import ZoneInfo
            stale = stale or checkpoint['request_date'] != tasks.now().astimezone(ZoneInfo('Asia/Shanghai')).date().isoformat()
        if (snapshot and snapshot != current) or stale or source_deleted:
            task.runtime = {**(task.runtime or {}),'refresh_required':True}
            await db.execute(update(SkillInteraction).where(SkillInteraction.task_id == task.id,
                SkillInteraction.status == 'pending').values(status='superseded'))
    if payload.action == 'resume':
        if active:
            raise ApiError(409, 'session_busy', '请等待当前执行暂停完成。')
        previous_id = (session.last_request_state or {}).get('skill_task_id')
        if previous_id and previous_id != str(task.id):
            previous = await db.get(SkillTask, UUID(previous_id), with_for_update=True)
            if previous:
                await tasks.pause_idle(db, previous)
        task.version += 1
        task.status = 'waiting' if await pending(db, task) else 'ready'
        task.ended_at = None
        await tasks.rebind_interaction(db, task)
        tasks.select_task(session, task)
        command.status = 'completed'
        command.result = dict(resume_request_id=str(uuid5(NAMESPACE_URL,'skill-resume:'+str(command.id))))
        command.result = {**command.result,'resume_dispatch':'interaction' if await pending(db,task) else 'pending',
            'resume_version':task.version,'resume_session_id':str(task.session_id)}
    elif active and active.id == task.last_run_id:
        task.status = 'pausing'
        task.runtime = {**(task.runtime or {}), 'close_requested':payload.action == 'close',
            'pause_command_id':str(command.id)}
        # Keep the owner/version until its in-flight call has safely completed.
    else:
        if active and active_identity == str(task.id):
            from app.modules.qa.service import event
            active.run_state='cancelled';active.stage='finished';active.lease_until=None;active.lease_epoch+=1
            active.cancel_requested_at=tasks.now()
            active.error={'code':'task_controlled','message':'本轮已按任务操作安全停止。'}
            event(db,active,'run_finished',{'run_state':'cancelled','error':active.error})
        await tasks.pause_idle(db, task)
        if task.status != 'paused':
            task.version += 1
        await finish(db, command, task)
    await db.flush()
    return command


async def dispatch_resumptions(factory,settings):
    """Durable command outbox: a disconnected client cannot lose continuation."""
    from app.modules.accounts.models import Account
    from app.modules.qa import service
    from app.api.v1.qa.schemas import QuestionCreate
    from app.modules.skill_runtime.contracts import SkillTurn
    async with factory() as db:
        ids = list(await db.scalars(select(SkillCommand.id).where(SkillCommand.status=='completed',
            SkillCommand.result['resume_dispatch'].as_string()=='pending',
            SkillCommand.action.in_(('resume','transfer_to_new_session'))).order_by(SkillCommand.created_at).limit(20)))
    for identifier in ids:
        async with factory() as db,db.begin():
            command = await db.get(SkillCommand,identifier)
            if command.result.get('resume_dispatch')!='pending':
                continue
            await db.scalar(select(Account).where(Account.id==command.principal_id).with_for_update())
            await db.refresh(command,with_for_update=True)
            if command.result.get('resume_dispatch')!='pending':
                continue
            task = await db.get(SkillTask,command.task_id)
            db.info['principal_id']=command.principal_id
            session = await db.get(QASession,task.session_id,with_for_update=True)
            await db.refresh(task,with_for_update=True)
            active = await db.scalar(select(Message.id).where(Message.session_id==task.session_id,Message.run_state.in_(service.ACTIVE)))
            if (session.deleted_at is not None or task.status in ('closed','expired','paused','pausing')
                    or tasks.aware(task.expires_at)<=tasks.now() or task.version!=command.result.get('resume_version')
                    or str(task.session_id)!=command.result.get('resume_session_id') or active or await pending(db,task)):
                command.result={**command.result,'resume_dispatch':'superseded'}
                continue
            try:
                # A rejected admission must not leave half-created messages or
                # reservations in the outer outbox transaction.
                async with db.begin_nested():
                    _,answer,_=await service.question(db,task.session_id,QuestionCreate(
                        request_id=UUID(command.result['resume_request_id']),question='继续当前业务任务',
                        skill_id=task.skill_id,knowledge_base_ids=await tasks.selected_scope(db,task),
                        skill_turn=SkillTurn(task_id=task.id,expected_version=task.version,action='continue')),settings)
            except ApiError as error:
                command.result={**command.result,'resume_dispatch':'blocked','resume_error':error.code}
                await db.refresh(task, with_for_update=True)
                if task.status == 'ready':
                    await tasks.end_task(db, task, outcome='blocked')
            else:
                command.result={**command.result,'resume_dispatch':'queued','resume_run_id':str(answer.id)}
