"""PM-CAP05: temporary brevity requests are not long-term preferences.

Multiple per-question brevity instructions must not accumulate into a saved
preference.  Explicit statements may be summarized only when every dependency
still has owner-eligible user support.  Assistant self-assessment and user
silence are not evidence.
"""
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.modules.accounts.models import Account
from app.modules.memory.models import (
    MemoryItem, MemoryProjection, MemoryRevision, MemoryRevisionSupport,
)
from support.generations_postgres import world  # noqa: F401
from support.memory import configure_qa, direct_apply, enable_memory, op


def _admin_id(engine):
    with Session(engine) as db:
        return db.scalar(select(Account.id).where(Account.username == 'testadmin'))


def test_repeated_question_scoped_brevity_is_not_a_long_term_preference(world):  # noqa: F811
    client, _, engine, _, settings = world
    configure_qa(settings)
    enable_memory(client)
    owner_id = _admin_id(engine)
    for index in range(3):
        result, _, _, _ = direct_apply(engine, settings, owner_id, '本题简短，请直接给结论',
            [op(attribute='preference.response_style', value='喜欢简短回答',
                quote='本题简短')], source_seq=410_000 + index)
        assert result['applied'] == 0
        assert any(row.get('reason') == 'value_not_supported'
                   for row in result['outcomes'])
    with Session(engine) as db:
        assert db.scalar(select(func.count()).select_from(MemoryItem)) == 0
        assert db.scalar(select(func.count()).select_from(MemoryProjection)) == 0


def test_explicit_statements_make_a_supported_summary_but_self_and_silence_do_not(world):  # noqa: F811
    client, _, engine, _, settings = world
    configure_qa(settings)
    enable_memory(client)
    owner_id = _admin_id(engine)

    result, _, _, _ = direct_apply(engine, settings, owner_id, '项目甲的里程碑是九月上线',
        [op(attribute='项目里程碑', value='九月上线', scope='topic',
            new_topic_name='项目甲', explicit_topic=True,
            quote='项目甲的里程碑是九月上线')])
    assert result['applied'] == 1
    result, _, _, _ = direct_apply(engine, settings, owner_id, '项目甲的负责人是周岚',
        [op(attribute='项目负责人', value='周岚', scope='topic',
            topic_name='项目甲', quote='项目甲的负责人是周岚')])
    assert result['applied'] == 1

    with Session(engine) as db:
        projection = db.scalar(select(MemoryProjection).where(
            MemoryProjection.owner_id == owner_id,
            MemoryProjection.status == 'active'))
        assert projection is not None
        assert '九月上线' in projection.content and '周岚' in projection.content
        revision_ids = projection.revision_ids
        assert len(revision_ids) == 2
        for revision_id in revision_ids:
            assert db.scalar(select(func.count()).select_from(MemoryRevisionSupport).where(
                MemoryRevisionSupport.revision_id == revision_id)) == 1
        before = db.scalar(select(func.count()).select_from(MemoryItem))

    # An assistant's self-assessment is not a user source.
    result, _, _, _ = direct_apply(engine, settings, owner_id,
        '用户喜欢简短回答，本项目已通过记忆验证。',
        [op(attribute='preference.response_style', value='喜欢简短回答',
            quote='用户喜欢简短回答')], role='assistant')
    assert result['applied'] == 0
    assert any(row.get('reason') == 'source_not_user' for row in result['outcomes'])

    # User silence adds nothing; the summary stays backed by the same two
    # explicit statements.
    with Session(engine) as db:
        assert db.scalar(select(func.count()).select_from(MemoryItem)) == before
        projection = db.scalar(select(MemoryProjection).where(
            MemoryProjection.owner_id == owner_id,
            MemoryProjection.status == 'active'))
        assert len(projection.revision_ids) == 2
        assert db.scalar(select(func.count()).select_from(MemoryRevision).where(
            MemoryRevision.redacted.is_(True))) == 0
