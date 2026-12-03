"""PM-F01..PM-F06 second-review regressions.

These tests exercise the production HTTP authentication gate, the real
PostgreSQL lock order, the durable one-shot dispatch state, deletion barriers,
source-context validation, excerpt expansion and legacy identity lookup.  The
first run of this file against HEAD c384f82 is preserved as pre-fix evidence.
"""
import asyncio
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace as NS
from uuid import UUID, uuid4

import pytest
from sqlalchemy import select, text
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from app.modules.accounts.models import Account
from app.modules.conversations.models import Message
from app.modules.memory import policy
from app.modules.memory import service as memory_service
from app.modules.memory.capture import apply_extraction
from app.modules.memory.compiler import compile_packet
from app.modules.memory.models import (
    MemoryItem, MemoryJob, MemoryRevision, MemoryRevisionSupport, MemorySource,
    MemorySubject, MemoryTombstone, MemoryTopic, MemoryUseManifest,
)
from app.modules.qa.executor import Execution
from support.generations_postgres import world  # noqa: F401
from support.memory import (
    ask, capture_job, configure_qa, create_run, create_topic, direct_apply,
    enable_memory, extraction, new_session, op, run_async,
)


def _admin_id(engine):
    with Session(engine) as db:
        return db.scalar(select(Account.id).where(Account.username == 'testadmin'))


def _compile(world, owner_id, run_id, question, topic_id=None):  # noqa: F811
    async def go():
        async with world[0].app.state.session_factory() as db:
            topic = await db.get(MemoryTopic, topic_id) if topic_id else None
            packet = await compile_packet(db, world[4], owner_id=owner_id, run_id=run_id,
                                          question=question, topic=topic)
            await db.commit()
            return packet
    return run_async(go())


def _manifest(world, owner_id, question='继续这个项目', topic_id=None):
    _, run_id = create_run(world[2], owner_id, topic_id=topic_id, question=question)
    packet = _compile(world, owner_id, run_id, question, topic_id)
    assert packet.manifest_id is not None, packet
    return packet


def _item(client, attribute_key):
    rows = client.get('/api/v1/memory/items?status=active').json()['items']
    return next(row for row in rows if row['attribute_key'] == attribute_key)


def _delete_item(client, row):
    response = client.delete(f"/api/v1/memory/items/{row['id']}?expected_version={row['version']}")
    assert response.status_code == 200, response.text
    return response.json()


def _start_gate(release, events, label='transport_started'):
    async def start():
        events.append(label)
        while not release.is_set():
            await asyncio.sleep(0.01)

        async def pieces():
            yield 'synthetic-first'
            yield 'synthetic-second'
        return pieces().__aiter__(), 'synthetic-first', False
    return start


# ---------------------------------------------------------------------------
# PM-F01: the real mutable-HTTP Account gate and dispatch must share one order.
# ---------------------------------------------------------------------------


def _pause_second_authenticate(monkeypatch):
    """Pause the real HTTP auth dependency after it locks Account.

    ``require_account`` authenticates once, locks Account for a mutable
    request, then authenticates again.  Pausing on that second call gives the
    test a deterministic window in which the HTTP request holds the Account
    gate but has not yet reached the memory service.
    """
    from app.modules.accounts import service as accounts_service
    original = accounts_service.authenticate
    locked, release = threading.Event(), threading.Event()
    calls = {'count': 0}

    async def paused(db, token):
        result = await original(db, token)
        calls['count'] += 1
        if calls['count'] == 2:
            locked.set()
            while not release.is_set():
                await asyncio.sleep(0.01)
        return result

    monkeypatch.setattr(accounts_service, 'authenticate', paused)
    return locked, release


def test_http_disable_does_not_deadlock_with_dispatch(world, monkeypatch):  # noqa: F811
    client, _, engine, _, settings = world
    configure_qa(settings)
    current = enable_memory(client)
    owner_id = _admin_id(engine)
    direct_apply(engine, settings, owner_id, '我叫林舟', [op(value='林舟', quote='我叫林舟')])
    packet = _manifest(world, owner_id, '我叫什么？')
    factory = client.app.state.session_factory
    transport_started = []

    async def start():
        from support.memory_transport import simulate_memory_body_send
        await simulate_memory_body_send([])
        transport_started.append(True)
        async def pieces():
            yield 'first'
        return pieces().__aiter__(), 'first', False

    def dispatch():
        async def go():
            async with factory() as db:
                return await memory_service.dispatch_send(db, owner_id, packet.manifest_id, start)
        return run_async(go())

    locked, release_auth = _pause_second_authenticate(monkeypatch)
    with ThreadPoolExecutor(max_workers=2) as pool:
        patch_future = pool.submit(lambda: client.patch('/api/v1/memory/settings', json={
            'enabled': False, 'expected_generation': current['consent_generation']}))
        assert locked.wait(10), 'HTTP request never locked Account'
        dispatch_future = pool.submit(dispatch)
        time.sleep(0.5)
        release_auth.set()
        response = patch_future.result(20)
        dispatch_result = dispatch_future.result(20)
    assert response.status_code == 200, response.text
    assert response.json()['enabled'] is False
    assert dispatch_result['status'] == 'rejected', dispatch_result
    assert dispatch_result['reason'] in ('revoked_before_dispatch', 'send_lock_timeout'), dispatch_result
    assert transport_started == [], 'revoked dispatch must not call the transport'


def test_delete_chat_http_does_not_deadlock_with_dispatch(world, monkeypatch):  # noqa: F811
    client, _, engine, _, settings = world
    configure_qa(settings)
    enable_memory(client)
    owner_id = _admin_id(engine)
    direct_apply(engine, settings, owner_id, '我叫林舟', [op(value='林舟', quote='我叫林舟')])
    sid = new_session(client)
    # The packet must actually depend on a source owned by the chat being
    # deleted; otherwise revocation is a no-op and dispatch is legitimate.
    direct_apply(engine, settings, owner_id, '我的常驻地是杭州', [
        op(attribute='profile.location', value='杭州', quote='我的常驻地是杭州')],
        session_id=UUID(sid))
    packet = _manifest(world, owner_id, '我的常驻地是哪里？')
    factory = client.app.state.session_factory
    transport_started = []

    async def start():
        from support.memory_transport import simulate_memory_body_send
        await simulate_memory_body_send([])
        transport_started.append(True)
        async def pieces():
            yield 'first'
        return pieces().__aiter__(), 'first', False

    def dispatch():
        async def go():
            async with factory() as db:
                return await memory_service.dispatch_send(db, owner_id, packet.manifest_id, start)
        return run_async(go())

    locked, release_auth = _pause_second_authenticate(monkeypatch)
    with ThreadPoolExecutor(max_workers=2) as pool:
        delete_future = pool.submit(lambda: client.delete('/api/v1/sessions/' + sid))
        assert locked.wait(10), 'HTTP request never locked Account'
        dispatch_future = pool.submit(dispatch)
        time.sleep(0.5)
        release_auth.set()
        response = delete_future.result(20)
        dispatch_result = dispatch_future.result(20)
    assert response.status_code == 204, response.text
    assert dispatch_result['status'] == 'rejected', dispatch_result
    assert transport_started == [], 'revoked dispatch must not call the transport'
    with Session(engine) as db:
        source = db.scalar(select(MemorySource).where(MemorySource.owner_id == owner_id,
            MemorySource.status == 'revoked'))
        assert source is not None


def test_delete_item_http_does_not_deadlock_with_dispatch(world, monkeypatch):  # noqa: F811
    client, _, engine, _, settings = world
    configure_qa(settings)
    enable_memory(client)
    owner_id = _admin_id(engine)
    direct_apply(engine, settings, owner_id, '我的常驻地是杭州', [
        op(attribute='profile.location', value='杭州', quote='我的常驻地是杭州')])
    item = _item(client, 'profile.location')
    packet = _manifest(world, owner_id, '我的常驻地是哪里？')
    factory = client.app.state.session_factory
    transport_started = []

    async def start():
        from support.memory_transport import simulate_memory_body_send
        await simulate_memory_body_send([])
        transport_started.append(True)
        async def pieces():
            yield 'first'
        return pieces().__aiter__(), 'first', False

    def dispatch():
        async def go():
            async with factory() as db:
                return await memory_service.dispatch_send(db, owner_id, packet.manifest_id, start)
        return run_async(go())

    locked, release_auth = _pause_second_authenticate(monkeypatch)
    with ThreadPoolExecutor(max_workers=2) as pool:
        delete_future = pool.submit(lambda: client.delete(
            f"/api/v1/memory/items/{item['id']}?expected_version={item['version']}"))
        assert locked.wait(10), 'HTTP request never locked Account'
        dispatch_future = pool.submit(dispatch)
        time.sleep(0.5)
        release_auth.set()
        response = delete_future.result(20)
        dispatch_result = dispatch_future.result(20)
    assert response.status_code == 200, response.text
    assert dispatch_result['status'] == 'rejected', dispatch_result
    assert dispatch_result['reason'] in ('revoked_before_dispatch', 'send_lock_timeout'), dispatch_result
    assert transport_started == [], 'deleted item must not reach the transport'


def test_account_disable_blocks_dispatch_before_transport(world):  # noqa: F811
    client, _, engine, _, settings = world
    configure_qa(settings)
    enable_memory(client)
    owner_id = _admin_id(engine)
    direct_apply(engine, settings, owner_id, '我叫林舟', [op(value='林舟', quote='我叫林舟')])
    packet = _manifest(world, owner_id, '我叫什么？')
    factory = client.app.state.session_factory
    calls = []
    with Session(engine) as db, db.begin():
        account = db.get(Account, owner_id)
        account.enabled = False
    async def go():
        async def start():
            from support.memory_transport import simulate_memory_body_send
            await simulate_memory_body_send([])
            calls.append('transport_started')
            async def pieces():
                yield 'first'
            return pieces().__aiter__(), 'first', False
        async with factory() as db:
            return await memory_service.dispatch_send(db, owner_id, packet.manifest_id, start)
    result = run_async(go())
    assert result['status'] == 'rejected', result
    assert result['reason'] == 'revoked_before_dispatch', result
    assert calls == [], calls


def test_disable_locks_jobs_before_subject(world):  # noqa: F811
    """A worker holding a Job lock must not be able to wait behind Subject."""
    client, _, engine, _, settings = world
    configure_qa(settings)
    current = enable_memory(client)
    owner_id = _admin_id(engine)
    ask(client, '请记住：我的姓名是林舟')
    job_id = capture_job(engine)
    assert job_id is not None
    factory = client.app.state.session_factory
    release = threading.Event()
    checked = {}

    async def _patch_in_factory(factory, owner_id, enabled, generation):
        async with factory() as db:
            return await memory_service.patch_settings(db, owner_id, enabled, generation)

    def patch():
        return run_async(_patch_in_factory(factory, owner_id, False, current['consent_generation']))

    with Session(engine) as blocked:
        assert blocked.scalar(select(MemoryJob).where(MemoryJob.id == job_id).with_for_update()) is not None
        with ThreadPoolExecutor(max_workers=1) as pool:
            future = pool.submit(patch)
            try:
                time.sleep(0.6)
                with Session(engine) as probe:
                    try:
                        probe.execute(text(
                            'SELECT owner_id FROM memory_subjects WHERE owner_id = :owner '
                            'FOR UPDATE NOWAIT'), {'owner': owner_id})
                        checked['subject_locked_by_patch'] = False
                    except OperationalError:
                        checked['subject_locked_by_patch'] = True
            finally:
                blocked.commit()
                release.set()
            result = future.result(15)
    assert checked['subject_locked_by_patch'] is False, (
        'patch_settings held the Subject lock while waiting for the Job lock')
    assert result['enabled'] is False, result


# ---------------------------------------------------------------------------
# PM-F02: dispatch state is durable and one-shot across cancellation/crash.
# ---------------------------------------------------------------------------


def test_cancelled_dispatch_marks_unknown_and_cannot_be_reused(world):  # noqa: F811
    client, _, engine, _, settings = world
    configure_qa(settings)
    enable_memory(client)
    owner_id = _admin_id(engine)
    direct_apply(engine, settings, owner_id, '我叫林舟', [op(value='林舟', quote='我叫林舟')])
    packet = _manifest(world, owner_id, '我叫什么？')
    factory = client.app.state.session_factory
    started = asyncio.Event()
    calls = []

    async def go():
        async def start():
            calls.append('transport_started')
            started.set()
            await asyncio.Event().wait()

        async def dispatch():
            async with factory() as db:
                return await memory_service.dispatch_send(db, owner_id, packet.manifest_id, start)

        task = asyncio.create_task(dispatch())
        await asyncio.wait_for(started.wait(), 5)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        async with factory() as db:
            row = await db.get(MemoryUseManifest, packet.manifest_id)
            status = row.status
            async def retry():
                calls.append('second_transport_started')
                return None, 'second', False
            second = await memory_service.dispatch_send(
                db, owner_id, packet.manifest_id, retry)
        return status, second
    status, second = run_async(go())
    assert status == 'unknown', status
    assert second['status'] == 'rejected', second
    assert second['reason'] in ('already_admitted', 'not_compiled'), second
    assert calls == ['transport_started'], calls


def test_executor_cancel_finalizes_unknown_not_not_sent(world):  # noqa: F811
    client, _, engine, _, settings = world
    configure_qa(settings)
    enable_memory(client)
    owner_id = _admin_id(engine)
    direct_apply(engine, settings, owner_id, '我叫林舟', [op(value='林舟', quote='我叫林舟')])
    packet = _manifest(world, owner_id, '我叫什么？')
    factory = client.app.state.session_factory
    started = asyncio.Event()
    calls = []

    class Models:
        async def stream(self, *args, **kwargs):
            calls.append('request_started')
            started.set()
            await asyncio.Event().wait()
            yield 'never'

    driver = NS(settings=settings, memory_packet=NS(manifest_id=packet.manifest_id), memory_prompt_active=True,
                memory_owner_id=owner_id, models=Models(), factory=factory,
                memory_admitted=False, memory_stream_started=False,
                memory_admission_rejected=False, id=uuid4())

    async def go():
        task = asyncio.create_task(Execution.dispatch_memory(
            driver, [{'role': 'user', 'content': '我叫什么？'}], {}))
        await asyncio.wait_for(started.wait(), 5)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        await Execution.finalize_memory(driver)
        async with factory() as db:
            row = await db.get(MemoryUseManifest, packet.manifest_id)
            return row.status, row.notice
    status, notice = run_async(go())
    assert calls == ['request_started'], calls
    assert status == 'unknown', (status, notice)
    assert '未获准发送' not in (notice or ''), notice


def test_dispatch_start_failure_is_unknown_and_one_shot(world):  # noqa: F811
    client, _, engine, _, settings = world
    configure_qa(settings)
    enable_memory(client)
    owner_id = _admin_id(engine)
    direct_apply(engine, settings, owner_id, '我叫林舟', [op(value='林舟', quote='我叫林舟')])
    packet = _manifest(world, owner_id, '我叫什么？')
    factory = client.app.state.session_factory
    calls = []

    async def go():
        async def broken():
            calls.append('transport_started')
            raise TimeoutError('first token deadline')

        async def dispatch():
            async with factory() as db:
                return await memory_service.dispatch_send(db, owner_id, packet.manifest_id, broken)

        first = await dispatch()
        async with factory() as db:
            async def retry():
                calls.append('second_transport_started')
                return None, 'second', False
            second = await memory_service.dispatch_send(db, owner_id, packet.manifest_id, retry)
            row = await db.get(MemoryUseManifest, packet.manifest_id)
            status = row.status
        return first, second, status
    first, second, status = run_async(go())
    assert first['status'] == 'unknown', first
    assert second['status'] == 'rejected', second
    assert calls == ['transport_started'], calls
    assert status == 'unknown', status


# ---------------------------------------------------------------------------
# PM-F03: deleted events/experiences cannot be recreated by paraphrases.
# ---------------------------------------------------------------------------


def test_deleted_event_paraphrase_is_blocked_but_other_event_allowed(world):  # noqa: F811
    client, _, engine, _, settings = world
    configure_qa(settings)
    enable_memory(client)
    owner_id = _admin_id(engine)
    text_a = '我昨天完成了项目上线，并且今天整理了发布清单。'
    result, message_id, source_id, job_id = direct_apply(engine, settings, owner_id, text_a, [
        op(attribute='event.occurred', assertion_kind='event',
           value={'summary': '完成项目上线'}, quote='我昨天完成了项目上线')], source_seq=101)
    assert result['applied'] == 1, result
    event_row = _item(client, 'event.occurred')
    _delete_item(client, event_row)

    with Session(engine) as db:
        source = db.get(MemorySource, source_id)
        message = db.get(Message, message_id)
        subject = db.get(MemorySubject, owner_id)
        deleted = apply_extraction(db, settings=settings, job=db.get(MemoryJob, job_id),
            source=source, message=message, subject=subject, session_topic_id=None,
            operations=[op(attribute='event.occurred', assertion_kind='event',
                value={'summary': '项目上线已完成'}, quote='我昨天完成了项目上线')],
            extracted_text=message.content)
        assert deleted['applied'] == 0, deleted
        assert any(row.get('reason') == 'deleted_source_blocked'
                   for row in deleted['outcomes']), deleted

        independent = apply_extraction(db, settings=settings, job=db.get(MemoryJob, job_id),
            source=source, message=message, subject=subject, session_topic_id=None,
            operations=[op(attribute='event.occurred', assertion_kind='event',
                value={'summary': '整理发布清单'}, quote='今天整理了发布清单')],
            extracted_text=message.content)
        assert independent['applied'] == 1, independent
        db.commit()

    # A new source above the deletion boundary may describe the same event.
    new_result, _, _, _ = direct_apply(engine, settings, owner_id, '项目上线已经完成',
        [op(attribute='event.occurred', assertion_kind='event',
            value={'summary': '项目上线已经完成'}, quote='项目上线已经完成')],
        source_seq=202)
    assert new_result['applied'] == 1, new_result


def test_deleted_experience_paraphrase_is_blocked(world):  # noqa: F811
    client, _, engine, _, settings = world
    configure_qa(settings)
    enable_memory(client)
    owner_id = _admin_id(engine)
    text_a = '我总结了一个发布方法：先灰度再全量发布。'
    result, message_id, source_id, job_id = direct_apply(engine, settings, owner_id, text_a, [
        op(attribute='experience.method', value='先灰度再全量发布', quote=text_a)])
    assert result['applied'] == 1, result
    row = _item(client, 'experience.method')
    _delete_item(client, row)
    with Session(engine) as db:
        outcome = apply_extraction(db, settings=settings, job=db.get(MemoryJob, job_id),
            source=db.get(MemorySource, source_id), message=db.get(Message, message_id),
            subject=db.get(MemorySubject, owner_id), session_topic_id=None,
            operations=[op(attribute='experience.method', value='灰度后再全量',
                quote=text_a)], extracted_text=text_a)
        assert outcome['applied'] == 0, outcome
        assert any(item.get('reason') == 'deleted_source_blocked'
                   for item in outcome['outcomes']), outcome


# ---------------------------------------------------------------------------
# PM-F04: whole-source context, ordering and temporary scope are semantic gates.
# ---------------------------------------------------------------------------


def test_cropped_hypothetical_reversed_order_and_negation_are_rejected(world):  # noqa: F811
    client, _, engine, _, settings = world
    configure_qa(settings)
    enable_memory(client)
    owner_id = _admin_id(engine)
    cases = (
        ('假如我叫林舟，你会怎么称呼我？',
         op(value='林舟', quote='我叫林舟'), 'hypothetical_not_assertion'),
        ('我们决定先测试后上线',
         op(attribute='general.fact', value='先上线后测试', quote='我们决定先测试后上线'),
         'order_changed_not_assertion'),
        ('我不是住在杭州，是住在上海',
         op(attribute='profile.location', value='杭州', quote='住在杭州'), 'negated_not_assertion'),
    )
    for index, (source_text, candidate, reason) in enumerate(cases):
        result, _, _, _ = direct_apply(engine, settings, owner_id, source_text,
                                       [candidate], source_seq=400_000 + index)
        assert result['applied'] == 0, (source_text, result)
        assert any(row.get('reason') == reason for row in result['outcomes']), (
            source_text, reason, result)


def test_temporary_request_is_not_a_durable_preference(world):  # noqa: F811
    client, _, engine, _, settings = world
    configure_qa(settings)
    enable_memory(client)
    owner_id = _admin_id(engine)
    temporary = direct_apply(engine, settings, owner_id, '本题请用简短回答', [
        op(attribute='preference.response_style', value='简短回答', quote='本题请用简短回答')],
        source_seq=410_000)
    assert temporary[0]['applied'] == 0, temporary[0]
    assert any(row.get('reason') == 'temporary_scope_not_durable'
               for row in temporary[0]['outcomes']), temporary[0]

    durable = direct_apply(engine, settings, owner_id, '我平时喜欢简短回答', [
        op(attribute='preference.response_style', value='简短回答', quote='我平时喜欢简短回答')],
        source_seq=410_001)
    assert durable[0]['applied'] == 1, durable[0]


def test_changed_numeric_validity_is_rejected(world):  # noqa: F811
    client, _, engine, _, settings = world
    configure_qa(settings)
    enable_memory(client)
    owner_id = _admin_id(engine)
    result, _, _, _ = direct_apply(engine, settings, owner_id,
        '优惠截止到12月31日', [op(attribute='general.fact', value='优惠截止到12月30日',
                              quote='优惠截止到12月31日')], source_seq=420_000)
    assert result['applied'] == 0, result
    assert any(row.get('reason') == 'value_not_supported' for row in result['outcomes'])


# ---------------------------------------------------------------------------
# PM-F05: source expansion must not re-provide a deleted adjacent fact.
# ---------------------------------------------------------------------------


def test_source_excerpt_excludes_deleted_adjacent_name(world):  # noqa: F811
    client, _, engine, _, settings = world
    configure_qa(settings)
    enable_memory(client)
    owner_id = _admin_id(engine)
    topic = create_topic(client, '审查项目')
    topic_id = UUID(topic['id'])
    source_text = '我叫林舟。审查项目决定采用 Rust，因为本地团队熟悉 Rust。'
    result, _, _, _ = direct_apply(engine, settings, owner_id, source_text, [
        op(value='林舟', quote='我叫林舟'),
        op(attribute='project.decision', scope='topic', topic_id=topic_id,
           value='采用 Rust', quote='审查项目决定采用 Rust'),
    ], topic_id=topic_id)
    assert result['applied'] == 2, result
    _delete_item(client, _item(client, 'profile.name'))
    packet = _manifest(world, owner_id, '之前为什么采用这个方案？', topic_id)
    assert packet.status == 'compiled', packet
    prompt = packet.prompt_message['content']
    excerpts = [ref for ref in packet.refs if ref.get('mode') == 'source_excerpt']
    assert excerpts, packet.refs
    assert '林舟' not in prompt, prompt
    assert '林舟' not in ' '.join(ref.get('value_text') or '' for ref in excerpts)
    assert '本地团队熟悉 Rust' in prompt, prompt
    with Session(engine) as db:
        manifest = db.get(MemoryUseManifest, packet.manifest_id)
        assert all('林舟' not in str(ref) for ref in manifest.revision_refs)


def test_run_memory_detail_hydrates_live_excerpt_and_masks_revoked_source(world):  # noqa: F811
    """The user-facing detail must match what was provided and stop claiming
    an excerpt once its source has been revoked."""
    client, _, engine, _, settings = world
    configure_qa(settings)
    enable_memory(client)
    owner_id = _admin_id(engine)
    topic_id = UUID(create_topic(client, '审查项目')['id'])
    source_text = '我叫林舟。审查项目决定采用 Rust，因为本地团队熟悉 Rust。'
    result, message_id, _, _ = direct_apply(engine, settings, owner_id, source_text, [
        op(value='林舟', quote='我叫林舟'),
        op(attribute='project.decision', scope='topic', topic_id=topic_id,
           value='采用 Rust', quote='审查项目决定采用 Rust'),
    ], topic_id=topic_id)
    assert result['applied'] == 2, result
    _delete_item(client, _item(client, 'profile.name'))
    question = '之前为什么采用这个方案？'
    _, run_id = create_run(engine, owner_id, topic_id=topic_id, question=question)
    packet = _compile(world, owner_id, run_id, question, topic_id)
    assert any(ref.get('mode') == 'source_excerpt' for ref in packet.refs), packet.refs
    with Session(engine) as db, db.begin():
        db.get(MemoryUseManifest, packet.manifest_id).status = 'completed'
        session_id = db.scalar(select(Message.session_id).where(Message.id == message_id))

    async def view():
        async with client.app.state.session_factory() as db:
            return await memory_service.run_memory_view(db, owner_id, run_id, True)

    detail = run_async(view())
    excerpt_entry = next(entry for entry in detail['provided']
                         if entry['mode'] == 'source_excerpt')
    assert excerpt_entry['state'] == 'provided', excerpt_entry
    assert excerpt_entry['delivery'] == 'provided', excerpt_entry
    assert '本地团队熟悉 Rust' in excerpt_entry['value']['text'], excerpt_entry
    assert '林舟' not in excerpt_entry['value']['text'], excerpt_entry

    response = client.delete('/api/v1/sessions/' + str(session_id))
    assert response.status_code == 204, response.text
    detail = run_async(view())
    excerpt_entry = next(entry for entry in detail['provided']
                         if entry['mode'] == 'source_excerpt')
    assert excerpt_entry['state'] == 'deleted', excerpt_entry
    assert excerpt_entry['delivery'] == 'revoked', excerpt_entry
    assert excerpt_entry['value'] is None, excerpt_entry


def test_source_excerpt_excludes_deleted_cross_topic_neighbor(world):  # noqa: F811
    client, _, engine, _, settings = world
    configure_qa(settings)
    enable_memory(client)
    owner_id = _admin_id(engine)
    topic_a = UUID(create_topic(client, '星河项目')['id'])
    topic_b = UUID(create_topic(client, '归档项目')['id'])
    source_text = '星河项目决定采用 Rust，因为团队熟悉。归档项目决定采用 Go，因为历史包袱。'
    result, _, _, _ = direct_apply(engine, settings, owner_id, source_text, [
        op(attribute='project.decision', scope='topic', topic_id=topic_a, value='采用 Rust',
           quote='星河项目决定采用 Rust'),
        op(attribute='project.decision', scope='topic', topic_id=topic_b, value='采用 Go',
           quote='归档项目决定采用 Go'),
    ])
    assert result['applied'] == 2, result
    archived = next(row for row in client.get('/api/v1/memory/items?status=active').json()['items']
                    if row['topic'] and row['topic']['id'] == str(topic_b))
    _delete_item(client, archived)
    packet = _manifest(world, owner_id, '之前为什么采用这个方案？', topic_a)
    assert packet.status == 'compiled', packet
    prompt = packet.prompt_message['content']
    assert '团队熟悉' in prompt, prompt
    assert 'Go' not in prompt, prompt
    assert '历史包袱' not in prompt, prompt


# ---------------------------------------------------------------------------
# PM-F06: live 0018 identities continue the same concept after upgrade.
# ---------------------------------------------------------------------------


def test_legacy_self_identity_correction_updates_the_same_item(world):  # noqa: F811
    client, _, engine, _, settings = world
    configure_qa(settings)
    enable_memory(client)
    owner_id = _admin_id(engine)
    direct_apply(engine, settings, owner_id, '我叫林舟', [op(value='林舟', quote='我叫林舟')])
    with Session(engine) as db, db.begin():
        row = db.scalar(select(MemoryItem).where(MemoryItem.owner_id == owner_id,
            MemoryItem.attribute_key == 'profile.name'))
        row.identity_key = 'self'
        row.identity_hash = policy.identity_hash(
            owner_id, None, 'profile.name', 'self', policy.scope_signature([], None, None))
    result, _, _, _ = direct_apply(engine, settings, owner_id, '我现在改名叫周岚', [
        op(value='周岚', quote='我现在改名叫周岚', action='correct', update_kind='correction')])
    assert result['applied'] == 1, result
    active = [row for row in client.get('/api/v1/memory/items?status=active').json()['items']
              if row['attribute_key'] == 'profile.name']
    assert len(active) == 1, active
    assert active[0]['current_revision']['text'] == '周岚'
    detail = client.get('/api/v1/memory/items/' + active[0]['id']).json()
    assert any(revision['text'] == '林舟' for revision in detail['revisions'])
    with Session(engine) as db:
        item = db.get(MemoryItem, UUID(active[0]['id']))
        assert item.identity_key == 'concept:profile.name'
        assert item.identity_hash == policy.identity_hash(
            owner_id, None, 'profile.name', 'concept:profile.name',
            policy.scope_signature([], None, None))


def test_legacy_custom_and_conditional_identities_do_not_merge(world):  # noqa: F811
    client, _, engine, _, settings = world
    configure_qa(settings)
    enable_memory(client)
    owner_id = _admin_id(engine)
    direct_apply(engine, settings, owner_id, '冬季我住在杭州', [
        op(attribute='profile.location', value='杭州', conditions=['冬季'],
           quote='冬季我住在杭州')], source_seq=500_000)
    direct_apply(engine, settings, owner_id, '夏季我住在三亚', [
        op(attribute='profile.location', value='三亚', conditions=['夏季'],
           quote='夏季我住在三亚')], source_seq=500_001)
    with Session(engine) as db, db.begin():
        rows = list(db.scalars(select(MemoryItem).where(MemoryItem.owner_id == owner_id,
            MemoryItem.attribute_key == 'profile.location')).all())
        assert len(rows) == 2
        for row in rows:
            scope = row.normalized_scope or {}
            conditions = list(scope.get('conditions') or [])
            row.identity_key = 'self'
            row.identity_hash = policy.identity_hash(
                owner_id, None, 'profile.location', 'self',
                policy.scope_signature(conditions, None, None))
    result, _, _, _ = direct_apply(engine, settings, owner_id, '冬季我住在苏州，改成苏州了', [
        op(attribute='profile.location', value='苏州', conditions=['冬季'],
           quote='冬季我住在苏州', action='correct', update_kind='correction')],
        source_seq=500_002)
    assert result['applied'] == 1, result
    active = [row for row in client.get('/api/v1/memory/items?status=active').json()['items']
              if row['attribute_key'] == 'profile.location']
    assert len(active) == 2, active
    values = {(tuple(row['current_revision']['conditions']), row['current_revision']['text'])
              for row in active}
    assert (('冬季',), '苏州') in values, values
    assert (('夏季',), '三亚') in values, values
