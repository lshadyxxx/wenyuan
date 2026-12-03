"""Real PG serializes requests, fences leases and freezes a repeatable snapshot."""
import asyncio
from concurrent.futures import ThreadPoolExecutor
from uuid import UUID, uuid4
from sqlalchemy import select
from sqlalchemy.orm import Session
from app.modules.conversations.models import Message
from app.modules.qa.executor import Executor, Execution
from support.generations_postgres import world
from support.chat35_migration_baseline import migration_baseline
from support.qa import ready, create_question, FakeModels


def test_identical_request_race_creates_one_run(world, tmp_path):
    ready(world, tmp_path)
    client = world[0]
    sid = client.post('/api/v1/sessions', json={}).json()['id']
    payload = {'request_id': str(uuid4()), 'question': '退货规则？', 'knowledge_base_ids': [world[3]]}
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda _: client.post(f'/api/v1/sessions/{sid}/questions', json=payload), range(2)))
    assert [r.status_code for r in results] == [202, 202]
    assert results[0].json() == results[1].json()
    with Session(world[2]) as db:
        assert len(db.scalars(select(Message)).all()) == 2


def test_distinct_requests_race_has_one_active_answer(world, tmp_path):
    ready(world, tmp_path); client = world[0]
    sid = client.post('/api/v1/sessions', json={}).json()['id']
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda _: create_question(world, sid=sid)[2], range(2)))
    assert sorted(r.status_code for r in results) == [202, 409]


def test_two_executors_claim_once_and_freeze_is_repeatable_read(world, tmp_path):
    _, chunk, _, search = ready(world, tmp_path)
    _, _, response = create_question(world); rid = UUID(response.json()['assistant_message']['id'])
    client = world[0]
    async def check():
        from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
        engine = create_async_engine(world[4].database_url)
        factory = async_sessionmaker(engine, expire_on_commit=False)
        try:
            a, b = Executor(factory, world[4]), Executor(factory, world[4])
            claims = await asyncio.gather(a.claim(), b.claim())
            assert len([c for c in claims if c]) == 1
            index = 0 if claims[0] else 1; owner = (a, b)[index].owner
            run_id, epoch = claims[index]
            execution = Execution(factory, world[4], run_id, owner, epoch, models=FakeModels(), search=search)
            await execution.run()
        finally:
            await engine.dispose()
    asyncio.run(check(), loop_factory=asyncio.SelectorEventLoop)
    result = client.get('/api/v1/runs/' + str(rid)).json()
    assert result['run_state'] == 'succeeded', result
    assert result['knowledge_references'][0]['revision_id'] == chunk['revision_id']


def test_incremental_migration_keeps_existing_chunks_and_disables(migration_baseline):
    old = migration_baseline('0008_chunk_indexes', enabled=False, confirmed=True)
    old.upgrade_preserving_records()
    with old.client() as client:
        response = client.get('/api/v1/chunks/' + str(old.ids['child']))
        assert response.status_code == 200, response.text
        current = response.json()
        assert current['content'] == '退货规则：商品签收后七天内可申请退货。'
        assert current['revision_id'] == current['confirmed_revision_id'] == str(old.ids['child_revision'])
        assert not current['enabled'] and not current['searchable']
        assert client.post('/api/v1/sessions', json={}).status_code == 201
