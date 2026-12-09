"""Skill suggestion over HTTP: per-principal catalog, offer, and server-checked choice."""
import asyncio
import json
import os
from uuid import UUID, uuid4

from sqlalchemy.orm import Session

from app.modules.capabilities.models import CapabilityEntry, CapabilityGrant
from app.modules.conversations.models import Message, QASession
from qa_routing.planning_fixtures import concept
if os.environ.get('WENYUAN_TEST_POSTGRES') == '1':
    from support.generations_postgres import world
else:
    from support.indexing import world
from support.qa import FakeModels, create_question, ready

QUESTION = '评估 SOFA-M3 的翻单'
EXAMPLES = {'use': ['RO-3108 这张翻单帮我过一下终审'], 'skip': ['翻单终审一般看哪几个指标？']}


def run_async(coroutine):
    return asyncio.run(coroutine, loop_factory=asyncio.SelectorEventLoop)


async def execute(world, rid, models):
    from sqlalchemy.ext.asyncio import create_async_engine, async_sessionmaker
    from app.modules.qa.executor import Executor, Execution
    engine = create_async_engine(world[4].database_url)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    models.settings, models.factory = world[4], factory
    def no_search(*args):
        raise AssertionError('a Skill offer must not retrieve evidence')
    try:
        executor = Executor(factory, world[4])
        claim = await executor.claim()
        assert claim and claim[0] == UUID(rid)
        await Execution(factory, world[4], claim[0], executor.owner, claim[1], models=models, search=no_search).run()
    finally:
        await engine.dispose()


async def read_facts(world, rid):
    from sqlalchemy.ext.asyncio import create_async_engine, async_sessionmaker
    from app.modules.qa.planning_context import request_facts
    engine = create_async_engine(world[4].database_url)
    try:
        async with async_sessionmaker(engine)() as db:
            return await request_facts(db, await db.get(Message, UUID(rid)), [], world[4])
    finally:
        await engine.dispose()


def install_skills(world, sid):
    """One suggestible Skill plus three that must stay out of the catalog.

    The test principal is an administrator, who is granted every Skill; grant
    filtering itself is covered by capabilities.registry.granted.
    """
    ids = {name: uuid4() for name in ('reorder', 'disabled', 'no_examples', 'missing_tool')}
    with Session(world[2]) as db, db.begin():
        principal = db.get(QASession, UUID(sid)).principal_id
        def skill(key, name, *, enabled=True, examples=EXAMPLES, tools=()):
            manifest = {'display_name': name, 'domain': 'supply_chain', 'tools': list(tools), 'builtins': []}
            if examples:
                manifest['routing_examples'] = examples
            db.add(CapabilityEntry(id=ids[key], source='skill', name=key, description=name + '的说明',
                status='registered', enabled=enabled, access='read', manifest=manifest))
        skill('reorder', '翻单终审评估')
        skill('disabled', '已停用技能', enabled=False)
        skill('no_examples', '无示例技能', examples=None)
        skill('missing_tool', '缺工具技能', tools=['demo-hub.absent'])
        db.flush()
        for key in ('reorder', 'disabled', 'no_examples', 'missing_tool'):
            db.add(CapabilityGrant(account_id=principal, entry_id=ids[key], granted_by=principal))
    return ids


class SuggestingModel(FakeModels):
    async def invoke(self, messages, *, max_output_tokens=None):
        facts = json.loads(messages[1]['content'])['facts']
        assert list(facts['skill_catalog']) == ['skill_1'], facts['skill_catalog']
        proposal = concept()
        task = proposal['tasks'][0]
        task.update(action='recommend', domains=['procurement_supply'], target=QUESTION,
            standalone_question=QUESTION, input_refs=['msg_1'], constraints=[], skill_refs=['skill_1'],
            conditions=[dict(name='sku', value='SOFA-M3', raw_text='SOFA-M3', status='explicit',
                source_refs=[dict(ref_id='msg_1', quote='SOFA-M3')], applies_to=['t1'])])
        task['evidence'].update(basis='none', allowed_source_refs=[], freshness='live')
        return json.dumps(proposal, ensure_ascii=False)


def offered_run(world, tmp_path, monkeypatch=None):
    ready(world, tmp_path)
    world[4].qa_routing_policy = 'foundation_v1'
    sid = world[0].post('/api/v1/sessions', json={}).json()['id']
    ids = install_skills(world, sid)
    _, _, response = create_question(world, question=QUESTION, sid=sid)
    assert response.status_code == 202, response.text
    rid = response.json()['assistant_message']['id']
    run_async(execute(world, rid, SuggestingModel()))
    return sid, rid, ids


def test_unselected_business_question_is_offered_the_granted_skill(world, tmp_path):
    sid, rid, ids = offered_run(world, tmp_path)
    current = world[0].get('/api/v1/runs/' + rid).json()
    assert current['run_state'] == 'succeeded', current
    item = current['result_context']['task_results'][0]
    assert item['outcome'] == 'needs_skill_selection'
    assert item['skill_options'] == [{'entry_id': str(ids['reorder']), 'name': '翻单终审评估'}]
    assert item['suggested_question'] == QUESTION
    assert '能力尚未交付' not in current['content'] and '翻单终审评估' in current['content']
    with Session(world[2]) as db:
        snapshot = db.get(Message, UUID(rid)).planning_context
    assert list(snapshot['facts']['skill_catalog']) == ['skill_1']
    assert 'skill_catalog_sha256' in snapshot['facts']['config_fingerprints']
    assert 'skill_routing_examples_sha256' in snapshot['facts']['config_fingerprints']


def test_plain_choice_is_checked_against_the_stored_offer(world, tmp_path):
    sid, rid, _ = offered_run(world, tmp_path)
    url = f'/api/v1/sessions/{sid}/questions'
    def body(**changes):
        value = {'request_id': str(uuid4()), 'question': QUESTION,
            'skill_suggestion_of': {'run_id': rid, 'task_id': 't1', 'choice': 'plain'}}
        value.update(changes)
        return value
    for bad in (body(question='评估 SOFA-M3 的翻单，顺便改量'),
            body(skill_suggestion_of={'run_id': rid, 'task_id': 't2', 'choice': 'plain'}),
            body(skill_suggestion_of={'run_id': str(uuid4()), 'task_id': 't1', 'choice': 'plain'})):
        response = world[0].post(url, json=bad)
        assert response.status_code == 409 and response.json()['code'] == 'skill_suggestion_mismatch', response.text
    accepted = world[0].post(url, json=body())
    assert accepted.status_code == 202, accepted.text
    context = accepted.json()['assistant_message']['execution_context']
    assert context['skill_suggestion_of'] == {'run_id': rid, 'task_id': 't1', 'choice': 'plain'}
    facts = run_async(read_facts(world, accepted.json()['assistant_message']['id']))
    assert facts.skill_catalog == {}, 'declining the offer must not offer it again'


def test_offer_from_another_session_is_rejected(world, tmp_path):
    _, rid, _ = offered_run(world, tmp_path)
    other = world[0].post('/api/v1/sessions', json={}).json()['id']
    response = world[0].post(f'/api/v1/sessions/{other}/questions', json={'request_id': str(uuid4()),
        'question': QUESTION, 'skill_suggestion_of': {'run_id': rid, 'task_id': 't1', 'choice': 'plain'}})
    assert response.status_code == 409 and response.json()['code'] == 'skill_suggestion_mismatch'


def test_choice_and_skill_id_must_agree(world, tmp_path):
    ready(world, tmp_path)
    sid = world[0].post('/api/v1/sessions', json={}).json()['id']
    origin = {'run_id': str(uuid4()), 'task_id': 't1'}
    url = f'/api/v1/sessions/{sid}/questions'
    for body in ({'skill_suggestion_of': {**origin, 'choice': 'skill'}},
            {'skill_suggestion_of': {**origin, 'choice': 'plain'}, 'skill_id': str(uuid4())},
            {'skill_suggestion_of': {**origin, 'choice': 'plain'}, 'clarification_of': str(uuid4())},
            {'skill_suggestion_of': {**origin, 'choice': 'skill'}, 'skill_id': str(uuid4()), 'skill_selection': 'default'}):
        response = world[0].post(url, json={'request_id': str(uuid4()), 'question': QUESTION, **body})
        assert response.status_code == 422, response.text


class DependentOfferModel(SuggestingModel):
    """The real planner made the offered task depend on an answered task."""
    async def invoke(self, messages, *, max_output_tokens=None):
        offered = json.loads(await super().invoke(messages, max_output_tokens=max_output_tokens))['tasks'][0]
        greeting = concept()['tasks'][0]
        greeting.update(task_id='t1', action='converse', domains=['other'], target='回应问候',
            standalone_question='你好', constraints=[], input_refs=[], conditions=[])
        greeting['evidence'].update(basis='none', allowed_source_refs=[], freshness='unspecified')
        offered.update(task_id='t2', depends_on=['t1'])
        offered['conditions'][0]['applies_to'] = ['t2']
        return json.dumps(dict(version=1, tasks=[greeting, offered]), ensure_ascii=False)


def test_offer_survives_a_dependency_on_an_answered_task(world, tmp_path):
    ready(world, tmp_path)
    world[4].qa_routing_policy = 'foundation_v1'
    sid = world[0].post('/api/v1/sessions', json={}).json()['id']
    ids = install_skills(world, sid)
    _, _, response = create_question(world, question='你好，' + QUESTION, sid=sid)
    rid = response.json()['assistant_message']['id']
    run_async(execute(world, rid, DependentOfferModel()))
    current = world[0].get('/api/v1/runs/' + rid).json()
    assert current['run_state'] == 'succeeded', current
    offer = next(item for item in current['result_context']['task_results'] if item['task_id'] == 't2')
    assert offer['outcome'] == 'needs_skill_selection'
    assert offer['skill_options'] == [{'entry_id': str(ids['reorder']), 'name': '翻单终审评估'}]
    assert '依赖任务结果尚未获准作为下游输入。' not in offer['limitations']
