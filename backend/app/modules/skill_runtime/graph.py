"""Read-only Skill execution integrated with the owning QA run lifecycle."""
import asyncio
from datetime import datetime
import json
import time
import re
from uuid import UUID
from zoneinfo import ZoneInfo
from langchain_core.messages import SystemMessage, HumanMessage, AIMessage, ToolMessage, messages_to_dict, messages_from_dict
from langgraph.graph import StateGraph, START, END
from jsonschema import Draft202012Validator
from typing import TypedDict
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError
from app.core.qa_errors import QAFailure
from app.core.errors import ApiError
from app.modules.accounts.models import Account
from app.modules.capabilities.models import CapabilityEntry, CapabilityCall
from app.modules.capabilities.registry import CapabilityRegistry, executable, granted, fingerprint, invocation_disabled
from app.modules.capabilities.service import list_entries
from app.modules.qa import retrieval, turn_context
from app.modules.qa.service import event
from app.modules.retrieval_agent.contracts import RetrievalRequest, RetrievalDeps
from app.modules.retrieval_agent.graph import run_retrieval
from app.modules.skill_runtime.calculators import DATE_INJECTED_CALCULATORS
from app.modules.skill_runtime.loader import load_package, SkillInvalid, resources_for, resource_receipt
from app.modules.skill_runtime.mcp_client import McpConnections
from app.modules.skill_runtime.verify import verify_answer, remove_unverified_sentences
from app.modules.skill_runtime.tools import ToolPayloads
from app.modules.skill_runtime.errors import task_budget_message, tool_error
from app.modules.qa.planning_contracts import ResultContext
from app.integrations.models.chat_budget import inspect_budget, require_budget
from app.modules.telemetry.capture import record_tool


def model_input_schema(entry):
    schema = dict(entry.manifest.get('inputSchema', {}))
    if entry.name in DATE_INJECTED_CALCULATORS:
        schema = {**schema, 'properties': {key: value for key, value in schema.get('properties', {}).items() if key != 'as_of_date'},
            'required': [key for key in schema.get('required', []) if key != 'as_of_date']}
    return schema


class State(TypedDict, total=False):
    complete: bool


def contains_value(value, expected):
    if isinstance(value, dict):
        return any(contains_value(child, expected) for child in value.values())
    if isinstance(value, list):
        return any(contains_value(child, expected) for child in value)
    return str(value) == expected


class SkillExecution:
    def __init__(self, execution, state):
        self.execution, self.state = execution, state
        self.settings, self.models = execution.settings, execution.models
        from app.modules.skill_runtime.model_budget import BudgetedModels
        self.models = BudgetedModels(execution, self.models, task_owned=True, phase='inputs')
        self.deadline = min(execution.run_deadline, time.monotonic() + self.settings.skill_total_timeout_seconds)
        self.skill, self.account_id, self.package = None, None, None
        self.trace = {'skill': {}, 'inputs': {}, 'steps': [], 'verify': {'passed': False, 'repairs': 0, 'removed_sentences': 0}}
        self.references, self.tool_messages, self.steps, self.notices = [], [], [], []
        self.ended, self.answer, self.outcome, self.blocker = False, '', 'ready', None
        self.request_date = datetime.now(ZoneInfo('Asia/Shanghai')).date().isoformat()
        self.compose_count = 0
        self.paused = False
        self.failure_detail = None
        self.payloads = ToolPayloads(self.settings)

    async def fresh_grant(self):
        async with self.execution.factory() as db:
            await self.execution.locked(db)
            account = await db.get(Account, self.account_id, populate_existing=True)
            return await granted(db, account, self.skill.id)

    def end(self, code, message, *, outcome='capability_gap'):
        self.ended, self.blocker, self.answer, self.outcome = True, code, message, outcome

    def end_tool(self, error, tool):
        self.failure_detail = {**error, 'tool': tool}
        if self.package:
            self.trace.setdefault('resources',[]).extend(resource_receipt(self.package,'recovery'))
        attempts = error['attempts']
        message = f"{error['message']} 工具 {tool}。"
        if attempts:
            message += f' 已尝试 {attempts} 次，最多 3 次。'
        message += ' ' + error['detail'] + ' ' + error['suggestion']
        outcome = 'capability_gap' if error['category'] in ('connection', 'configuration', 'timeout') else 'technical_error'
        self.end(error['code'], message, outcome=outcome)

    def active_budget_exhausted(self):
        return (hasattr(self, 'active_started') and self.active_base + max(0, time.monotonic() - self.active_started)
            >= self.limits['active_seconds'])

    def exhaust_task_budget(self, code, *, end=False):
        message = task_budget_message(code, self.skill, self.trace['inputs'] or self.task_parameters)
        self.budget_exhausted = True
        self.task_budget_notice = message
        if message not in self.notices:
            self.notices.append(message)
        if end:
            self.end(code, message, outcome='needs_source')

    async def load_skill(self):
        from app.modules.skill_runtime import tasks
        await self.execution.activity('读取已选择的 Skill 与授权')
        async with self.execution.factory() as db:
            run = await self.execution.locked(db)
            frozen = run.execution_context['skill']
            self.account_id = UUID(run.execution_context['principal_id'])
            self.scope = sorted(set(run.execution_context['knowledge_base_ids']) | set(frozen['bound_kb_ids']))
            from app.modules.qa.service import validate_scope
            await validate_scope(db, self.scope)
            self.skill = await db.get(CapabilityEntry, UUID(frozen['entry_id']), populate_existing=True)
            account = await db.get(Account, self.account_id, populate_existing=True)
            if self.skill is None or not await granted(db, account, UUID(frozen['entry_id'])):
                self.end_tool(tool_error('grant_revoked'), frozen['name'])
                return
            entries = await list_entries(db)
            ready, missing = executable(self.skill, {item.name:item for item in entries if item.source != 'skill'})
            self.entries = {item.name:item for item in entries}
            if not ready:
                name = missing[0] if missing else self.skill.name
                entry = self.entries.get(name)
                code = 'connector_unavailable' if entry and entry.status == 'unavailable' else 'tool_unavailable'
                if entry and entry.access != 'read':
                    code = 'tool_write_forbidden'
                if not self.skill.enabled:
                    code, name = 'skill_disabled', self.skill.name
                elif entry and not entry.enabled:
                    code = 'tool_disabled'
                self.end_tool(tool_error(code), name)
                return
            try:
                from app.modules.skill_runtime.loader import task_package, snapshot
                existing_task=await tasks.owned_task(db, run) if run.execution_context.get('skill_task') else None
                self.package = task_package(self.skill, existing_task, self.settings.skill_max_bytes)
            except SkillInvalid:
                self.end('skill_unavailable', 'Skill 文件当前不可用，请重新扫描。')
                return
            if self.package['content_sha256'] != frozen['content_sha256']:
                self.end('skill_changed', 'Skill 已更新，请重新选择并提交。')
                return
            self.trace['skill'] = {'name': self.skill.name, 'content_sha256': frozen['content_sha256']}
            self.display_name = self.package['manifest']['display_name']
            from app.modules.skill_runtime import tasks
            self.task = await tasks.owned_task(db, run)
            if self.task is None:
                try:
                    self.task = await tasks.new_task(db, run, self.skill, self.scope)
                except ApiError as error:
                    if error.code not in ('capacity_reached', 'session_busy'):
                        raise
                    raise QAFailure(error.code, error.message) from None
            self.task_id = self.task.id
            trace = getattr(self.execution, 'trace', None)
            if trace is not None:
                trace.task_id = self.task.id  # Shared scope object: already-copied child contexts see it.
            if not self.task.runtime.get('package_snapshot'):
                self.task.runtime={**self.task.runtime,'package_snapshot':snapshot(self.package)}
            if (self.task.runtime or {}).get('legacy_budget_unknown'):
                self.end('legacy_budget_unknown', '旧任务缺少可核实的累计预算，请保留历史并明确新建任务。')
                return
            self.scope_changed = self.task.scope != self.scope or bool((self.task.runtime or {}).get('confirm_refresh'))
            if self.scope_changed:
                self.task.scope = self.scope
            self.task_parameters = dict(self.task.parameters)
            self.task_runtime = dict(self.task.runtime or {})
            self.refresh_needed = bool(self.task_runtime.get('confirm_refresh'))
            self.refresh_baseline = []
            if self.refresh_needed and self.task_runtime.get('refresh_source_run_id'):
                from app.modules.conversations.models import Message, QASession
                old = await db.get(Message,UUID(self.task_runtime['refresh_source_run_id']))
                source = await db.get(QASession,old.session_id) if old else None
                if old and source and source.deleted_at is None and source.principal_id == self.account_id:
                    self.refresh_baseline = (old.turn_context or {}).get('skill_trace',{}).get('steps',[])
            self.limits = self.task_runtime.get('limits') or dict(model_rounds=self.settings.skill_max_steps,
                tool_calls=self.settings.skill_max_tool_calls, active_seconds=self.settings.skill_total_timeout_seconds)
            self.active_base = self.task_runtime.get('active_seconds',0)
            remaining = self.limits['active_seconds'] - self.active_base
            self.active_started = time.monotonic()
            self.deadline = min(self.deadline, self.active_started + max(0, remaining))
            # Reserve remaining activity before dispatch. A crashed worker cannot
            # give its unknown execution time back; normal completion settles it.
            self.task.runtime = {**self.task.runtime,'limits':self.limits,
                'model_call_limit':self.task.runtime.get('model_call_limit',self.settings.skill_max_model_calls),
                'active_seconds':self.limits['active_seconds'],'active_reservation_run':str(run.id),
                'active_reserved_at':tasks.now().isoformat(),'active_before_reservation':self.active_base}
            self.task_context = dict(run.execution_context['skill_task'])
            self.scope_changed = self.scope_changed or bool(
                (self.task_context.get('resume') or {}).get('payload', {}).get('requires_scope_confirmation'))
            if self.task.skill_sha256 != self.package['content_sha256']:
                self.end('skill_changed', 'Skill 方法已更新，请重新开始任务并确认条件。')
                return
            resume = self.task_context.get('resume') or {}
            if resume and resume['response'].get('action') != 'cancel':
                if (datetime.fromisoformat(resume['expires_at']) <= tasks.now()
                        or resume['fingerprint'] != await tasks.context_fingerprint(db, self.task, self.settings)):
                    self.end('skill_context_changed', '等待期间资料或配置已变化，请重新开始并确认条件。')
                    return
            resume_id = self.task_runtime.get('resume_run_id')
            if resume_id and not resume and not self.scope_changed:
                from app.modules.conversations.models import Message, QASession
                prior = await db.get(Message, UUID(resume_id))
                origin = await db.get(QASession, prior.session_id) if prior else None
                checkpoint = (prior.turn_context or {}).get('skill_resume') if prior else None
                if checkpoint and origin and origin.deleted_at is None and origin.principal_id == self.account_id:
                    if (checkpoint.get('request_date') == self.request_date
                            and checkpoint.get('fingerprint') == await tasks.context_fingerprint(db,self.task,self.settings)
                            and (tasks.now()-datetime.fromisoformat(checkpoint['saved_at'])).total_seconds() < 900):
                        self.task_context['resume'] = dict(at='paused_tool_loop', checkpoint=checkpoint, response={})
                    else:
                        self.scope_changed = True
                        self.task.runtime = {**self.task.runtime, 'resume_run_id':None, 'refresh_revision':self.task.runtime.get('refresh_revision',0)+1}
            await db.commit()
        if remaining <= 0:
            self.exhaust_task_budget('skill_active_budget_exhausted', end=True)

    async def structured(self, instructions, value):
        messages = [SystemMessage(content=instructions), HumanMessage(content=json.dumps(value, ensure_ascii=False))]
        require_budget(await inspect_budget(self.models, self.settings, messages, purpose='plan'))
        response = await asyncio.wait_for(self.models.invoke(messages, max_output_tokens=self.settings.qa_planning_output_max_tokens), max(.01,self.deadline-time.monotonic()))
        text = response if isinstance(response,str) else response.content
        return json.loads(text.strip().removeprefix('```json').removeprefix('```').removesuffix('```').strip())

    async def collect_inputs(self):
        if self.ended:
            return
        probe = getattr(self.models, 'supports_native_tools', None)
        if probe is not None and not await probe():
            self.end('model_tools_unsupported', '当前模型的原生工具调用未通过探测，请检查模型配置。', outcome='technical_error')
            return
        await self.execution.activity('检查业务参数')
        schema = dict(self.package['manifest']['inputs'])
        stages=self.package['manifest'].get('stages',[])
        schema['required']=list(dict.fromkeys([*schema.get('required',[]),
            *(field for stage in stages for field in stage.get('required_inputs',[]))]))
        self.trace.setdefault('resources',[]).extend(resource_receipt(self.package,'inputs'))
        resume = self.task_context.get('resume', {})
        reply = resume.get('response', {})
        if reply.get('action') == 'cancel':
            self.end('task_cancelled', '当前业务任务已取消。')
            return
        patch = reply.get('values')
        selected_reorder = (self.skill.name == 'reorder-final-review' and resume.get('at') == 'tool_loop'
            and reply.get('action') == 'select' and (resume.get('payload') or {}).get('field') == 'reorder_keyword')
        if selected_reorder:
            patch = {'reorder_keyword': reply['option_id']}
        elif resume.get('at') in ('tool_loop','paused_tool_loop','data_refresh','source_scope') or reply.get('action') == 'confirm' and resume.get('at') == 'act':
            patch = {}
        elif not patch:
            patch = await self.structured('逐字段抽取本轮明确提出的业务参数变更，输出 JSON 对象。即使参数不全，也返回本轮已提供的字段。'
                '例如“算 LAMP-001 的利润”返回 {"sku":"LAMP-001"}，“售价改24.99”返回 {"price":24.99}。'
                '已有参数由应用继承，从当前 question 提取变更。明确要求清空的字段写 null。'
                '美国 DemoMart 站点写 demomart-us，日本写 demomart-jp，毛利率转为 0～1。只保留 schema 字段。',
            {'schema': schema, 'question': self.state['question'], 'resources':resources_for(self.package,'inputs')})
        if not isinstance(patch,dict):
            raise QAFailure('skill_inputs_invalid','业务参数提取失败，请重试。')
        if set(patch)-set(schema.get('properties', {})):
            raise QAFailure('skill_inputs_invalid', '模型返回了未声明的业务字段。')
        proposed_fields = {key for key, child in patch.items() if key not in self.task_parameters or child != self.task_parameters[key]}
        if not reply.get('values') and not selected_reorder:
            from app.modules.skill_runtime.inputs import grounded_patch
            patch = grounded_patch(patch, self.state['question'], schema)
        partial_schema = {**schema, 'required': []}
        patch = {key:child for key,child in patch.items() if child is None or not list(
            Draft202012Validator(partial_schema).iter_errors({key:child}))}
        rejected_fields = sorted(proposed_fields-set(patch))
        value = dict(self.task_parameters)
        for key in rejected_fields:
            value.pop(key, None)
        dependencies = self.package['manifest'].get('input_dependencies', {})
        for key, invalidated in dependencies.items():
            if key in patch and patch[key] != value.get(key) and not selected_reorder:
                for field in invalidated:
                    value.pop(field, None)
        value.update({key:child for key, child in patch.items() if child is not None})
        for key, child in patch.items():
            if child is None:
                value.pop(key, None)
        self.trace['inputs'] = value
        from app.modules.skill_runtime import tasks
        async with self.execution.factory() as db, db.begin():
            run = await self.execution.locked(db)
            task = await tasks.owned_task(db, run)
            await tasks.save_inputs(db, task, value, run.id)
            if reply.get('action') == 'confirm':
                task.runtime = {**task.runtime,'confirm_refresh':False}
                self.refresh_needed = False
                if resume.get('at')=='source_scope':
                    task.runtime = {**task.runtime,'confirmed_source_scope':resume['payload']['scope_digest']}
                    self.task_runtime['confirmed_source_scope']=resume['payload']['scope_digest']
        errors = list(Draft202012Validator(schema).iter_errors(value))
        if errors or rejected_fields:
            fields = [key for key in schema.get('required',[]) if key not in value]
            fields += [str(error.path[0]) for error in errors if error.path and str(error.path[0]) not in fields]
            fields += [key for key in rejected_fields if key not in fields]
            self.missing_fields = fields
            names = [schema['properties'].get(field,{}).get('description',field) for field in fields]
            self.end('missing_inputs', '请补充或修正' + '、'.join(names) + '。', outcome='needs_clarification')
            async with self.execution.factory() as db, db.begin():
                run = await self.execution.locked(db)
                task = await tasks.owned_task(db, run)
                await tasks.wait_for_user(db, task, run, self.settings, kind='inputs',
                    payload=dict(question=self.answer, fields=fields, schema=schema,
                        requires_scope_confirmation=self.scope_changed))
        elif (((self.scope_changed and not self.refresh_needed) or self.package['manifest'].get('interaction', {}).get('confirm_inputs'))
                and resume.get('at') not in ('tool_loop','paused_tool_loop')
                and not (reply.get('action') == 'confirm' and resume.get('at') == 'act')):
            fields = self.package['manifest'].get('interaction', {}).get('confirm_inputs', [])
            question = '资料范围已变化，请确认本轮参数和所选知识库后继续。' if self.scope_changed else '请确认本轮业务参数后继续。'
            self.end('confirmation_required', question, outcome='needs_clarification')
            self.missing_fields = []
            async with self.execution.factory() as db, db.begin():
                run = await self.execution.locked(db)
                task = await tasks.owned_task(db, run)
                await tasks.wait_for_user(db, task, run, self.settings, kind='confirm', resume_at='act',
                    payload=dict(question=self.answer, fields=fields, parameters=value, schema=schema, knowledge_base_ids=self.scope))

    async def step_event(self, key, kind, tool, status, elapsed=0, *, attempts=None, error=None):
        entry = self.entries.get(tool)
        # Built-in tools keep the title under annotations; MCP tools keep it at the top level.
        label = ((entry.manifest.get('annotations') or {}).get('title') or entry.manifest.get('title')) if entry else None
        data = dict(step_id=key,kind=kind,tool=tool,label=label or tool,status=status,elapsed_ms=elapsed)
        if attempts is not None:
            data.update(attempts=attempts, max_attempts=3)
        if error:
            data['error'] = self.payloads.clean(error)
        await self.execution.write('agent_step',data)
        if status != 'running':
            self.steps = [step for step in self.steps if step['step_id'] != key]
            self.steps.append(data)

    async def knowledge(self, query):
        if not self.scope:
            raise ValueError('knowledge_scope_empty')
        pack = await run_retrieval(RetrievalRequest(question=query,kb_ids=self.scope,purpose='skill',
            run_id=str(self.execution.id),deadline=self.deadline),mode='evidence',
            deps=RetrievalDeps(self.settings,self.models,self.execution.factory,self.execution.search))
        async with self.execution.factory() as db:
            if db.bind.dialect.name == 'postgresql':
                await db.connection(execution_options={'isolation_level': 'REPEATABLE READ'})
            refs = await retrieval.freeze(db,pack.records,self.scope,self.settings)
        known = {item['index_id']:item for item in self.references}
        for reference in refs:
            if reference['index_id'] not in known:
                reference['ref_no'] = len(self.references)+1
                self.references.append(reference)
                known[reference['index_id']] = reference
        refs = [known[reference['index_id']] for reference in refs]
        self.notices.extend(pack.notices)
        return {'evidence':[{'ref':f"K{ref['ref_no']}",'text':ref['actual_text']} for ref in refs],
            'insufficient':pack.insufficient,'notices':pack.notices}

    async def act(self):
        self.models.phase = 'act'
        if self.ended:
            return
        manifest = self.package['manifest']
        allowed = [*manifest['tools'],*manifest['builtins']]
        if manifest['knowledge']:
            allowed.append('kb.search')
        stage = next((s for s in manifest.get('stages',[]) if s['id']=='act'),None)
        if stage:
            allowed = [tool for tool in allowed if tool in stage['allowed_tools']]
        schemas, names = [], {}
        for name in allowed:
            entry = self.entries[name]
            safe_name = name.replace('.', '__').replace('-', '_')
            names[safe_name] = name
            schema = model_input_schema(entry)
            schemas.append({'type':'function','function':{'name':safe_name,'description':entry.description, 'parameters':schema}})
        schemas.append({'type':'function', 'function':{'name':'user__request',
            'description':'关键条件有歧义或需用户选择时暂停。候选 id 必须逐字来自 source_ref 对应的实际工具结果。',
            'parameters':{'type':'object', 'additionalProperties':False,
                'properties':{'kind':{'type':'string','enum':['confirm','select','multi_select','text']},
                    'question':{'type':'string','maxLength':1000},
                    'field':{'type':'string','description':'可跳过字段必须是输入Schema中的可选字段'},
                    'allow_other':{'type':'boolean'},'allow_skip':{'type':'boolean'},
                    'options':{'type':'array','maxItems':10,'items':{'type':'object',
                        'properties':{'id':{'type':'string'},'label':{'type':'string'},'source_ref':{'type':'string'}},
                        'required':['id','label','source_ref'],'additionalProperties':False}}},
                'required':['kind','question']}}})
        system = ('按 Skill 完成只读业务任务，调用实际工具取得数据。所有金额与比率来自计算工具，工具参数保持原始数据。'
            '关键条件有歧义时单独调用 user__request 暂停，多个实际记录无法唯一确定时请求 select。'
            '候选 id 和 label 只能使用对应 source_ref 实际记录中的标识，不自行替用户选择。'
            '知识库使用 [K#]，ERP 使用 [E#]，计算使用 [C#] 引用。数据缺失时说明缺口。'
            'ERP 数据标注截至时间，data_label=demo 时说明演示数据。' + self.package['body']
            + json.dumps(resources_for(self.package, 'act'), ensure_ascii=False))
        self.trace.setdefault('resources', []).extend(resource_receipt(self.package, 'act'))
        self.tool_messages = [SystemMessage(content=system),HumanMessage(content=json.dumps(
            {'question':self.state['question'],'inputs':self.trace['inputs']},ensure_ascii=False))]
        resume = self.task_context.get('resume') or {}
        checkpoint = resume.get('checkpoint') or {}
        if resume.get('at') in ('tool_loop','paused_tool_loop','data_refresh','source_scope'):
            if checkpoint['request_date'] != self.request_date:
                self.end('data_expired', '等待期间已跨过业务日期，请重新开始并读取最新数据。')
                return
            inputs = self.trace['inputs']
            self.trace = checkpoint['trace']
            if self.skill.name == 'reorder-final-review':
                self.trace['inputs'] = inputs
            self.references = checkpoint['references']
            self.steps = checkpoint['steps']
            self.tool_messages = messages_from_dict(checkpoint['messages'])
            if resume.get('at') == 'tool_loop':
                self.tool_messages.append(ToolMessage(content=json.dumps(resume['response'], ensure_ascii=False),
                    tool_call_id=checkpoint['tool_call_id']))
        self.restored_checkpoint = checkpoint
        if self.task_runtime.get('tool_calls', 0) >= self.limits['tool_calls']:
            self.exhaust_task_budget('tool_budget_exhausted')
            return
        pending_calls = checkpoint.get('pending_calls',[])
        async with McpConnections(self.settings,self.account_id,self.execution.id) as connections:
            self.connections = connections
            requested_calls = checkpoint.get('requested_calls', 0)
            first_round = max(checkpoint.get('rounds',0),self.task_runtime.get('model_rounds',0))-(1 if pending_calls else 0)
            for round_no in range(max(0,first_round), self.limits['model_rounds']+1):
                from app.modules.skill_runtime import tasks
                checkpoint_now = dict(trace=self.trace,references=self.references,steps=self.steps,
                    messages=messages_to_dict(self.tool_messages),requested_calls=requested_calls,
                    rounds=round_no,request_date=self.request_date,saved_at=tasks.now().isoformat(),pending_calls=pending_calls)
                if await tasks.safe_point(self, checkpoint=checkpoint_now):
                    return
                if self.active_budget_exhausted():
                    self.exhaust_task_budget('skill_active_budget_exhausted', end=True)
                    return
                if time.monotonic() >= self.deadline - 10 or requested_calls >= self.limits['tool_calls']:
                    self.budget_exhausted = True
                    self.notices.append('工具执行达到本轮上限，部分步骤尚未完成。')
                    break
                if not await self.fresh_grant():
                    self.end_tool(tool_error('grant_revoked'), self.skill.name)
                    return
                async with self.execution.factory() as db:
                    disabled = set(await db.scalars(select(CapabilityEntry.name).where(
                        CapabilityEntry.name.in_([self.skill.name, *allowed]), CapabilityEntry.enabled.is_(False))))
                if self.skill.name in disabled:
                    self.end_tool(tool_error('skill_disabled'), self.skill.name)
                    return
                if pending_calls:
                    calls, pending_calls = pending_calls, []
                else:
                    if round_no >= self.limits['model_rounds']:
                        self.budget_exhausted = True
                        self.notices.append('任务累计模型轮数达到上限。')
                        break
                    async with self.execution.factory() as db, db.begin():
                        owned = await tasks.owned_task(db, await self.execution.locked(db))
                        owned.runtime = {**owned.runtime,'model_rounds':round_no+1}
                    active_schemas = [schema for schema in schemas if names.get(schema['function']['name']) not in disabled]
                    if self.settings.qa_chat_budget_admission != 'tokenizer':
                        budget_messages = [HumanMessage(content=json.dumps(dict(messages=messages_to_dict(self.tool_messages),tools=active_schemas),ensure_ascii=False))]
                        require_budget(await inspect_budget(self.models,self.settings,budget_messages,purpose='plan'))
                    response = await asyncio.wait_for(self.models.invoke_tools(self.tool_messages,active_schemas),max(.01,self.deadline-time.monotonic()))
                    self.tool_messages.append(response)
                    calls = response.tool_calls
                if not calls:
                    break
                if any(call['name'] == 'user__request' for call in calls) and len(calls) != 1:
                    for call in calls:
                        self.tool_messages.append(ToolMessage(content='交互请求必须单独调用，请重新提出。', tool_call_id=call['id']))
                    requested_calls += len(calls)
                    continue
                for call_index, call in enumerate(calls):
                    if requested_calls >= self.limits['tool_calls']:
                        self.budget_exhausted = True
                        self.notices.append('工具调用达到本轮上限。')
                        return
                    requested_calls += 1
                    if call['name'] == 'user__request':
                        accepted = await self.request_user(call, requested_calls, round_no+1)
                        if accepted:
                            return
                        self.tool_messages.append(ToolMessage(content='候选项或来源无效，请使用本轮实际工具记录。', tool_call_id=call['id']))
                        continue
                    tool, args = names.get(call['name']), call['args']
                    checkpoint_now = dict(trace=self.trace,references=self.references,steps=self.steps,
                        messages=messages_to_dict(self.tool_messages),requested_calls=requested_calls-1,
                        rounds=round_no+1,request_date=self.request_date,saved_at=tasks.now().isoformat(),
                        pending_calls=calls[call_index:])
                    if await tasks.safe_point(self,checkpoint=checkpoint_now):
                        return
                    if self.active_budget_exhausted():
                        self.exhaust_task_budget('skill_active_budget_exhausted', end=True)
                        return
                    if tool and tool.startswith('calc.') and await self.confirm_refreshed_data(checkpoint_now):
                        return
                    if tool is None:
                        async with self.execution.factory() as db, db.begin():
                            task=await tasks.owned_task(db,await self.execution.locked(db))
                            if task.runtime.get('tool_calls',0)>=self.limits['tool_calls']:
                                self.exhaust_task_budget('tool_budget_exhausted')
                                return
                            task.runtime={**task.runtime,'tool_calls':task.runtime.get('tool_calls',0)+1}
                            await CapabilityRegistry(self.settings).invoke(db, entry_id=UUID(int=0),
                                args=args, account_id=self.account_id, skill_entry_id=self.skill.id, run_id=self.execution.id)
                        self.tool_messages.append(ToolMessage(content=json.dumps({'error':{'code':'tool_not_declared'}}),tool_call_id=call['id']))
                        continue
                    kind = 'kb' if tool == 'kb.search' else 'calc' if tool.startswith('calc.') else 'mcp'
                    prefix = 'B' if kind == 'kb' else 'C' if kind == 'calc' else 'E'
                    key = prefix + str(1 + sum(step['kind'] == kind for step in self.trace['steps']))
                    started = time.monotonic()
                    started_at = datetime.now(ZoneInfo('Asia/Shanghai')).isoformat()
                    await self.step_event(key, kind, tool, 'running')
                    if tool in DATE_INJECTED_CALCULATORS:
                        args = {**args, 'as_of_date': self.request_date}
                    from app.modules.skill_runtime.calculation_inputs import input_issues
                    issues = input_issues(tool, args, self.trace['inputs'], self.trace['steps'])
                    binding = None
                    if kind=='calc' and self.package['manifest'].get('completion',{}).get('source_binding'):
                        from app.modules.skill_runtime.source_bindings import validate
                        binding=validate(tool,args,self.trace['inputs'],self.trace['steps'],self.references,
                            confirmed_scope=self.task_runtime.get('confirmed_source_scope'))
                        issues.extend(binding['issues'])
                        if not issues and binding['scope_confirmation']:
                            question='以下规则没有明确标注当前站点。请确认这些来源适用于本次业务条件，确认前不会计算。'
                            async with self.execution.factory() as db,db.begin():
                                run=await self.execution.locked(db);task=await tasks.owned_task(db,run)
                                await tasks.wait_for_user(db,task,run,self.settings,kind='confirm',resume_at='source_scope',
                                    payload=dict(question=question,scope_digest=binding['scope_digest'],
                                        scope_evidence=binding['scope_confirmation'],parameters=self.trace['inputs']),checkpoint=checkpoint_now)
                            self.missing_fields=[]
                            self.end('source_scope_confirmation',question,outcome='needs_clarification')
                            return
                    from app.modules.skill_runtime.operations import invoke as invoke_operation
                    result = await invoke_operation(self, tool, args, invalid=issues or None)
                    if result['status'] == 'paused':
                        await tasks.safe_point(self, checkpoint=checkpoint_now)
                        return
                    requested_calls += max(0, result['attempts'] - 1)
                    body, status = result['content'], result['status']
                    error = body.get('error') if isinstance(body, dict) else None
                    elapsed = round((time.monotonic() - started) * 1000)
                    if kind == 'kb' and status == 'ran':
                        stored = {'evidence_keys': [item['ref'] for item in body['evidence']]}
                        tool_body, truncated = self.payloads.bounded(body)
                    else:
                        stored, truncated = self.payloads.bounded(body)
                        tool_body = stored
                    self.trace['steps'].append(dict(id=key, kind=kind, tool=tool, args=self.payloads.clean(args),
                        status=status, result=stored, result_ref=result['result_ref'],
                        result_sha256=result['result_sha256'], truncated=truncated, elapsed_ms=elapsed, started_at=started_at,
                        attempts=result['attempts'], attempt_history=result['attempt_history'],source_binding=binding))
                    entry = self.entries.get(tool)
                    await record_tool(tool, status=status, started_at=datetime.fromisoformat(started_at),
                        duration_ms=elapsed, error_code=error.get('code') if error else None,
                        input_schema=entry.manifest.get('inputSchema', {}) if entry is not None else None,
                        response_sha256=result['result_sha256'])
                    await self.step_event(key, kind, tool, status, elapsed, attempts=result['attempts'], error=error)
                    if self.active_budget_exhausted():
                        self.exhaust_task_budget('skill_active_budget_exhausted', end=True)
                        return
                    if code := result.get('task_budget_exhausted'):
                        self.exhaust_task_budget(code)
                        return
                    if error and (kind == 'mcp' and error['category'] != 'arguments'
                            or error['category'] == 'permission'):
                        if error['category'] != 'permission' and any(step['status']=='ran' for step in self.trace['steps']):
                            self.notices.append(f"{tool} 未完成：{error['message']}；仅展示已经核实的部分结果。")
                            self.partial_failure = error
                            self.outcome = 'needs_source'
                        else:
                            self.end_tool(error, tool)
                        return
                    payload = {'step': key, 'content': tool_body} if kind == 'kb' else {'ref': key, 'content': tool_body}
                    self.tool_messages.append(ToolMessage(content=json.dumps(payload,ensure_ascii=False),tool_call_id=call['id']))
            else:
                self.budget_exhausted = True
                self.notices.append('工具执行轮数达到本轮上限，部分步骤尚未完成。')
        if self.refresh_needed:
            await self.confirm_refreshed_data(None)

    async def confirm_refreshed_data(self, checkpoint):
        if not self.refresh_needed:
            return False
        from app.modules.skill_runtime import tasks
        fresh = [s for s in self.trace['steps'] if s['status']=='ran' and s['kind'] in ('mcp','kb')]
        # The same tool may read several suppliers; matching only by tool name
        # would compare every new supplier against the last old supplier.
        def read_key(step):
            return (step['tool'], json.dumps(step.get('args',{}),sort_keys=True,ensure_ascii=False))
        previous = {read_key(s):s.get('result') for s in self.refresh_baseline if s['status']=='ran'}
        differences = [dict(tool=s['tool'],arguments=s.get('args',{}),before=previous.get(read_key(s)),after=s['result']) for s in fresh
            if previous.get(read_key(s)) != s['result']]
        if not differences and fresh:
            self.refresh_needed = False
            async with self.execution.factory() as db,db.begin():
                task = await tasks.owned_task(db,await self.execution.locked(db))
                task.runtime = {**task.runtime,'confirm_refresh':False}
            return False
        if not fresh:
            self.end('refresh_unavailable','尚未取得可核实的新数据，已保留参数；本次不能沿用旧数据计算。',outcome='needs_source')
            return True
        question = '已重新读取业务数据，以下内容与上次不同或无法复用旧来源。请核对差异后确认继续计算。'
        async with self.execution.factory() as db,db.begin():
            run = await self.execution.locked(db)
            task = await tasks.owned_task(db,run)
            await tasks.wait_for_user(db,task,run,self.settings,kind='confirm',resume_at='data_refresh' if checkpoint else 'act',
                payload=dict(question=question,differences=differences,parameters=self.trace['inputs']),checkpoint=checkpoint)
        self.missing_fields = []
        self.end('data_confirmation_required',question,outcome='needs_clarification')
        return True

    async def request_user(self, call, requested_calls, rounds):
        from app.modules.skill_runtime import tasks
        args = call['args']
        if (not isinstance(args, dict) or args.get('kind') not in ('confirm','select','multi_select','text')
                or not isinstance(args.get('question'), str) or not 0 < len(args['question']) <= 1000):
            return False
        options = args.get('options', [])
        field=args.get('field')
        schema=self.package['manifest']['inputs']
        allow_skip=args.get('allow_skip') is True and field in schema.get('properties',{}) and field not in schema.get('required',[])
        if args.get('allow_skip') and not allow_skip:
            return False
        actual = {step['id']:step for step in self.trace['steps'] if step['status'] == 'ran' and not step.get('truncated')}
        if args['kind'] in ('select','multi_select'):
            if not isinstance(options, list) or not 1 <= len(options) <= 10:
                return False
            identities = []
            for option in options:
                if not isinstance(option, dict) or set(option) != {'id','label','source_ref'}:
                    return False
                source = actual.get(option['source_ref'])
                if (not source or not all(isinstance(option[key], str) and 0 < len(option[key]) <= 128 for key in ('id','label'))
                        or not contains_value(source['result'], option['id'])):
                    return False
                description = None
                if self.skill.name == 'reorder-final-review':
                    row = next((row for row in source['result'].get('records', [])
                        if row.get('state') == 8 and row.get('reorder_id') == option['id']), None)
                    if args['kind'] != 'select' or field != 'reorder_keyword' \
                            or source['tool'] != 'demo-hub.pur_list_reorders' or row is None:
                        return False
                    quantity = row.get('quantity')
                    description = ' · '.join(str(part) for part in (row.get('sku'), row.get('name'),
                        f'{quantity} 件' if quantity is not None else None, row.get('platforms')) if part)
                identities.append(option['id'])
                option['label'] = option['id']
                if description:
                    option['description'] = description
            if len(identities) != len(set(identities)):
                return False
        checkpoint = dict(trace=self.trace, references=self.references, steps=self.steps,
            messages=messages_to_dict(self.tool_messages), tool_call_id=call['id'],
            requested_calls=requested_calls, rounds=rounds, request_date=self.request_date)
        if len(json.dumps(checkpoint, ensure_ascii=False).encode()) > 512000:
            return False
        async with self.execution.factory() as db, db.begin():
            run = await self.execution.locked(db)
            task = await tasks.owned_task(db, run)
            await tasks.wait_for_user(db, task, run, self.settings, kind=args['kind'],
                payload=dict(question=args['question'], options=options,allow_skip=allow_skip,
                    allow_other=self.skill.name != 'reorder-final-review' and args.get('allow_other') is True
                        and args['kind'] in ('select','multi_select'),field=field), resume_at='tool_loop', checkpoint=checkpoint)
        self.missing_fields = []
        self.end('user_input_required', args['question'], outcome='needs_clarification')
        return True

    async def compose(self, issues=None):
        self.models.phase = 'repair' if issues else 'compose'
        if self.ended:
            return
        if not any(step['kind'] == 'calc' and step['status'] == 'ran' for step in self.trace['steps']):
            self.outcome = 'needs_source'
        self.trace.setdefault('resources',[]).extend(resource_receipt(self.package,'compose'))
        await self.execution.activity('组织业务结果并核对来源')
        instructions = ('根据已执行工具的真实结果回答当前问题。所有金额与比率采用计算工具输出。'
            '业务结果状态以 application_completion 为准，不自行声称完整、成功、全部完成；不要另写结果状态行。'
            'partial 时只给已核实子集的分析，明确缺项，不说可直接下单或已经满足所有条件。'
            '利润成本表使用站点币种字段 purchase_cost_site、freight_site、advertising、returns；freight 是采购币种原值，variable 是广告加退货合计。'
            '成本表固定列为 项目|字段|数值|单位|来源。成本表只列站点币种金额，不列采购币种 freight 原值，字段和单位均不可改写。'
            '每行只给工具提供的成本，不自行换算。表中金额与该字段对应，单位严格按 units。'
            '附成本或比价表、结论、缺口与截至时间，演示数据标注演示数据。'
            '知识库用 K、ERP 用 E、计算用 C 加实际编号的方括号引用，例如 [K1]、[E1]、[C1]。'
            '只引用本轮已经取得的来源，没有计算结果时直接说明未计算，不输出占位引用。'
            '每个引用单独写成 [E1][E2]，不用范围、注释或 B 步骤引用。'
            '工具没有提供的差价、比例或换算结果不要自行计算。'
            '比价差价与节省比例只使用 calc.quote_compare.outputs.comparisons，明确 supplier_id 与 compared_to。'
            '未计入项目须说明。只输出最终答案。')
        if self.skill.name == 'reorder-final-review':
            instructions += '翻单终审结论、风险、数量与合同行只使用 calc.reorder_review 输出，不自行改判或换算。'
        from app.modules.skill_runtime.completion import evaluate
        application_completion = evaluate(self.package,self.trace,self.references,verified=True,
            blocked=bool(self.blocker or self.outcome!='ready' or getattr(self,'budget_exhausted',False)))
        messages = [SystemMessage(content=instructions),HumanMessage(content=json.dumps({
            'question':self.state['question'],'skill':self.package['body'],'trace':self.trace,
            'application_completion':application_completion,
            'resources':resources_for(self.package, 'compose'),
            'knowledge':[{'ref':f"K{ref['ref_no']}",'text':ref['actual_text']} for ref in self.references],
            'notices':self.notices,'repair_issues':issues or []},ensure_ascii=False))]
        require_budget(await inspect_budget(self.models,self.settings,messages,purpose='answer'))
        response = await asyncio.wait_for(self.models.invoke(messages,max_output_tokens=self.settings.qa_output_max_tokens),max(.01,self.deadline-time.monotonic()))
        self.answer = self.payloads.clean(response if isinstance(response,str) else response.content)
        self.answer = re.sub(r'(?m)^\s*\*{0,2}结果状态[：:].*$', '', self.answer).strip()
        self.trace.setdefault('compose_attempts', []).append({'answer_sha256':fingerprint(self.answer), 'issues':issues or []})
        self.compose_count += 1
        self.final_messages = turn_context.logical_messages(messages)

    async def verify(self):
        if self.ended:
            return
        issues = verify_answer(self.answer,self.trace,self.references)
        if issues:
            await self.compose(issues)
            self.trace['verify']['repairs'] = 1
            issues = verify_answer(self.answer,self.trace,self.references)
        if issues:
            self.answer,removed = remove_unverified_sentences(self.answer,self.trace,self.references)
            self.trace['verify']['removed_sentences'] = removed
        self.trace['verify']['passed'] = not verify_answer(self.answer,self.trace,self.references)
        if self.trace['verify']['passed'] and self.skill.name == 'supplier-quote-compare':
            self.answer = '当前能力仅提供查询和分析，不执行下单或其他写入操作。' + chr(10)*2 + self.answer.lstrip()
        if not self.trace['verify']['passed']:
            self.end('verification_failed', '业务结果未通过来源核对，请检查数据后重试。', outcome='technical_error')

    async def persist(self):
        if self.skill and not self.ended:
            async with self.execution.factory() as db:
                disabled = await invocation_disabled(db, self.skill.id, self.skill.id)
            if disabled:
                self.end_tool(tool_error(disabled), self.skill.name)
        if self.blocker == 'grant_revoked':
            self.trace['steps'],self.references = [],[]
            self.final_messages = []
        if self.skill and not self.ended and not await self.fresh_grant():
            self.end('grant_revoked','该 Skill 的授权已撤销，本轮已停止。')
            self.trace['steps'],self.references = [],[]
            self.final_messages = []
        result = {'version':1,'task_results':[{'task_id':'t1','outcome':self.outcome,'actual_route':'skill_execution',
            'evidence_keys':[f"K{ref['ref_no']}" for ref in self.references],'coverage':{'verification_passed':self.trace['verify']['passed']},
            'condition_changes':[],'limitations':self.notices,'error':{'code':self.blocker,'message':self.answer} if self.blocker else None}],
            'skill':{'name':self.skill.name if self.skill else '', 'display_name':getattr(self,'display_name',''),
                'content_sha256':self.trace['skill'].get('content_sha256')},'agent_steps':self.steps,'external_sources':[]}
        from app.modules.skill_runtime.completion import evaluate
        completion = evaluate(self.package,self.trace,self.references,verified=self.trace['verify']['passed'],
            blocked=bool(self.blocker or self.outcome!='ready' or getattr(self,'budget_exhausted',False)
                or self.trace['verify'].get('removed_sentences'))) if self.package else dict(outcome='blocked',missing_requirements=['技能不可用'])
        self.trace['completion'] = completion
        if not self.ended and completion['outcome'] != 'complete':
            self.outcome = 'needs_source'
            result['task_results'][0]['outcome'] = self.outcome
            result['task_results'][0]['limitations'].extend(completion['missing_requirements'])
            self.answer = '本次为部分结果，尚未满足完整业务结论条件。\n\n'+self.answer
        elif not self.ended:
            self.answer = '结果状态：完整（按本次已声明口径）。\n\n'+self.answer
        if self.trace['verify']['passed'] and self.skill.name == 'reorder-final-review':
            self.answer = '当前能力仅提供终审建议，不执行审批、驳回或生成合同。\n\n' + self.answer.lstrip()
        notice = getattr(self, 'task_budget_notice', None)
        if notice and notice not in self.answer:
            self.answer = (self.answer + '\n\n' + notice).lstrip()
        if self.failure_detail:
            result['task_results'][0]['error'].update({key: str(value) for key, value in
                self.failure_detail.items() if key in ('category', 'detail', 'suggestion', 'tool', 'attempts', 'max_attempts', 'remote_detail')})
        if self.outcome == 'needs_clarification':
            result['clarification'] = {'question':self.answer,'missing_fields':self.missing_fields,'task_ids':['t1']}
        for step in self.trace['steps']:
            if step['status'] != 'ran':
                continue
            if step['truncated']:
                result['external_sources'].append({'ref':step['id'],'kind':'calc' if step['kind']=='calc' else 'erp',
                    'tool':step['tool'],'truncated':True})
            elif step['kind']=='calc':
                result['external_sources'].append({'ref':step['id'],'kind':'calc','tool':step['tool'],**step['result']})
            elif step['kind']=='mcp':
                body=step['result']
                for record in body.get('records',[{}]):
                    result['external_sources'].append({'ref':step['id'],'kind':'erp','tool':step['tool'],
                        'record_type':record.get('record_type'),'record_id':record.get('record_id'),
                        'as_of':body.get('as_of'),'data_label':body.get('data_label'),'truncated':step['truncated']})
        result = ResultContext.model_validate(result).model_dump(mode='json')
        async with self.execution.factory() as db,db.begin():
            message=await self.execution.locked(db)
            from app.modules.skill_runtime import tasks
            task = await tasks.owned_task(db, message)
            if task is not None:
                if task.status not in ('waiting','pausing','paused','closed','expired'):
                    await tasks.end_task(db, task)
                    if self.outcome == 'ready':
                        task.result_run_id = message.id
                outcome = completion['outcome']
                self.trace['completion'].update(task_id=str(task.id),result_revision=task.version,
                    input_revision=task.runtime.get('input_revision',0),persistence_state='saved',limitations=self.notices)
                if outcome in ('complete','partial'):
                    task.result_run_id = message.id
                task.runtime = {**(task.runtime or {}),'outcome':outcome}
                if hasattr(self,'active_started'):
                    task.runtime = {**task.runtime,'active_reservation_run':None,
                        'active_seconds':self.active_base+max(0,time.monotonic()-self.active_started)}
                if not self.paused:
                    task.runtime = {**task.runtime,'fingerprint':await tasks.context_fingerprint(db,task,self.settings),
                        'data_saved_at':tasks.now().isoformat(),'resume_run_id':None}
                result['skill_task'] = await tasks.task_view(db, task)
                result['interaction'] = result['skill_task']['interaction']
            internal = {key:message.turn_context[key] for key in ('skill_resume','skill_operations') if key in (message.turn_context or {})}
            frozen=turn_context.freeze_turn_context(message,retrieved=self.references,included=self.references,skipped=[],
                messages=getattr(self,'final_messages',[]),coverage={'complete':not self.blocker,'skill_execution':True})
            frozen['skill_trace']=self.trace
            frozen.update(internal)
            frozen['cited_ref_nos'] = sorted({int(key) for key in re.findall(r'\[K([1-9][0-9]*)\]', self.answer)})
            message.turn_context=frozen
            message.source_references=self.references
            message.knowledge_references=self.references
            message.result_context=result
            event(db,message,'context',{key:value for key,value in frozen.items() if key not in ('skill_resume','skill_operations')})
            event(db,message,'references',{'references':self.references})
        # Publish only the verified result, keeping streamed revisions consistent.
        rendered = re.sub(r'\[K([0-9]+)\]',r'[\1]',self.answer)
        rendered = re.sub(r'(\[(?:[EC])?[1-9][0-9]*\])(?=\[(?:[EC])?[1-9][0-9]*\])', r'\1 ', rendered)
        for offset in range(0,len(rendered),120):
            await self.execution.write('answer_delta',{'delta':rendered[offset:offset+120]})
        return result


async def execute_skill(execution,state):
    runtime=SkillExecution(execution,state)
    graph=StateGraph(State)
    names=('load_skill','collect_inputs','act','compose','verify')
    for name in names:
        async def node(state,name=name):
            if name != 'load_skill' and not runtime.ended:
                from app.modules.skill_runtime import tasks
                if await tasks.safe_point(runtime):
                    return {'complete':True}
            try:
                if not runtime.ended and runtime.active_budget_exhausted():
                    runtime.exhaust_task_budget('skill_active_budget_exhausted', end=True)
                else:
                    await getattr(runtime, name)()
                    if not runtime.ended and runtime.active_budget_exhausted():
                        runtime.exhaust_task_budget('skill_active_budget_exhausted', end=True)
            except TimeoutError:
                if not runtime.active_budget_exhausted():
                    raise
                runtime.exhaust_task_budget('skill_active_budget_exhausted', end=True)
            except QAFailure as exc:
                if exc.code != 'skill_model_budget_exhausted':
                    raise
                runtime.exhaust_task_budget(exc.code, end=True)
            return {'complete':True}
        graph.add_node(name,node)
    graph.add_edge(START,names[0])
    for first,second in zip(names,names[1:]):
        graph.add_edge(first,second)
    graph.add_edge(names[-1],END)
    try:
        await graph.compile().ainvoke({})
        return await runtime.persist()
    except SQLAlchemyError:
        error = tool_error('skill_save_failed')
        raise QAFailure(error['code'], ' '.join((error['message'], error['detail'], error['suggestion']))) from None
