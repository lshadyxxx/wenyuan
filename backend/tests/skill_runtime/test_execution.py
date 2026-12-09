import asyncio
from uuid import UUID, uuid4

from langchain_core.messages import AIMessage
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.modules.capabilities.models import CapabilityEntry, CapabilityCall, CapabilityGrant
from app.modules.skill_runtime.mcp_client import McpConnections
from app.modules.skill_runtime.verify import numeric_values, verify_answer, remove_unverified_sentences
from app.modules.qa.planning_contracts import ResultContext
from support.indexing import world
from support.qa import ready, execute, FakeModels


def profit_args():
    return dict(price='19.99', site_currency='USD', fx_rate='7.20', purchase_cost='18.50',
        weight_kg='.62', length_cm=30, width_cm=12, height_cm=8, volumetric_divisor=6000,
        freight_rate_per_kg=12, referral_rate='.15', referral_min_fee='.30', ad_rate='.08',
        return_rate='.03', target_margin='.20', fulfillment_fee_bands=[{'max_kg': 1, 'fee': '4.10'}])


class SkillModel(FakeModels):
    def __init__(self, *, missing=False, incorrect=False, endless=False):
        super().__init__()
        self.missing, self.incorrect, self.endless = missing, incorrect, endless
        self.tool_rounds, self.compositions = 0, 0

    async def invoke(self, messages, *, max_output_tokens=None):
        if __import__('json').loads(messages[-1].content).get('purpose') == 'skill_intent':
            return '{"intent":"start"}'
        if 'schema' in __import__('json').loads(messages[-1].content):
            return '{"sku":"LAMP-001"}' if self.missing else '{"sku":"LAMP-001","site":"demomart-us","price":19.99}'
        self.compositions += 1
        return '利润为 7.50 美元。[C1]' if self.incorrect else 'LAMP-001 利润为 7.09 美元。[C1] 演示数据。'

    async def invoke_tools(self, messages, tools, *, max_output_tokens=None):
        self.tool_rounds += 1
        if self.tool_rounds == 1 or self.endless:
            return AIMessage(content='', tool_calls=[dict(name='demo_erp__get_product', args={'sku':'LAMP-001'}, id=f'p{self.tool_rounds}', type='tool_call')])
        if self.tool_rounds == 2:
            return AIMessage(content='', tool_calls=[dict(name='calc__profit', args=profit_args(), id='c1', type='tool_call')])
        return AIMessage(content='Collected.')


def selected(world, tmp_path):
    _, _, _, search = ready(world, tmp_path)
    world[4].qa_routing_policy = 'foundation_v1'
    world[4].qa_chat_budget_admission = 'bounded'
    world[4].qa_compaction_enabled = False
    with Session(world[2]) as db, db.begin():
        skill = db.scalar(select(CapabilityEntry).where(CapabilityEntry.name == 'new-product-profit'))
        skill_id = str(skill.id)
        for name in skill.manifest['tools']:
            db.add(CapabilityEntry(id=uuid4(), source='mcp', name=name, server_id='demo-erp',
                access='read', status='registered', manifest={'inputSchema': {'type':'object'}}))
    sid = world[0].post('/api/v1/sessions', json={}).json()['id']
    payload = dict(request_id=str(uuid4()), question='核算 LAMP-001，19.99 美元美国站',
        knowledge_base_ids=[], skill_id=skill_id)
    return sid, payload, search


def test_skill_entry_rejects_calculation_without_complete_sources_and_persists_trace(world, tmp_path, monkeypatch):
    sid, payload, search = selected(world, tmp_path)
    async def call(self, server_id, name, args, **kwargs):
        return {'records':[{'record_id':'LAMP-001','record_type':'product','sku':'LAMP-001'}],
            'data_label':'demo','as_of':'2026-11-11T00:00:00+08:00'}, False
    monkeypatch.setattr(McpConnections, 'call', call)
    response = world[0].post(f'/api/v1/sessions/{sid}/questions', json=payload)
    assert response.status_code == 202, response.text
    rid = response.json()['assistant_message']['id']
    asyncio.run(execute(world, rid, SkillModel(), search))
    message = world[0].get('/api/v1/runs/' + rid).json()
    assert message['run_state'] == 'succeeded', message['error']
    assert '7.09' not in message['content']
    result = ResultContext.model_validate(message['result_context'])
    assert result.task_results[0].actual_route == 'skill_execution'
    assert len(result.agent_steps) == 2
    assert {source['kind'] for source in result.external_sources} == {'erp'}
    calculation=message['turn_context']['skill_trace']['steps'][-1]
    assert calculation['status']=='invalid_arg'
    assert calculation['source_binding']['issues']
    # The model, not the user, passed these values: the step names the mismatched field and asks nothing of the user.
    error = message['result_context']['agent_steps'][-1]['error']
    assert error['message'] == '计算参数与来源数据不一致。'
    assert calculation['source_binding']['issues'][0]['field'] in error['detail']
    assert error['suggestion'] == '问源会按来源数据修正参数后自动重试，无需你操作。'
    assert message['turn_context']['skill_trace']['verify']['passed']
    with Session(world[2]) as db:
        assert len(db.scalars(select(CapabilityCall).where(CapabilityCall.run_id == UUID(rid))).all()) == 1
    assert 'event: agent_step' in world[0].get(f'/api/v1/runs/{rid}/events').text


def test_missing_inputs_clarify_and_keep_same_skill(world, tmp_path):
    sid, payload, search = selected(world, tmp_path)
    response = world[0].post(f'/api/v1/sessions/{sid}/questions', json=payload)
    rid = response.json()['assistant_message']['id']
    model = SkillModel(missing=True)
    asyncio.run(execute(world, rid, model, search))
    message = world[0].get('/api/v1/runs/' + rid).json()
    assert message['run_state'] == 'succeeded', message['error']
    assert message['result_context']['task_results'][0]['outcome'] == 'needs_clarification'
    assert 'price' in message['result_context']['clarification']['missing_fields']
    assert model.tool_rounds == 0
    response = world[0].post(f'/api/v1/sessions/{sid}/questions', json=dict(
        request_id=str(uuid4()), question='19.99 美元，美国站', clarification_of=rid))
    assert response.status_code == 202, response.text
    assert response.json()['assistant_message']['execution_context']['skill']['entry_id'] == payload['skill_id']


def test_wrong_number_repaired_once_then_removed(world, tmp_path, monkeypatch):
    sid, payload, search = selected(world, tmp_path)
    async def call(*args, **kwargs):
        return {'records':[{'sku':'LAMP-001'}]}, False
    monkeypatch.setattr(McpConnections, 'call', call)
    response = world[0].post(f'/api/v1/sessions/{sid}/questions', json=payload)
    rid = response.json()['assistant_message']['id']
    model = SkillModel(incorrect=True)
    asyncio.run(execute(world, rid, model, search))
    message = world[0].get('/api/v1/runs/' + rid).json()
    assert message['run_state'] == 'succeeded', message['error']
    assert '7.50' not in message['content']
    assert model.compositions == 2
    assert message['turn_context']['skill_trace']['verify']['removed_sentences'] >= 1


def test_identifiers_dates_and_failed_steps_do_not_authorize_numbers():
    assert not numeric_values({'sku':'LAMP-999','as_of':'2026-11-11','supplier_id':'S888'})
    trace = {'steps':[{'id':'E1','kind':'mcp','status':'failed','result':{'price':'7.50'}}]}
    assert verify_answer('利润 7.50 美元。[E1]', trace, [])
    refs = [{'ref_no':1,'actual_text':'原始规则的最低售价。'}]
    assert verify_answer('“虚构的规则文字”[K1]', {'steps':[]}, refs)[0]['code'] == 'quote_not_in_source'


def test_profit_currency_and_cost_component_membership():
    from app.modules.skill_runtime.calculators import profit
    result=profit(profit_args())
    trace={'steps':[{'id':'C1','kind':'calc','tool':'calc.profit','status':'ran','result':result}]}
    assert not verify_answer('|采购成本|purchase_cost_site|2.57|USD|原始 18.50 CNY|',trace,[])
    assert verify_answer('|头程运费|freight_site|1.03 CNY|',trace,[])[0]['code']=='component_currency_mismatch'
    assert verify_answer('|广告预留|advertising|2.20|USD|',trace,[])[0]['code']=='component_amount_mismatch'
    assert verify_answer('来源 [E1–E4]',trace,[])[0]['code']=='invalid_reference_syntax'


def test_placeholder_citations_are_rejected_and_markdown_fallback_keeps_whole_claims():
    trace = {'steps': [{'id': 'E1', 'kind': 'mcp', 'status': 'ran', 'result': {}}]}
    for token in ('[C#]', '[C# 未生成]', '[C?]', '[K]', '[E 1]', '[B1]'):
        assert verify_answer('未计算。' + token, trace, [])[0]['code'] == 'invalid_reference_syntax'
    answer = '**结论可以保留。虚构金额为 7.50 美元。**[E1]\n[E1]\n真实查询没有记录。[E1]\n'
    cleaned, removed = remove_unverified_sentences(answer, trace, [])
    assert removed == 2
    assert cleaned.startswith('真实查询没有记录。[E1]')
    assert '7.50' not in cleaned and '**' not in cleaned
    assert not verify_answer(cleaned, trace, [])


def test_tool_loop_limit_stops_and_records_limit(world,tmp_path,monkeypatch):
    sid,payload,search=selected(world,tmp_path)
    world[4].skill_max_steps=2
    async def call(*args, **kwargs):
        return {'records':[{'sku':'LAMP-001'}]},False
    monkeypatch.setattr(McpConnections,'call',call)
    model=SkillModel(endless=True)
    rid=world[0].post(f'/api/v1/sessions/{sid}/questions',json=payload).json()['assistant_message']['id']
    asyncio.run(execute(world,rid,model,search))
    message=world[0].get('/api/v1/runs/'+rid).json()
    assert model.tool_rounds==2
    assert any('上限' in item for item in message['result_context']['task_results'][0]['limitations'])


def test_model_tool_gate_before_business_calls(world,tmp_path):
    sid,payload,search=selected(world,tmp_path)
    class Unsupported(SkillModel):
        async def supports_native_tools(self):return False
    model=Unsupported()
    rid=world[0].post(f'/api/v1/sessions/{sid}/questions',json=payload).json()['assistant_message']['id']
    asyncio.run(execute(world,rid,model,search))
    message=world[0].get('/api/v1/runs/'+rid).json()
    assert message['run_state']=='failed'
    assert message['error']['code']=='model_tools_unsupported'
    assert model.tool_rounds==0


def test_connector_failure_returns_gap_without_business_numbers(world,tmp_path,monkeypatch):
    sid,payload,search=selected(world,tmp_path)
    calls = []
    async def unavailable(*args, **kwargs):
        calls.append(args)
        raise ConnectionError('fixture offline')
    monkeypatch.setattr(McpConnections,'call',unavailable)
    rid=world[0].post(f'/api/v1/sessions/{sid}/questions',json=payload).json()['assistant_message']['id']
    asyncio.run(execute(world,rid,SkillModel(),search))
    message=world[0].get('/api/v1/runs/'+rid).json()
    assert message['result_context']['task_results'][0]['error']['code']=='connector_unavailable'
    assert '7.09' not in message['content']
    assert message['result_context']['external_sources']==[]
    assert len(calls) == 3
    task = message['result_context']['task_results'][0]
    assert task['outcome'] == 'capability_gap'
    assert task['error']['attempts'] == '3'
    assert '已尝试 3 次' in message['content']
    step = message['result_context']['agent_steps'][0]
    assert step['attempts'] == 3 and step['error']['category'] == 'connection'
    events = world[0].get(f'/api/v1/runs/{rid}/events').text
    assert 'retrying' in events and 'fixture offline' not in events


def test_remote_permission_failure_is_specific_and_not_retried(world, tmp_path, monkeypatch):
    import httpx
    sid, payload, search = selected(world, tmp_path)
    calls = []
    async def forbidden(*args, **kwargs):
        calls.append(args)
        request = httpx.Request('POST', 'https://fixture.invalid/mcp')
        raise httpx.HTTPStatusError('private token', request=request,
            response=httpx.Response(403, request=request))
    monkeypatch.setattr(McpConnections, 'call', forbidden)
    rid = world[0].post(f'/api/v1/sessions/{sid}/questions', json=payload).json()['assistant_message']['id']
    asyncio.run(execute(world, rid, SkillModel(), search))
    message = world[0].get('/api/v1/runs/' + rid).json()
    assert len(calls) == 1
    assert message['run_state'] == 'failed'
    assert message['error']['code'] == 'remote_permission_denied'
    assert '没有权限访问远程数据或工具' in message['content']
    assert 'private token' not in str(message)
    assert message['result_context']['agent_steps'][0]['error']['suggestion']


def test_skill_save_failure_is_reported_as_storage_failure(world, tmp_path, monkeypatch):
    from sqlalchemy.exc import OperationalError
    from app.modules.skill_runtime.graph import SkillExecution
    sid, payload, search = selected(world, tmp_path)
    async def failed_save(self):
        raise OperationalError('private SQL', {}, RuntimeError('private credentials'))
    monkeypatch.setattr(SkillExecution, 'persist', failed_save)
    async def call(*args, **kwargs):
        return {'records': [{'sku': 'LAMP-001'}]}, False
    monkeypatch.setattr(McpConnections, 'call', call)
    rid = world[0].post(f'/api/v1/sessions/{sid}/questions', json=payload).json()['assistant_message']['id']
    asyncio.run(execute(world, rid, SkillModel(), search))
    message = world[0].get('/api/v1/runs/' + rid).json()
    assert message['run_state'] == 'failed'
    assert message['error']['code'] == 'skill_save_failed'
    assert '保存失败' in message['error']['message']
    assert 'private' not in str(message)


def test_configured_connector_token_is_redacted_from_run_and_events(world, tmp_path, monkeypatch):
    import json
    sid, payload, search = selected(world, tmp_path)
    token = 'fixture-private-erp-token-93412'
    monkeypatch.setenv('SKILL_RUNTIME_TEST_TOKEN', token)
    world[4].mcp_servers = [{'id': 'demo-erp', 'url': 'http://fixture.invalid/mcp',
        'auth_env': 'SKILL_RUNTIME_TEST_TOKEN'}]
    async def call(*args, **kwargs):
        return {'records': [{'sku': 'LAMP-001', 'note': token}]}, False
    monkeypatch.setattr(McpConnections, 'call', call)
    rid = world[0].post(f'/api/v1/sessions/{sid}/questions', json=payload).json()['assistant_message']['id']
    asyncio.run(execute(world, rid, SkillModel(), search))
    message = world[0].get('/api/v1/runs/' + rid).json()
    assert message['run_state'] == 'succeeded'
    assert token not in json.dumps(message)
    assert token not in world[0].get(f'/api/v1/runs/{rid}/events').text
    with Session(world[2]) as db:
        records = db.scalars(select(CapabilityCall).where(CapabilityCall.run_id == UUID(rid))).all()
        assert token not in json.dumps([{column.name: str(getattr(row, column.name))
            for column in CapabilityCall.__table__.columns} for row in records])


def test_unknown_tool_requests_count_toward_total_limit(world,tmp_path):
    sid,payload,search=selected(world,tmp_path)
    world[4].skill_max_tool_calls=2
    class Unknown(SkillModel):
        async def invoke_tools(self,*args,**kwargs):
            self.tool_rounds+=1
            return AIMessage(content='',tool_calls=[
                {'id':str(index),'name':'unlisted_tool','args':{}} for index in range(5)])
    model=Unknown()
    rid=world[0].post(f'/api/v1/sessions/{sid}/questions',json=payload).json()['assistant_message']['id']
    asyncio.run(execute(world,rid,model,search))
    with Session(world[2]) as db:
        assert len(db.scalars(select(CapabilityCall).where(CapabilityCall.run_id==UUID(rid))).all())==2
    assert model.tool_rounds==1


def test_submission_gates_and_distinct_skill_idempotency(world,tmp_path):
    sid,payload,_=selected(world,tmp_path)
    url=f'/api/v1/sessions/{sid}/questions'
    response=world[0].post(url,json={**payload,'attachment_ids':[str(uuid4())]})
    assert response.status_code==422 and response.json()['code']=='skill_attachment_unsupported'
    world[4].qa_routing_policy='legacy'
    assert world[0].post(url,json=payload).json()['code']=='skill_not_enabled'
    world[4].qa_routing_policy='foundation_v1'
    assert world[0].post(url,json=payload).status_code==202
    with Session(world[2]) as db:
        other=db.scalar(select(CapabilityEntry).where(CapabilityEntry.name=='supplier-quote-compare'))
        payload['skill_id']=str(other.id)
    assert world[0].post(url,json=payload).json()['code']=='request_conflict'


def test_ungranted_account_cannot_see_or_submit_skill_or_create_messages(world, tmp_path):
    from app.modules.accounts.models import Account
    from app.modules.accounts.passwords import hash_password
    from app.modules.conversations.models import Message
    from support.accounts import PASSWORD
    from sqlalchemy import func
    _, payload, _ = selected(world, tmp_path)
    with Session(world[2]) as db, db.begin():
        db.add(Account(id=uuid4(), username='ungranted-member', password_hash=hash_password(PASSWORD),
            role='member', enabled=True, must_change_password=False))
    world[0].cookies.clear()
    response = world[0].post('/api/v1/auth/login', json={'username': 'ungranted-member', 'password': PASSWORD})
    world[0].headers['X-CSRF-Token'] = response.json()['csrf_token']
    assert world[0].get('/api/v1/skills').json()['items'] == []
    sid = world[0].post('/api/v1/sessions', json={}).json()['id']
    with Session(world[2]) as db:
        before = db.scalar(select(func.count()).select_from(Message))
    response = world[0].post(f'/api/v1/sessions/{sid}/questions', json=payload)
    assert response.status_code == 403 and response.json()['code'] == 'capability_not_granted'
    with Session(world[2]) as db:
        assert db.scalar(select(func.count()).select_from(Message)) == before


def test_revoke_during_call_hides_erp_and_audits_denial(world,tmp_path,monkeypatch):
    from app.modules.accounts.models import Account
    from app.modules.accounts.passwords import hash_password
    from support.accounts import PASSWORD
    sid,payload,search=selected(world,tmp_path)
    with Session(world[2]) as db,db.begin():
        admin=db.scalar(select(Account).where(Account.role=='admin'))
        member=Account(id=uuid4(),username='revoked-member',password_hash=hash_password(PASSWORD),role='member',enabled=True,must_change_password=False)
        db.add(member);db.flush();member_id=member.id
        db.add(CapabilityGrant(account_id=member.id,entry_id=UUID(payload['skill_id']),granted_by=admin.id))
    world[0].cookies.clear()
    response=world[0].post('/api/v1/auth/login',json={'username':'revoked-member','password':PASSWORD})
    world[0].headers['X-CSRF-Token']=response.json()['csrf_token']
    sid=world[0].post('/api/v1/sessions',json={}).json()['id']
    calls=0
    async def call(*args, **kwargs):
        nonlocal calls
        calls+=1
        with Session(world[2]) as db,db.begin():
            db.delete(db.get(CapabilityGrant,(member_id,UUID(payload['skill_id']))))
        return {'records':[{'sku':'LAMP-001','private_value':'ERP_PRIVATE_SENTINEL'}]},False
    monkeypatch.setattr(McpConnections,'call',call)
    rid=world[0].post(f'/api/v1/sessions/{sid}/questions',json=payload).json()['assistant_message']['id']
    asyncio.run(execute(world,rid,SkillModel(),search))
    message=world[0].get('/api/v1/runs/'+rid).json()
    assert calls==1
    assert message['result_context']['task_results'][0]['error']['code']=='grant_revoked'
    assert 'ERP_PRIVATE_SENTINEL' not in __import__('json').dumps(message)
    with Session(world[2]) as db:
        call=db.scalar(select(CapabilityCall).where(CapabilityCall.run_id==UUID(rid)))
        assert call.status=='denied' and call.error_code=='grant_revoked'
