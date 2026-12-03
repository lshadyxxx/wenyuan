"""Public recovery contract under real PostgreSQL row-lock contention."""
import asyncio
from concurrent.futures import ThreadPoolExecutor
from uuid import UUID, uuid4
from support.generations_postgres import world
from support.qa import ready, create_question, FakeModels
from app.modules.qa.executor import Execution, Executor


def finish(world, rid):
    async def scenario():
        from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
        engine = create_async_engine(world[4].database_url)
        try:
            factory = async_sessionmaker(engine, expire_on_commit=False)
            executor = Executor(factory, world[4]); claim = await executor.claim()
            if claim:
                await Execution(factory, world[4], claim[0], executor.owner, claim[1], models=FakeModels()).terminal('succeeded', {})
        finally:
            await engine.dispose()
    asyncio.run(scenario(), loop_factory=asyncio.SelectorEventLoop)


def test_concurrent_retry_same_id_reuses_and_distinct_id_cannot_duplicate(world, tmp_path):
    ready(world, tmp_path)
    sid, _, response = create_question(world); rid = response.json()['assistant_message']['id']
    world[0].post('/api/v1/runs/' + rid + '/stop')
    payload = {'request_id': str(uuid4())}
    with ThreadPoolExecutor(max_workers=2) as pool:
        responses = list(pool.map(lambda _: world[0].post('/api/v1/runs/' + rid + '/retry', json=payload), range(2)))
    assert [r.status_code for r in responses] == [202, 202]
    assert responses[0].json() == responses[1].json()
    next_id = responses[0].json()['assistant_message']['id']
    assert world[0].post('/api/v1/runs/' + rid + '/retry', json={'request_id': str(uuid4())}).status_code == 409
    assert create_question(world, sid=sid)[2].status_code == 409
    world[0].post('/api/v1/runs/' + next_id + '/stop')
    stale = world[0].post('/api/v1/runs/' + rid + '/retry', json={'request_id': str(uuid4())})
    assert stale.json()['code'] == 'retry_superseded'
    assert len(world[0].get(f'/api/v1/sessions/{sid}/messages').json()['items']) == 3


def test_stop_and_completion_compete_for_one_immutable_terminal(world, tmp_path):
    ready(world, tmp_path)
    for _ in range(5):
        _, _, response = create_question(world); rid = response.json()['assistant_message']['id']
        with ThreadPoolExecutor(max_workers=2) as pool:
            a = pool.submit(finish, world, rid)
            b = pool.submit(world[0].post, '/api/v1/runs/' + rid + '/stop')
            try:
                a.result()
            except Exception as error:
                from app.modules.qa.executor import LostLease
                if not isinstance(error, LostLease): raise
            stopped = b.result()
        saved = world[0].get('/api/v1/runs/' + rid).json()
        assert saved['run_state'] in ('cancelled', 'succeeded')
        assert stopped.json()['run_state'] == saved['run_state']
        assert world[0].post('/api/v1/runs/' + rid + '/stop').json() == saved
        events = world[0].get('/api/v1/runs/' + rid + '/events').text
        assert events.count('event: run_finished') == 1


def test_heartbeat_commit_during_evidence_snapshot_does_not_fail_answer(world, tmp_path):
    from sqlalchemy import select, update
    from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
    from app.modules.conversations.models import Message
    from app.modules.qa.service import now
    from datetime import timedelta

    _, _, _, search = ready(world, tmp_path)
    _, _, response = create_question(world)
    rid = UUID(response.json()['assistant_message']['id'])
    injected = []
    models = FakeModels()

    async def scenario():
        engine = create_async_engine(world[4].database_url)
        ordinary = async_sessionmaker(engine, expire_on_commit=False)

        class ConcurrentHeartbeatSession(AsyncSession):
            async def connection(self, **kwargs):
                connection = await super().connection(**kwargs)
                if kwargs.get('execution_options', {}).get('isolation_level') == 'REPEATABLE READ' and not injected:
                    # Hold the real PostgreSQL snapshot before another connection renews this lease.
                    await super().execute(select(Message.id).where(Message.id == rid))
                    async with ordinary() as other, other.begin():
                        await other.execute(update(Message).where(Message.id == rid).values(lease_until=now() + timedelta(seconds=60)))
                    injected.append(True)
                return connection

        try:
            factory = async_sessionmaker(engine, class_=ConcurrentHeartbeatSession, expire_on_commit=False)
            executor = Executor(factory, world[4])
            claim = await executor.claim()
            assert claim and claim[0] == rid
            await Execution(factory, world[4], rid, executor.owner, claim[1], models=models, search=search).run()
        finally:
            await engine.dispose()

    asyncio.run(scenario(), loop_factory=asyncio.SelectorEventLoop)
    result = world[0].get('/api/v1/runs/' + str(rid)).json()
    assert injected == [True]
    assert result['run_state'] == 'succeeded', result
    assert result['content'] == models.output
    assert models.generated == 1
    events = world[0].get('/api/v1/runs/' + str(rid) + '/events').text
    assert events.count('event: references') == 1
    assert events.count('event: run_finished') == 1
