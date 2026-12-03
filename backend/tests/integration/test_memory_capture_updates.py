"""Capture transaction, attribute updates, conflicts and history (DB/W)."""
import asyncio
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.modules.accounts.models import Account
from app.modules.conversations.models import Message, QASession
from app.modules.memory import policy
from app.modules.memory.capture import enqueue_question_capture
from app.modules.memory.compiler import compile_packet
from app.modules.memory.extraction import ExtractionFailure
from app.modules.memory.jobs import process_memory_job
from app.modules.memory.models import (
    MemoryConflict, MemoryItem, MemoryJob, MemoryOutbox, MemoryReceipt, MemoryRevision,
    MemorySource, MemorySubject, MemoryTopic, MemoryUseManifest,
)
from app.modules.memory.repository import eligible_items, eligible_projection, history_revisions
from support.generations_postgres import world  # noqa: F401
from support.memory import (
    ask, capture_job, configure_qa, configure_real_qa, create_member, create_run, create_topic, direct_apply,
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


def test_atomic_outbox_rollback_and_worker_idempotency(world):  # noqa: F811
    client, _, engine, _, settings = world
    configure_real_qa(settings)
    enable_memory(client)
    owner_id = _admin_id(engine)

    async def rollback_enqueue():
        async with client.app.state.session_factory() as db:
            subject = await db.get(MemorySubject, owner_id)
            session_row = QASession(id=uuid4(), principal_id=owner_id)
            db.add(session_row)
            await db.flush()
            message = Message(id=uuid4(), session_id=session_row.id, request_id=uuid4(),
                              role='user', content='请记住：我的姓名是林舟')
            db.add(message)
            await db.flush()
            receipt = await enqueue_question_capture(db, session_row, message, settings)
            assert receipt is not None and receipt.status == 'saving'
            await db.flush()
            await db.rollback()
    run_async(rollback_enqueue())
    with Session(engine) as db:
        assert db.scalar(select(func.count()).select_from(MemorySource)) == 0
        assert db.scalar(select(func.count()).select_from(MemoryJob)) == 0
        assert db.scalar(select(func.count()).select_from(MemoryOutbox)) == 0

    sid, response = ask(client, '请记住：我的姓名是林舟')
    job_id = capture_job(engine)
    with Session(engine) as db:
        assert db.scalar(select(func.count()).select_from(MemorySource)) == 1
        assert db.scalar(select(func.count()).select_from(MemoryJob)) == 1
        assert db.scalar(select(func.count()).select_from(MemoryOutbox)) == 1
    process_memory_job(settings, job_id)
    process_memory_job(settings, job_id)  # duplicate delivery is a no-op
    process_memory_job(settings, job_id)
    with Session(engine) as db:
        item = db.scalar(select(MemoryItem).where(MemoryItem.owner_id == owner_id))
        revisions = db.scalars(select(MemoryRevision).where(
            MemoryRevision.item_id == item.id)).all()
        assert len(revisions) == 1
        assert len(db.scalars(select(MemorySource)).all()) == 1
        assert db.scalar(select(MemoryJob).where(MemoryJob.id == job_id)).status == 'succeeded'
    receipt = client.get('/api/v1/memory/receipts/' + response['memory_receipt']['id']).json()
    assert receipt['status'] == 'saved'

def test_explicit_receipt_failure_and_saved_only_recall(world, monkeypatch):
    client, _, engine, _, settings = world
    configure_real_qa(settings)
    enable_memory(client)
    owner_id = _admin_id(engine)
    _, response = ask(client, '请记住：我的姓名是林舟')
    assert response['memory_receipt']['status'] == 'saving'
    _, run_before = create_run(engine, owner_id, question='我叫什么？')
    assert _compile(world, owner_id, run_before, '我叫什么？').refs == []
    process_memory_job(settings, capture_job(engine))
    _, run_after = create_run(engine, owner_id, question='我叫什么？')
    packet = _compile(world, owner_id, run_after, '我叫什么？')
    assert [ref['value_text'] for ref in packet.refs] == ['林舟']

    # The real extractor must reject a transient chat request as non-durable.
    _, empty = ask(client, '请记住：今天中午随便聊聊天气。')
    process_memory_job(settings, capture_job(engine))
    receipt = client.get('/api/v1/memory/receipts/' + empty['memory_receipt']['id']).json()
    assert receipt['status'] == 'failed' and receipt['error_code'] == 'no_capture', receipt

    # Interrupt actual transport after body release; never invent a response.
    from app.integrations.models.memory_transport import SyncMemoryBoundary
    original = SyncMemoryBoundary.trace
    delivered = []
    def interrupted(self, event, info):
        original(self, event, info)
        if event == 'http11.send_request_body.complete':
            delivered.append(self.request_body_sha256)
            raise RuntimeError('controlled_receive_interruption')
    monkeypatch.setattr(SyncMemoryBoundary, 'trace', interrupted)
    _, failed = ask(client, '请记住：我的常驻地是杭州。')
    job_id = capture_job(engine)
    process_memory_job(settings, job_id)
    process_memory_job(settings, job_id)
    receipt = client.get('/api/v1/memory/receipts/' + failed['memory_receipt']['id']).json()
    assert receipt['status'] == 'failed' and receipt['error_code'] == 'partial_capture', receipt
    with Session(engine) as db:
        job = db.get(MemoryJob, job_id)
        assert job.status == 'skipped' and len(delivered) == 1
        assert job.capture_report['attempts'][0]['status'] == 'unknown'
        assert job.capture_report['calls_reserved'] == 1


def test_saved_preferred_name_is_available_in_new_sessions_and_can_be_corrected(world):
    client, _, engine, _, settings = world
    configure_qa(settings)
    enable_memory(client)
    owner_id = _admin_id(engine)
    direct_apply(engine, settings, owner_id, '以后叫我大王', [op(
        attribute='profile.preferred_name', value='大王', quote='以后叫我大王',
        assertion_kind='preference')])
    _, first_run = create_run(engine, owner_id, question='你好')
    first = _compile(world, owner_id, first_run, '你好')
    assert [ref['value_text'] for ref in first.refs] == ['大王']
    assert '可用于称呼和表达方式' in first.prompt_message['content']
    direct_apply(engine, settings, owner_id, '改一下，以后叫我小王', [op(
        attribute='profile.preferred_name', value='小王', quote='以后叫我小王',
        assertion_kind='preference', update_kind='correction')])
    _, second_run = create_run(engine, owner_id, question='你好')
    second = _compile(world, owner_id, second_run, '你好')
    assert [ref['value_text'] for ref in second.refs] == ['小王']
    assert '大王' not in second.prompt_message['content']


def test_source_eligibility_quotes_and_sensitive_screening(world):  # noqa: F811
    client, _, engine, _, settings = world
    configure_qa(settings)
    enable_memory(client)
    owner_id = _admin_id(engine)

    transient = Message(id=uuid4(), session_id=uuid4(), request_id=uuid4(),
                        role='assistant', content='我的姓名是林舟')
    assert run_async(enqueue_question_capture(None, None, transient, settings)) is None

    # Explicit sensitive content is rejected before a source/job exists.
    _, rejected = ask(client, '请记住：我的密码是 hunter2')
    assert rejected['memory_receipt']['status'] == 'sensitive_rejected'
    assert rejected['memory_receipt']['error_code'] in ('password', 'sensitive')
    with Session(engine) as db:
        assert db.scalar(select(func.count()).select_from(MemorySource)) == 0

    # Quote must be a literal span of the user's message.
    result, _, _, _ = direct_apply(engine, settings, owner_id, '我的姓名是林舟',
        [op(value='林舟', quote='这句话不在原文')])
    assert any(row.get('reason') == 'quote_not_in_source' for row in result['outcomes'])
    assert result['applied'] == 0

    # A sensitive value produced by the model is rejected even if the quote is valid.
    result, _, _, _ = direct_apply(engine, settings, owner_id, '我的卡号是 6222020202020202',
        [op(value='6222020202020202', quote='我的卡号是 6222020202020202')])
    assert any(row.get('reason') == 'sensitive_value' for row in result['outcomes'])
    assert result['applied'] == 0

    # no_capture is a no-op, not an empty item.
    result, _, _, _ = direct_apply(engine, settings, owner_id, '今天天气不错',
        [op(action='no_capture', value='')])
    assert result['applied'] == 0
    with Session(engine) as db:
        assert db.scalar(select(func.count()).select_from(MemoryItem)) == 0


def test_non_assertion_candidates_never_become_owner_facts(world):  # noqa: F811
    client, _, engine, _, settings = world
    configure_qa(settings)
    enable_memory(client)
    owner_id = _admin_id(engine)

    cases = (
        ('项目目标是什么？', '项目目标是什么？', 'question_not_assertion'),
        ('如果项目决定用 Rust。', '如果项目决定用 Rust。', 'hypothetical_not_assertion'),
        ('他叫林舟。', '他叫林舟。', 'third_party_not_assertion'),
    )
    for text, quote, expected in cases:
        result, _, _, _ = direct_apply(engine, settings, owner_id, text,
            [op(value='候选值', quote=quote)])
        assert result['applied'] == 0, text
        assert any(row.get('reason') == expected for row in result['outcomes']), text

    # A first-person statement with a literal quote is still applied.
    result, _, _, _ = direct_apply(engine, settings, owner_id, '我喜欢简洁回答',
        [op(attribute='general.fact', value='喜欢简洁回答', quote='我喜欢简洁回答')])
    assert result['applied'] == 1
    with Session(engine) as db:
        assert db.scalar(select(func.count()).select_from(MemoryItem)) == 1


def test_only_explicit_statement_can_create_a_topic(world):  # noqa: F811
    client, _, engine, _, settings = world
    configure_qa(settings)
    enable_memory(client)
    owner_id = _admin_id(engine)

    def project_op(quote, name):
        return op(attribute='project.goal', value='上线', scope='topic',
                  new_topic_name=name, explicit_topic=True, quote=quote)

    for text, quote, reason in (
        ('项目目标是什么？', '项目目标是什么？', 'question_not_assertion'),
        ('如果项目目标是在九月上线', '如果项目目标是在九月上线', 'hypothetical_not_assertion'),
        ('他说项目目标是在九月上线', '他说项目目标是在九月上线', 'reported_not_assertion'),
    ):
        result, _, _, _ = direct_apply(engine, settings, owner_id, text,
                                       [project_op(quote, '不该创建的项目')])
        assert result['applied'] == 0
        assert any(row.get('reason') == reason for row in result['outcomes'])
        with Session(engine) as db:
            assert db.scalar(select(func.count()).select_from(MemoryTopic)) == 0

    result, _, _, _ = direct_apply(engine, settings, owner_id, '项目目标是在九月上线',
                                   [project_op('项目目标是在九月上线', '九月项目')])
    assert result['applied'] == 1
    with Session(engine) as db:
        topic = db.scalar(select(MemoryTopic))
        item = db.scalar(select(MemoryItem))
        assert topic is not None and topic.name == '九月项目'
        assert item.topic_id == topic.id


def test_attribute_aliases_extension_append_only_and_identity(world):  # noqa: F811
    client, _, engine, _, settings = world
    configure_qa(settings)
    enable_memory(client)
    owner_id = _admin_id(engine)

    result, _, _, _ = direct_apply(engine, settings, owner_id, '我的名字是林舟',
        [op(attribute='名字', value='林舟', quote='我的名字是林舟')])
    assert result['applied'] == 1
    with Session(engine) as db:
        item = db.scalar(select(MemoryItem))
        assert item.attribute_key == 'profile.name'
    # A synonymous attribute adds support to the same identity.
    result, _, _, _ = direct_apply(engine, settings, owner_id, '我叫林舟',
        [op(attribute='姓名', value='林舟', quote='我叫林舟', action='create')])
    assert any(row.get('status') == 'support_added' for row in result['outcomes'])
    with Session(engine) as db:
        assert db.scalar(select(func.count()).select_from(MemoryItem)) == 1
        assert db.scalar(select(func.count()).select_from(MemoryRevision)) == 1

    # Unknown attribute is a controlled extension with append-only semantics:
    # a differing value creates a pending conflict instead of overwriting.
    result, _, _, _ = direct_apply(engine, settings, owner_id, '我的穿衣尺码是 M',
        [op(attribute='穿衣尺码', value='M', quote='我的穿衣尺码是 M')])
    assert result['applied'] == 1
    with Session(engine) as db:
        extension = db.scalar(select(MemoryItem).where(
            MemoryItem.attribute_key.like('custom.%')))
        assert extension is not None
    result, _, _, _ = direct_apply(engine, settings, owner_id, '我的穿衣尺码是 L',
        [op(attribute='穿衣尺码', value='L', quote='我的穿衣尺码是 L')])
    assert result['conflicts'] == 1
    with Session(engine) as db:
        extension = db.scalar(select(MemoryItem).where(
            MemoryItem.attribute_key.like('custom.%')).with_for_update())
        assert extension.conflict_pending is True
        current = db.get(MemoryRevision, extension.current_revision_id)
        assert current.value['text'] == 'M'
        assert db.scalar(select(MemoryConflict).where(
            MemoryConflict.item_id == extension.id)).status == 'pending'

    # A third-party statement is not the owner's fact.  Model-provided identity
    # is untrusted, so it must not create a separate "friend" memory either.
    result, _, _, _ = direct_apply(engine, settings, owner_id, '我朋友叫林舟',
        [op(value='林舟', identity='friend:林舟', quote='我朋友叫林舟')])
    assert result['applied'] == 0
    assert any(row.get('reason') == 'third_party_not_assertion'
               for row in result['outcomes'])
    with Session(engine) as db:
        assert db.scalar(select(func.count()).select_from(MemoryItem).where(
            MemoryItem.identity_key == 'friend:林舟')) == 0


def test_corrections_multi_value_events_and_stale_sources(world):  # noqa: F811
    client, _, engine, _, settings = world
    configure_qa(settings)
    enable_memory(client)
    owner_id = _admin_id(engine)

    result, _, _, _ = direct_apply(engine, settings, owner_id, '我叫林舟',
        [op(value='林舟', quote='我叫林舟')], source_seq=2_000_000)
    assert result['applied'] == 1
    result, _, _, _ = direct_apply(engine, settings, owner_id, '不对，我叫林舟川',
        [op(value='林舟川', quote='我叫林舟川', update_kind='correction')],
        source_seq=2_000_100)
    assert result['applied'] == 1
    with Session(engine) as db:
        item = db.scalar(select(MemoryItem))
        current = db.get(MemoryRevision, item.current_revision_id)
        revisions = db.scalars(select(MemoryRevision).where(
            MemoryRevision.item_id == item.id).order_by(MemoryRevision.revision_no)).all()
        assert current.value['text'] == '林舟川' and current.revision_no == 2
        assert [row.status for row in revisions] == ['superseded', 'current']
        assert revisions[0].value['text'] == '林舟'

    # A late old source cannot overwrite the newer decision.
    result, _, _, _ = direct_apply(engine, settings, owner_id, '我叫林舟',
        [op(value='林舟', quote='我叫林舟', update_kind='correction')],
        source_seq=1_000_000)
    assert any(row.get('reason') == 'stale_source' for row in result['outcomes'])
    with Session(engine) as db:
        assert db.scalar(select(MemoryRevision).where(
            MemoryRevision.status == 'current')).value['text'] == '林舟川'

    # Multi-value skills add and remove only the named member.
    direct_apply(engine, settings, owner_id, '我会 Python',
        [op(attribute='profile.skill', value={'values': ['Python']}, quote='我会 Python')])
    direct_apply(engine, settings, owner_id, '我还会 Go',
        [op(attribute='profile.skill', value={'values': ['Go']}, action='add_value',
           quote='我还会 Go')])
    with Session(engine) as db:
        skill = db.scalar(select(MemoryItem).where(MemoryItem.attribute_key == 'profile.skill'))
        assert db.get(MemoryRevision, skill.current_revision_id).value['values'] == ['Go', 'Python']
    direct_apply(engine, settings, owner_id, '我不再使用 Python',
        [op(attribute='profile.skill', value={'values': ['Python']}, action='remove_value',
           quote='我不再使用 Python')])
    with Session(engine) as db:
        skill = db.scalar(select(MemoryItem).where(MemoryItem.attribute_key == 'profile.skill'))
        assert db.get(MemoryRevision, skill.current_revision_id).value['values'] == ['Go']

    # Events with distinct source sequences stay distinct records.
    direct_apply(engine, settings, owner_id, '昨天发布了 1.0',
        [op(attribute='event.occurred', value={'summary': '发布 1.0'}, assertion_kind='event',
           quote='昨天发布了 1.0')], source_seq=3_000_000)
    direct_apply(engine, settings, owner_id, '今天发布了 1.1',
        [op(attribute='event.occurred', value={'summary': '发布 1.1'}, assertion_kind='event',
           quote='今天发布了 1.1')], source_seq=3_000_100)
    with Session(engine) as db:
        events = db.scalars(select(MemoryItem).where(
            MemoryItem.attribute_key == 'event.occurred')).all()
        assert len(events) == 2


def test_validity_history_and_disabled_history_checks(world):  # noqa: F811
    client, _, engine, _, settings = world
    configure_qa(settings)
    enable_memory(client)
    owner_id = _admin_id(engine)

    past_from = (datetime.now(UTC) - timedelta(days=30)).isoformat()
    past_to = (datetime.now(UTC) - timedelta(days=1)).isoformat()
    # Structured validity is server-verified against explicit source dates.
    source_text = (f'这个决定从{past_from[:10]}开始生效，'
                   f'有效期至{past_to[:10]}。')
    direct_apply(engine, settings, owner_id, source_text, [
        op(attribute='general.fact', value={'text': '这个决定'}, scope='global',
           identity='decision:jan', valid_from=past_from, valid_to=past_to,
           quote=source_text)])
    with Session(engine) as db:
        item = db.scalar(select(MemoryItem))
        current = db.get(MemoryRevision, item.current_revision_id)
        assert current.valid_to is not None

    async def read():
        async with client.app.state.session_factory() as db:
            current_rows = await eligible_items(db, owner_id, topic_ids=None)
            history_rows = await history_revisions(db, owner_id, item.id)
            return current_rows, history_rows
    current_rows, history_rows = run_async(read())
    assert all(row['item_id'] != item.id for row in current_rows)
    assert [row['revision_no'] for row in history_rows] == [1]

    client.patch(f'/api/v1/memory/items/{item.id}', json={
        'enabled': False, 'expected_version': item.version})
    current_rows, history_rows = run_async(read())
    assert current_rows == [] and history_rows == []

    # A manually inserted stale projection is never used as fallback.
    from app.modules.memory.models import MemoryProjection
    with Session(engine) as db:
        topic = MemoryTopic(owner_id=owner_id, name='投影测试')
        db.add(topic)
        db.flush()
        db.add(MemoryProjection(owner_id=owner_id, topic_id=topic.id, status='active',
                                revision_ids=[str(uuid4())], content='陈旧正文'))
        db.commit()
        topic_id = topic.id

    async def projection():
        async with client.app.state.session_factory() as db:
            return await eligible_projection(db, owner_id, topic_id)
    assert run_async(projection()) is None


def test_conflict_resolution_and_direct_correction(world):  # noqa: F811
    client, _, engine, _, settings = world
    configure_qa(settings)
    enable_memory(client)
    owner_id = _admin_id(engine)

    direct_apply(engine, settings, owner_id, '我叫林舟',
        [op(value='林舟', quote='我叫林舟')])
    direct_apply(engine, settings, owner_id, '我叫林舟川',
        [op(value='林舟川', quote='我叫林舟川')])
    item = client.get('/api/v1/memory/items?status=conflict').json()['items'][0]
    assert item['conflict_pending'] is True
    assert client.get('/api/v1/memory/items?status=active').json()['items'] == []
    conflicts = client.get('/api/v1/memory/conflicts?status=pending').json()
    assert len(conflicts) == 1
    conflict = conflicts[0]
    revisions = {row['text']: row['id'] for row in conflict['revisions']}
    resolved = client.post(f"/api/v1/memory/conflicts/{conflict['id']}/resolve", json={
        'revision_id': revisions['林舟川'], 'expected_version': conflict['version']})
    assert resolved.status_code == 200, resolved.text
    current = client.get('/api/v1/memory/items/' + item['id']).json()
    assert current['current_revision']['text'] == '林舟川'
    assert current['status'] == 'active' and current['conflict_pending'] is False

    # Explicit correction creates a new current revision directly.
    direct_apply(engine, settings, owner_id, '不对，我叫林舟川川',
        [op(value='林舟川川', quote='我叫林舟川川', update_kind='correction')])
    current = client.get('/api/v1/memory/items/' + item['id']).json()
    assert current['current_revision']['text'] == '林舟川川'
    assert len(client.get('/api/v1/memory/conflicts?status=pending').json()) == 0
