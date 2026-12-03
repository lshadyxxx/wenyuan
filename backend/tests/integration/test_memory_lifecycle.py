"""Revocation barriers, cleanup, archive and recall failure boundaries."""
import asyncio
import json
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.modules.accounts.models import Account
from app.modules.conversations.models import Message, QASession
from app.modules.memory import policy, repository
from app.modules.memory import service as memory_service
from app.modules.memory.compiler import compile_packet
from app.modules.memory.jobs import (
    MemoryDispatcher, claim_job, process_memory_job, recover_memory_jobs,
)
from app.modules.memory.models import (
    MemoryCleanupComponent, MemoryConflict, MemoryDeletion, MemoryItem, MemoryJob,
    MemoryOutbox, MemoryProjection, MemoryRevision, MemoryRevisionSupport, MemorySource,
    MemorySubject, MemoryTopic, MemoryTombstone, MemoryUseManifest,
)
from app.modules.memory.repository import eligible_items, history_revisions
from support.generations_postgres import world  # noqa: F401
from support.memory import (
    ask, capture_job, cleanup_job, configure_qa, create_member, create_run, create_topic,
    direct_apply, enable_memory, extraction, new_session, op, run_async,
)


def _admin_id(engine):
    with Session(engine) as db:
        return db.scalar(select(Account.id).where(Account.username == 'testadmin'))


def _compile(world, owner_id, run_id, question, topic_id=None, unresolved=False):  # noqa: F811
    async def go():
        async with world[0].app.state.session_factory() as db:
            topic = await db.get(MemoryTopic, topic_id) if topic_id else None
            packet = await compile_packet(db, world[4], owner_id=owner_id, run_id=run_id,
                                          question=question, topic=topic,
                                          topic_unresolved=unresolved)
            await db.commit()
            return packet
    return run_async(go())


def _manifest(world, manifest_id):
    async def go():
        async with world[0].app.state.session_factory() as db:
            row = await db.get(MemoryUseManifest, manifest_id)
            await db.refresh(row)
            return dict(id=row.id, status=row.status, notice=row.notice,
                        admission_epoch=row.admission_epoch, packet_epoch=row.packet_epoch)
    return run_async(go())


def _admit(world, owner_id, manifest_id):
    async def go():
        async with world[0].app.state.session_factory() as db:
            return await memory_service.admit_send(db, owner_id, manifest_id)
    return run_async(go())


def _complete(world, owner_id, manifest_id, delivered, epoch):
    async def go():
        async with world[0].app.state.session_factory() as db:
            return await memory_service.complete_send(db, owner_id, manifest_id,
                delivered=delivered, epoch=epoch)
    return run_async(go())


def _epoch(world, owner_id):
    async def go():
        async with world[0].app.state.session_factory() as db:
            return await db.scalar(select(MemorySubject.revocation_epoch).where(
                MemorySubject.owner_id == owner_id))
    return run_async(go())


def test_multi_connection_barrier_rejects_revoked_packet(world):  # noqa: F811
    client, _, engine, _, settings = world
    configure_qa(settings)
    enable_memory(client)
    owner_id = _admin_id(engine)
    direct_apply(engine, settings, owner_id, '我叫林舟', [op(value='林舟', quote='我叫林舟')])
    _, run_id = create_run(engine, owner_id, question='我叫什么？')
    packet = _compile(world, owner_id, run_id, '我叫什么？')
    assert packet.manifest_id is not None

    async def barrier():
        async with client.app.state.session_factory() as first, client.app.state.session_factory() as second:
            subject = await first.scalar(select(MemorySubject).where(
                MemorySubject.owner_id == owner_id).with_for_update())
            subject.enabled = False
            subject.consent_generation += 1
            subject.revocation_epoch += 1
            task = asyncio.create_task(memory_service.admit_send(second, owner_id,
                                                                 packet.manifest_id))
            await asyncio.sleep(0.3)
            assert not task.done(), 'admission must wait for the revocation lock'
            await first.commit()
            return await asyncio.wait_for(task, 5)
    result = run_async(barrier())
    assert result['status'] == 'rejected'
    assert result['reason'] == 'revoked_before_admission'
    state = _manifest(world, packet.manifest_id)
    assert state['status'] == 'rejected' and '撤销' in (state['notice'] or '')
    assert _compile(world, owner_id, run_id, '我叫什么？').status == 'disabled'


def test_admitted_stream_may_finish_but_permit_is_not_reused(world):  # noqa: F811
    client, _, engine, _, settings = world
    configure_qa(settings)
    enable_memory(client)
    owner_id = _admin_id(engine)
    direct_apply(engine, settings, owner_id, '我叫林舟', [op(value='林舟', quote='我叫林舟')])
    _, run_id = create_run(engine, owner_id, question='我叫什么？')
    packet = _compile(world, owner_id, run_id, '我叫什么？')
    admitted = _admit(world, owner_id, packet.manifest_id)
    assert admitted['status'] == 'admitted'
    enable_memory(client, enabled=False)
    epoch = _epoch(world, owner_id)
    refused = _admit(world, owner_id, packet.manifest_id)
    assert refused == {'status': 'rejected', 'reason': 'revoked_after_admission'}
    completed = _complete(world, owner_id, packet.manifest_id, True, epoch)
    assert completed['status'] == 'completed'
    assert '冻结上下文' in completed['notice']
    view = client.get(f'/api/v1/runs/{run_id}/memory').json()
    assert view['status'] == 'completed'
    assert view['provided'][0]['delivery'] == 'provided'
    assert '冻结上下文' in (view['notice'] or '')

    enable_memory(client)
    _, unstarted_run = create_run(engine, owner_id, question='我叫什么？')
    unstarted = _compile(world, owner_id, unstarted_run, '我叫什么？')
    assert unstarted.manifest_id is not None
    view = client.get(f'/api/v1/runs/{unstarted_run}/memory').json()
    assert view['status'] == 'not_sent'
    assert view['not_provided_count'] == 1
    assert view['provided'] == []


def test_lease_takeover_and_revocation_during_capture(world):  # noqa: F811
    client, _, engine, _, settings = world
    configure_qa(settings)
    enable_memory(client)
    owner_id = _admin_id(engine)
    import app.modules.memory.jobs as jobs_module
    original = jobs_module.extract_operations

    def fake_extract(settings, *, text, topics, current_topic, candidates, explicit):
        if '常驻地' in text:
            return extraction(op(attribute='profile.location', value='杭州',
                                 quote='我的常驻地是杭州'))
        if '技能' in text:
            return extraction(op(attribute='profile.skill', value={'values': ['写作']},
                                 quote='我的技能是写作'))
        return extraction(op(value='林舟', quote='我的姓名是林舟'))
    jobs_module.extract_operations = fake_extract
    try:
        sid, response = ask(client, '请记住：我的姓名是林舟')
        job_id = capture_job(engine)
        first = claim_job(engine, settings, job_id)
        assert first and first['epoch'] == 1
        with Session(engine) as db, db.begin():
            job = db.get(MemoryJob, job_id)
            job.lease_until = datetime.now(UTC) - timedelta(seconds=1)
        second = claim_job(engine, settings, job_id)
        assert second and second['epoch'] == 2
        # The stale worker no longer owns the lease and cannot apply.
        jobs_module._finish_capture(engine, settings, first,
            [op(value='林舟', quote='我的姓名是林舟')], '请记住：我的姓名是林舟')
        with Session(engine) as db:
            assert db.scalar(select(func.count()).select_from(MemoryItem)) == 0
        with Session(engine) as db, db.begin():
            db.get(MemoryJob, job_id).lease_until = datetime.now(UTC) - timedelta(seconds=1)
        jobs_module._finish_capture(engine, settings, second,
            [op(value='林舟', quote='我的姓名是林舟')], '请记住：我的姓名是林舟')
        with Session(engine) as db:
            assert db.scalar(select(func.count()).select_from(MemoryItem)) == 1

        # Disabling while a job is running cancels it; a later normal job proceeds.
        sid2, second_response = ask(client, '请记住：我的常驻地是杭州')
        job2 = capture_job(engine)
        claimed = claim_job(engine, settings, job2)
        assert claimed is not None
        enable_memory(client, enabled=False)
        jobs_module._finish_capture(engine, settings, claimed,
            [op(attribute='profile.location', value='杭州', quote='我的常驻地是杭州')],
            '请记住：我的常驻地是杭州')
        with Session(engine) as db:
            assert db.get(MemoryJob, job2).status == 'cancelled'
            assert db.scalar(select(func.count()).select_from(MemoryItem)) == 1
        enable_memory(client)
        sid3, third = ask(client, '请记住：我的常驻地是杭州')
        process_memory_job(settings, capture_job(engine))
        with Session(engine) as db:
            assert db.scalar(select(func.count()).select_from(MemoryItem)) == 2

        # Deleting the source session revokes the queued capture before apply.
        sid4, fourth = ask(client, '请记住：我的技能是写作')
        deleted = client.delete(f'/api/v1/sessions/{sid4}')
        assert deleted.status_code in (200, 204), deleted.text
        process_memory_job(settings, capture_job(engine))
        with Session(engine) as db:
            assert db.scalar(select(func.count()).select_from(MemoryItem)) == 2
            source = db.scalar(select(MemorySource).order_by(MemorySource.created_at.desc()))
            assert source.status == 'revoked'
    finally:
        jobs_module.extract_operations = original


def test_source_revocation_keeps_independent_support_only(world):  # noqa: F811
    client, _, engine, _, settings = world
    configure_qa(settings)
    enable_memory(client)
    owner_id = _admin_id(engine)
    first = direct_apply(engine, settings, owner_id, '我叫林舟', [op(value='林舟', quote='我叫林舟')])
    second = direct_apply(engine, settings, owner_id, '我叫林舟', [op(value='林舟', quote='我叫林舟')])
    with Session(engine) as db:
        item = db.scalar(select(MemoryItem))
        session_one = db.scalar(select(Message.session_id).where(Message.id == first[1]))
        session_two = db.scalar(select(Message.session_id).where(Message.id == second[1]))
        assert db.scalar(select(func.count()).select_from(MemoryRevisionSupport)) == 2

    async def revoke(sid):
        async with client.app.state.session_factory() as db:
            result = await memory_service.revoke_session_sources(db, sid)
            await db.commit()
            return result
    run_async(revoke(session_one))

    async def rows():
        async with client.app.state.session_factory() as db:
            return await eligible_items(db, owner_id, topic_ids=None)
    current = run_async(rows())
    assert len(current) == 1 and current[0]['source_count'] == 1
    with Session(engine) as db:
        item = db.scalar(select(MemoryItem))
        assert item.invalidated_at is None

    run_async(revoke(session_two))
    assert run_async(rows()) == []
    with Session(engine) as db:
        item = db.scalar(select(MemoryItem))
        assert item.invalidated_at is not None
        assert item.invalidation_reason == 'source_revoked'


def test_cleanup_component_failure_deadline_and_overdue(world):  # noqa: F811
    client, _, engine, _, settings = world
    configure_qa(settings)
    enable_memory(client)
    owner_id = _admin_id(engine)
    import app.modules.memory.jobs as jobs_module
    original = jobs_module.cleanup_component
    try:
        direct_apply(engine, settings, owner_id, '我叫林舟', [op(value='林舟', quote='我叫林舟')])
        item = client.get('/api/v1/memory/items?status=active').json()['items'][0]
        deletion = client.delete(f"/api/v1/memory/items/{item['id']}?expected_version="
                                 f"{item['version']}").json()
        with Session(engine) as db:
            original_deadline = db.get(MemoryDeletion, UUID(deletion['id'])).deadline_at
        settings.memory_cleanup_max_attempts = 1

        def flaky(session, row, component):
            if component == 'support_quotes':
                raise RuntimeError('simulated component failure')
            return original(session, row, component)
        jobs_module.cleanup_component = flaky
        process_memory_job(settings, cleanup_job(engine, UUID(deletion['id'])))
        final = client.get('/api/v1/memory/deletions/' + deletion['id']).json()
        assert final['status'] == 'failed'
        assert final['error_code'] == 'cleanup_failed'
        components = {row['component']: row for row in final['components']}
        assert components['revision_text']['status'] == 'completed'
        assert components['support_quotes']['status'] == 'failed'
        assert components['support_quotes']['attempts'] == 1
        with Session(engine) as db:
            row = db.get(MemoryDeletion, UUID(deletion['id']))
            assert row.deadline_at == original_deadline
            assert db.scalar(select(MemoryRevision)).redacted is True
            assert db.get(MemoryItem, UUID(item['id'])).current_revision_id is None
        assert final['overdue'] is False
        with Session(engine) as db, db.begin():
            db.get(MemoryDeletion, UUID(deletion['id'])).deadline_at = (
                datetime.now(UTC) - timedelta(hours=1))
        assert client.get('/api/v1/memory/deletions/' + deletion['id']).json()['overdue'] is True
    finally:
        jobs_module.cleanup_component = original


def test_cleanup_crash_recovery_and_lease_fencing(world):  # noqa: F811
    client, _, engine, _, settings = world
    configure_qa(settings)
    enable_memory(client)
    owner_id = _admin_id(engine)
    direct_apply(engine, settings, owner_id, '我叫林舟', [op(value='林舟', quote='我叫林舟')])
    item = client.get('/api/v1/memory/items?status=active').json()['items'][0]
    deletion = client.delete(f"/api/v1/memory/items/{item['id']}?expected_version="
                             f"{item['version']}").json()
    job_id = cleanup_job(engine, UUID(deletion['id']))
    claimed = claim_job(engine, settings, job_id)
    assert claimed and claimed['kind'] == 'cleanup'
    # Simulate a crashed worker whose lease expires; recovery re-queues it.
    with Session(engine) as db, db.begin():
        db.get(MemoryJob, job_id).lease_until = datetime.now(UTC) - timedelta(seconds=1)
    recover_memory_jobs(engine, settings, datetime.now(UTC))
    with Session(engine) as db:
        job = db.get(MemoryJob, job_id)
        assert job.status == 'queued' and job.lease_epoch > claimed['epoch']
        assert db.scalar(select(MemoryOutbox).where(
            MemoryOutbox.job_id == job_id).order_by(MemoryOutbox.dispatch_no.desc())).published_at is None
    process_memory_job(settings, job_id)
    final = client.get('/api/v1/memory/deletions/' + deletion['id']).json()
    assert final['status'] == 'completed'
    assert all(row['status'] == 'completed' for row in final['components'])


def test_dispatcher_publishes_and_recovers_broker_failure(world):  # noqa: F811
    client, _, engine, _, settings = world
    configure_qa(settings)
    enable_memory(client)
    owner_id = _admin_id(engine)
    import app.modules.memory.jobs as jobs_module
    original = jobs_module.extract_operations
    jobs_module.extract_operations = lambda settings, **kwargs: extraction(
        op(value='林舟', quote='我的姓名是林舟'))
    try:
        ask(client, '请记住：我的姓名是林舟')
        class Publisher:
            def __init__(self):
                self.fail = True
                self.calls = []
            def publish(self, name, step_id, delivery_id):
                self.calls.append((name, step_id, delivery_id))
                if self.fail:
                    raise RuntimeError('broker down')
        publisher = Publisher()
        dispatcher = MemoryDispatcher(settings, publisher)
        try:
            assert dispatcher.tick() == 0
            with Session(engine) as db:
                event = db.scalar(select(MemoryOutbox))
                assert event.last_error_code == 'broker_unavailable'
                event.available_at = datetime.now(UTC) - timedelta(seconds=1)
                db.commit()
            publisher.fail = False
            settings.memory_job_poll_seconds = 0.01
            assert dispatcher.tick() == 1
            assert publisher.calls[-1][0] == 'wenyuan.memory_job'
            with Session(engine) as db:
                event = db.scalar(select(MemoryOutbox))
                assert event.published_at is not None and event.last_error_code is None
            # A duplicate outbox delivery may be published again after crash/retry
            # but the worker's claim remains idempotent.
            process_memory_job(settings, UUID(publisher.calls[-1][1]))
            process_memory_job(settings, UUID(publisher.calls[-1][1]))
            with Session(engine) as db:
                assert db.scalar(select(func.count()).select_from(MemoryRevision)) == 1
        finally:
            dispatcher.close()
    finally:
        jobs_module.extract_operations = original
