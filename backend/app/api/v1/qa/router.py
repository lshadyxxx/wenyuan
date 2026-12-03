"""Business API and read-only persisted SSE subscription."""
import asyncio
import json
from uuid import UUID
from fastapi import APIRouter, Depends, Header, Request
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.responses import StreamingResponse
from app.api.dependencies import get_session as database
from app.core.errors import ApiError
from app.api.v1.qa.schemas import QuestionCreate, QuestionResponse, RetryCreate
from app.modules.conversations.views import MessageResponse
from app.modules.chunks.locator_compat import project_message, project_references, project_sources
from app.modules.qa import service, turn_context
from app.modules.attachments.contracts import TurnContext
from app.modules.skill_runtime.contracts import InteractionReply, SkillTurn, SkillTaskView, SkillTaskPage, TaskCommandCreate, TaskCommandView

router = APIRouter(prefix='/api/v1', tags=['qa'])


@router.get('/sessions/{sid}/skill-tasks', response_model=SkillTaskPage)
async def skill_tasks(sid: UUID, db: AsyncSession = Depends(database)):
    from app.modules.skill_runtime import tasks
    return await tasks.session_tasks(db, sid)


@router.get('/skill-tasks/{task_id}', response_model=SkillTaskView)
async def skill_task(task_id: UUID, db: AsyncSession = Depends(database)):
    from app.modules.skill_runtime import tasks
    return await tasks.task_view(db, await tasks.get_task(db, task_id))


@router.post('/skill-tasks/{task_id}/commands', response_model=TaskCommandView, status_code=202)
async def task_command(task_id: UUID, payload: TaskCommandCreate, request: Request, db: AsyncSession = Depends(database)):
    from app.modules.skill_runtime import commands
    command = await commands.apply(db, task_id, payload, request.app.state.settings)
    await db.commit()
    return await commands.view(db, command)


@router.get('/skill-task-commands/{command_id}', response_model=TaskCommandView)
async def task_command_status(command_id: UUID, db: AsyncSession = Depends(database)):
    from app.modules.skill_runtime import commands
    return await commands.view(db, await commands.get_command(db, command_id))


@router.post('/skill-tasks/{task_id}/respond', response_model=QuestionResponse, status_code=202)
async def skill_respond(task_id: UUID, payload: InteractionReply, request: Request,
                        db: AsyncSession = Depends(database)):
    from app.modules.skill_runtime import tasks
    task = await tasks.get_task(db, task_id)
    if payload.source_session_id is not None and task.session_id != payload.source_session_id:
        raise ApiError(409, 'task_transferred', '任务已转到其他会话。', {'session_id':str(task.session_id)})
    turn = SkillTurn(task_id=task_id, expected_version=payload.expected_version,
        action='respond', interaction_id=payload.interaction_id,
        response=payload.model_dump(mode='json', exclude={'request_id','expected_version','interaction_id','source_session_id'}))
    question = QuestionCreate(request_id=payload.request_id, question=(payload.text or '').strip() or
        {'confirm':'确认当前条件', 'submit':'补充任务参数', 'select':'选择候选项', 'multi_select':'选择多个候选项', 'text':'补充说明', 'skip':'跳过可选项', 'cancel':'取消当前任务'}[payload.action],
        skill_turn=turn, knowledge_base_ids=[UUID(value) for value in await tasks.selected_scope(db, task)])
    result = await service.submit_question(task.session_id, question, request.app.state.settings, db)
    result['assistant_message'] = await project_message(db, result['assistant_message'])
    return result


@router.post('/sessions/{sid}/questions', response_model=QuestionResponse, status_code=202)
async def question(sid: UUID, payload: QuestionCreate, request: Request, db: AsyncSession = Depends(database)):
    result = await service.submit_question(sid,payload,request.app.state.settings,db)
    result['assistant_message'] = await project_message(db, result['assistant_message'])
    return result


@router.get('/runs/{rid}', response_model=MessageResponse)
async def run(rid: UUID, db: AsyncSession = Depends(database)):
    return await project_message(db, await service.get_run(db, rid))


@router.get('/runs/{rid}/context', response_model=TurnContext)
async def context(rid: UUID, db: AsyncSession = Depends(database)):
    return await turn_context.get_context(db, rid)


@router.post('/runs/{rid}/stop', response_model=MessageResponse)
async def stop(rid: UUID, db: AsyncSession = Depends(database)):
    return await project_message(db, await service.stop_run(db, rid))


@router.post('/runs/{rid}/retry', response_model=QuestionResponse, status_code=202)
async def retry(rid: UUID, payload: RetryCreate, request: Request, db: AsyncSession = Depends(database)):
    result = await service.retry_run(db, rid, payload.request_id, request.app.state.settings)
    result['assistant_message'] = await project_message(db, result['assistant_message'])
    return result


def sse(kind, message, sequence, data):
    body = {'version': 1, 'session_id': str(message.session_id), 'run_id': str(message.id),
            'seq': sequence, 'time': service.now().isoformat(), 'data': data}
    return f'id: {message.id}:{sequence}\nevent: {kind}\ndata: {json.dumps(body, ensure_ascii=False)}\n\n'


@router.get('/runs/{rid}/events', response_class=StreamingResponse)
async def events(rid: UUID, request: Request, after: str | None = None, last_event_id: str | None = Header(None),
                 db: AsyncSession = Depends(database)):
    principal_id = db.info['principal_id']
    await service.validate_subscription(db, rid)
    cursor = last_event_id or after
    sequence = 0
    if cursor:
        try:
            run_id, number = cursor.rsplit(':', 1)
            if len(cursor) > 64 or UUID(run_id) != rid or not number.isascii() or not number.isdecimal():
                raise ValueError()
            sequence = int(number)
            if sequence > 2**31 - 1:
                raise ValueError()
        except (ValueError, TypeError):
            raise ApiError(422, 'invalid_event_cursor', '事件游标无效，请重新读取消息快照。') from None
    factory = request.app.state.session_factory

    async def stream():
        nonlocal sequence
        idle = 0
        while not await request.is_disconnected():
            from app.api.auth import stream_authorized
            if not await stream_authorized(request):
                return
            async with factory() as session:
                session.info['principal_id'] = principal_id
                message, rows = await service.event_page(session, rid, sequence)
                if sequence > message.last_seq or sequence < message.last_seq and (not rows or rows[0].seq != sequence + 1):
                    if not await stream_authorized(request):
                        return
                    sequence = message.last_seq
                    yield sse('snapshot', message, sequence, {'message': (await project_message(session, message)).model_dump(mode='json')})
                    rows = []
                terminal = message.run_state in service.TERMINAL
                last_seq = message.last_seq
                for row in rows:
                    if not await stream_authorized(request):
                        return
                    sequence = row.seq
                    body = service.envelope(message, row)
                    if row.event_type == 'references':
                        body['data'] = {**body['data'], 'references': await project_references(session, body['data'].get('references', [])),
                            'sources': await project_sources(session, body['data'].get('sources', []))}
                    yield f'id: {rid}:{row.seq}\nevent: {row.event_type}\ndata: {json.dumps(body, ensure_ascii=False)}\n\n'
            if terminal and sequence >= last_seq:
                return
            idle += 1
            if idle % 40 == 0:
                yield ': keepalive\n\n'
            await asyncio.sleep(0.25)
    return StreamingResponse(stream(), media_type='text/event-stream',
        headers={'Cache-Control': 'no-cache, no-transform', 'X-Accel-Buffering': 'no'})
