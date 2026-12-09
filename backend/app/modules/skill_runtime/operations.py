"""Task-owned attempts survive Run rollback, pause, and session transfer."""
import asyncio
from uuid import uuid4
from sqlalchemy import select
from app.modules.skill_runtime.models import SkillOperation
from app.modules.skill_runtime import tasks
from app.modules.capabilities.registry import CapabilityRegistry, fingerprint, invocation_disabled
from app.modules.skill_runtime.errors import MAX_TOOL_ATTEMPTS, RETRY_DELAYS, task_budget_message, tool_error


def verified_subject(args, steps):
    """Only identity columns of actual records can distinguish operations."""
    return {name:args[name] for name in ('supplier_id','product_id','record_id') if name in args
        and any(step.get('status')=='ran' and not step.get('truncated')
            and any(isinstance(record,dict) and record.get(name)==args[name]
                for record in step.get('result',{}).get('records',[])) for step in steps)}


ISSUE_TEXT = {'source_value_mismatch': '与来源数据不一致', 'source_missing': '来源中缺少此项',
    'source_conflict': '多个来源取值冲突', 'source_missing_or_conflicting': '来源缺失或取值冲突',
    'supplier_mismatch': '与翻单记录的供应商不一致', 'invalid_quotes': '报价数据无效'}


def mismatch_error(issues, attempt):
    """Calculator arguments come from the model, so the error names each field and asks nothing of the user."""
    def describe(issue):
        reason = ISSUE_TEXT.get(issue.get('code')) or ('与用户给出的值不一致' if issue.get('source') == 'user' else '与来源数据不一致')
        expected = f"，应为 {issue['expected']}" if issue.get('expected') is not None else ''
        return f"{issue.get('field')}{reason}{expected}"
    return {**tool_error('schema_validation_failed', attempts=attempt), 'issues': issues, 'code': 'calculation_input_mismatch',
        'message': '计算参数与来源数据不一致。', 'detail': '；'.join(describe(issue) for issue in issues[:6]) + '。',
        'suggestion': '问源会按来源数据修正参数后自动重试，无需你操作。'}


async def invoke(runtime, tool, args, *, invalid=None):
    key = None
    for _ in range(MAX_TOOL_ATTEMPTS):
        async with runtime.execution.factory() as db, db.begin():
            run = await runtime.execution.locked(db)
            task = await tasks.owned_task(db, run)
            if task.status == 'pausing':
                return {'status':'paused', 'content':{}, 'attempts':0}
            disabled = await invocation_disabled(db, runtime.entries[tool].id, runtime.skill.id)
            if disabled:
                error = tool_error(disabled)
                return dict(status='denied', content={'error':error}, attempts=0, result_ref='',
                    result_sha256=fingerprint(error), attempt_history=[])
            state = dict(task.runtime or {})
            # Identity fields distinguish actual records (e.g. two suppliers), not
            # arbitrary model call IDs or cosmetic changes to other arguments.
            # A model-selected record is a separate operation only when that
            # identity exists in an already validated tool receipt. Arbitrary
            # argument changes cannot mint a fresh three-attempt allowance.
            subject = verified_subject(args, runtime.trace['steps'])
            dependencies = runtime.package['manifest'].get('operation_dependencies',{}).get(tool)
            revision = {name:task.parameters.get(name) for name in dependencies} if dependencies is not None else task.parameters
            business_key = fingerprint(dict(tool=tool,subject=subject,business_inputs=revision))
            prior_operations = list(await db.scalars(select(SkillOperation).where(SkillOperation.task_id==task.id,
                SkillOperation.tool_name==tool).with_for_update()))
            matching = [op for op in prior_operations if any(r.get('business_key')==business_key for r in op.receipts)]
            unfinished = next((op for op in matching if not any(r.get('status')=='ran' for r in op.receipts)),None)
            key = unfinished.operation_key if unfinished else fingerprint(dict(business_key=business_key,
                refresh_revision=state.get('refresh_revision',0)))
            operation = await db.scalar(select(SkillOperation).where(SkillOperation.task_id == task.id,
                SkillOperation.operation_key == key).with_for_update())
            if operation is None:
                operation = SkillOperation(id=uuid4(),task_id=task.id,operation_key=key,tool_name=tool,attempts=0,receipts=[])
                db.add(operation)
            # Repeat of the same successful operation is a receipt read, not a dispatch.
            for receipt in reversed(operation.receipts):
                if receipt.get('status') == 'ran' and receipt.get('args_hash') == fingerprint(args):
                    from app.modules.conversations.models import Message, QASession
                    from uuid import UUID
                    prior = await db.get(Message, UUID(receipt['run_id']))
                    source = await db.get(QASession, prior.session_id) if prior else None
                    saved = (prior.turn_context or {}).get('skill_operations',{}).get(receipt['receipt_id']) if prior else None
                    if saved and source and source.deleted_at is None and source.principal_id == task.principal_id and tool != 'kb.search':
                        return {**saved, 'attempts':0, 'reused':True}
            task_limit = state.get('limits', {}).get('tool_calls', runtime.settings.skill_max_tool_calls)
            task_exhausted = state.get('tool_calls', 0) >= task_limit
            consecutive = 0
            for receipt in reversed(operation.receipts):
                if receipt.get('status') == 'ran':
                    break
                consecutive += 1
            else:
                consecutive = max(consecutive, operation.attempts)
            if consecutive >= MAX_TOOL_ATTEMPTS or task_exhausted:
                error = tool_error('tool_budget_exhausted', attempts=consecutive)
                if task_exhausted:
                    error['message'] = task_budget_message(error['code'], runtime.skill, task.parameters)
                result = dict(status='failed', content={'error': error}, attempts=0, result_ref='',
                    result_sha256='', attempt_history=[])
                if task_exhausted:
                    result['task_budget_exhausted'] = error['code']
                return result
            operation.attempts += 1
            receipt_id = str(uuid4())
            receipt = dict(receipt_id=receipt_id, attempt=operation.attempts,status='unknown',
                run_id=str(run.id),args_hash=fingerprint(args),at=tasks.now().isoformat(),business_key=business_key,
                supersedes_operation_id=str(matching[-1].id) if matching and not unfinished else None,
                reason='data_refresh' if state.get('refresh_revision') else state.get('input_change_reason','initial'))
            operation.receipts = [*operation.receipts,receipt]
            task.runtime = {**state,'tool_calls':state.get('tool_calls',0)+1}
            operation_id, attempt = operation.id, consecutive + 1
        # No task/account/Run locks are held over the network call.
        if invalid:
            error = mismatch_error(invalid, attempt)
            result = dict(status='invalid_arg',content={'error':error},attempts=1,
                result_ref=receipt_id,result_sha256=fingerprint(error),attempt_history=[])
        else:
            async with runtime.execution.factory() as db:
                result = await CapabilityRegistry(runtime.settings).invoke(db, entry_id=runtime.entries[tool].id,
                    args=args,account_id=runtime.account_id,skill_entry_id=runtime.skill.id,
                    run_id=runtime.execution.id, connections=runtime.connections, request_date=runtime.request_date,
                    knowledge=runtime.knowledge,deadline=runtime.deadline-10,max_attempts=1,release_for_io=True)
                await db.commit()
        async with runtime.execution.factory() as db, db.begin():
            run = await runtime.execution.locked(db)
            task = await tasks.owned_task(db,run)
            result = runtime.payloads.clean(result)
            operation = await db.get(SkillOperation,operation_id,with_for_update=True)
            operation.receipts = [{**r,'status':result['status']} if r['receipt_id']==receipt_id else r for r in operation.receipts]
            frozen = dict(run.turn_context or {})
            frozen['skill_operations'] = {**frozen.get('skill_operations',{}),receipt_id:result}
            run.turn_context = frozen
            pausing = task.status == 'pausing'
        error = result.get('content',{}).get('error') if isinstance(result.get('content'),dict) else None
        if error:
            error['attempts'] = attempt
        result['attempts'] = attempt
        if invalid or pausing or not error or not error.get('retryable') or attempt >= MAX_TOOL_ATTEMPTS:
            return result
        await asyncio.sleep(RETRY_DELAYS[attempt - 1])
    return result
