"""PM-D01..PM-D04 fourth-review regressions.

The first run of this file at HEAD ``c03b628`` is preserved as pre-fix
evidence.  Every case calls the production capture, disable/delete, compiler,
manifest and run-detail paths on a disposable PostgreSQL schema.  No provider
or shared service is contacted.
"""
import copy
from datetime import UTC, datetime
from uuid import UUID, uuid4

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.modules.memory import policy
from app.modules.memory import service as memory_service
from app.modules.memory.compiler import compile_packet
from app.modules.memory.models import (
    MemoryItem, MemoryRevision, MemoryUseManifest,
)
from support.generations_postgres import world  # noqa: F401
from support.memory import (
    configure_qa, create_member, create_run, create_topic, direct_apply, enable_memory,
    op, run_async,
)


def _compile(world, owner_id, run_id, question, topic_id=None):  # noqa: F811
    async def go():
        async with world[0].app.state.session_factory() as db:
            topic = await db.get(memory_service.MemoryTopic, topic_id) if topic_id else None
            packet = await compile_packet(db, world[4], owner_id=owner_id, run_id=run_id,
                                          question=question, topic=topic)
            await db.commit()
            return packet
    return run_async(go())


def _manifest(world, owner_id, question='继续这个项目', topic_id=None):  # noqa: F811
    _, run_id = create_run(world[2], owner_id, topic_id=topic_id, question=question)
    packet = _compile(world, owner_id, run_id, question, topic_id)
    assert packet.manifest_id is not None, packet
    packet.test_run_id = run_id
    return packet


def _item(client, attribute_key, status='active'):
    rows = client.get(f'/api/v1/memory/items?status={status}').json()['items']
    return next(row for row in rows if row['attribute_key'] == attribute_key)


def _item_any(client, attribute_key):
    for status in ('active', 'disabled'):
        try:
            return _item(client, attribute_key, status)
        except StopIteration:
            continue
    raise AssertionError(f'item {attribute_key} not found')


def _set_enabled(client, row, enabled):
    response = client.patch(f"/api/v1/memory/items/{row['id']}",
                            json={'enabled': enabled, 'expected_version': row['version']})
    assert response.status_code == 200, response.text
    return response.json()


def _delete_item(client, row):
    response = client.delete(f"/api/v1/memory/items/{row['id']}?expected_version={row['version']}")
    assert response.status_code == 200, response.text
    return response.json()


def _owner(engine, label):
    return create_member(engine, f'{label}-{uuid4().hex[:10]}')


def _stored(engine, owner_id):
    with Session(engine) as db:
        rows = db.execute(select(MemoryRevision, MemoryItem).join(
            MemoryItem, MemoryItem.id == MemoryRevision.item_id).where(
            MemoryItem.owner_id == owner_id)).all()
        return [dict(attribute=item.attribute_key, value=revision.value,
                     conditions=list(revision.conditions or []),
                     valid_from=revision.valid_from, valid_to=revision.valid_to)
                for revision, item in rows]


def _admin_id(client, engine):
    from app.modules.accounts.models import Account
    with Session(engine) as db:
        return db.scalar(select(Account.id).where(Account.username == 'testadmin'))


# ---------------------------------------------------------------------------
# PM-D01: scope is proven for the expanded text, not inferred from extracted
# claims only.  Partial extraction must not carry the other topic's sentence.
# ---------------------------------------------------------------------------


def test_partial_extraction_does_not_carry_unextracted_other_topic(world):  # noqa: F811
    client, _, engine, _, settings = world
    configure_qa(settings)
    enable_memory(client)
    owner_id = _admin_id(client, engine)
    topic_a = UUID(create_topic(client, '星河项目')['id'])
    create_topic(client, '远山项目')
    source = '星河项目决定采用 Rust，因为团队熟悉。远山项目决定采用 Go，因为远山团队偏好。'
    result, _, _, _ = direct_apply(engine, settings, owner_id, source, [
        op(attribute='project.decision', scope='topic', topic_id=topic_a,
           value='采用 Rust', quote='星河项目决定采用 Rust')], topic_id=topic_a)
    assert result['applied'] == 1, result

    packet = _manifest(world, owner_id, '之前为什么采用这个方案？', topic_a)
    assert packet.status == 'compiled', packet
    prompt = packet.prompt_message['content']
    assert '采用 Rust' in prompt, prompt
    assert '团队熟悉' in prompt, prompt
    assert '采用 Go' not in prompt, prompt
    assert '远山团队偏好' not in prompt, prompt
    # The omitted neighbour is reported as a scope gap, not silently widened.
    actions = packet.supplement_actions
    assert any(action.get('limited_count') for action in actions), actions


def test_verified_excerpt_stays_inside_the_support_clause(world):  # noqa: F811
    client, _, engine, _, settings = world
    configure_qa(settings)
    enable_memory(client)
    owner_id = _admin_id(client, engine)
    topic_id = UUID(create_topic(client, '星河项目')['id'])
    create_topic(client, '远山项目')
    # Both topics are in the same clause: the window cannot prove it is only
    # about the target, so the source is skipped and the gap is reported.
    source = '星河项目和远山项目都决定采用 Rust，因为团队熟悉。'
    result, _, _, _ = direct_apply(engine, settings, owner_id, source, [
        op(attribute='project.decision', scope='topic', topic_id=topic_id,
           value='采用 Rust', quote='星河项目和远山项目都决定采用 Rust')], topic_id=topic_id)
    assert result['applied'] == 1, result
    packet = _manifest(world, owner_id, '之前为什么采用这个方案？', topic_id)
    prompt = packet.prompt_message['content'] if packet.prompt_message else ''
    assert '远山项目' not in prompt, prompt
    assert any(action.get('blocked_reason') or action.get('limited_count')
               for action in packet.supplement_actions), packet.supplement_actions


def test_newly_eligible_memory_is_available_to_a_new_run(world):  # noqa: F811
    client, _, engine, _, settings = world
    configure_qa(settings)
    enable_memory(client)
    owner_id = _admin_id(client, engine)
    topic_id = UUID(create_topic(client, '甲项目')['id'])
    result, _, _, _ = direct_apply(engine, settings, owner_id,
        '我叫林舟。甲项目决定采用 Rust，因为团队熟悉。', [
            op(value='林舟', quote='我叫林舟'),
            op(attribute='project.decision', scope='topic', topic_id=topic_id,
               value='采用 Rust', quote='甲项目决定采用 Rust')], topic_id=topic_id)
    assert result['applied'] == 2, result
    _set_enabled(client, _item(client, 'profile.name'), False)
    disabled = _manifest(world, owner_id, '我叫什么？', topic_id)
    assert '林舟' not in (disabled.prompt_message or {}).get('content', ''), disabled.prompt_message
    _set_enabled(client, _item_any(client, 'profile.name'), True)
    enabled = _manifest(world, owner_id, '我叫什么？', topic_id)
    assert '林舟' in enabled.prompt_message['content'], enabled.prompt_message


# ---------------------------------------------------------------------------
# PM-D02: conditions and fact modality travel with the stored value.
# ---------------------------------------------------------------------------


def test_required_condition_cannot_be_dropped(world):  # noqa: F811
    client, _, engine, _, settings = world
    configure_qa(settings)
    enable_memory(client)
    owner_id = _owner(engine, 'r4-condition-drop')
    result, _, _, _ = direct_apply(engine, settings, owner_id, '只有测试通过才允许上线。', [
        op(attribute='general.fact', value='允许上线', quote='只有测试通过才允许上线')],
        source_seq=810_000)
    assert result['applied'] == 0, result
    assert any(row.get('reason') == 'required_condition_dropped'
               for row in result['outcomes']), result
    assert not _stored(engine, owner_id), _stored(engine, owner_id)


def test_required_condition_positive_forms_are_preserved(world):  # noqa: F811
    client, _, engine, _, settings = world
    configure_qa(settings)
    enable_memory(client)
    full_owner = _owner(engine, 'r4-condition-positive')
    full, _, _, _ = direct_apply(engine, settings, full_owner, '只有测试通过才允许上线。', [
        op(attribute='general.fact', value='只有测试通过才允许上线',
           quote='只有测试通过才允许上线')], source_seq=811_000)
    assert full['applied'] == 1, full
    assert _stored(engine, full_owner)[0]['value'] == {
        'text': '只有测试通过才允许上线'}, _stored(engine, full_owner)
    recalled = _manifest(world, full_owner, '我的上线规则是什么？')
    assert '只有测试通过才允许上线' in recalled.prompt_message['content'], recalled.prompt_message
    condition_owner = _owner(engine, 'r4-condition-positive-2')
    with_condition, _, _, _ = direct_apply(engine, settings, condition_owner,
        '只有测试通过才允许上线。', [
            op(attribute='general.fact', value='允许上线',
               conditions=['测试通过'], quote='只有测试通过才允许上线')],
        source_seq=811_001)
    assert with_condition['applied'] == 1, with_condition
    conditioned = _stored(engine, condition_owner)[0]
    assert conditioned['value'] == {'text': '允许上线'}, conditioned
    assert '测试通过' in ' '.join(str(item) for item in conditioned['conditions']), conditioned


def test_aspiration_is_not_stored_as_current_location(world):  # noqa: F811
    client, _, engine, _, settings = world
    configure_qa(settings)
    enable_memory(client)
    owner_id = _owner(engine, 'r4-aspiration')
    result, _, _, _ = direct_apply(engine, settings, owner_id, '我希望住在杭州。', [
        op(attribute='profile.location', value='杭州', quote='我希望住在杭州')],
        source_seq=812_000)
    assert result['applied'] == 0, result
    assert any(row.get('reason') == 'aspiration_not_current_fact'
               for row in result['outcomes']), result
    assert not _stored(engine, owner_id), _stored(engine, owner_id)


def test_uncertain_location_is_not_stored_as_current_fact(world):  # noqa: F811
    client, _, engine, _, settings = world
    configure_qa(settings)
    enable_memory(client)
    owner_id = _owner(engine, 'r4-uncertain')
    result, _, _, _ = direct_apply(engine, settings, owner_id, '我可能住在杭州。', [
        op(attribute='profile.location', value='杭州', quote='我可能住在杭州')],
        source_seq=812_001)
    assert result['applied'] == 0, result
    assert any(row.get('reason') == 'uncertain_not_assertion'
               for row in result['outcomes']), result
    assert not _stored(engine, owner_id), _stored(engine, owner_id)


def test_current_location_is_stored_and_recalled(world):  # noqa: F811
    client, _, engine, _, settings = world
    configure_qa(settings)
    enable_memory(client)
    owner_id = _owner(engine, 'r4-location')
    result, _, _, _ = direct_apply(engine, settings, owner_id, '我住在杭州。', [
        op(attribute='profile.location', value='杭州', quote='我住在杭州')],
        source_seq=813_000)
    assert result['applied'] == 1, result
    stored = _stored(engine, owner_id)
    assert stored[0]['attribute'] == 'profile.location', stored
    assert stored[0]['value'] == {'text': '杭州'}, stored
    packet = _manifest(world, owner_id, '我住在哪里？')
    assert '杭州' in packet.prompt_message['content'], packet.prompt_message


def test_durable_preference_and_correction_still_apply(world):  # noqa: F811
    client, _, engine, _, settings = world
    configure_qa(settings)
    enable_memory(client)
    owner_id = _owner(engine, 'r4-preference')
    preference, _, _, _ = direct_apply(engine, settings, owner_id,
        '我平时喜欢简短回答。', [
            op(attribute='preference.response_style', value='简短回答',
               quote='我平时喜欢简短回答')], source_seq=814_000)
    assert preference['applied'] == 1, preference
    correction, _, _, _ = direct_apply(engine, settings, owner_id,
        '不对，我现在住在上海。', [
            op(attribute='profile.location', value='上海',
               quote='我现在住在上海')], source_seq=814_001)
    assert correction['applied'] == 1, correction
    values = [row['value'] for row in _stored(engine, owner_id)]
    assert {'text': '上海'} in values, values


# ---------------------------------------------------------------------------
# PM-D03: validity belongs to the claim that states it.
# ---------------------------------------------------------------------------


def _two_rule_topics(client):
    return (UUID(create_topic(client, '甲项目')['id']),
            UUID(create_topic(client, '乙项目')['id']))


def _two_rule_ops(topic_a, topic_b, *, supplied=(), order='ab'):
    ops = [
        op(attribute='project.constraint', scope='topic', topic_id=topic_a,
           value='甲规则', quote='甲规则有效期至2026-11-30',
           valid_to=('2026-11-30T00:00:00Z' if 'a' in supplied else None)),
        op(attribute='project.constraint', scope='topic', topic_id=topic_b,
           value='乙规则', quote='乙规则有效期至2026-12-31',
           valid_to=('2026-12-31T00:00:00Z' if 'b' in supplied else None)),
    ]
    return ops if order == 'ab' else list(reversed(ops))


def _rule_stored(engine, owner_id):
    return {row['value']['text']: row for row in _stored(engine, owner_id)}


def test_unrelated_month_does_not_expire_name(world):  # noqa: F811
    client, _, engine, _, settings = world
    configure_qa(settings)
    enable_memory(client)
    owner_id = _owner(engine, 'r4-month')
    created_at = datetime(2026, 11, 10, 9, tzinfo=UTC)
    result, _, _, _ = direct_apply(engine, settings, owner_id,
        '本月按这个规则处理。我的名字叫林舟。', [
            op(attribute='general.fact', value='按这个规则处理', quote='本月按这个规则处理'),
            op(value='林舟', quote='我的名字叫林舟')],
        source_seq=820_000, created_at=created_at)
    assert result['applied'] == 2, result
    stored = {row['attribute']: row for row in _stored(engine, owner_id)}
    month = stored['general.fact']
    assert month['valid_from'] == datetime(2026, 11, 1, tzinfo=UTC), month
    assert month['valid_to'] == datetime(2026, 12, 1, tzinfo=UTC), month
    assert '相对时间' in ' '.join(str(item) for item in month['conditions']), month
    name = stored['profile.name']
    assert name['valid_from'] is None and name['valid_to'] is None, name
    assert not name['conditions'], name


def test_distinct_claim_dates_are_verified_per_claim(world):  # noqa: F811
    client, _, engine, _, settings = world
    configure_qa(settings)
    enable_memory(client)
    owner_id = _admin_id(client, engine)
    topic_a, topic_b = _two_rule_topics(client)
    result, _, _, _ = direct_apply(engine, settings, owner_id,
        '甲规则有效期至2026-11-30。乙规则有效期至2026-12-31。',
        _two_rule_ops(topic_a, topic_b, supplied='ab'), source_seq=821_000)
    assert result['applied'] == 2, result
    rules = _rule_stored(engine, owner_id)
    assert rules['甲规则']['valid_to'] == datetime(2026, 12, 1, tzinfo=UTC), rules
    assert rules['乙规则']['valid_to'] == datetime(2027, 1, 1, tzinfo=UTC), rules


def test_distinct_claim_dates_are_order_independent(world):  # noqa: F811
    client, _, engine, _, settings = world
    configure_qa(settings)
    enable_memory(client)
    owner_id = _admin_id(client, engine)
    topic_a, topic_b = _two_rule_topics(client)
    result, _, _, _ = direct_apply(engine, settings, owner_id,
        '甲规则有效期至2026-11-30。乙规则有效期至2026-12-31。',
        _two_rule_ops(topic_a, topic_b, supplied='ab', order='ba'),
        source_seq=822_000)
    assert result['applied'] == 2, result
    rules = _rule_stored(engine, owner_id)
    assert rules['甲规则']['valid_to'] == datetime(2026, 12, 1, tzinfo=UTC), rules
    assert rules['乙规则']['valid_to'] == datetime(2027, 1, 1, tzinfo=UTC), rules


def test_server_parses_each_claim_date_when_model_supplies_none(world):  # noqa: F811
    client, _, engine, _, settings = world
    configure_qa(settings)
    enable_memory(client)
    owner_id = _admin_id(client, engine)
    topic_a, topic_b = _two_rule_topics(client)
    result, _, _, _ = direct_apply(engine, settings, owner_id,
        '甲规则有效期至2026-11-30。乙规则有效期至2026-12-31。',
        _two_rule_ops(topic_a, topic_b), source_seq=823_000)
    assert result['applied'] == 2, result
    rules = _rule_stored(engine, owner_id)
    assert rules['甲规则']['valid_to'] == datetime(2026, 12, 1, tzinfo=UTC), rules
    assert rules['乙规则']['valid_to'] == datetime(2027, 1, 1, tzinfo=UTC), rules


def test_other_claim_date_is_rejected_and_2099_stays_rejected(world):  # noqa: F811
    client, _, engine, _, settings = world
    configure_qa(settings)
    enable_memory(client)
    owner_id = _admin_id(client, engine)
    topic_a, topic_b = _two_rule_topics(client)
    wrong = direct_apply(engine, settings, owner_id,
        '甲规则有效期至2026-11-30。乙规则有效期至2026-12-31。', [
            op(attribute='project.constraint', scope='topic', topic_id=topic_a,
               value='甲规则', quote='甲规则有效期至2026-11-30',
               valid_to='2026-12-31T00:00:00Z'),
            op(attribute='project.constraint', scope='topic', topic_id=topic_b,
               value='乙规则', quote='乙规则有效期至2026-12-31',
               valid_to='2099-12-31T00:00:00Z')], source_seq=824_000)[0]
    assert wrong['applied'] == 0, wrong
    assert len([row for row in wrong['outcomes']
                if row.get('reason') == 'validity_to_not_supported']) == 2, wrong
    assert not _stored(engine, owner_id), _stored(engine, owner_id)


# ---------------------------------------------------------------------------
# PM-D04: the excerpt identity is fixed at send time and only masks further.
# ---------------------------------------------------------------------------


def _completed_run(world, owner_id, topic_id):
    """Create a reason run with the name disabled and return its packet."""
    _set_enabled(world[0], _item(world[0], 'profile.name'), False)
    packet = _manifest(world, owner_id, '之前为什么采用这个方案？', topic_id)
    with Session(world[2]) as db, db.begin():
        db.get(MemoryUseManifest, packet.manifest_id).status = 'completed'
    return packet


def _excerpt(packet):
    return next(ref for ref in packet.refs if ref.get('mode') == 'source_excerpt')


def test_manifest_stores_non_body_excerpt_identity(world):  # noqa: F811
    client, _, engine, _, settings = world
    configure_qa(settings)
    enable_memory(client)
    owner_id = _admin_id(client, engine)
    topic_id = UUID(create_topic(client, '甲项目')['id'])
    result, _, _, _ = direct_apply(engine, settings, owner_id,
        '我叫林舟。甲项目决定采用 Rust，因为团队熟悉。', [
            op(value='林舟', quote='我叫林舟'),
            op(attribute='project.decision', scope='topic', topic_id=topic_id,
               value='采用 Rust', quote='甲项目决定采用 Rust')], topic_id=topic_id)
    assert result['applied'] == 2, result
    packet = _completed_run(world, owner_id, topic_id)
    actual = _excerpt(packet)['value_text']
    assert '林舟' not in actual, actual
    with Session(engine) as db:
        manifest = db.get(MemoryUseManifest, packet.manifest_id)
        ref = next(row for row in manifest.revision_refs
                   if row.get('mode') == 'source_excerpt')
    assert isinstance(ref.get('excerpt_start'), int), ref
    assert isinstance(ref.get('excerpt_end'), int), ref
    assert ref['excerpt_end'] > ref['excerpt_start'], ref
    assert ref.get('excerpt_hash') == policy.sha(actual), ref


def test_old_answer_detail_uses_send_time_bounds_after_reenable(world):  # noqa: F811
    client, _, engine, _, settings = world
    configure_qa(settings)
    enable_memory(client)
    owner_id = _admin_id(client, engine)
    topic_id = UUID(create_topic(client, '甲项目')['id'])
    result, _, _, _ = direct_apply(engine, settings, owner_id,
        '我叫林舟。甲项目决定采用 Rust，因为团队熟悉。', [
            op(value='林舟', quote='我叫林舟'),
            op(attribute='project.decision', scope='topic', topic_id=topic_id,
               value='采用 Rust', quote='甲项目决定采用 Rust')], topic_id=topic_id)
    assert result['applied'] == 2, result
    packet = _completed_run(world, owner_id, topic_id)
    actual = _excerpt(packet)['value_text']
    assert '林舟' not in actual, actual
    _set_enabled(client, _item_any(client, 'profile.name'), True)

    detail = _run_view(client, owner_id, packet)

    entry = next(row for row in detail['provided'] if row.get('mode') == 'source_excerpt')
    assert entry['state'] == 'provided', entry
    assert entry['value']['text'] == actual, (entry, actual)
    assert '林舟' not in entry['value']['text'], entry


def test_stored_bounds_win_over_a_different_current_state(world):  # noqa: F811
    client, _, engine, _, settings = world
    configure_qa(settings)
    enable_memory(client)
    owner_id = _admin_id(client, engine)
    topic_id = UUID(create_topic(client, '甲项目')['id'])
    direct_apply(engine, settings, owner_id,
        '我叫林舟。甲项目决定采用 Rust，因为团队熟悉。', [
            op(value='林舟', quote='我叫林舟'),
            op(attribute='project.decision', scope='topic', topic_id=topic_id,
               value='采用 Rust', quote='甲项目决定采用 Rust')], topic_id=topic_id)
    packet = _completed_run(world, owner_id, topic_id)
    actual = _excerpt(packet)['value_text']
    # Simulate a narrower send-time window that is still a real slice of the
    # message.  The view must use the manifest identity, not today's eligibility.
    with Session(engine) as db, db.begin():
        manifest = db.get(MemoryUseManifest, packet.manifest_id)
        refs = copy.deepcopy(list(manifest.revision_refs or []))
        row = next(item for item in refs if item.get('mode') == 'source_excerpt')
        from app.modules.conversations.models import Message
        from app.modules.memory.models import MemorySource
        source = db.get(MemorySource, UUID(str(row['source_id'])))
        text = db.get(Message, source.message_id).content
        start = text.find('甲项目')
        end = start + len('甲项目决定采用 Rust')
        row['excerpt_start'] = start
        row['excerpt_end'] = end
        row['excerpt_hash'] = policy.sha(text[start:end])
        manifest.revision_refs = refs
    _set_enabled(client, _item_any(client, 'profile.name'), True)
    detail = _run_view(client, owner_id, packet)
    entry = next(row for row in detail['provided'] if row.get('mode') == 'source_excerpt')
    assert entry['value']['text'] == '甲项目决定采用 Rust', entry
    assert entry['value']['text'] != actual, entry


def test_deleted_sent_excerpt_is_masked_in_the_old_detail(world):  # noqa: F811
    client, _, engine, _, settings = world
    configure_qa(settings)
    enable_memory(client)
    owner_id = _admin_id(client, engine)
    topic_id = UUID(create_topic(client, '甲项目')['id'])
    direct_apply(engine, settings, owner_id,
        '我叫林舟。甲项目决定采用 Rust，因为团队熟悉。', [
            op(value='林舟', quote='我叫林舟'),
            op(attribute='project.decision', scope='topic', topic_id=topic_id,
               value='采用 Rust', quote='甲项目决定采用 Rust')], topic_id=topic_id)
    packet = _completed_run(world, owner_id, topic_id)
    assert '林舟' not in _excerpt(packet)['value_text']
    _delete_item(client, _item(client, 'project.decision'))

    detail = _run_view(client, owner_id, packet)

    entry = next(row for row in detail['provided'] if row.get('mode') == 'source_excerpt')
    assert entry['state'] in ('deleted', 'restricted'), entry
    assert not entry.get('value'), entry


def test_old_manifest_without_identity_is_restricted_not_regenerated(world):  # noqa: F811
    client, _, engine, _, settings = world
    configure_qa(settings)
    enable_memory(client)
    owner_id = _admin_id(client, engine)
    topic_id = UUID(create_topic(client, '甲项目')['id'])
    direct_apply(engine, settings, owner_id,
        '我叫林舟。甲项目决定采用 Rust，因为团队熟悉。', [
            op(value='林舟', quote='我叫林舟'),
            op(attribute='project.decision', scope='topic', topic_id=topic_id,
               value='采用 Rust', quote='甲项目决定采用 Rust')], topic_id=topic_id)
    packet = _completed_run(world, owner_id, topic_id)
    with Session(engine) as db, db.begin():
        manifest = db.get(MemoryUseManifest, packet.manifest_id)
        manifest.revision_refs = [
            {key: value for key, value in ref.items()
             if key not in ('excerpt_start', 'excerpt_end', 'excerpt_hash')}
            for ref in (manifest.revision_refs or [])]
    _set_enabled(client, _item_any(client, 'profile.name'), True)

    detail = _run_view(client, owner_id, packet)

    entry = next(row for row in detail['provided'] if row.get('mode') == 'source_excerpt')
    assert entry['state'] == 'restricted', entry
    assert not entry.get('value'), entry


def _run_view(client, owner_id, packet):
    run_id = packet.test_run_id

    async def view():
        async with client.app.state.session_factory() as db:
            return await memory_service.run_memory_view(db, owner_id, run_id, True)
    return run_async(view())
