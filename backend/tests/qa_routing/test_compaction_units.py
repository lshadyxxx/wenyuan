"""Deterministic compaction helpers; no provider and no database."""
from uuid import uuid4

from app.core.config import Settings
from app.modules.qa import compaction, retrieval
from app.modules.qa.planning_contracts import HistorySummary


def rounds(count, answer_size=10):
    return [dict(user_id=uuid4(), answer_id=uuid4(), question=f'问题{i}',
        answer='答' * answer_size) for i in range(count)]


def test_select_rounds_is_contiguous_and_byte_bounded():
    values = rounds(10, answer_size=100)
    selected = compaction.select_rounds(values, max_bytes=1024)
    assert selected == values[:len(selected)]
    assert 0 < len(selected) < len(values)


def test_oversized_first_round_is_kept_with_an_explicit_marker():
    item = dict(user_id=uuid4(), answer_id=uuid4(), question='问题', answer='答' * 4000)
    selected = compaction.select_rounds([item], max_bytes=2048)
    assert len(selected) == 1
    assert '超出压缩输入上限' in selected[0]['answer']
    assert len(selected[0]['answer'].encode()) < len(item['answer'].encode())


def test_coverage_hash_changes_when_a_covered_message_changes():
    values = rounds(3)
    first = compaction.entries_for(values)
    changed = [*values]
    changed[1] = {**changed[1], 'answer': changed[1]['answer'] + '改写'}
    second = compaction.entries_for(changed)
    assert compaction.aggregate_hash(first) != compaction.aggregate_hash(second)


def test_extension_preserves_origin_and_increments_generation():
    sid, values = uuid4(), rounds(3)
    first = compaction.build_record(sid, None, values[:2], '第一代', 'test', 100)
    second = compaction.build_record(sid, {**first, 'id': uuid4()}, values[2:], '第二代', 'test', 120)
    assert first['generation'] == 1 and second['generation'] == 2
    assert second['origin_user_id'] == first['origin_user_id']
    assert second['covered_count'] == 3
    assert second['covered_rounds'][:2] == first['covered_rounds']


def test_summary_view_is_a_valid_planning_fact_and_stays_out_of_sources():
    value = {'id': uuid4(), 'summary': '摘要正文', 'generation': 2, 'covered_count': 4,
        'covered_hash': 'a' * 64, 'covered_rounds': [dict(answer_id=str(uuid4()))]}
    view = compaction.view(value)
    from uuid import UUID
    fact = HistorySummary(text=view['text'], summary_id=UUID(view['summary_id']),
        summary_sha256=view['sha256'], covered_rounds=view['covered_rounds'],
        covered_through=UUID(view['covered_through']), generation=view['generation'])
    assert fact.covered_rounds == 4 and fact.generation == 2
    # The summary is only rendered as a fenced data block, never as evidence text.
    rendered = compaction.render(view['text'])
    assert '不得作为引用来源' in rendered and '<summary>' in rendered


def test_explicit_compaction_intent_is_recognized():
    for text in ('压缩一下上下文', '帮我整理历史对话', '上下文太长了，压缩下',
                 '把对话压缩一下', '精简会话记录', '清理聊天记录'):
        assert compaction.wants_compaction(text), text
    for text in ('总结一下退货规则', '整理这个文档', '历史订单怎么查', '帮我分析这段对话'):
        assert not compaction.wants_compaction(text), text


def test_only_intent_requires_no_other_task():
    for text in ('帮我压缩一下上下文', '把对话压缩一下。', '整理历史对话', '压缩上下文'):
        assert compaction.compaction_only(text), text
    assert not compaction.compaction_only('帮我压缩一下上下文，然后告诉我退货规则')
    assert not compaction.compaction_only('压缩上下文并总结退货规则')


def test_summary_fact_is_not_a_source_entry():
    from app.modules.qa.planning_context import summary_fact
    view = {'summary_id': str(uuid4()), 'text': '摘要正文', 'generation': 1,
        'covered_rounds': 3, 'covered_through': str(uuid4()), 'sha256': 'b' * 64}
    fact = summary_fact(view).model_dump(mode='json')
    assert fact['covered_rounds'] == 3
    assert 'kind' not in fact and 'resource_id' not in fact


def test_prompt_budget_counts_the_summary_exactly():
    messages = retrieval.prompt('问题', [('旧问题', '旧回答')], [], mode='plain')
    with_summary = retrieval.prompt('问题', [('旧问题', '旧回答')], [], mode='plain', summary='摘要')
    assert len(with_summary) == len(messages) + 1
    assert sum(len(item.content.encode()) for item in with_summary) > sum(
        len(item.content.encode()) for item in messages)
    assert retrieval.conservative_tokens(compaction.render('摘要')) > 0
    # Settings used by the real budget path keep the new purpose explicit.
    assert Settings(_env_file=None).qa_compaction_output_max_tokens > 0
