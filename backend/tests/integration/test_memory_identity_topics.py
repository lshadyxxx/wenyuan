"""Account isolation, consent generations and topic scope (DB/API level)."""
import asyncio
from datetime import UTC, datetime
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.modules.accounts.models import Account
from app.modules.conversations.models import QASession
from app.modules.memory import policy
from app.modules.memory.compiler import compile_packet
from app.modules.memory.contracts import ExtractedOperation
from app.modules.memory.models import (
    MemoryItem, MemoryJob, MemoryReceipt, MemorySource, MemorySubject, MemoryTopic,
)
from app.modules.memory.jobs import process_memory_job
from app.modules.memory.repository import resolve_question_topic
from support.accounts import PASSWORD
from support.generations_postgres import world  # noqa: F401
from support.memory import (
    ask, capture_job, configure_qa, configure_real_qa, create_member, create_run, create_topic, direct_apply,
    enable_memory, extraction, new_session, op, run_async,
)


def _cookies(client):
    return dict(client.cookies)


def _member_client(world, username='member-one'):  # noqa: F811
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
    return member, UUID(created.json()['account']['id'])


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


def test_two_accounts_cannot_read_or_mutate_each_others_memory(world):  # noqa: F811
    client, _, engine, _, settings = world
    configure_qa(settings)
    enable_memory(client)
    admin_id = _admin_id(engine)
    member, member_id = _member_client(world)
    enable_memory(member)

    topic = create_topic(client, '管理员私有主题')
    result, _, _, _ = direct_apply(engine, settings, admin_id, '我的姓名是林舟',
                                   [op(value='林舟', quote='我的姓名是林舟')])
    assert result['applied'] == 1
    item = client.get('/api/v1/memory/items?status=active').json()['items'][0]
    admin_session = new_session(client)
    _, admin_question = ask(client, '我叫什么？', session_id=admin_session)
    admin_run = admin_question['assistant_message']['id']

    member_topic = create_topic(member, '成员私有主题')
    result, _, member_source_id, member_job_id = direct_apply(
        engine, settings, member_id, '我的姓名是周岚', [op(value='周岚', quote='我的姓名是周岚')])
    assert result['applied'] == 1
    member_item = member.get('/api/v1/memory/items?status=active').json()['items'][0]
    member_session = new_session(member)
    _, member_question = ask(
        member, '请记住：我叫周岚', session_id=member_session,
        request_id=str(uuid4()))
    receipt_id = member_question['memory_receipt']['id']
    member_run = member_question['assistant_message']['id']
    deletion = member.delete(f"/api/v1/memory/items/{member_item['id']}?expected_version="
                             f"{member_item['version']}")
    assert deletion.status_code == 200, deletion.text
    deletion_id = deletion.json()['id']

    # List endpoints never reveal the other owner.
    assert all(row['id'] != member_topic['id'] for row in client.get('/api/v1/memory/topics').json())
    assert all(row['id'] != item['id'] for row in member.get('/api/v1/memory/items').json()['items'])

    guesses = [
        ('get', f'/api/v1/memory/items/{member_item["id"]}', {}),
        ('patch', f'/api/v1/memory/items/{member_item["id"]}',
         {'json': {'enabled': True, 'expected_version': 1}}),
        ('get', f'/api/v1/memory/receipts/{receipt_id}', {}),
        ('get', f'/api/v1/memory/deletions/{deletion_id}', {}),
        ('get', f'/api/v1/runs/{member_run}/memory', {}),
        ('patch', f'/api/v1/memory/topics/{member_topic["id"]}',
         {'json': {'status': 'archived', 'expected_version': 1}}),
        ('delete', f'/api/v1/memory/topics/{member_topic["id"]}?expected_version=1', {}),
        ('delete', f'/api/v1/memory/items/{member_item["id"]}?expected_version=1', {}),
    ]
    for method, path, kwargs in guesses:
        response = getattr(client, method)(path, **kwargs)
        assert response.status_code == 404, (method, path, response.status_code, response.text)

    # The member's own rows are unchanged and their private run stays readable.
    with Session(engine) as db:
        still = db.get(MemoryItem, UUID(member_item['id']))
        assert still.deleted_at is not None and still.owner_id == member_id
        assert db.get(MemoryReceipt, UUID(receipt_id)).owner_id == member_id
        receipts = db.scalars(select(MemoryReceipt)).all()
        assert all(row.owner_id == member_id or row.owner_id == admin_id for row in receipts)
    assert member.get('/api/v1/runs/' + member_run + '/memory').status_code == 200
    assert client.get('/api/v1/runs/' + admin_run + '/memory').status_code == 200

    # Nested revision/source/cleanup identifiers do not open cross-owner paths.
    nested = member.get('/api/v1/memory/items/' + member_item['id']).json()
    revision_id = nested['revisions'][0]['id']
    assert revision_id
    with Session(engine) as db:
        source = db.get(MemorySource, member_source_id)
        assert source.owner_id == member_id
        job = db.get(MemoryJob, member_job_id)
        assert job.owner_id == member_id
    assert client.get('/api/v1/memory/items/' + member_item['id']).status_code == 404


def test_consent_generation_disabled_period_and_restore_rules(world):  # noqa: F811
    client, _, engine, _, settings = world
    configure_real_qa(settings)
    owner_id = _admin_id(engine)

    # Initial state is disabled; explicit remember yields a not_enabled receipt,
    # ordinary messages are not captured at all.
    _, explicit = ask(client, '请记住：我的姓名是林舟')
    assert explicit['memory_receipt']['status'] == 'not_enabled'
    assert explicit['memory_receipt']['error_code'] == 'memory_disabled'
    _, ordinary = ask(client, '我叫林舟')
    assert ordinary['memory_receipt'] is None
    with Session(engine) as db:
        assert db.scalar(select(MemorySource)) is None
        assert db.scalar(select(MemoryJob)) is None

    enabled = enable_memory(client)
    assert enabled['consent_generation'] == 1

    request_id = str(uuid4())
    sid, first = ask(client, '请记住：我的姓名是林舟', request_id=request_id)
    assert first['memory_receipt']['status'] == 'saving'
    job_id = capture_job(engine)
    assert job_id is not None
    # A second request with the same request_id does not create another source.
    duplicate = client.post(f'/api/v1/sessions/{sid}/questions', json={
        'request_id': request_id,
        'question': '请记住：我的姓名是林舟', 'knowledge_base_ids': []})
    assert duplicate.status_code == 202, duplicate.text
    with Session(engine) as db:
        assert len(db.scalars(select(MemorySource)).all()) == 1
        assert len(db.scalars(select(MemoryJob)).all()) == 1

    # Disable before the worker commits -> cancel, receipt failed, no item.
    enable_memory(client, enabled=False)
    process_memory_job(settings, job_id)
    with Session(engine) as db:
        job = db.get(MemoryJob, job_id)
        assert job.status == 'cancelled' and job.error_code == 'memory_disabled'
        assert db.scalar(select(MemoryItem)) is None
    failed = client.get('/api/v1/memory/receipts/' + first['memory_receipt']['id']).json()
    assert failed['status'] == 'failed' and failed['error_code'] == 'memory_disabled'

    # Messages sent while disabled are not retroactively captured.
    _, disabled = ask(client, '我叫林舟')
    assert disabled['memory_receipt'] is None
    with Session(engine) as db:
        assert len(db.scalars(select(MemorySource)).all()) == 1

    enable_memory(client)
    with Session(engine) as db:
        assert db.get(MemorySubject, owner_id).consent_generation == 3
        assert db.scalar(select(MemoryItem)) is None

    # Save a qualified item, then verify settings toggles preserve it.
    sid2, saved = ask(client, '请记住：我的姓名是林舟', session_id=new_session(client))
    job2 = capture_job(engine)
    process_memory_job(settings, job2)
    items = client.get('/api/v1/memory/items?status=active').json()['items']
    assert len(items) == 1 and items[0]['current_revision']['text'] == '林舟'
    receipt = client.get('/api/v1/memory/receipts/' + saved['memory_receipt']['id']).json()
    assert receipt['status'] == 'saved'

    enable_memory(client, enabled=False)
    enable_memory(client, enabled=True)
    items = client.get('/api/v1/memory/items?status=active').json()['items']
    assert len(items) == 1 and items[0]['enabled'] is True

    # Per-item disable/delete survive consent toggles.
    item = items[0]
    disabled_item = client.patch(f"/api/v1/memory/items/{item['id']}", json={
        'enabled': False, 'expected_version': item['version']}).json()
    enable_memory(client, enabled=False)
    enable_memory(client, enabled=True)
    refreshed = client.get('/api/v1/memory/items/' + item['id']).json()
    assert refreshed['enabled'] is False and refreshed['status'] == 'disabled'

    deleted = client.delete(f"/api/v1/memory/items/{item['id']}?expected_version="
                            f"{refreshed['version']}")
    assert deleted.status_code == 200, deleted.text
    enable_memory(client, enabled=False)
    enable_memory(client, enabled=True)
    after = client.get('/api/v1/memory/items/' + item['id']).json()
    assert after['status'] == 'deleted' and after['current_revision'] is None

def test_owner_binding_and_model_field_rejection(world):  # noqa: F811
    client, _, engine, _, settings = world
    configure_qa(settings)
    enable_memory(client)
    admin_id = _admin_id(engine)
    member_id = create_member(engine, 'member-scope')
    with Session(engine) as db:
        db.add(MemorySubject(owner_id=member_id, enabled=True, consent_generation=1))
        db.commit()
    member_result, _, _, _ = direct_apply(engine, settings, member_id, '我叫周岚',
        [op(value='周岚', quote='我叫周岚')])
    assert member_result['applied'] == 1
    with Session(engine) as db:
        member_item_id = db.scalar(select(MemoryItem.id).where(MemoryItem.owner_id == member_id))
    # A model cannot address another owner's item.
    result, _, _, _ = direct_apply(engine, settings, admin_id, '我叫林舟',
        [op(value='林舟', quote='我叫林舟', target_item_id=member_item_id)])
    assert any(row.get('reason') == 'target_missing' for row in result['outcomes'])
    assert result['applied'] == 0
    # Client/model extra ownership fields are rejected by the strict contract.
    with pytest.raises(ValidationError):
        ExtractedOperation.model_validate({'attribute': 'profile.name', 'value': '越权',
                                          'owner_id': str(member_id)})
    with pytest.raises(ValidationError):
        ExtractedOperation.model_validate({'attribute': 'profile.name', 'value': '越权',
                                          'scope': 'private'})
    # Instance data is data: privileged-looking attributes cannot create auth keys.
    key, _, _ = policy.normalize_attribute('system role permission')
    assert key.startswith('custom.fact-') and 'permission' not in key


def test_topic_resolution_requires_unambiguous_explicit_reference(world):  # noqa: F811
    client, _, engine, _, settings = world
    configure_qa(settings)
    enable_memory(client)
    owner_id = _admin_id(engine)
    project = create_topic(client, '问源项目')
    other = create_topic(client, '另一个项目')
    member_id = create_member(engine, 'member-topic')
    with Session(engine) as db:
        db.add(MemorySubject(owner_id=member_id, enabled=True, consent_generation=1))
        db.add(MemoryTopic(owner_id=member_id, name='问源项目'))
        db.commit()

    async def resolve(text, explicit=None, clear=False):
        async with world[0].app.state.session_factory() as db:
            session_row = await db.get(QASession, session_id)
            result = await resolve_question_topic(db, owner_id, session_row, text, explicit, clear)
            await db.commit()
            return result
    session_id = UUID(new_session(client))

    mentioned = run_async(resolve('问源项目接下来怎么安排？'))
    assert mentioned['topic'] is None  # Naming alone is not read permission.
    got = run_async(resolve('请继续问源项目，接下来怎么安排？'))
    assert got['topic'] is not None and got['topic'].id == UUID(project['id'])
    assert got['auto'] is True

    ambiguous = run_async(resolve('上次那个项目怎么样？'))
    assert ambiguous['topic'] is None and ambiguous['unresolved'] is True
    assert ambiguous['reason'] == 'ambiguous_topic'

    clear = run_async(resolve('重新开始', clear=True))
    assert clear['topic'] is None and clear['reason'] == 'cleared'

    # With no current topic, a short name alone is not enough to guess.
    silent = run_async(resolve('问源接下来怎么安排？'))
    assert silent['topic'] is None and silent['unresolved'] is False

    history = run_async(resolve('请回顾问源项目，之前为什么这么决定？'))
    assert history['topic'] is not None and history['topic'].id == UUID(project['id'])

    explicit = run_async(resolve('随便聊聊', explicit=UUID(other['id'])))
    assert explicit['topic'] is not None and explicit['topic'].id == UUID(other['id'])

    # Same display name for a different owner is a different topic and never
    # appears in this owner's resolution candidates.
    with Session(engine) as db:
        names = db.scalars(select(MemoryTopic).where(MemoryTopic.name == '问源项目')).all()
        assert len(names) == 2 and {row.owner_id for row in names} == {owner_id, member_id}


def test_topic_scope_switch_cross_topic_and_request_identity(world):  # noqa: F811
    client, _, engine, _, settings = world
    configure_qa(settings)
    enable_memory(client)
    owner_id = _admin_id(engine)
    topic_a = create_topic(client, '问源项目')
    topic_b = create_topic(client, '另一个项目')

    direct_apply(engine, settings, owner_id, '项目决定使用蓝桥', [
        op(attribute='project.decision', value='蓝桥', scope='topic', topic_id=UUID(topic_a['id']),
           quote='项目决定使用蓝桥')])
    direct_apply(engine, settings, owner_id, '另一个项目决定使用赤霄', [
        op(attribute='project.decision', value='赤霄', scope='topic', topic_id=UUID(topic_b['id']),
           quote='另一个项目决定使用赤霄')])
    direct_apply(engine, settings, owner_id, '我的姓名是林舟', [
        op(value='林舟', quote='我的姓名是林舟')])

    with Session(engine) as db:
        items = db.scalars(select(MemoryItem).where(MemoryItem.owner_id == owner_id)).all()
        by_value = {row.attribute_key: row for row in items}
        assert by_value['project.decision'].topic_id in (
            UUID(topic_a['id']), UUID(topic_b['id']))
        assert len([row for row in items if row.attribute_key == 'project.decision']) == 2
        # A question-level topic choice becomes the session default and never
        # rewrites the topic recorded on older items.
        first_session = UUID(new_session(client))
        ask(client, '继续这个项目', session_id=str(first_session), topic_id=topic_a['id'])
        assert db.get(QASession, first_session).memory_topic_id == UUID(topic_a['id'])
        assert by_value['project.decision'].topic_id in (
            UUID(topic_a['id']), UUID(topic_b['id']))
    _, run = create_run(engine, owner_id, topic_id=UUID(topic_a['id']), question='继续这个项目')
    packet_a = _compile(world, owner_id, run, '继续这个项目', UUID(topic_a['id']))
    values_a = {ref['value_text'] for ref in packet_a.refs}
    assert '蓝桥' in values_a and '赤霄' not in values_a and '林舟' in values_a

    packet_cross = _compile(world, owner_id, run, '请比较问源项目和另一个项目的决定。', None)
    values_cross = {ref['value_text'] for ref in packet_cross.refs}
    assert {'蓝桥', '赤霄'} <= values_cross

    packet_unrelated = _compile(world, owner_id, run, '退货需要什么材料？', None)
    assert packet_unrelated.refs == []

    # Project facts cannot silently become global facts.
    result, _, _, _ = direct_apply(engine, settings, owner_id, '项目状态完成了', [
        op(attribute='project.status', value='完成', scope='global', quote='项目状态完成了')])
    assert any(row.get('reason') == 'scope_global_not_allowed' for row in result['outcomes'])
    assert result['applied'] == 0

    # Renaming keeps the id; a duplicate name is rejected rather than merged.
    renamed = client.patch(f"/api/v1/memory/topics/{topic_a['id']}", json={
        'name': '问源项目二期', 'expected_version': topic_a['version']})
    assert renamed.status_code == 200, renamed.text
    assert renamed.json()['id'] == topic_a['id']
    conflict = client.patch(f"/api/v1/memory/topics/{topic_a['id']}", json={
        'name': '另一个项目', 'expected_version': renamed.json()['version']})
    assert conflict.status_code == 409, conflict.text

    # Same request_id with a different memory topic is a different request.
    request_id = str(uuid4())
    request_session, first = ask(client, '继续这个项目', topic_id=topic_a['id'],
                                 request_id=request_id)
    clash = client.post(f'/api/v1/sessions/{request_session}/questions',
                        json={'request_id': request_id, 'question': '继续这个项目',
                              'knowledge_base_ids': [], 'memory_topic_id': topic_b['id']})
    assert clash.status_code == 409, clash.text
