"""Reserve language-model dispatches before IO; consultation owns a Run budget."""
from uuid import uuid4
from app.core.qa_errors import QAFailure
from app.modules.capabilities.models import CapabilityEntry
from app.modules.skill_runtime import tasks
from app.modules.skill_runtime.errors import task_budget_message
from app.modules.telemetry.context import UNLABELED, current_label, span_purpose

PHASE_PURPOSES = {'inputs': 'skill_inputs', 'act': 'skill_act', 'compose': 'skill_compose',
    'repair': 'skill_repair', 'skill_intent': 'skill_intent', 'skill_consult': 'skill_consult'}


class BudgetedModels:
    def __init__(self, execution, inner, *, task_owned=False, phase='intent'):
        self.execution, self.inner = execution, inner
        self.settings = execution.settings
        self.task_owned, self.phase = task_owned, phase

    def __getattr__(self, name):
        return getattr(self.inner, name)

    async def reserve(self, method):
        async with self.execution.factory() as db, db.begin():
            run = await self.execution.locked(db)
            task = await tasks.owned_task(db, run) if self.task_owned else None
            state = dict(task.runtime if task else run.execution_context)
            if task and 'model_dispatches' not in state and state.get('model_rounds',0):
                raise QAFailure('legacy_model_budget_unknown', '旧任务缺少完整模型调用记录，请保留历史并明确新建任务。')
            ledger = list(state.get('model_dispatches', []))
            limit = state.get('model_call_limit', self.settings.skill_max_model_calls if task else self.settings.skill_consult_max_model_calls)
            if len(ledger) >= limit:
                code = 'skill_model_budget_exhausted'
                if task is None:
                    raise QAFailure(code, '本轮咨询的模型调用预算已用完，请重新发起咨询。')
                entry = await db.get(CapabilityEntry, task.skill_id)
                raise QAFailure(code, task_budget_message(code, entry, task.parameters))
            identifier = str(uuid4())
            ledger.append(dict(id=identifier, run_id=str(run.id), phase=self.phase, method=method,
                status='unknown', at=tasks.now().isoformat()))
            state.update(model_dispatches=ledger, model_call_limit=limit)
            if task:
                task.runtime = state
            else:
                run.execution_context = state
            return identifier

    async def settle(self, identifier, status):
        async with self.execution.factory() as db, db.begin():
            run = await self.execution.locked(db)
            task = await tasks.owned_task(db, run) if self.task_owned else None
            state = dict(task.runtime if task else run.execution_context)
            state['model_dispatches'] = [{**row, 'status':status} if row['id']==identifier else row
                for row in state.get('model_dispatches', [])]
            if task:
                task.runtime = state
            else:
                run.execution_context = state

    def label(self, identifier):
        # A purpose set by an inner caller (e.g. the retrieval agent) wins; the dispatch id is always attached.
        purpose, _ = current_label()
        if purpose == UNLABELED:
            purpose = PHASE_PURPOSES.get(self.phase, UNLABELED)
        return span_purpose(purpose, identifier)

    async def call(self, method, *args, **kwargs):
        identifier = await self.reserve(method)
        try:
            with self.label(identifier):
                result = await getattr(self.inner, method)(*args, **kwargs)
        except Exception:
            await self.settle(identifier, 'failed')
            raise
        await self.settle(identifier, 'succeeded')
        return result

    async def invoke(self, *args, **kwargs):
        return await self.call('invoke', *args, **kwargs)

    async def invoke_tools(self, *args, **kwargs):
        return await self.call('invoke_tools', *args, **kwargs)

    async def verify(self, *args, **kwargs):
        return await self.call('verify', *args, **kwargs)

    async def stream(self, *args, **kwargs):
        identifier = await self.reserve('stream')
        try:
            with self.label(identifier):
                inner = self.inner.stream(*args, **kwargs)
            async for delta in inner:
                yield delta
        except Exception:
            await self.settle(identifier, 'failed')
            raise
        await self.settle(identifier, 'succeeded')

    async def supports_native_tools(self):
        from app.integrations.models.chat import Models
        inner = getattr(self.inner, 'inner', self.inner)
        if isinstance(inner, Models):
            from app.modules.skill_runtime.model_tools import supported
            return await supported(self)
        probe = getattr(self.inner, 'supports_native_tools', None)
        return await probe() if probe else True
