"""Repair regression tests for the review findings PM-R01 through PM-R07.

These tests deliberately exercise the production paths: the QA execution
adapter, the capture transaction, cleanup verification and the recall compiler.
The first run of this file is preserved as pre-fix failure evidence.
"""
import asyncio
import json
import threading
import time
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import pytest
from sqlalchemy import select, text
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from app.modules.accounts.models import Account
from app.modules.conversations.models import Message, QASession
from app.modules.memory import policy, repository
from app.modules.memory import service as memory_service
from app.modules.memory.capture import apply_extraction
from app.modules.memory.compiler import compile_packet
from app.modules.memory.jobs import process_memory_job
from app.modules.memory.models import (
    MemoryItem, MemoryJob, MemoryRevision, MemoryRevisionSupport, MemorySource,
    MemorySubject, MemoryTombstone, MemoryTopic, MemoryUseManifest,
)
from app.modules.qa.executor import Execution, Executor
from support.generations_postgres import world  # noqa: F401
from support.memory import (
    ask, capture_job, cleanup_job, configure_qa, create_run, create_topic, direct_apply,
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


# ---------------------------------------------------------------------------
# PM-R01: send admission must be one-shot and linearized with the transport.
# ---------------------------------------------------------------------------


def test_admission_permit_is_one_shot(world):  # noqa: F811
    client, _, engine, _, settings = world
    configure_qa(settings)
    enable_memory(client)
    owner_id = _admin_id(engine)
    direct_apply(engine, settings, owner_id, '我叫林舟', [op(value='林舟', quote='我叫林舟')])
    _, run_id = create_run(engine, owner_id, question='我叫什么？')
    packet = _compile(world, owner_id, run_id, '我叫什么？')
    assert packet.manifest_id is not None
    first = _admit(world, owner_id, packet.manifest_id)
    second = _admit(world, owner_id, packet.manifest_id)
    assert first['status'] == 'admitted'
    assert second['status'] == 'rejected'
    assert second['reason'] in ('already_admitted', 'permit_consumed')


class _RacingModels:
    """A transport that lets an independent revocation race the first byte."""

    def __init__(self, factory, owner_id, events):
        self.factory, self.owner_id, self.events = factory, owner_id, events
        self.prompts = []
        self.revocation_done_at_transport = None
        self.output = '我是林舟。'

    async def _revoke(self):
        async with self.factory() as db:
            subject = await db.scalar(select(MemorySubject).where(
                MemorySubject.owner_id == self.owner_id).with_for_update())
            subject.enabled = False
            subject.consent_generation += 1
            subject.revocation_epoch += 1
            await db.commit()
        self.events.append('revocation_committed')

    async def stream(self, messages, *, max_output_tokens=None):
        self.prompts.append(messages)
        from support.memory_transport import simulate_memory_body_send
        revocation = None

        async def before_body():
            nonlocal revocation
            revocation = asyncio.create_task(self._revoke())
            await asyncio.sleep(0.05)
            self.events.append('transport_started')
            self.revocation_done_at_transport = revocation.done()

        # This controlled seam tests application ordering only. Real body-write
        # and cancellation evidence lives in test_memory_transport_postgres.
        await simulate_memory_body_send(messages, before_body=before_body)
        yield self.output[:4]
        await revocation
        yield self.output[4:]


def test_transport_start_is_linearized_with_revocation(world):  # noqa: F811
    client, _, engine, _, settings = world
    configure_qa(settings)
    enable_memory(client)
    owner_id = _admin_id(engine)
    direct_apply(engine, settings, owner_id, '我叫林舟', [op(value='林舟', quote='我叫林舟')])
    _, response = ask(client, '我叫什么？')
    run_id = UUID(response['assistant_message']['id'])
    events = []
    models = _RacingModels(client.app.state.session_factory, owner_id, events)

    async def go():
        executor = Executor(client.app.state.session_factory, settings)
        claim = await executor.claim()
        assert claim is not None and claim[0] == run_id
        execution = Execution(executor.factory, settings, claim[0], executor.owner, claim[1],
                              models=models, search=None)
        await execution.ensure_memory({})
        assert execution.memory_packet is not None
        assert execution.memory_packet.manifest_id is not None
        prompt = execution.inject_memory([{'role': 'user', 'content': '我叫什么？'}])
        await execution.generate_answer({'prompt_messages': prompt, 'execution_version': 1,
                                         'answer_mode': 'plain', 'mode': 'plain'})
        await execution.finalize_memory()
        return execution
    execution = run_async(go())

    assert 'transport_started' in events and 'revocation_committed' in events
    assert events.index('transport_started') < events.index('revocation_committed')
    assert models.revocation_done_at_transport is False
    assert any('林舟' in str(message.get('content') if isinstance(message, dict)
                            else getattr(message, 'content', '')) for message in models.prompts[0])
    assert execution.memory_stream_started is True
    assert execution.memory_stream_completed is True


def test_capture_holds_subject_lock_across_the_extraction_call(world, monkeypatch):  # noqa: F811
    """R01 background path: revocation cannot interleave with model extraction.

    The worker holds the subject row lock for the whole external call.  A
    second connection using FOR UPDATE NOWAIT must fail while extraction is in
    flight; after release the worker applies normally.
    """
    client, _, engine, _, settings = world
    configure_qa(settings)
    enable_memory(client)
    ask(client, '请记住：我的姓名是林舟')
    job_id = capture_job(engine)
    started, release = threading.Event(), threading.Event()

    def slow_extract(settings, *, text, topics, current_topic, candidates, explicit):
        started.set()
        assert release.wait(timeout=10), 'test did not release extraction'
        return extraction(op(value='林舟', quote='我的姓名是林舟'))

    import app.modules.memory.jobs as jobs_module
    monkeypatch.setattr(jobs_module, 'extract_operations', slow_extract)
    worker = threading.Thread(target=process_memory_job, args=(settings, job_id),
                              daemon=True)
    worker.start()
    try:
        assert started.wait(timeout=10), 'extraction did not start'
        with Session(engine) as db:
            with pytest.raises(OperationalError) as blocked:
                db.execute(text(
                    'SELECT owner_id FROM memory_subjects WHERE owner_id = :owner '
                    'FOR UPDATE NOWAIT'),
                    {'owner': _admin_id(engine)})
            assert 'lock' in str(blocked.value).lower()
    finally:
        release.set()
        worker.join(timeout=15)
    assert not worker.is_alive()
    with Session(engine) as db:
        assert db.get(MemoryJob, job_id).status == 'succeeded'


def test_capture_context_excludes_ineligible_existing_memory(world):  # noqa: F811
    client, _, engine, _, settings = world
    configure_qa(settings)
    enable_memory(client)
    owner_id = _admin_id(engine)
    past_to = (datetime.now(UTC) - timedelta(days=1)).isoformat()
    direct_apply(engine, settings, owner_id, '我住在旧城市', [
        op(attribute='profile.location', value='旧城市', quote='我住在旧城市',
           valid_from=(datetime.now(UTC) - timedelta(days=30)).isoformat(), valid_to=past_to)])
    seen = {}
    import app.modules.memory.jobs as jobs_module
    original = jobs_module.extract_operations

    def capture(settings, *, text, topics, current_topic, candidates, explicit):
        seen['candidates'] = list(candidates)
        return extraction()
    jobs_module.extract_operations = capture
    try:
        ask(client, '请记住：我的常驻地是杭州')
        process_memory_job(settings, capture_job(engine))
    finally:
        jobs_module.extract_operations = original
    values = {row.get('value_text') for row in seen.get('candidates', [])}
    assert '旧城市' not in values


# ---------------------------------------------------------------------------
# PM-R02: deletion barrier uses server-owned identity and the source boundary.
# ---------------------------------------------------------------------------


def test_deletion_barrier_blocks_identity_condition_and_retry_variants(world):  # noqa: F811
    client, _, engine, _, settings = world
    configure_qa(settings)
    enable_memory(client)
    owner_id = _admin_id(engine)
    text_a = '我叫林舟，仅在工作日使用这个名字，大家也叫我林舟先生，我会写作'
    result, message_id, source_id, job_id = direct_apply(
        engine, settings, owner_id, text_a,
        [op(value='林舟', identity='MODEL_BODY_IDENTITY', quote='我叫林舟，仅在工作日使用这个名字')],
        source_seq=100_000)
    assert result['applied'] == 1
    item = client.get('/api/v1/memory/items?status=active').json()['items'][0]
    # The model-provided identity is not authoritative for the item concept.
    assert item['identity_key'] != 'MODEL_BODY_IDENTITY'
    deletion = client.delete(f"/api/v1/memory/items/{item['id']}?expected_version="
                             f"{item['version']}")
    assert deletion.status_code == 200, deletion.text

    with Session(engine) as db:
        source = db.get(MemorySource, source_id)
        message = db.get(Message, message_id)
        subject = db.get(MemorySubject, owner_id)
        variants = [
            op(value='林舟', identity='user_name',
               quote='我叫林舟，仅在工作日使用这个名字'),
            # Same concept and source boundary but a changed condition signature.
            op(value='林舟', conditions=['仅在工作日使用这个名字'],
               quote='我叫林舟，仅在工作日使用这个名字'),
            # A paraphrased value from the same old source.
            op(value='林舟先生', quote='大家也叫我林舟先生'),
        ]
        for candidate in variants:
            outcome = apply_extraction(db, settings=settings, job=db.get(MemoryJob, job_id),
                source=source, message=message, subject=subject, session_topic_id=None,
                operations=[candidate], extracted_text=message.content)
            assert outcome['applied'] == 0, outcome
            assert any(row.get('reason') == 'deleted_source_blocked'
                       for row in outcome['outcomes']), outcome

        # An unrelated attribute from the same old source is not collateral.
        unrelated = apply_extraction(db, settings=settings, job=db.get(MemoryJob, job_id),
            source=source, message=message, subject=subject, session_topic_id=None,
            operations=[op(attribute='profile.skill', value={'values': ['写作']},
                           quote='我会写作')], extracted_text=message.content)
        assert unrelated['applied'] == 1, unrelated
        db.commit()

    # A genuinely new explicit statement above the boundary recreates the item.
    result, _, _, _ = direct_apply(engine, settings, owner_id, '我叫林舟',
        [op(value='林舟', quote='我叫林舟')], source_seq=200_000)
    assert result['applied'] == 1, result
    active = client.get('/api/v1/memory/items?status=active').json()['items']
    assert any(row['attribute_key'] == 'profile.name' and
               row['current_revision']['text'] == '林舟' for row in active)


# ---------------------------------------------------------------------------
# PM-R03: quote and semantic support are mandatory for captured facts.
# ---------------------------------------------------------------------------


def test_capture_rejects_unsupported_and_non_owner_candidates(world):  # noqa: F811
    client, _, engine, _, settings = world
    configure_qa(settings)
    enable_memory(client)
    owner_id = _admin_id(engine)
    cases = (
        ('请记住：我叫林舟。', op(attribute='profile.location', value='从未在原消息提到的城市',
                              quote=''), 'missing_source_span'),
        ('今天心情不错。我叫林舟。', op(attribute='profile.location', value='从未在原消息提到的城市',
                                   quote='今天心情不错'), 'value_not_supported'),
        ('我朋友叫林舟', op(attribute='profile.preferred_name', value='林舟',
                          quote='我朋友叫林舟'), 'third_party_not_assertion'),
        ('我在想如果项目决定用 Rust 会怎样', op(attribute='profile.location', value='Rust',
                                        quote='我在想如果项目决定用 Rust 会怎样'),
         'hypothetical_not_assertion'),
        ('我不叫林舟，我叫周岚', op(value='林舟', quote='我不叫林舟'), 'negated_not_assertion'),
        ('助手说我的姓名是林舟', op(value='林舟', quote='助手说我的姓名是林舟'),
         'reported_not_assertion'),
        ('我住在杭州', op(attribute='profile.location', value='杭州',
                        conditions=['仅限冬季'], quote='我住在杭州'),
         'condition_not_supported'),
    )
    for index, (text_a, candidate, expected) in enumerate(cases):
        result, _, _, _ = direct_apply(engine, settings, owner_id, text_a,
                                       [candidate], source_seq=300_000 + index)
        assert result['applied'] == 0, (text_a, result)
        assert any(row.get('reason') == expected for row in result['outcomes']), (
            text_a, expected, result)

    # A conservative semantic paraphrase that is actually supported still saves.
    result, _, _, _ = direct_apply(engine, settings, owner_id, '请用简洁的方式回答我',
        [op(attribute='preference.response_style', value='喜欢简洁回答',
            quote='请用简洁的方式回答我')])
    assert result['applied'] == 1, result


# ---------------------------------------------------------------------------
# PM-R04: immediate masking, complete cleanup and proof before completed.
# ---------------------------------------------------------------------------


def test_delete_masks_all_controlled_body_fields_immediately(world):  # noqa: F811
    client, _, engine, _, settings = world
    configure_qa(settings)
    enable_memory(client)
    owner_id = _admin_id(engine)
    text_a = '我希望在合成客户 ALPHA 的特殊合同里称呼我合成称呼。'
    result, message_id, source_id, job_id = direct_apply(engine, settings, owner_id, text_a, [
        op(attribute='profile.preferred_name', value='合成称呼', identity='合成称呼',
           conditions=['仅针对合成客户 ALPHA 的特殊合同'], quote=text_a)])
    assert result['applied'] == 1
    item = client.get('/api/v1/memory/items?status=active').json()['items'][0]
    deletion = client.delete(f"/api/v1/memory/items/{item['id']}?expected_version="
                             f"{item['version']}").json()

    with Session(engine) as db:
        row = db.get(MemoryItem, UUID(item['id']))
        assert row.identity_key == ''
        assert row.normalized_scope == {}
        assert row.current_revision_id is None
        tombstone = db.scalar(select(MemoryTombstone).where(
            MemoryTombstone.item_id == UUID(item['id'])))
        payload = json.dumps(tombstone.metadata_json, ensure_ascii=False)
        assert 'identity_key' not in tombstone.metadata_json
        assert '合成称呼' not in payload and 'ALPHA' not in payload
        revisions = db.scalars(select(MemoryRevision).where(
            MemoryRevision.item_id == UUID(item['id']))).all()
        assert revisions
        for revision in revisions:
            assert revision.redacted is True and revision.text_repr == ''
            assert revision.value == {'redacted': True} and revision.conditions == []
        supports = db.scalars(select(MemoryRevisionSupport).where(
            MemoryRevisionSupport.revision_id.in_([revision.id for revision in revisions]))).all()
        assert supports
        assert all(support.span_text is None and support.quote_redacted for support in supports)
        assert db.get(Message, message_id).content == text_a

    detail = client.get('/api/v1/memory/items/' + item['id']).json()
    assert detail['status'] == 'deleted'
    assert detail['identity_key'] is None
    assert all(revision['text'] is None for revision in detail['revisions'])

    process_memory_job(settings, cleanup_job(engine, UUID(deletion['id'])))
    final = client.get('/api/v1/memory/deletions/' + deletion['id']).json()
    assert final['status'] == 'completed'
    assert all(row['status'] == 'completed' for row in final['components'])


def test_cleanup_cannot_mark_completed_without_coverage_proof(world, monkeypatch):  # noqa: F811
    client, _, engine, _, settings = world
    configure_qa(settings)
    enable_memory(client)
    owner_id = _admin_id(engine)
    direct_apply(engine, settings, owner_id, '我叫林舟', [op(value='林舟', quote='我叫林舟')])
    item = client.get('/api/v1/memory/items?status=active').json()['items'][0]
    deletion = client.delete(f"/api/v1/memory/items/{item['id']}?expected_version="
                             f"{item['version']}").json()
    # Inject a residual body field after the delete transaction.  A cleanup
    # that does not actually prove coverage must not report completed.
    with Session(engine) as db, db.begin():
        db.get(MemoryItem, UUID(item['id'])).normalized_scope = {
            'conditions': ['RESIDUAL_BODY_ALPHA']}
    settings.memory_cleanup_max_attempts = 1
    import app.modules.memory.jobs as jobs_module
    original = jobs_module.cleanup_component
    jobs_module.cleanup_component = lambda *args, **kwargs: None
    try:
        process_memory_job(settings, cleanup_job(engine, UUID(deletion['id'])))
    finally:
        jobs_module.cleanup_component = original
    final = client.get('/api/v1/memory/deletions/' + deletion['id']).json()
    assert final['status'] != 'completed'
    assert any(row['status'] != 'completed' for row in final['components'])
    with Session(engine) as db:
        assert db.get(MemoryItem, UUID(item['id'])).normalized_scope == {
            'conditions': ['RESIDUAL_BODY_ALPHA']}


# ---------------------------------------------------------------------------
# PM-R05: topic summaries participate in the same item/budget manifest.
# ---------------------------------------------------------------------------


def test_projection_dependencies_cannot_bypass_item_budget_or_manifest(world):  # noqa: F811
    client, _, engine, _, settings = world
    configure_qa(settings)
    enable_memory(client)
    owner_id = _admin_id(engine)
    topic = create_topic(client, '摘要预算项目')
    topic_id = UUID(topic['id'])
    direct_apply(engine, settings, owner_id, '项目决定使用蓝桥', [
        op(attribute='project.decision', value='蓝桥', scope='topic', topic_id=topic_id,
           quote='项目决定使用蓝桥')])
    direct_apply(engine, settings, owner_id, '项目目标是上线', [
        op(attribute='project.goal', value='上线', scope='topic', topic_id=topic_id,
           quote='项目目标是上线')])
    settings.memory_max_items_per_run = 1
    settings.memory_max_input_bytes = 4800
    packet = _compile(world, owner_id, create_run(engine, owner_id, topic_id=topic_id)[1],
                      '继续这个项目', topic_id)
    assert len(packet.refs) == 1
    prompt = packet.prompt_message['content']
    provided = {ref['value_text'] for ref in packet.refs}
    for value in ('蓝桥', '上线'):
        if value in prompt:
            assert value in provided
    with Session(engine) as db:
        manifest = db.get(MemoryUseManifest, packet.manifest_id)
        manifest_values = {str(ref.get('revision_id')) for ref in manifest.revision_refs}
    assert {str(ref['revision_id']) for ref in packet.refs} <= manifest_values
    settings.memory_max_items_per_run = 8


# ---------------------------------------------------------------------------
# PM-R06: reason-only-in-source is expanded within owner/topic/purpose bounds.
# ---------------------------------------------------------------------------


def test_reason_gap_expands_qualified_source_excerpts(world):  # noqa: F811
    client, _, engine, _, settings = world
    configure_qa(settings)
    enable_memory(client)
    owner_id = _admin_id(engine)
    topic = create_topic(client, '来源原因项目')
    topic_id = UUID(topic['id'])
    text_a = '项目决定使用蓝桥，因为成本考虑 SOURCE_REASON_ONLY，所以采用这个方案。'
    direct_apply(engine, settings, owner_id, text_a, [
        op(attribute='project.decision', value='蓝桥', scope='topic', topic_id=topic_id,
           quote='项目决定使用蓝桥')])
    packet = _compile(world, owner_id, create_run(engine, owner_id, topic_id=topic_id)[1],
                      '之前为什么采用这个方案？', topic_id)
    assert packet.status == 'compiled', packet
    prompt = packet.prompt_message['content']
    assert 'SOURCE_REASON_ONLY' in prompt
    excerpts = [ref for ref in packet.refs if ref.get('mode') == 'source_excerpt']
    assert excerpts and excerpts[0].get('source_id') is not None
    with Session(engine) as db:
        manifest = db.get(MemoryUseManifest, packet.manifest_id)
    assert any(ref.get('mode') == 'source_excerpt' and ref.get('source_id')
               for ref in manifest.revision_refs)

    ordinary = _compile(world, owner_id, create_run(engine, owner_id, topic_id=topic_id)[1],
                        '继续这个项目', topic_id)
    assert 'SOURCE_REASON_ONLY' not in (ordinary.prompt_message or {}).get('content', '')


# ---------------------------------------------------------------------------
# PM-R07: one cancellable deadline covers recall, supplement and projection.
# ---------------------------------------------------------------------------


def test_recall_deadline_cancels_slow_queries_and_releases_the_connection(world):  # noqa: F811
    client, _, engine, _, settings = world
    configure_qa(settings)
    enable_memory(client)
    owner_id = _admin_id(engine)
    direct_apply(engine, settings, owner_id, '我叫林舟', [op(value='林舟', quote='我叫林舟')])
    original = repository.eligible_items

    async def slow(db, *args, **kwargs):
        await db.execute(text('select pg_sleep(0.5)'))
        return []
    repository.eligible_items = slow
    settings.memory_recall_timeout_seconds = 0.05
    try:
        started = time.monotonic()
        packet = _compile(world, owner_id, create_run(engine, owner_id)[1], '我叫什么？')
        elapsed = time.monotonic() - started
    finally:
        repository.eligible_items = original
        settings.memory_recall_timeout_seconds = 0.3
    assert packet.status == 'degraded' and packet.reason == 'recall_timeout'
    assert elapsed < 0.3, elapsed
    factory = client.app.state.session_factory
    async_engine = factory.kw['bind']

    async def still_usable():
        async with factory() as db:
            assert await db.scalar(text('select 1')) == 1
        return async_engine.pool.checkedout()
    assert run_async(still_usable()) == 0


def test_shared_deadline_covers_history_supplement(world):  # noqa: F811
    client, _, engine, _, settings = world
    configure_qa(settings)
    enable_memory(client)
    owner_id = _admin_id(engine)
    topic = create_topic(client, '补查时限项目')
    topic_id = UUID(topic['id'])
    direct_apply(engine, settings, owner_id, '项目决定使用蓝桥', [
        op(attribute='project.decision', value='蓝桥', scope='topic', topic_id=topic_id,
           quote='项目决定使用蓝桥')])
    original = repository.history_revisions

    async def slow(*args, **kwargs):
        await asyncio.sleep(0.25)
        return []
    repository.history_revisions = slow
    settings.memory_recall_timeout_seconds = 0.05
    try:
        started = time.monotonic()
        packet = _compile(world, owner_id, create_run(engine, owner_id, topic_id=topic_id)[1],
                          '之前为什么采用这个方案？', topic_id)
        elapsed = time.monotonic() - started
    finally:
        repository.history_revisions = original
        settings.memory_recall_timeout_seconds = 0.3
    assert packet.status == 'degraded' and packet.reason == 'recall_timeout'
    assert elapsed < 0.2, elapsed
