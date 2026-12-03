"""Deterministic PG policy/storage tests. Seeded records are not model results."""
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import pytest

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.modules.accounts.models import Account
from app.modules.conversations.models import Message, QASession
from app.modules.memory import evidence, policy, repository
from app.modules.memory.compiler import compile_packet
from app.modules.memory.contracts import ExtractedOperation
from app.modules.memory.jobs import process_memory_job, _all_manifests
from app.modules.memory.models import (MemoryJob, MemoryRevisionSupport, MemorySource,
    MemoryProjection, MemoryUseManifest, MemoryTombstone)
from app.modules.memory.service import _manifest_refs_live
from support.generations_postgres import world  # noqa: F401
from support.memory import (configure_qa, enable_memory, direct_apply, create_run,
    create_topic, run_async, op, cleanup_job, ask, new_session)


def setup(world):
    configure_qa(world[4])  # No model is invoked in this module.
    enable_memory(world[0])
    with Session(world[2]) as db:
        return db.scalar(select(Account.id).where(Account.username == 'testadmin'))


def read_items(world, owner):
    async def read():
        async with world[0].app.state.session_factory() as db:
            return await repository.eligible_items(db, owner, topic_ids=[])
    return run_async(read())


def seed_claim(world, owner):
    text = '我日常使用 PowerShell；仅在本机开发时适用。'
    operation = ExtractedOperation(attribute='profile.skill', scope='global',
        value={'values':['PowerShell']}, conditions=['仅在本机开发时适用'], quote=text,
        server_unit_id='u001', field_evidence=[
            dict(path='/value/values/0',unit_id='u001',quote='PowerShell'),
            dict(path='/conditions/0',unit_id='u001',quote='仅在本机开发时适用')])
    # direct_apply intentionally tests the legacy deterministic application seam;
    # v2 requires server units, so insert a verifiable map on its stored support.
    result, mid, source_id, job_id = direct_apply(world[2], world[4], owner, text,
        [op(attribute='profile.skill',value={'values':['PowerShell']},
            conditions=['仅在本机开发时适用'],quote=text)])
    assert result['applied'] or result['supports']
    proof = evidence.build_map(text, policy.sha(text), operation, operation.value,
        operation.conditions, units=evidence.make_units(text, world[4]))
    with Session(world[2]) as db, db.begin():
        support = db.scalar(select(MemoryRevisionSupport).where(MemoryRevisionSupport.source_id == source_id))
        support.evidence_map = proof
        revision_id = support.revision_id
        job = db.get(MemoryJob, job_id)
        job.status = 'succeeded'
        job.capture_report = {'version':1,'units':[{'claim_revision_ids':[str(revision_id)]}]}
    return mid, source_id, job_id, revision_id


def test_sources_or_fields_and_withdrawal_and_send_time_recheck(world):
    owner = setup(world)
    _, first, _, revision = seed_claim(world, owner)
    second_mid, second, _, same_revision = seed_claim(world, owner)
    assert revision == same_revision and len(read_items(world, owner)) == 1
    with Session(world[2]) as db, db.begin():
        a = db.scalar(select(MemoryRevisionSupport).where(MemoryRevisionSupport.source_id == first))
        b = db.scalar(select(MemoryRevisionSupport).where(MemoryRevisionSupport.source_id == second))
        a.evidence_map = {**a.evidence_map,'fields':a.evidence_map['fields'][:1]}
        b.evidence_map = {**b.evidence_map,'fields':b.evidence_map['fields'][1:]}
        second_sid = db.get(Message, second_mid).session_id
    assert len(read_items(world, owner)) == 1
    _, run = create_run(world[2], owner, question='我使用什么工具？')
    async def compile_and_check():
        async with world[0].app.state.session_factory() as db:
            packet = await compile_packet(db, world[4], owner_id=owner, run_id=run,
                question='我使用什么工具？',topic=None)
            await db.commit()
            return packet.manifest_id
    manifest_id = run_async(compile_and_check())
    assert manifest_id
    assert world[0].delete('/api/v1/sessions/' + str(second_sid)).status_code == 204
    assert read_items(world, owner) == []
    async def recheck():
        async with world[0].app.state.session_factory() as db:
            manifest = await db.get(MemoryUseManifest, manifest_id)
            return await _manifest_refs_live(db, owner, manifest)
    assert run_async(recheck()) is False


def test_delete_masks_every_span_and_projection_state_and_more_than_5000_manifests(world):
    owner = setup(world)
    _, _, job_id, revision = seed_claim(world, owner)
    item = world[0].get('/api/v1/memory/items?status=active').json()['items'][0]
    topic = create_topic(world[0], '清理主题')
    _, run = create_run(world[2], owner)
    with Session(world[2]) as db, db.begin():
        # The item is global; projections referencing it must still be erased.
        for status in ('active','invalidated','superseded'):
            db.add(MemoryProjection(owner_id=owner,topic_id=UUID(topic['id']),status=status,
                revision_ids=[str(revision)],content='PowerShell 仅在本机开发时适用'))
        for index in range(5005):
            db.add(MemoryUseManifest(owner_id=owner,run_id=run,call_id=uuid4(),packet_epoch=1,
                revision_refs=[dict(item_id=item['id'],revision_id=str(revision))],
                status=('compiled','admitted','unknown','completed','failed')[index % 5],
                created_at=datetime.now(UTC)-timedelta(days=index)))
    deleted = world[0].delete('/api/v1/memory/items/'+item['id']+'?expected_version='+str(item['version']))
    assert deleted.status_code == 200, deleted.text
    with Session(world[2]) as db:
        assert db.get(MemoryJob,job_id).capture_report['units'][0]['claim_revision_ids'] == []
        tombstone = db.scalar(select(MemoryTombstone))
        assert len(tombstone.claim_spans) == 2
        assert all(row.evidence_map is None for row in db.scalars(select(MemoryRevisionSupport)))
        cleanup = cleanup_job(world[2],UUID(deleted.json()['id']))
    process_memory_job(world[4],cleanup)
    with Session(world[2]) as db:
        manifests = list(_all_manifests(db,owner))
        assert len(manifests) == 5005
        assert all('已删除' in (row.notice or '') for row in manifests)
        assert all(not p.content and not p.revision_ids for p in db.scalars(select(MemoryProjection)))


def test_request_scope_is_frozen_without_directory_or_implicit_topic_switch(world):
    owner = setup(world)
    a,b,c = [create_topic(world[0],name) for name in ('项目甲','项目乙','项目丙')]
    sid = new_session(world[0])
    _, response = ask(world[0], '请比较项目甲与项目乙的历史决定。',session_id=sid)
    with Session(world[2]) as db:
        run = db.get(Message,UUID(response['assistant_message']['id']))
        scope = run.execution_context['memory_read_scope']
        assert set(scope['allowed_topic_ids']) == {a['id'],b['id']}
        assert c['id'] not in str(scope) and '项目丙' not in str(scope)
        assert scope['request_sha256'] == policy.sha('请比较项目甲与项目乙的历史决定。')
        assert db.get(QASession,UUID(sid)).memory_topic_id is None
    _, negative = ask(world[0],'不要读取所有项目，也不要读取项目丙。')
    with Session(world[2]) as db:
        run = db.get(Message,UUID(negative['assistant_message']['id']))
        assert run.execution_context['memory_read_scope']['allowed_topic_ids'] == []


@pytest.mark.parametrize('broken', ['source_workspace','source_revoked','message_role',
    'conversation_owner','conversation_workspace','conversation_deleted','message_hash',
    'account_disabled','subject_disabled'])
def test_complete_proof_never_bypasses_live_source_chain(world, broken):
    owner = setup(world)
    mid, source_id, _, _ = seed_claim(world, owner)
    assert read_items(world, owner)
    from app.modules.memory.models import MemorySubject
    from support.memory import create_member
    other = create_member(world[2], 'other-source-owner') if broken == 'conversation_owner' else None
    with Session(world[2]) as db, db.begin():
        source, message = db.get(MemorySource,source_id), db.get(Message,mid)
        conversation = db.get(QASession,message.session_id)
        if broken == 'source_workspace': source.workspace_id = uuid4()
        elif broken == 'source_revoked': source.status = 'revoked'
        elif broken == 'message_role': message.role = 'assistant'
        elif broken == 'conversation_owner': conversation.principal_id = other
        elif broken == 'conversation_workspace': conversation.workspace_id = uuid4()
        elif broken == 'conversation_deleted': conversation.deleted_at = datetime.now(UTC)
        elif broken == 'message_hash': message.content += '已修改'
        elif broken == 'account_disabled': db.get(Account,owner).enabled = False
        elif broken == 'subject_disabled': db.get(MemorySubject,owner).enabled = False
    assert read_items(world, owner) == []
