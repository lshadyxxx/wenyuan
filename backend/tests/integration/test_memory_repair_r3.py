"""PM-C01..PM-C03 third-review regressions.

The first run of this file against HEAD ``1c4c8c4`` is preserved as pre-fix
evidence.  These tests exercise the production capture path, the production
item disable/delete routes, the real compiler, the run-detail view, the real
cleanup components and migration 0020's actual backfill function.  No model or
shared service is contacted.
"""
import importlib.util
from datetime import UTC, datetime
from pathlib import Path
from uuid import UUID, uuid4

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.modules.conversations.models import Message
from app.modules.memory import service as memory_service
from app.modules.memory.compiler import compile_packet
from app.modules.memory.jobs import cleanup_component
from app.modules.memory.models import (
    MemoryDeletion, MemoryItem, MemoryRevision, MemoryTombstone, MemoryTopic,
)
from support.generations_postgres import world  # noqa: F401
from support.memory import (
    create_member, create_run, create_topic, direct_apply, enable_memory, op,
    run_async, configure_qa,
)

ROOT = Path(__file__).resolve().parents[3]


def _compile(world, owner_id, run_id, question, topic_id=None):  # noqa: F811
    async def go():
        async with world[0].app.state.session_factory() as db:
            topic = await db.get(MemoryTopic, topic_id) if topic_id else None
            packet = await compile_packet(db, world[4], owner_id=owner_id, run_id=run_id,
                                          question=question, topic=topic)
            await db.commit()
            return packet
    return run_async(go())


def _manifest(world, owner_id, question='继续这个项目', topic_id=None):  # noqa: F811
    _, run_id = create_run(world[2], owner_id, topic_id=topic_id, question=question)
    packet = _compile(world, owner_id, run_id, question, topic_id)
    assert packet.manifest_id is not None, packet
    return packet


def _item(client, attribute_key, status='active'):
    rows = client.get(f'/api/v1/memory/items?status={status}').json()['items']
    return next(row for row in rows if row['attribute_key'] == attribute_key)


def _disable_item(client, row):
    response = client.patch(f"/api/v1/memory/items/{row['id']}",
                            json={'enabled': False, 'expected_version': row['version']})
    assert response.status_code == 200, response.text
    return response.json()


def _delete_item(client, row):
    response = client.delete(f"/api/v1/memory/items/{row['id']}?expected_version={row['version']}")
    assert response.status_code == 200, response.text
    return response.json()


def _owner(engine, label):
    return create_member(engine, f'{label}-{uuid4().hex[:10]}')


def _migration_0020():
    spec = importlib.util.spec_from_file_location(
        'migration0020_for_r3', ROOT / 'backend/migrations/versions/0020_memory_claim_spans.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _legacy_cleanup(engine, item_id):
    """Turn a new-shape deletion into the exact post-0019-cleanup shape.

    The tombstone has no coordinates, every cleanup component has physically
    removed the deleted item's support rows, and 0020's real backfill function
    then runs.  The resulting ``[]`` is *not* proof that nothing was deleted.
    """
    with Session(engine) as db, db.begin():
        tombstone = db.scalar(select(MemoryTombstone).where(
            MemoryTombstone.item_id == UUID(str(item_id))))
        assert tombstone is not None
        tombstone.claim_spans = []
        deletion = db.get(MemoryDeletion, tombstone.deletion_id)
        for component in memory_service.COMPONENTS:
            cleanup_component(db, deletion, component)
        db.flush()
        _migration_0020()._backfill_claim_spans(db.connection())
        db.flush()
        db.refresh(tombstone)
        assert tombstone.claim_spans == [], tombstone.claim_spans
        assert tombstone.metadata_json == {'reason': 'user_deleted'}, tombstone.metadata_json
        return str(tombstone.id)


def _legacy_without_cleanup(engine, item_id):
    """A pre-0020 tombstone whose surviving support rows still name its source."""
    with Session(engine) as db, db.begin():
        tombstone = db.scalar(select(MemoryTombstone).where(
            MemoryTombstone.item_id == UUID(str(item_id))))
        assert tombstone is not None
        tombstone.claim_spans = []
        return str(tombstone.id)


# ---------------------------------------------------------------------------
# PM-C01: the actual excerpt window is eligibility-scoped, not just its anchor.
# ---------------------------------------------------------------------------


def test_excerpt_excludes_disabled_name_but_keeps_reason(world):  # noqa: F811
    client, _, engine, _, settings = world
    configure_qa(settings)
    enable_memory(client)
    owner_id = _admin_id(client, engine)
    topic_id = UUID(create_topic(client, '甲项目')['id'])
    source_text = '我叫林舟。甲项目决定采用 Rust，因为团队熟悉。'
    result, _, _, _ = direct_apply(engine, settings, owner_id, source_text, [
        op(value='林舟', quote='我叫林舟'),
        op(attribute='project.decision', scope='topic', topic_id=topic_id,
           value='采用 Rust', quote='甲项目决定采用 Rust'),
    ], topic_id=topic_id)
    assert result['applied'] == 2, result
    _disable_item(client, _item(client, 'profile.name'))

    packet = _manifest(world, owner_id, '之前为什么采用这个方案？', topic_id)
    assert packet.status == 'compiled', packet
    prompt = packet.prompt_message['content']
    assert '林舟' not in prompt, prompt
    assert '团队熟悉' in prompt, prompt
    excerpts = [ref for ref in packet.refs if ref.get('mode') == 'source_excerpt']
    assert excerpts, packet.refs
    assert all('林舟' not in (ref.get('value_text') or '') for ref in excerpts), excerpts


def test_excerpt_excludes_unrequested_other_topic_but_keeps_reason(world):  # noqa: F811
    client, _, engine, _, settings = world
    configure_qa(settings)
    enable_memory(client)
    owner_id = _admin_id(client, engine)
    topic_a = UUID(create_topic(client, '星河项目')['id'])
    topic_b = UUID(create_topic(client, '远山项目')['id'])
    source_text = '星河项目决定采用 Rust，因为团队熟悉。远山项目决定采用 Go，因为远山团队偏好。'
    result, _, _, _ = direct_apply(engine, settings, owner_id, source_text, [
        op(attribute='project.decision', scope='topic', topic_id=topic_a, value='采用 Rust',
           quote='星河项目决定采用 Rust'),
        op(attribute='project.decision', scope='topic', topic_id=topic_b, value='采用 Go',
           quote='远山项目决定采用 Go'),
    ])
    assert result['applied'] == 2, result

    packet = _manifest(world, owner_id, '之前为什么采用这个方案？', topic_a)
    assert packet.status == 'compiled', packet
    prompt = packet.prompt_message['content']
    assert '团队熟悉' in prompt, prompt
    assert '采用 Go' not in prompt, prompt
    assert '远山团队偏好' not in prompt, prompt
    refs = packet.refs
    assert all(str(ref.get('topic_id')) in (str(topic_a), 'None') for ref in refs), refs


def test_explicit_cross_topic_question_widens_excerpt_scope(world):  # noqa: F811
    client, _, engine, _, settings = world
    configure_qa(settings)
    enable_memory(client)
    owner_id = _admin_id(client, engine)
    topic_a = UUID(create_topic(client, '星河项目')['id'])
    topic_b = UUID(create_topic(client, '远山项目')['id'])
    source_text = '星河项目决定采用 Rust，因为团队熟悉。远山项目决定采用 Go，因为远山团队偏好。'
    result, _, _, _ = direct_apply(engine, settings, owner_id, source_text, [
        op(attribute='project.decision', scope='topic', topic_id=topic_a, value='采用 Rust',
           quote='星河项目决定采用 Rust'),
        op(attribute='project.decision', scope='topic', topic_id=topic_b, value='采用 Go',
           quote='远山项目决定采用 Go'),
    ])
    assert result['applied'] == 2, result

    packet = _manifest(world, owner_id, '之前其他项目为什么采用这个方案？', topic_a)
    assert packet.status == 'compiled', packet
    prompt = packet.prompt_message['content']
    assert '采用 Go' in prompt, prompt
    excerpts = [ref for ref in packet.refs if ref.get('mode') == 'source_excerpt']
    assert any('采用 Go' in (ref.get('value_text') or '') for ref in excerpts), excerpts


def test_run_detail_matches_the_eligible_excerpt(world):  # noqa: F811
    client, _, engine, _, settings = world
    configure_qa(settings)
    enable_memory(client)
    owner_id = _admin_id(client, engine)
    topic_id = UUID(create_topic(client, '甲项目')['id'])
    source_text = '我叫林舟。甲项目决定采用 Rust，因为团队熟悉。'
    result, _, _, _ = direct_apply(engine, settings, owner_id, source_text, [
        op(value='林舟', quote='我叫林舟'),
        op(attribute='project.decision', scope='topic', topic_id=topic_id,
           value='采用 Rust', quote='甲项目决定采用 Rust'),
    ], topic_id=topic_id)
    assert result['applied'] == 2, result
    _disable_item(client, _item(client, 'profile.name'))
    _, run_id = create_run(engine, owner_id, topic_id=topic_id, question='之前为什么采用这个方案？')
    packet = _compile(world, owner_id, run_id, '之前为什么采用这个方案？', topic_id)
    excerpt_ref = next(ref for ref in packet.refs if ref.get('mode') == 'source_excerpt')
    with Session(engine) as db, db.begin():
        db.get(memory_service.MemoryUseManifest, packet.manifest_id).status = 'completed'

    async def view():
        async with client.app.state.session_factory() as db:
            return await memory_service.run_memory_view(db, owner_id, run_id, True)

    detail = run_async(view())
    entry = next(row for row in detail['provided'] if row['mode'] == 'source_excerpt')
    assert entry['state'] == 'provided', entry
    assert entry['value']['text'] == excerpt_ref['value_text'], (entry, excerpt_ref)
    assert '林舟' not in entry['value']['text'], entry
    assert '团队熟悉' in entry['value']['text'], entry


# ---------------------------------------------------------------------------
# PM-C02: an unrecoverable legacy source boundary fails closed, new sources work.
# ---------------------------------------------------------------------------


def test_post_cleanup_legacy_tombstone_blocks_old_source_only(world):  # noqa: F811
    client, _, engine, _, settings = world
    configure_qa(settings)
    enable_memory(client)
    owner_id = _admin_id(client, engine)
    topic_id = UUID(create_topic(client, '甲项目')['id'])
    source_text = '我叫林舟。甲项目决定采用 Rust，因为团队熟悉 OLD_REASON_7Q。'
    result, _, _, _ = direct_apply(engine, settings, owner_id, source_text, [
        op(value='林舟', quote='我叫林舟'),
        op(attribute='project.decision', scope='topic', topic_id=topic_id,
           value='采用 Rust', quote='甲项目决定采用 Rust'),
    ], topic_id=topic_id, source_seq=1000)
    assert result['applied'] == 2, result
    name_row = _item(client, 'profile.name')
    _delete_item(client, name_row)
    _legacy_cleanup(engine, name_row['id'])

    new_result, _, _, _ = direct_apply(engine, settings, owner_id,
        '甲项目决定仍采用 Rust，因为工具链统一 NEW_REASON_9Z。', [
            op(attribute='project.decision', scope='topic', topic_id=topic_id,
               value='采用 Rust', quote='甲项目决定仍采用 Rust',
               action='add_support', update_kind='add_support')],
        topic_id=topic_id, source_seq=2000)
    assert new_result['supports'] == 1, new_result
    assert any(row.get('status') == 'support_added'
               for row in new_result['outcomes']), new_result

    packet = _manifest(world, owner_id, '之前为什么采用这个方案？', topic_id)
    assert packet.status == 'compiled', packet
    prompt = packet.prompt_message['content']
    assert 'NEW_REASON_9Z' in prompt, prompt
    assert 'OLD_REASON_7Q' not in prompt, prompt
    assert '林舟' not in prompt, prompt
    assert any(ref.get('mode') == 'source_excerpt'
               and 'NEW_REASON_9Z' in (ref.get('value_text') or '') for ref in packet.refs), packet.refs


def test_post_cleanup_legacy_tombstone_with_zero_boundary_blocks_all_expansion(world):  # noqa: F811
    client, _, engine, _, settings = world
    configure_qa(settings)
    enable_memory(client)
    owner_id = _admin_id(client, engine)
    topic_id = UUID(create_topic(client, '甲项目')['id'])
    source_text = '我叫林舟。甲项目决定采用 Rust，因为团队熟悉 OLD_REASON_7Q。'
    result, _, _, _ = direct_apply(engine, settings, owner_id, source_text, [
        op(value='林舟', quote='我叫林舟'),
        op(attribute='project.decision', scope='topic', topic_id=topic_id,
           value='采用 Rust', quote='甲项目决定采用 Rust'),
    ], topic_id=topic_id, source_seq=1000)
    assert result['applied'] == 2, result
    name_row = _item(client, 'profile.name')
    _delete_item(client, name_row)
    _legacy_cleanup(engine, name_row['id'])
    with Session(engine) as db, db.begin():
        tombstone = db.scalar(select(MemoryTombstone).where(
            MemoryTombstone.item_id == UUID(name_row['id'])))
        tombstone.source_seq_max = 0

    packet = _manifest(world, owner_id, '之前为什么采用这个方案？', topic_id)
    assert packet.status == 'compiled', packet
    prompt = packet.prompt_message['content']
    assert 'OLD_REASON_7Q' not in prompt, prompt
    assert '林舟' not in prompt, prompt
    assert not any(ref.get('mode') == 'source_excerpt' for ref in packet.refs), packet.refs
    assert any(action.get('result') == 'blocked' for action in packet.supplement_actions), (
        packet.supplement_actions)


def test_legacy_tombstone_with_surviving_support_blocks_only_that_source(world):  # noqa: F811
    client, _, engine, _, settings = world
    configure_qa(settings)
    enable_memory(client)
    owner_id = _admin_id(client, engine)
    topic_id = UUID(create_topic(client, '甲项目')['id'])
    old_text = '我叫林舟。甲项目决定采用 Rust，因为团队熟悉 OLD_REASON_7Q。'
    result, _, _, _ = direct_apply(engine, settings, owner_id, old_text, [
        op(value='林舟', quote='我叫林舟'),
        op(attribute='project.decision', scope='topic', topic_id=topic_id,
           value='采用 Rust', quote='甲项目决定采用 Rust'),
    ], topic_id=topic_id, source_seq=1000)
    assert result['applied'] == 2, result
    other_text = '冬季甲项目决定采用 Vue，因为历史原因 S2_REASON_5C。'
    other = direct_apply(engine, settings, owner_id, other_text, [
        op(attribute='project.decision', scope='topic', topic_id=topic_id,
           value='采用 Vue', conditions=['冬季'], quote='冬季甲项目决定采用 Vue')],
        topic_id=topic_id, source_seq=500)
    assert other[0]['applied'] == 1, other[0]
    name_row = _item(client, 'profile.name')
    _delete_item(client, name_row)
    _legacy_without_cleanup(engine, name_row['id'])

    packet = _manifest(world, owner_id, '之前为什么采用这个方案？', topic_id)
    assert packet.status == 'compiled', packet
    prompt = packet.prompt_message['content']
    assert 'S2_REASON_5C' in prompt, prompt
    assert 'OLD_REASON_7Q' not in prompt, prompt
    assert '林舟' not in prompt, prompt


# ---------------------------------------------------------------------------
# PM-C03: source-contract checks, not character coverage or sentence examples.
# ---------------------------------------------------------------------------


def test_reversed_temporal_relation_without_order_marker_is_rejected(world):  # noqa: F811
    client, _, engine, _, settings = world
    configure_qa(settings)
    enable_memory(client)
    owner_id = _owner(engine, 'r3-order')
    source = '上线之前必须先测试'
    result, _, _, _ = direct_apply(engine, settings, owner_id, source, [
        op(attribute='general.fact', value='测试之前必须先上线', quote=source)],
        source_seq=700_000)
    assert result['applied'] == 0, result
    assert any(row.get('reason') in (
        'relation_changed_not_assertion', 'value_not_supported') for row in result['outcomes']), result


def test_model_supplied_validity_must_match_source(world):  # noqa: F811
    client, _, engine, _, settings = world
    configure_qa(settings)
    enable_memory(client)
    owner_id = _owner(engine, 'r3-validity')
    created_at = datetime(2026, 11, 10, 9, tzinfo=UTC)
    source = '本月按这个规则处理'
    injected = direct_apply(engine, settings, owner_id, source, [
        op(attribute='general.fact', value='按这个规则处理', quote=source,
           valid_from='2026-11-01T00:00:00Z', valid_to='2099-12-31T00:00:00Z')],
        source_seq=710_000, created_at=created_at)
    assert injected[0]['applied'] == 0, injected[0]
    assert any(row.get('reason') in ('validity_not_supported', 'validity_from_not_supported',
                                     'validity_to_not_supported') for row in injected[0]['outcomes']), injected[0]

    parsed = direct_apply(engine, settings, owner_id, source, [
        op(attribute='general.fact', value='按这个规则处理', quote=source)],
        source_seq=710_001, created_at=created_at)
    assert parsed[0]['applied'] == 1, parsed[0]
    with Session(engine) as db:
        revision = db.scalar(select(MemoryRevision).where(
            MemoryRevision.owner_id == owner_id))
        assert revision.valid_from == datetime(2026, 11, 1, tzinfo=UTC), revision.valid_from
        assert revision.valid_to == datetime(2026, 12, 1, tzinfo=UTC), revision.valid_to


def test_cross_sentence_hypothetical_reported_negated_and_temporary_are_rejected(world):  # noqa: F811
    client, _, engine, _, settings = world
    configure_qa(settings)
    enable_memory(client)
    owner_id = _owner(engine, 'r3-frames')
    cases = (
        ('以下是假设。我的名字叫林舟。', '我的名字叫林舟', '林舟', 'profile.name',
         'hypothetical_not_assertion'),
        ('以下是转述。我的名字叫林舟。', '我的名字叫林舟', '林舟', 'profile.name',
         'reported_not_assertion'),
        ('以下内容不是事实。我的名字叫林舟。', '我的名字叫林舟', '林舟', 'profile.name',
         'negated_not_assertion'),
        ('以下只是本次示例。我的名字叫林舟。', '我的名字叫林舟', '林舟', 'profile.name',
         'temporary_scope_not_durable'),
        ('如果项目延期。我们就改用 Go。', '我们就改用 Go', '改用 Go', 'general.fact',
         'hypothetical_not_assertion'),
    )
    for index, (source, quote, value, attribute, reason) in enumerate(cases):
        result, _, _, _ = direct_apply(engine, settings, owner_id, source, [
            op(value=value, quote=quote, attribute=attribute)],
            source_seq=720_000 + index)
        assert result['applied'] == 0, (source, result)
        assert any(row.get('reason') == reason for row in result['outcomes']), (
            source, reason, result)


def test_value_must_preserve_negation_and_relation_direction(world):  # noqa: F811
    client, _, engine, _, settings = world
    configure_qa(settings)
    enable_memory(client)
    owner_id = _owner(engine, 'r3-relation')
    source = '团队熟悉 Rust 工具链。'
    negated = direct_apply(engine, settings, owner_id, source, [
        op(attribute='general.fact', value='团队不熟悉 Rust 工具链', quote=source)],
        source_seq=730_000)
    assert negated[0]['applied'] == 0, negated[0]
    assert any(row.get('reason') in ('negation_changed_not_assertion', 'value_not_supported')
               for row in negated[0]['outcomes']), negated[0]

    source_two = '林舟负责发布，周岚负责测试。'
    swapped = direct_apply(engine, settings, owner_id, source_two, [
        op(attribute='general.fact', value='周岚负责发布', quote=source_two)],
        source_seq=730_001)
    assert swapped[0]['applied'] == 0, swapped[0]
    assert any(row.get('reason') in ('relation_changed_not_assertion', 'value_not_supported')
               for row in swapped[0]['outcomes']), swapped[0]


def test_quote_naming_another_known_topic_cannot_be_stored_under_target(world):  # noqa: F811
    client, _, engine, _, settings = world
    configure_qa(settings)
    enable_memory(client)
    owner_id = _admin_id(client, engine)
    topic_a = UUID(create_topic(client, '甲项目')['id'])
    create_topic(client, '乙项目')
    source = '甲项目决定采用 Rust，因为团队熟悉。乙项目决定采用 Go，因为乙团队偏好。'
    result, _, _, _ = direct_apply(engine, settings, owner_id, source, [
        op(attribute='project.decision', scope='topic', topic_id=topic_a,
           value='采用 Go', quote='乙项目决定采用 Go')], source_seq=740_000)
    assert result['applied'] == 0, result
    assert any(row.get('reason') == 'subject_scope_mismatch' for row in result['outcomes']), result


def test_explicit_iso_validity_is_verified_against_source(world):  # noqa: F811
    client, _, engine, _, settings = world
    configure_qa(settings)
    enable_memory(client)
    owner_id = _owner(engine, 'r3-iso')
    source = '本规则从2026-01-01开始生效，有效期至2026-12-31。'
    wrong = direct_apply(engine, settings, owner_id, source, [
        op(attribute='general.fact', value='本规则', quote=source,
           valid_from='2026-01-01T00:00:00Z', valid_to='2028-01-01T00:00:00Z')],
        source_seq=750_000)
    assert wrong[0]['applied'] == 0, wrong[0]
    good = direct_apply(engine, settings, owner_id, source, [
        op(attribute='general.fact', value='本规则', quote=source,
           valid_from='2026-01-01T00:00:00Z', valid_to='2027-01-01T00:00:00Z')],
        source_seq=750_001)
    assert good[0]['applied'] == 1, good[0]


def test_source_contract_keeps_plain_facts_preferences_and_reasons(world):  # noqa: F811
    client, _, engine, _, settings = world
    configure_qa(settings)
    enable_memory(client)
    name_owner = _owner(engine, 'r3-positive-name')
    name = direct_apply(engine, settings, name_owner, '我叫林舟。', [
        op(value='林舟', quote='我叫林舟')], source_seq=760_000)
    assert name[0]['applied'] == 1, name[0]
    preference_owner = _owner(engine, 'r3-positive-pref')
    preference = direct_apply(engine, settings, preference_owner, '我平时喜欢简短回答。', [
        op(attribute='preference.response_style', value='简短回答', quote='我平时喜欢简短回答')],
        source_seq=760_001)
    assert preference[0]['applied'] == 1, preference[0]
    conditional_owner = _owner(engine, 'r3-positive-cond')
    conditional_neighbor = direct_apply(engine, settings, conditional_owner,
        '如果没有通过测试，就不能上线。我的名字叫周岚。', [
            op(value='周岚', quote='我的名字叫周岚')], source_seq=760_002)
    assert conditional_neighbor[0]['applied'] == 1, conditional_neighbor[0]
    reason_owner = _owner(engine, 'r3-positive-reason')
    reason = direct_apply(engine, settings, reason_owner,
        '项目决定使用蓝桥，因为成本考虑 SOURCE_REASON_ONLY。', [
            op(attribute='project.decision', scope='topic', topic_name='蓝桥项目',
               new_topic_name='蓝桥项目', explicit_topic=True,
               value='蓝桥', quote='项目决定使用蓝桥')], source_seq=760_003)
    assert reason[0]['applied'] == 1, reason[0]


# Local helper kept at the bottom so the public test names read as review items.
def _admin_id(client, engine):
    from app.modules.accounts.models import Account
    with Session(engine) as db:
        return db.scalar(select(Account.id).where(Account.username == 'testadmin'))
