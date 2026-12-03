"""Archive, budget/status boundaries, manifests and immediate deletion masks."""
import asyncio
import json
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.modules.accounts.models import Account
from app.modules.conversations.models import Message, QASession
from app.modules.memory import policy, repository
from app.modules.memory import service as memory_service
from app.modules.memory.capture import apply_extraction
from app.modules.memory.compiler import compile_packet
from app.modules.memory.jobs import process_memory_job
from app.modules.memory.models import (
    MemoryItem, MemoryJob, MemoryOutbox, MemoryRevision, MemorySource, MemorySubject,
    MemoryTopic, MemoryTombstone, MemoryUseManifest,
)
from support.accounts import PASSWORD
from support.generations_postgres import world  # noqa: F401
from support.memory import (
    ask, capture_job, configure_qa, create_member, create_run, create_topic, direct_apply,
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


def test_archive_restore_does_not_restore_disabled_or_deleted(world):  # noqa: F811
    client, _, engine, _, settings = world
    configure_qa(settings)
    enable_memory(client)
    owner_id = _admin_id(engine)
    topic = create_topic(client, '归档项目')
    topic_id = UUID(topic['id'])
    direct_apply(engine, settings, owner_id, '项目决定使用蓝桥', [
        op(attribute='project.decision', value='蓝桥', scope='topic', topic_id=topic_id,
           quote='项目决定使用蓝桥')])
    # A user-reported completion never auto-archives the topic.
    direct_apply(engine, settings, owner_id, '我完成了这个项目', [
        op(attribute='project.status', value='完成', scope='topic', topic_id=topic_id,
           quote='我完成了这个项目')])
    assert client.get('/api/v1/memory/topics').json()[0]['status'] == 'active'
    assert policy.user_reported_completion('我完成了这个项目') is True

    archived = client.patch(f"/api/v1/memory/topics/{topic['id']}", json={
        'status': 'archived', 'expected_version': topic['version']})
    assert archived.status_code == 200, archived.text
    daily = _compile(world, owner_id, create_run(engine, owner_id, question='继续这个项目')[1],
                     '继续这个项目', topic_id)
    assert daily.refs == []
    assert '归档' in (daily.notice or '')
    history = _compile(world, owner_id, create_run(engine, owner_id, question='之前为什么这么决定')[1],
                       '之前为什么这么决定？', topic_id)
    assert {ref['value_text'] for ref in history.refs} >= {'蓝桥', '完成'}

    restored = client.patch(f"/api/v1/memory/topics/{topic['id']}", json={
        'status': 'active', 'expected_version': archived.json()['version']})
    assert restored.status_code == 200, restored.text
    items = client.get('/api/v1/memory/items?status=active').json()['items']
    decision = next(row for row in items if row['attribute_key'] == 'project.decision')
    disabled = client.patch(f"/api/v1/memory/items/{decision['id']}", json={
        'enabled': False, 'expected_version': decision['version']}).json()
    assert disabled['enabled'] is False
    client.patch(f"/api/v1/memory/topics/{topic['id']}", json={
        'status': 'archived', 'expected_version': restored.json()['version']})
    client.patch(f"/api/v1/memory/topics/{topic['id']}", json={
        'status': 'active', 'expected_version': restored.json()['version'] + 1})
    assert client.get('/api/v1/memory/items/' + decision['id']).json()['enabled'] is False

    # Emptying a topic is required before deletion; deletion is distinct.
    live = client.get('/api/v1/memory/items').json()['items']
    assert {row['status'] for row in live} >= {'disabled'}
    for row in live:
        deletion = client.delete(f"/api/v1/memory/items/{row['id']}?expected_version={row['version']}")
        assert deletion.status_code == 200, deletion.text
    current = client.get('/api/v1/memory/topics').json()[0]
    deleted = client.delete(f"/api/v1/memory/topics/{topic['id']}?expected_version="
                            f"{current['version']}")
    assert deleted.status_code == 200, deleted.text
    assert all(row['id'] != topic['id'] for row in client.get('/api/v1/memory/topics').json())


def test_recall_statuses_budget_and_supplements(world):  # noqa: F811
    client, _, engine, _, settings = world
    configure_qa(settings)
    enable_memory(client)
    owner_id = _admin_id(engine)
    topic = create_topic(client, '预算项目')
    topic_id = UUID(topic['id'])
    direct_apply(engine, settings, owner_id, '项目决定使用蓝桥', [
        op(attribute='project.decision', value='蓝桥', scope='topic', topic_id=topic_id,
           quote='项目决定使用蓝桥')])
    direct_apply(engine, settings, owner_id, '不对，项目决定改成赤霄', [
        op(attribute='project.decision', value='赤霄', scope='topic', topic_id=topic_id,
           quote='项目决定改成赤霄', update_kind='correction')])
    direct_apply(engine, settings, owner_id, '项目目标是上线', [
        op(attribute='project.goal', value='上线', scope='topic', topic_id=topic_id,
           quote='项目目标是上线')])

    packet = _compile(world, owner_id, create_run(engine, owner_id)[1],
                      '这个项目之前为什么这么决定？', topic_id)
    assert packet.status == 'compiled'
    assert any(ref.get('mode') == 'historical' for ref in packet.refs)
    assert packet.supplement_actions
    action = packet.supplement_actions[0]
    assert action['action'] == 'read_history' and action['scope_ref'] == 'current_topic'
    assert action['result'] == 'added' and action['item_ids']
    assert set(action) <= {'action', 'purpose', 'query', 'scope_ref', 'expand_sources',
                           'result', 'item_ids'}

    settings.memory_max_supplements = 0
    limited = _compile(world, owner_id, create_run(engine, owner_id)[1],
                       '这个项目之前为什么这么决定？', topic_id)
    assert limited.supplement_actions == []

    settings.memory_max_supplements = 2
    settings.memory_max_items_per_run = 1
    bounded = _compile(world, owner_id, create_run(engine, owner_id)[1],
                       '继续这个项目', topic_id)
    assert len(bounded.refs) == 1
    assert bounded.budget['budget_exhausted'] is True
    assert bounded.budget['mode'] == 'utf8_bytes_guard_not_exact'
    assert bounded.budget['input_bytes'] > 0 and bounded.budget['items'] == 1
    assert bounded.manifest_id is not None
    with Session(engine) as db:
        bounded_manifest = db.get(MemoryUseManifest, bounded.manifest_id)
        assert len(bounded_manifest.revision_refs) == 1
        assert len(bounded_manifest.candidate_refs) >= 2
        assert bounded_manifest.budget['mode'] == 'utf8_bytes_guard_not_exact'

    settings.memory_max_items_per_run = 8
    settings.memory_max_input_bytes = 256
    over = _compile(world, owner_id, create_run(engine, owner_id)[1],
                    '继续这个项目', topic_id)
    assert over.refs == [] and over.status == 'degraded' and over.reason == 'budget'
    settings.memory_max_input_bytes = 4800

    # No subject / disabled / exceptional recall are distinct, non-fatal states.
    member_id = create_member(engine, 'member-no-subject')
    _, member_run = create_run(engine, member_id, question='我叫什么？')
    no_subject = _compile(world, member_id, member_run, '我叫什么？')
    assert no_subject.status == 'disabled' and no_subject.reason == 'no_subject'

    enable_memory(client, enabled=False)
    disabled = _compile(world, owner_id, create_run(engine, owner_id)[1], '我叫什么？')
    assert disabled.status == 'disabled' and disabled.reason == 'memory_disabled'
    enable_memory(client)

    original = repository.eligible_items

    async def broken(*args, **kwargs):
        raise RuntimeError('recall down')
    repository.eligible_items = broken
    try:
        failed = _compile(world, owner_id, create_run(engine, owner_id)[1], '我叫什么？')
        assert failed.status == 'unavailable' and failed.reason == 'recall_failed'
        assert '不能核对' in (failed.notice or '')
    finally:
        repository.eligible_items = original

    async def slow(*args, **kwargs):
        await asyncio.sleep(0.05)
        return []
    repository.eligible_items = slow
    settings.memory_recall_timeout_seconds = 0.001
    try:
        timed = _compile(world, owner_id, create_run(engine, owner_id)[1], '我叫什么？')
        assert timed.status == 'degraded' and timed.reason == 'recall_timeout'
    finally:
        repository.eligible_items = original
        settings.memory_recall_timeout_seconds = 0.3


def test_manifest_contains_no_body(world):  # noqa: F811
    client, _, engine, _, settings = world
    configure_qa(settings)
    enable_memory(client)
    owner_id = _admin_id(engine)
    direct_apply(engine, settings, owner_id, '我叫林舟', [op(value='林舟', quote='我叫林舟')])
    _, run_id = create_run(engine, owner_id, question='我叫什么？')
    packet = _compile(world, owner_id, run_id, '我叫什么？')
    assert packet.manifest_id
    with Session(engine) as db:
        row = db.get(MemoryUseManifest, packet.manifest_id)
        payload = json.dumps(dict(revision_refs=row.revision_refs,
                                  candidate_refs=row.candidate_refs,
                                  budget=row.budget, notice=row.notice),
                             ensure_ascii=False, default=str)
        assert '林舟' not in payload
        assert all(key not in ref for ref in row.revision_refs
                   for key in ('value', 'value_text', 'text', 'quote', 'span_text'))
        assert len(row.prompt_fingerprint) == 64
        assert len(row.input_digest) == 64


def test_deletion_masks_immediately_but_keeps_original_chat(world):  # noqa: F811
    client, _, engine, _, settings = world
    configure_qa(settings)
    enable_memory(client)
    owner_id = _admin_id(engine)
    result, message_id, source_id, job_id = direct_apply(engine, settings, owner_id,
        '我叫林舟', [op(value='林舟', quote='我叫林舟')])
    item = client.get('/api/v1/memory/items?status=active').json()['items'][0]
    _, run_id = create_run(engine, owner_id, question='我叫什么？')
    packet = _compile(world, owner_id, run_id, '我叫什么？')
    assert _admit(world, owner_id, packet.manifest_id)['status'] == 'admitted'
    assert _complete(world, owner_id, packet.manifest_id, True,
                     _epoch(world, owner_id))['status'] == 'completed'

    deletion = client.delete(f"/api/v1/memory/items/{item['id']}?expected_version="
                             f"{item['version']}").json()
    detail = client.get('/api/v1/memory/items/' + item['id']).json()
    assert detail['status'] == 'deleted' and detail['current_revision'] is None
    assert all(revision['text'] is None and revision['redacted'] for revision in detail['revisions'])
    view = client.get(f'/api/v1/runs/{run_id}/memory').json()
    assert view['provided'][0]['state'] == 'deleted'
    assert view['provided'][0]['value'] is None
    with Session(engine) as db:
        original = db.get(Message, message_id)
        assert original.content == '我叫林舟'
        tombstone = db.scalar(select(MemoryTombstone))
        assert tombstone is not None
        tombstone_payload = json.dumps(dict(attribute_key=tombstone.attribute_key,
            metadata=tombstone.metadata_json), ensure_ascii=False)
        assert '林舟' not in tombstone_payload
        assert tombstone.source_seq_max > 0

        subject = db.get(MemorySubject, owner_id)
        old_source = db.get(MemorySource, source_id)
        old_job = MemoryJob(owner_id=owner_id, kind='capture', source_id=old_source.id,
                            status='running', explicit=True,
                            idempotency_key='retry:' + uuid4().hex)
        db.add(old_job)
        db.flush()
        outcome = apply_extraction(db, settings=settings, job=old_job, source=old_source,
            message=db.get(Message, message_id), subject=subject, session_topic_id=None,
            operations=[op(value='林舟', quote='我叫林舟')], extracted_text='我叫林舟')
        assert any(row.get('reason') == 'deleted_source_blocked' for row in outcome['outcomes'])
        db.commit()
    assert client.get('/api/v1/memory/items?status=active').json()['items'] == []
    assert client.get('/api/v1/memory/deletions/' + deletion['id']).json()['status'] in (
        'pending', 'completed')


def _member_client(world, username='member-e2e'):  # noqa: F811
    admin = world[0]
    created = admin.post('/api/v1/accounts', json={'username': username})
    assert created.status_code == 201, created.text
    temporary = created.json()['temporary_password']
    member = TestClient(admin.app, backend_options={'loop_factory': asyncio.SelectorEventLoop})
    login = member.post('/api/v1/auth/login', json={'username': username, 'password': temporary})
    assert login.status_code == 200, login.text
    member.headers['X-CSRF-Token'] = login.json()['csrf_token']
    if login.json()['account']['must_change_password']:
        changed = member.post('/api/v1/auth/password', json={
            'current_password': temporary, 'password': PASSWORD})
        assert changed.status_code == 200, changed.text
        member.headers['X-CSRF-Token'] = changed.json()['csrf_token']
    return member


def test_two_accounts_two_topics_three_sessions_end_to_end(world):  # noqa: F811
    client, _, engine, _, settings = world
    configure_qa(settings)
    enable_memory(client)
    owner_id = _admin_id(engine)
    topic_a = create_topic(client, '问源项目')
    topic_b = create_topic(client, '另一个项目')
    past_to = (datetime.now(UTC) - timedelta(days=1)).isoformat()

    import app.modules.memory.jobs as jobs_module
    original = jobs_module.extract_operations

    def fake_extract(settings, *, text, topics, current_topic, candidates, explicit):
        if '项目决定用蓝桥' in text:
            return extraction(
                op(value='林舟', quote='我叫林舟'),
                op(attribute='project.decision', value='蓝桥', scope='topic',
                   quote='项目决定用蓝桥'))
        if '另一个项目目标' in text:
            return extraction(op(attribute='project.goal', value='九月上线', scope='topic',
                                 valid_to=past_to, quote='另一个项目目标是在九月上线'))
        if '改成赤霄' in text:
            return extraction(op(attribute='project.decision', value='赤霄', scope='topic',
                                 update_kind='correction', quote='项目决定改成赤霄'))
        if '改用玄武' in text:
            return extraction(op(attribute='project.decision', value='玄武', scope='topic',
                                 quote='项目决定改用玄武'))
        if '周岚' in text:
            return extraction(op(value='周岚', quote='我叫周岚'))
        return extraction()
    jobs_module.extract_operations = fake_extract
    try:
        # Session 1: save a global fact and a topic-A decision in one message.
        _, first = ask(client, '请记住：我叫林舟，项目决定用蓝桥', topic_id=topic_a['id'])
        assert first['memory_receipt']['status'] == 'saving'
        process_memory_job(settings, capture_job(engine))
        assert client.get('/api/v1/memory/receipts/' +
                          first['memory_receipt']['id']).json()['status'] == 'saved'

        # Session 2: a topic-B goal that is already expired.  The source states
        # the explicit end day that the extraction model reports.
        _, second = ask(client, f'请记住：另一个项目目标是在九月上线，有效期至{past_to[:10]}。',
                        topic_id=topic_b['id'])
        process_memory_job(settings, capture_job(engine))
        assert client.get('/api/v1/memory/receipts/' +
                          second['memory_receipt']['id']).json()['status'] == 'saved'

        # Session 3: recall in topic A only; topic B does not bleed in.
        packet = _compile(world, owner_id, create_run(engine, owner_id, topic_id=UUID(topic_a['id']))[1],
                          '问源项目接下来怎么安排？', UUID(topic_a['id']))
        values = {ref['value_text'] for ref in packet.refs}
        assert '蓝桥' in values and '林舟' in values
        assert '九月上线' not in values

        # Correction in a later session changes current but keeps history.
        _, corrected = ask(client, '不对，项目决定改成赤霄', topic_id=topic_a['id'])
        process_memory_job(settings, capture_job(engine))
        _, run_current = create_run(engine, owner_id, topic_id=UUID(topic_a['id']))
        current_packet = _compile(world, owner_id, run_current, '问源项目现在用什么？',
                                  UUID(topic_a['id']))
        assert '赤霄' in {ref['value_text'] for ref in current_packet.refs}
        history_packet = _compile(world, owner_id, create_run(engine, owner_id)[1],
                                  '问源项目之前为什么这么决定？', UUID(topic_a['id']))
        assert '蓝桥' in {ref['value_text'] for ref in history_packet.refs}

        # Archive exits ordinary recall and history still reads it.
        archived = client.patch(f"/api/v1/memory/topics/{topic_a['id']}", json={
            'status': 'archived', 'expected_version': topic_a['version']}).json()
        daily = _compile(world, owner_id, create_run(engine, owner_id)[1],
                         '继续这个项目', UUID(topic_a['id']))
        assert all(ref['attribute_key'] != 'project.decision' for ref in daily.refs)
        history = _compile(world, owner_id, create_run(engine, owner_id)[1],
                           '之前这个项目为什么这么决定？', UUID(topic_a['id']))
        assert '赤霄' in {ref['value_text'] for ref in history.refs}
        client.patch(f"/api/v1/memory/topics/{topic_a['id']}", json={
            'status': 'active', 'expected_version': archived['version']})

        # Expired goal is absent from current but readable for history.
        goal_daily = _compile(world, owner_id, create_run(engine, owner_id)[1],
                              '另一个项目目标怎么安排？', UUID(topic_b['id']))
        assert '九月上线' not in {ref['value_text'] for ref in goal_daily.refs}
        goal_history = _compile(world, owner_id, create_run(engine, owner_id)[1],
                                '之前的目标是什么？', UUID(topic_b['id']))
        assert '九月上线' in {ref['value_text'] for ref in goal_history.refs}
        assert any(ref.get('valid_to') for ref in goal_history.refs
                   if ref['value_text'] == '九月上线')

        # Delete the decision; an old capture retry cannot recreate it, while a
        # genuinely new explicit statement after the boundary can.
        items = client.get('/api/v1/memory/items').json()['items']
        decision = next(row for row in items if row['attribute_key'] == 'project.decision')
        deletion = client.delete(f"/api/v1/memory/items/{decision['id']}?expected_version="
                                 f"{decision['version']}")
        assert deletion.status_code == 200, deletion.text
        with Session(engine) as db:
            source = db.scalar(select(MemorySource).join(
                Message, Message.id == MemorySource.message_id).where(
                Message.content == '请记住：我叫林舟，项目决定用蓝桥'))
            subject = db.get(MemorySubject, owner_id)
            retry = MemoryJob(owner_id=owner_id, kind='capture', source_id=source.id,
                              status='queued', explicit=True,
                              topic_hint_id=UUID(topic_a['id']),
                              idempotency_key='e2e-retry:' + uuid4().hex)
            db.add(retry)
            db.flush()
            db.add(MemoryOutbox(job_id=retry.id, dispatch_no=1,
                                available_at=datetime.now(UTC)))
            db.commit()
            retry_id = retry.id
        process_memory_job(settings, retry_id)
        with Session(engine) as db:
            retry = db.get(MemoryJob, retry_id)
            assert retry.status == 'skipped'
            assert retry.error_code == 'deleted_source_blocked'
            live = db.scalars(select(MemoryItem).where(
                MemoryItem.deleted_at.is_(None),
                MemoryItem.attribute_key == 'project.decision')).all()
            assert live == []

        _, fresh = ask(client, '项目决定改用玄武', topic_id=topic_a['id'])
        process_memory_job(settings, capture_job(engine))
        active = client.get('/api/v1/memory/items?status=active').json()['items']
        decisions = [row for row in active if row['attribute_key'] == 'project.decision']
        assert len(decisions) == 1
        assert decisions[0]['current_revision']['text'] == '玄武'

        # The second account's memory stays private across every list.
        member = _member_client(world)
        enable_memory(member)
        _, member_answer = ask(member, '请记住：我叫周岚')
        process_memory_job(settings, capture_job(engine))
        admin_values = {row.get('current_revision', {}).get('text')
                        for row in client.get('/api/v1/memory/items').json()['items']}
        assert '周岚' not in admin_values
        member_values = {row.get('current_revision', {}).get('text')
                         for row in member.get('/api/v1/memory/items').json()['items']}
        assert '周岚' in member_values and '玄武' not in member_values
    finally:
        jobs_module.extract_operations = original
