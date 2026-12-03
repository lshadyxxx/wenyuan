"""P1 public HTTP contracts, isolated database and provider doubles."""
import asyncio
import os
import json
import pytest
from datetime import timedelta
from uuid import UUID
from sqlalchemy.orm import Session
from app.modules.conversations.models import Message
from app.modules.qa.service import now
from qa_routing.planning_fixtures import concept
if os.environ.get('WENYUAN_TEST_POSTGRES') == '1':
    from support.generations_postgres import world
else:
    from support.indexing import world
from uuid import uuid4
from support.qa import ready, create_question, FakeModels


def test_foundation_submission_defers_retrieval_config_until_planned_path(world, tmp_path):
    ready(world, tmp_path)
    world[4].qa_routing_policy = 'foundation_v1'
    world[4].embedding_model_api_key = ''
    _, _, response = create_question(world, question='你好')
    assert response.status_code == 202, response.text
    context = response.json()['assistant_message']['execution_context']
    assert context['version'] == 3
    assert context['routing_policy_version'] == 'foundation_v1'
    assert context['path_config_hashes'] == {}
    assert response.json()['assistant_message'].get('result_context') == {}


def test_legacy_submission_explicitly_rejects_continuation(world, tmp_path):
    ready(world, tmp_path)
    sid = world[0].post('/api/v1/sessions', json={}).json()['id']
    response = world[0].post(f'/api/v1/sessions/{sid}/questions', json={
        'request_id': str(uuid4()), 'question': '德国站', 'clarification_of': str(uuid4())})
    assert response.status_code == 409, response.text
    assert response.json()['code'] == 'qa_continuation_not_enabled'


def test_p2_greeting_answers_without_retrieval(world, tmp_path):
    from sqlalchemy.orm import Session
    from uuid import UUID
    from app.modules.conversations.models import Message
    ready(world, tmp_path)
    world[4].qa_routing_policy = 'foundation_v1'
    world[4].embedding_model_api_key = ''
    _, _, response = create_question(world, question='你好')
    rid = response.json()['assistant_message']['id']
    models = FakeModels()
    def forbidden_search(*args):
        raise AssertionError('P1 preflight must not perform retrieval')
    run_async(execute(world, rid, models, forbidden_search))
    current = world[0].get('/api/v1/runs/' + rid).json()
    assert current['run_state'] == 'succeeded'
    assert current['result_context']['task_results'][0]['outcome'] == 'ready'
    assert models.generated == 1
    with Session(world[2]) as db:
        snapshot = db.get(Message, UUID(rid)).planning_context
        assert snapshot['facts']['original_question'] == '你好'
        assert snapshot['revisions'][0]['tasks'][0]['route'] == 'direct_response'
    stream = world[0].get(f'/api/v1/runs/{rid}/events').text
    assert 'event: task_result' in stream and 'event: answer_delta' in stream
    assert 'SECRET' not in stream


def test_remembered_name_generates_a_reply_while_capture_is_disabled(world, tmp_path):
    ready(world, tmp_path)
    world[4].qa_routing_policy = 'foundation_v1'
    question = '记住一件事，每次回复我之前叫我大王'
    _, _, response = create_question(world, question=question)
    assert response.status_code == 202, response.text
    assert response.json()['memory_receipt']['status'] == 'not_enabled'
    rid = response.json()['assistant_message']['id']

    class NameModel(FakeModels):
        async def invoke(self, messages, *, max_output_tokens=None):
            proposal = concept()
            proposal['tasks'][0].update(action='memory_manage', target='记住称呼偏好',
                standalone_question=question, constraints=[])
            return json.dumps(proposal, ensure_ascii=False)

        async def stream(self, messages, **kwargs):
            system = messages[0].content
            assert '本轮明确提出的称呼' in system
            assert '保存成功' in system
            assert question in str(messages)
            self.output = '大王，好的。'
            async for part in super().stream(messages, **kwargs):
                yield part

    model = NameModel()
    def no_search(*args):
        raise AssertionError('A name preference must not retrieve the selected KB')
    run_async(execute(world, rid, model, no_search))
    current = world[0].get('/api/v1/runs/' + rid).json()
    assert current['run_state'] == 'succeeded', current
    assert current['content'] == '大王，好的。'
    assert current['result_context']['task_results'][0]['outcome'] == 'ready'
    assert current['source_references'] == []
    assert model.generated == 1


def test_name_preference_and_business_question_generate_one_cited_reply(world, tmp_path):
    from copy import deepcopy
    _, _, _, search = ready(world, tmp_path)
    world[4].qa_routing_policy = 'foundation_v1'
    question = '记住以后叫我大王，并查公司退货规则'
    _, _, response = create_question(world, question=question)
    rid = response.json()['assistant_message']['id']

    class MixedModel(FakeModels):
        async def invoke(self, messages, *, max_output_tokens=None):
            from support.qa_models import bound_review
            data = json.loads(messages[-1]['content'])
            if 'input' in data:
                return bound_review(messages)
            proposal = concept()
            business = deepcopy(proposal['tasks'][0])
            proposal['tasks'][0].update(action='memory_manage', target='记住称呼',
                standalone_question='记住以后叫我大王', constraints=[])
            business.update(task_id='t2', action='lookup', target='查询退货规则',
                standalone_question='公司退货规则是什么？', domains=['internal_sop'], constraints=[])
            proposal['tasks'].append(business)
            return json.dumps(proposal, ensure_ascii=False)

        async def verify(self, messages, *, max_output_tokens=None):
            data = json.loads(messages[-1]['content'])
            return json.dumps(dict(version=1, manifest_sha256=data['manifest_sha256'],
                tasks=[dict(task_id=task['task_id'], verdicts=[dict(index=claim['index'],
                    verdict='entailed', reason='fixture') for claim in task['claims']])
                    for task in data['tasks']]))

        async def stream(self, messages, **kwargs):
            assert question in str(messages)
            assert '记住以后叫我大王' in str(messages)
            self.output = '大王，退货需要保留原包装。[1]'
            async for part in super().stream(messages, **kwargs):
                yield part

    model = MixedModel()
    run_async(execute(world, rid, model, search))
    current = world[0].get('/api/v1/runs/' + rid).json()
    assert current['run_state'] == 'succeeded', current
    assert current['content'] == '大王，退货需要保留原包装。[1]'
    assert [task['outcome'] for task in current['result_context']['task_results']] == ['ready', 'ready']
    assert current['source_references']
    assert model.generated == 1


def test_p2_evidence_qa_executes_the_planned_retrieval_chain(world, tmp_path):
    _, _, _, search = ready(world, tmp_path)
    world[4].qa_routing_policy = 'foundation_v1'
    _, _, response = create_question(world, question='ACOS 是什么？')
    rid = response.json()['assistant_message']['id']

    class PlannedModels(FakeModels):
        async def invoke(self, messages, *, max_output_tokens=None):
            from support.qa_models import bound_review
            if 'input' in json.loads(messages[-1]['content']):
                return bound_review(messages)
            return type('Response', (), {'content': json.dumps(concept(), ensure_ascii=False)})()

    models = PlannedModels()
    run_async(execute(world, rid, models, search))
    current = world[0].get('/api/v1/runs/' + rid).json()
    assert current['run_state'] == 'failed', current
    assert current['error']['code'] == 'semantic_review_unverified'
    assert not current['knowledge_references']
    assert current['result_context']['task_results'][0]['error']['code'] == 'semantic_review_unverified'
    assert models.generated == 0
    with Session(world[2]) as db:
        snapshot = db.get(Message, UUID(rid)).planning_context
        assert snapshot['revisions'][0]['tasks'][0]['route'] == 'evidence_qa'


def test_p2_verified_evidence_task_is_authorized_and_answered(world, tmp_path):
    _, _, _, search = ready(world, tmp_path)
    world[4].qa_routing_policy = 'foundation_v1'
    _, _, response = create_question(world, question='ACOS 是什么？')
    rid = response.json()['assistant_message']['id']

    class VerifiedModels(FakeModels):
        async def invoke(self, messages, *, max_output_tokens=None):
            from support.qa_models import bound_review
            if 'input' in json.loads(messages[-1]['content']):
                return bound_review(messages)
            return type('Response', (), {'content': json.dumps(concept(), ensure_ascii=False)})()

        async def verify(self, messages, *, max_output_tokens=None):
            data = json.loads(messages[-1]['content'])
            return json.dumps(dict(version=1, manifest_sha256=data['manifest_sha256'],
                tasks=[dict(task_id=task['task_id'], verdicts=[dict(
                    index=claim['index'], verdict='entailed', reason='fixture')
                    for claim in task['claims']]) for task in data['tasks']]))

    models = VerifiedModels()
    run_async(execute(world, rid, models, search))
    current = world[0].get('/api/v1/runs/' + rid).json()
    assert current['run_state'] == 'succeeded', current
    assert models.generated == 1
    assert current['knowledge_references'] and current['source_references']
    task = current['result_context']['task_results'][0]
    assert task['outcome'] == 'ready'
    assert task['coverage']['semantic_verified'] is True
    assert task['coverage']['generation_authorized'] is True
    assert current['turn_context']['coverage']['evidence_review']['semantic_verified'] is True
    with Session(world[2]) as db:
        review = db.get(Message, UUID(rid)).planning_context['evidence_review']
        assert review['verification']['status'] == 'verified'
        assert review['verification']['calls'][0]['purpose'] == 'verify'


def test_continuation_is_mutually_exclusive_and_same_session_terminal(world, tmp_path):
    ready(world, tmp_path)
    world[4].qa_routing_policy = 'foundation_v1'
    sid, payload, response = create_question(world, question='你好')
    rid = response.json()['assistant_message']['id']
    base = dict(request_id=str(uuid4()), question='德国站', clarification_of=rid)
    both = world[0].post(f'/api/v1/sessions/{sid}/questions', json={**base,
        'suggestion_of': dict(run_id=rid, suggestion_id=str(uuid4()))})
    assert both.status_code == 422
    assert world[0].post(f'/api/v1/sessions/{sid}/questions',json=base).json()['code'] == 'continuation_not_ready'
    other = world[0].post('/api/v1/sessions',json={}).json()['id']
    assert world[0].post(f'/api/v1/sessions/{other}/questions',json=base).status_code == 404
    assert world[0].post(f'/api/v1/runs/{rid}/stop').status_code == 200
    assert world[0].post(f'/api/v1/sessions/{sid}/questions',json=base).json()['code'] == 'clarification_not_available'


def test_valid_clarification_replay_and_payload_conflict(world, tmp_path):
    ready(world, tmp_path)
    world[4].qa_routing_policy = 'foundation_v1'
    sid, _, response = create_question(world, question='退货怎么办？')
    rid = response.json()['assistant_message']['id']
    world[0].post(f'/api/v1/runs/{rid}/stop')
    # P1 accepts a persisted P3-shaped result; this fixture does not claim UI delivery.
    with Session(world[2]) as db, db.begin():
        old = db.get(Message, UUID(rid))
        old.result_context = {'version':1, 'task_results':[{'task_id':'t1','outcome':'needs_clarification'}],
            'clarification':{'question':'哪个平台？'}}
    body = dict(request_id=str(uuid4()),question='平台甲',clarification_of=rid,knowledge_base_ids=[])
    response = world[0].post(f'/api/v1/sessions/{sid}/questions',json=body)
    assert response.status_code == 202, response.text
    assert response.json()['assistant_message']['execution_context']['continuation'] == {'clarification_of':rid}
    assert world[0].post(f'/api/v1/sessions/{sid}/questions',json={**body,'clarification_of':str(uuid4())}).json()['code']=='request_conflict'
    world[4].qa_routing_policy = 'legacy'
    world[4].chat_model_api_key = ''
    assert world[0].post(f'/api/v1/sessions/{sid}/questions',json=body).json()['assistant_message']['id'] == response.json()['assistant_message']['id']


def test_queued_legacy_run_survives_policy_switch_and_retry_uses_new_policy(world, tmp_path):
    _, _, _, search = ready(world, tmp_path)
    sid, payload, response = create_question(world)
    rid = response.json()['assistant_message']['id']
    world[4].qa_routing_policy = 'foundation_v1'
    run_async(execute(world, rid, FakeModels(), search))
    assert world[0].get('/api/v1/runs/'+rid).json()['run_state'] == 'succeeded'
    _, _, failed = create_question(world, question='你好', sid=sid)
    first = failed.json()['assistant_message']['id']
    world[0].post(f'/api/v1/runs/{first}/stop')
    world[4].qa_routing_policy = 'legacy'
    retry = world[0].post(f'/api/v1/runs/{first}/retry',json={'request_id':str(uuid4())})
    assert retry.status_code == 202, retry.text
    new = retry.json()['assistant_message']
    assert new['execution_context']['version'] == 2
    assert new['execution_context']['knowledge_base_ids'] == payload['knowledge_base_ids']
    assert new['result_context'] == {}


@pytest.mark.parametrize('fence', ['stop','expiry','account'])
def test_delayed_plan_cannot_write_after_cancellation_or_lost_authority(world, tmp_path, fence):
    from app.modules.qa.executor import Executor, Execution
    from app.modules.qa.service import stop_run
    from app.modules.conversations.models import QASession
    ready(world, tmp_path)
    world[4].qa_routing_policy = 'foundation_v1'
    sid, _, response = create_question(world, question='ACOS 是什么？')
    rid = UUID(response.json()['assistant_message']['id'])
    class DelayedPlan(FakeModels):
        async def invoke(self, messages, *, max_output_tokens=None):
            async with self.factory() as db:
                if fence == 'stop':
                    await stop_run(db, rid)
                elif fence == 'account':
                    row = await db.get(QASession, UUID(sid))
                    from app.modules.accounts.models import Account
                    account = await db.get(Account, row.principal_id)
                    account.enabled = False
                    await db.commit()
                else:
                    row = await db.get(Message, rid)
                    row.lease_until = now() - timedelta(seconds=1)
                    await db.commit()
            return type('Response', (), {'content':json.dumps(concept(),ensure_ascii=False)})()
    model = DelayedPlan()
    run_async(execute(world, str(rid), model, lambda *args: []))
    with Session(world[2]) as db:
        row = db.get(Message, rid)
        assert row.planning_context == {} and row.result_context == {}
        assert not row.content and not row.source_references
        assert row.run_state != 'succeeded'
    assert model.generated == 0


def run_async(coroutine):
    return asyncio.run(coroutine, loop_factory=asyncio.SelectorEventLoop)


async def execute(world, rid, models, search):
    from sqlalchemy.ext.asyncio import create_async_engine, async_sessionmaker
    from app.modules.qa.executor import Executor, Execution
    engine = create_async_engine(world[4].database_url)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    models.settings = world[4]
    models.factory = factory
    try:
        executor = Executor(factory, world[4])
        claim = await executor.claim()
        assert claim and claim[0] == UUID(rid)
        await Execution(factory, world[4], claim[0], executor.owner, claim[1], models=models, search=search).run()
    finally:
        await engine.dispose()


def test_other_principal_cannot_link_private_continuation(world, tmp_path):
    from app.modules.conversations.models import QASession
    ready(world, tmp_path)
    world[4].qa_routing_policy = 'foundation_v1'
    sid, _, response = create_question(world, question='你好')
    rid = response.json()['assistant_message']['id']
    world[0].post(f'/api/v1/runs/{rid}/stop')
    other = world[0].post('/api/v1/sessions',json={}).json()['id']
    with Session(world[2]) as db, db.begin():
        db.get(QASession, UUID(sid)).principal_id = uuid4()
    response = world[0].post(f'/api/v1/sessions/{other}/questions',json={
        'request_id':str(uuid4()),'question':'德国站','clarification_of':rid})
    assert response.status_code == 404


def test_facts_snapshot_uses_current_scope_and_hides_configuration_secrets(world, tmp_path):
    from app.modules.qa.planning_context import request_facts
    ready(world, tmp_path)
    world[4].qa_routing_policy = 'foundation_v1'
    _, _, response = create_question(world,question='ACOS 是什么？')
    rid=UUID(response.json()['assistant_message']['id'])
    async def read():
        from sqlalchemy.ext.asyncio import create_async_engine, async_sessionmaker
        engine=create_async_engine(world[4].database_url)
        try:
            async with async_sessionmaker(engine)() as db:
                row=await db.get(Message,rid)
                return await request_facts(db,row,[],world[4])
        finally:
            await engine.dispose()
    facts=run_async(read())
    assert facts.original_question == 'ACOS 是什么？'
    selected=[s for s in facts.source_catalog.values() if s.kind=='selected_knowledge_base']
    assert [str(s.resource_id) for s in selected] == [world[3]]
    assert selected[0].text == ''
    assert 'SECRET' not in facts.model_dump_json() and 'api_key' not in facts.model_dump_json()


def test_unknown_suggestion_cannot_link_even_a_succeeded_answer(world, tmp_path):
    ready(world,tmp_path)
    world[4].qa_routing_policy='foundation_v1'
    sid,_,response=create_question(world,question='你好')
    rid=response.json()['assistant_message']['id']
    world[0].post(f'/api/v1/runs/{rid}/stop')
    suggestion=str(uuid4())
    with Session(world[2]) as db, db.begin():
        row=db.get(Message,UUID(rid))
        row.run_state='succeeded'
        row.result_context={'version':1,'related_questions_status':'ready', 'related_questions':[{'id':suggestion,'question':'ACOS 如何算？', 'evidence_keys':['e_fixture'], 'source_manifest_sha256':'a'*64}]}
        row.turn_context={'run_id':rid, 'state':'frozen', 'coverage':{'evidence_keys':['e_fixture'], 'evidence_review':{'source_manifest_sha256':'a'*64}}}
    body={'request_id':str(uuid4()),'question':'改过的问题','suggestion_of':{'run_id':rid,'suggestion_id':str(uuid4())}}
    assert world[0].post(f'/api/v1/sessions/{sid}/questions',json=body).json()['code']=='suggestion_not_available'
    body['suggestion_of']['suggestion_id']=suggestion
    accepted=world[0].post(f'/api/v1/sessions/{sid}/questions',json=body)
    assert accepted.status_code==202,accepted.text
    assert accepted.json()['user_message']['content']=='改过的问题'


def test_invalid_provider_plan_is_saved_privately_with_no_answer(world,tmp_path):
    ready(world,tmp_path)
    world[4].qa_routing_policy='foundation_v1'
    sid,_,response=create_question(world,question='ACOS 是什么？')
    rid=response.json()['assistant_message']['id']
    class Invalid(FakeModels):
        async def invoke(self,messages, *, max_output_tokens=None):
            return '{"version":1,"tasks":[]}'
    model=Invalid()
    run_async(execute(world,rid,model,lambda *args: []))
    current=world[0].get('/api/v1/runs/'+rid).json()
    assert current['error']['code']=='plan_invalid'
    assert current['result_context']=={} and current['content']==''
    with Session(world[2]) as db:
        saved=db.get(Message,UUID(rid)).planning_context
        assert saved['facts']['original_question']=='ACOS 是什么？'
        assert saved['revisions']==[]
        assert [c['purpose'] for c in saved['calls']]==['plan','repair']
        assert saved['error']=='plan_invalid'


def test_oversized_history_fails_facts_without_calling_provider(world,tmp_path):
    from app.modules.qa.executor import Executor,Execution
    from app.modules.conversations.models import Message
    ready(world,tmp_path)
    world[4].qa_routing_policy='foundation_v1'
    sid,_,response=create_question(world,question='ACOS 是什么？')
    rid=UUID(response.json()['assistant_message']['id'])
    async def check():
        from sqlalchemy.ext.asyncio import create_async_engine,async_sessionmaker
        from app.core.qa_errors import QAFailure
        engine=create_async_engine(world[4].database_url)
        factory=async_sessionmaker(engine,expire_on_commit=False)
        try:
            executor=Executor(factory,world[4])
            run_id,epoch=await executor.claim()
            execution=Execution(factory,world[4],run_id,executor.owner,epoch,models=FakeModels())
            with pytest.raises(QAFailure) as error:
                await execution.plan_request({'planning_history':[dict(user_id=str(uuid4()),answer_id=str(uuid4()),
                    question='x'*32769,answer='')]})
            assert error.value.code=='planning_facts_invalid'
        finally:
            await engine.dispose()
    run_async(check())
