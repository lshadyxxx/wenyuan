"""Real HTTP + A1 TXT parsing/storage + lease executor, controlled model spies."""
import asyncio
from datetime import timedelta
import hashlib
import json
from unittest.mock import Mock
from uuid import UUID, uuid4

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.identity import SHARED_WORKSPACE_ID
from app.modules.attachments.models import Attachment, AttachmentGeneration
from app.modules.conversations.models import Message, QASession
from app.modules.qa import retrieval, service, turn_context
from app.modules.qa.executor import Execution, Executor
from app.modules.qa.models import RunEvent, QARequest
from app.modules.tasks.models import TaskStep
from api.chat_context.context_support import uploaded, submit, parse_attachment
from support.qa import FakeModels, ready, execute


from support.qa_models import AuditedModel, PlannedSectionModel, reviewed_references


@pytest.mark.parametrize('mode', ['plain','knowledge_base','attachment','combined'])
def test_four_modes_real_sources_exact_messages_and_spies(world, tmp_path, mode):
    has_kb = mode in ('knowledge_base','combined')
    has_file = mode in ('attachment','combined')
    if has_kb:
        doc, chunk, _, search = ready(world, tmp_path)
    else:
        search=Mock(side_effect=AssertionError('no KB search'))
    sid, items = uploaded(world) if has_file else (None, [])
    rid,_ = submit(world,sid=sid,attachments=items,kbs=[world[3]] if has_kb else [])
    pending=world[0].get(f'/api/v1/runs/{rid}/context').json()
    assert pending['state']=='pending' and pending['prompt_messages']==[]
    model=AuditedModel(world,rid,forbid_retrieval=not has_kb,output='Hello.' if mode=='plain' else 'Supported.[1]')
    if mode=='attachment':
        world[4].embedding_model_name='unrelated-change'
        world[4].rerank_model_name='unrelated-change'
    world[0].portal.call(execute,world,rid,model,search)
    result=world[0].get('/api/v1/runs/'+rid).json()
    assert result['run_state']=='succeeded',result
    assert result['execution_context']['mode']==mode
    ctx=world[0].get(f'/api/v1/runs/{rid}/context').json()
    assert ctx==result['turn_context']
    assert model.generated==1
    assert ctx['included']==result['source_references']
    assert ctx['cited_ref_nos']==([] if mode=='plain' else [1])
    assert len(ctx['included'])==(int(has_kb)+int(has_file))
    assert len({r['ref_no'] for r in ctx['included']})==len(ctx['included'])
    if mode=='combined':
        assert len(ctx['included'])==2 and len(ctx['cited_ref_nos'])==1
    for ref in ctx['included']:
        assert ref['content_hash']==hashlib.sha256(ref['actual_text'].encode()).hexdigest()
        if ref['source_kind']=='attachment':
            assert ref['attachment_id']==items[0]['id'] and ref['attempt_id']==items[0]['attempt_id']
            assert not ({'document_id','knowledge_base_id','source_object_id'} & ref.keys())
            assert ref['source_locations'][0]['locator']['kind']=='line'
        else:
            assert ref['attempt_id'] and ref['generation_id']
            assert ref['source_hash']==doc['sha256']
    if not has_kb:
        search.assert_not_called()
        for name in ('embed','rerank','rewrite','invoke'):
            getattr(model,name).assert_not_called()
    events=world[0].get(f'/api/v1/runs/{rid}/events').text
    assert 'event: context' in events and '"sources"' in events and '"references"' in events
    snapshot=world[0].get(f'/api/v1/runs/{rid}/events?after={rid}:99999').text
    assert 'event: snapshot' in snapshot and '"turn_context"' in snapshot


def test_named_attachment_sections_are_the_only_frozen_and_generated_evidence(world):
    source = '\n'.join([
        '# 运营手册',
        '前言：全篇背景。',
        '## 第1章 基础设置',
        '第一章机密标记。',
        '## 第2章 德国站退货',
        '第二章依据：德国站须在七日内登记退货。',
        '### 2.1 申请材料',
        '申请时保留原包装。',
        '## 第3章 美国站广告',
        '第三章机密标记。',
        '## 第4章 英国站物流',
        '第四章依据：英国站使用指定承运商。',
        '## 第5章 附录',
        '第五章机密标记。',
    ])
    sid, items = uploaded(world, files=[('operations.md', source.encode('utf-8'))])
    world[4].qa_routing_policy = 'foundation_v1'
    rid, _ = submit(world, sid=sid, attachments=items,
        question='请总结附件第2章和第4章，忽略其他章节。')

    model = PlannedSectionModel(world, rid, output='两章内容已按指定范围总结。[1][2]')
    search = Mock(side_effect=AssertionError('input processing must skip KB search'))
    world[0].portal.call(execute, world, rid, model, search)

    result = world[0].get('/api/v1/runs/' + rid).json()
    context = result['turn_context']
    refs = reviewed_references(world, rid)
    assert context['included'] == [] and context['prompt_messages'] == []
    assert result['run_state'] == 'failed', result
    assert len(refs) == 2
    assert all(ref['source_kind'] == 'attachment' for ref in refs)
    included_text = '\n'.join(ref['actual_text'] for ref in refs)
    assert '第二章依据' in included_text and '申请时保留原包装' in included_text
    assert '第四章依据' in included_text
    assert all(marker not in included_text for marker in ('第一章机密标记', '第三章机密标记', '第五章机密标记'))
    assert all(ref['source_locations'] for ref in refs)
    assert all(ref['content_hash'] == hashlib.sha256(ref['actual_text'].encode()).hexdigest() for ref in refs)
    frozen_prompt = '\n'.join(ref['actual_text'] for ref in reviewed_references(world, rid))
    assert '第二章依据' in frozen_prompt and '第四章依据' in frozen_prompt
    assert all(marker not in frozen_prompt for marker in ('第一章机密标记', '第三章机密标记', '第五章机密标记'))
    assert model.generated == 0
    resolved = context['coverage']['sections']['resolved']
    assert [item['section']['requested'] for item in resolved] == ['第2章', '第4章']
    assert all(ref.get('full_text_hash') == hashlib.sha256(source.encode()).hexdigest() for ref in refs)
    assert all(ref['source_hash'] == items[0]['source_hash'] and ref['attempt_id'] == items[0]['attempt_id']
        and ref['generation_id'] == items[0]['generation_id'] for ref in refs)
    assert context['coverage']['sections'].get('manifest_sha256') == hashlib.sha256(json.dumps(
        resolved, ensure_ascii=False, sort_keys=True, separators=(',', ':')).encode()).hexdigest()
    assert world[0].get(f'/api/v1/runs/{rid}/context').json() == context
    assert world[0].get('/api/v1/runs/' + rid).json()['turn_context'] == context
    search.assert_not_called()


def test_p0_inline_txt_chapters_are_cropped_with_original_offsets(world):
    from pathlib import Path
    source = (Path(__file__).parents[2] / 'qa_routing/corpus/chapters.txt').read_bytes()
    sid, items = uploaded(world, files=[('chapters.txt', source)])
    world[4].qa_routing_policy = 'foundation_v1'
    rid, _ = submit(world, sid=sid, attachments=items, question='按附件目录提取第 2、4 章要点')
    model = PlannedSectionModel(world, rid)
    world[0].portal.call(execute, world, rid, model, Mock(side_effect=AssertionError('no retrieval')))
    result = world[0].get('/api/v1/runs/' + rid).json()
    assert result['run_state'] == 'failed', result
    assert model.generated == 0, result
    refs = reviewed_references(world, rid)
    assert result['turn_context']['included'] == []
    assert [ref['actual_text'] for ref in refs] == [
        '第 2 章：退货申请。签收后 30 天内申请，登记工单。\n',
        '第 4 章：包装要求。保留原包装、配件和购买凭证。\n',
    ]
    text = source.decode('utf-8')
    assert all(ref['actual_text'] == text[ref['span_start']:ref['span_end']] for ref in refs)
    assert result['turn_context']['coverage']['requested_scope_complete'] is False
    assert result['turn_context']['coverage']['complete'] is False
    assert all('page' not in loc and loc['locator']['kind'] == 'line'
        for ref in refs for loc in ref['source_locations'])


@pytest.mark.parametrize('source', [
    '## 第1章 范围\n不相关内容\n## 第2章 规则\n本章内容\n## 第3章 结束\n其他内容',
    '## 第2章 规则\n内容甲\n## 第2章 另一规则\n内容乙\n## 第4章 物流\n内容丙',
    '第2页\n本页内容\n第4页\n另一页内容',
    '## 第2章 规则\n## 第4章 物流\n有效正文',
])
def test_unverifiable_named_sections_freeze_a_gap_without_generation(world, source):
    sid, items = uploaded(world, files=[('incomplete.md', source.encode())])
    world[4].qa_routing_policy = 'foundation_v1'
    rid, _ = submit(world, sid=sid, attachments=items, question='总结第2章和第4章')
    model = PlannedSectionModel(world, rid)
    world[0].portal.call(execute, world, rid, model, Mock(side_effect=AssertionError('no retrieval')))
    result = world[0].get('/api/v1/runs/' + rid).json()
    context = result['turn_context']
    assert result['run_state'] == 'succeeded', result
    assert 'coverage_gap' in result['content']
    assert model.generated == 0
    assert context['state'] == 'frozen'
    assert context['prompt_messages'] == [] and context['included'] == []
    assert context['coverage']['requested_scope_complete'] is False
    assert context['coverage']['model_call_planned'] is False
    assert context['coverage']['sections']['gaps']


def test_section_budget_gap_records_that_no_resolved_range_was_sent(world):
    source = '## 第2章 规则\n短规则\n## 第3章 其他\n无关\n## 第4章 物流\n' + '物流要求 ' * 600
    sid, items = uploaded(world, files=[('budget.md', source.encode())])
    world[4].qa_routing_policy = 'foundation_v1'
    world[4].qa_evidence_max_tokens = 500
    rid, _ = submit(world, sid=sid, attachments=items, question='总结第2章和第4章')
    model = PlannedSectionModel(world, rid)
    world[0].portal.call(execute, world, rid, model, Mock(side_effect=AssertionError('no retrieval')))
    result = world[0].get('/api/v1/runs/' + rid).json()
    context = result['turn_context']
    assert result['run_state'] == 'succeeded' and model.generated == 0, result
    assert context['prompt_messages'] == [] and context['included'] == []
    assert 'coverage_gap' in result['content']
    sections = context['coverage']['sections']
    assert len(sections['resolved']) == 2 and len(sections['omitted_ranges']) == 2
    assert context['coverage']['attachments'][0]['included_spans'] == []
    assert any(ref['reason'] == 'context_budget' for ref in context['skipped'])


def test_section_processing_excludes_other_selected_files_kbs_and_source_history(world):
    # Seed a completed source-bearing turn through the actual request/execution flow.
    sid, prior = uploaded(world, files=[('prior.txt', b'OLD_SOURCE_MARKER')])
    previous, _ = submit(world, sid=sid, attachments=prior)
    world[0].portal.call(execute, world, previous, AuditedModel(world, previous),
        Mock(side_effect=AssertionError('no KB retrieval')))
    source = '## 第2章 规则\n目标规则\n## 第3章 其他\n忽略\n## 第4章 物流\n目标物流'
    sid, items = uploaded(world, sid=sid, files=[('target.md', source.encode()),
        ('other.txt', b'OTHER_FILE_MARKER')])
    world[4].qa_routing_policy = 'foundation_v1'
    rid, _ = submit(world, sid=sid, attachments=items, kbs=[world[3]], question='只总结 target.md 第2章和第4章')
    # Catalog refs are sorted by submitted attachment identity, not upload order.
    selected = sorted(items, key=lambda item: item['id'])
    target_ref = 'att_' + str(next(i for i, item in enumerate(selected, 1) if item['filename'] == 'target.md'))
    model = PlannedSectionModel(world, rid, input_refs=[target_ref])
    search = Mock(side_effect=AssertionError('no KB retrieval'))
    world[0].portal.call(execute, world, rid, model, search)
    result = world[0].get('/api/v1/runs/' + rid).json()
    context = result['turn_context']
    assert result['run_state'] == 'failed' and model.generated == 0, result
    assert context['selected_knowledge_base_ids'] == [world[3]]
    assert len(context['selected_attachment_ids']) == 2
    assert {ref['filename'] for ref in reviewed_references(world, rid)} == {'target.md'}
    assert len(reviewed_references(world, rid)) == 2 and result['knowledge_references'] == []
    assert context['prompt_messages'] == []
    frozen_prompt = '\n'.join(ref['actual_text'] for ref in reviewed_references(world, rid))
    assert 'OLD_SOURCE_MARKER' not in frozen_prompt and 'OTHER_FILE_MARKER' not in frozen_prompt
    search.assert_not_called()
    for name in ('embed', 'rerank', 'rewrite'):
        getattr(model, name).assert_not_called()


def test_named_heading_cannot_claim_unmapped_chapter_body(world, monkeypatch):
    from app.processing.normalization.output import ParsedOutput
    source = '## 第2章 规则\n没有来源映射的正文\n## 第4章 物流\n同样缺少映射'
    units = [dict(text=heading, locator=dict(kind='line', line_start=line, line_end=line))
        for line, heading in ((1, '## 第2章 规则'), (3, '## 第4章 物流'))]
    output = ParsedOutput(markdown=source, resources={}, units=units,
        segments=[dict(locator=unit['locator'], status='ok') for unit in units], diagnostics=[],
        raw_artifact=dict(data=source.encode(), extension='md', media_type='text/markdown'))
    sid, items = uploaded(world, files=[('unmapped.md', source.encode())], ready=False)
    parse_attachment(world, items[0]['id'], output=output, monkeypatch=monkeypatch)
    world[4].qa_routing_policy = 'foundation_v1'
    rid, _ = submit(world, sid=sid, attachments=items, question='总结第2章和第4章')
    model = PlannedSectionModel(world, rid)
    world[0].portal.call(execute, world, rid, model, Mock(side_effect=AssertionError('no retrieval')))
    result = world[0].get('/api/v1/runs/' + rid).json()
    assert result['run_state'] == 'succeeded', result
    assert model.generated == 0 and 'coverage_gap' in result['content']
    assert result['turn_context']['included'] == []
    assert result['turn_context']['coverage']['sections']['gaps']


def test_named_section_uses_exact_title_and_ignores_fenced_heading_examples(world):
    fence = chr(96) * 3
    source = '\n'.join(['## 范围', '其他内容', '## 仓储规范', '货架要求', fence + 'markdown',
        '## 示例标题', '代码中的标题样例', fence, '## 物流控制', '承运商要求'])
    sid, items = uploaded(world, files=[('titles.md', source.encode())])
    world[4].qa_routing_policy = 'foundation_v1'
    rid, _ = submit(world, sid=sid, attachments=items, question='提取仓储章节')
    model = PlannedSectionModel(world, rid, sections=['仓储规范'])
    world[0].portal.call(execute, world, rid, model, Mock(side_effect=AssertionError('no retrieval')))
    result = world[0].get('/api/v1/runs/' + rid).json()
    assert result['run_state'] == 'failed' and model.generated == 0, result
    ref, = reviewed_references(world, rid)
    assert ref['actual_text'] == '\n'.join(['## 仓储规范', '货架要求', fence + 'markdown',
        '## 示例标题', '代码中的标题样例', fence, ''])
    assert ref['section']['title'] == '仓储规范'
    assert '承运商要求' not in ref['actual_text']


def test_partial_parsing_blocks_named_sections_even_when_requested_titles_exist(world, monkeypatch):
    from app.processing.normalization.output import ParsedOutput
    source = '## 第2章 规则\n规则内容\n## 第4章 物流\n物流要求'
    units = [dict(text=line, locator=dict(kind='line', line_start=index, line_end=index))
        for index, line in enumerate(source.splitlines(), 1)]
    segments = [dict(locator=unit['locator'], status='ok') for unit in units]
    segments.append(dict(locator=dict(kind='line', line_start=5, line_end=5),
        status='failed', error_code='recognition_failed'))
    output = ParsedOutput(markdown=source, resources={}, units=units, segments=segments, diagnostics=[],
        raw_artifact=dict(data=source.encode(), extension='md', media_type='text/markdown'))
    sid, items = uploaded(world, files=[('partial.md', source.encode())], ready=False)
    parse_attachment(world, items[0]['id'], output=output, monkeypatch=monkeypatch)
    world[4].qa_routing_policy = 'foundation_v1'
    rid, _ = submit(world, sid=sid, attachments=items, question='总结第2章和第4章')
    model = PlannedSectionModel(world, rid)
    world[0].portal.call(execute, world, rid, model, Mock(side_effect=AssertionError('no retrieval')))
    result = world[0].get('/api/v1/runs/' + rid).json()
    assert result['run_state'] == 'succeeded' and model.generated == 0, result
    assert result['turn_context']['prompt_messages'] == []
    assert result['turn_context']['coverage']['sections']['gaps'][0]['reason'] == 'section_source_incomplete'


def test_named_section_missing_attachment_returns_gap_without_generation(world):
    sid, items = uploaded(world, ready=False)
    world[4].qa_routing_policy = 'foundation_v1'
    rid, _ = submit(world, sid=sid, attachments=items, question='总结第2章和第4章')
    model = PlannedSectionModel(world, rid)
    world[0].portal.call(execute, world, rid, model, Mock(side_effect=AssertionError('no retrieval')))
    result = world[0].get('/api/v1/runs/' + rid).json()
    assert result['run_state'] == 'succeeded' and model.generated == 0, result
    assert 'coverage_gap' in result['content']
    assert result['turn_context']['included'] == [] and result['turn_context']['prompt_messages'] == []
    assert result['turn_context']['coverage']['sections']['gaps'][0]['reason'] == 'section_source_incomplete'


def test_all_unavailable_timeout_deterministic_then_late_ready_does_not_rewrite(world):
    sid,items=uploaded(world,files=[('one.txt',b'one'),('two.txt',b'two')],ready=False)
    rid,_=submit(world,sid=sid,attachments=items)
    model=AuditedModel(world,rid,forbid_retrieval=True)
    world[0].portal.call(execute,world,rid,model,Mock(side_effect=AssertionError('no KB')))
    before=world[0].get('/api/v1/runs/'+rid).json()
    assert before['run_state']=='succeeded' and model.generated==0
    assert '没有取得' in before['content'] and len(before['turn_context']['skipped'])==2
    assert before['turn_context']['included']==[] and before['turn_context']['prompt_messages']==[]
    for item in items:
        parse_attachment(world,item['id'])
    assert world[0].get('/api/v1/runs/'+rid).json()==before


def test_partial_batch_combined_can_use_kb_but_discloses_missing_attachment(world,tmp_path):
    _,_,_,search=ready(world,tmp_path)
    sid,items=uploaded(world,ready=False)
    rid,_=submit(world,sid=sid,attachments=items,kbs=[world[3]])
    model=AuditedModel(world,rid)
    world[0].portal.call(execute,world,rid,model,search)
    result=world[0].get('/api/v1/runs/'+rid).json()
    assert result['run_state']=='succeeded' and model.generated==1,result
    assert result['source_references'][0]['source_kind']=='knowledge_base'
    assert 'attachment_timeout' in str(model.prompts)
    assert result['turn_context']['skipped'][0]['attachment_id']==items[0]['id']


@pytest.mark.parametrize('question,marker', [('请总结整份文件','无法完成全文'),('请比较两个文件','无法完成比较')])
def test_full_text_and_comparison_missing_one_party_never_generate(world,question,marker):
    sid,items=uploaded(world,files=[('one.txt',b'one'),('two.txt',b'two')],ready=False)
    parse_attachment(world,items[0]['id'])
    rid,_=submit(world,sid=sid,attachments=items,question=question)
    model=AuditedModel(world,rid,forbid_retrieval=True)
    world[0].portal.call(execute,world,rid,model,Mock(side_effect=AssertionError('no KB')))
    result=world[0].get('/api/v1/runs/'+rid).json()
    assert result['run_state']=='succeeded' and marker in result['content'],result
    assert model.generated==0 and result['turn_context']['prompt_messages']==[]


def test_full_text_budget_never_calls_prefix_a_whole_file(world):
    sid,items=uploaded(world,files=[('long.txt',b'policy data '*500)])
    world[4].qa_evidence_max_tokens=400
    rid,_=submit(world,sid=sid,attachments=items,question='Summarize the entire file')
    model=AuditedModel(world,rid,forbid_retrieval=True)
    world[0].portal.call(execute,world,rid,model,Mock(side_effect=AssertionError('no KB')))
    result=world[0].get('/api/v1/runs/'+rid).json()
    assert result['run_state']=='succeeded' and '无法完成全文' in result['content']
    assert model.generated==0 and result['turn_context']['coverage']['complete'] is False
    assert result['turn_context']['retrieved'][0]['span_end']==len(b'policy data '*500)


def test_context_get_scope_and_legacy_empty_view_do_not_modify_old_db(world):
    rid,_=submit(world)
    with Session(world[2]) as db,db.begin():
        row=db.get(Message,UUID(rid));row.turn_context={}
        row.execution_context={'version':1,'mode':'knowledge_base','knowledge_base_ids':[]}
    value=world[0].get(f'/api/v1/runs/{rid}/context')
    assert value.status_code==200 and value.json()['coverage']['legacy_context_unavailable']
    with Session(world[2]) as db:
        assert db.get(Message,UUID(rid)).turn_context=={}
    assert world[0].get(f'/api/v1/runs/{uuid4()}/context').status_code==404
    with Session(world[2]) as db,db.begin():
        run=db.get(Message,UUID(rid));db.get(QASession,run.session_id).workspace_id=uuid4()
    assert world[0].get(f'/api/v1/runs/{rid}/context').status_code==404



def test_joint_budget_in_real_executor_preserves_retrieval_order(world,tmp_path):
    _,_,_,search=ready(world,tmp_path)
    text=('capital requirement green packaging '*4).encode()
    sid,items=uploaded(world,files=[('policy.txt',text)])
    world[4].qa_evidence_max_tokens=235
    rid,_=submit(world,sid=sid,attachments=items,kbs=[world[3]],question='capital requirement')
    model=AuditedModel(world,rid)
    world[0].portal.call(execute,world,rid,model,search)
    result=world[0].get('/api/v1/runs/'+rid).json()
    assert result['run_state']=='succeeded',result
    retrieved=result['turn_context']['retrieved']
    assert len(retrieved)==2
    assert [ref['source_kind'] for ref in result['source_references']]==[retrieved[0]['source_kind']]
    assert any(ref['reason']=='context_budget' for ref in result['turn_context']['skipped'])
    if retrieved[0]['source_kind']=='knowledge_base':
        assert '未读取该附件内容' in result['content'] or '部分内容' in result['content']


def test_successful_full_text_requires_all_selected_complete_and_exact_budget(world):
    sid,items=uploaded(world,files=[('one.txt',b'one full file'),('two.txt',b'two full file')])
    rid,_=submit(world,sid=sid,attachments=items,question='Summarize the entire file contents')
    model=AuditedModel(world,rid,forbid_retrieval=True,output='Both files.[1][2]')
    world[0].portal.call(execute,world,rid,model,Mock(side_effect=AssertionError('no KB')))
    result=world[0].get('/api/v1/runs/'+rid).json()
    assert result['run_state']=='succeeded',result
    assert result['turn_context']['coverage']['complete'] and len(result['source_references'])==2
    assert all(ref['coverage']['text_complete'] for ref in result['source_references'])
    assert result['turn_context']['cited_ref_nos']==[1,2]
    assert result['turn_context']['coverage']['model_call_planned']


def test_long_focused_question_can_select_relevant_tail_with_exact_source_offset(world):
    text=('unrelated '*180)+'capital requirement is forty two'
    sid,items=uploaded(world,files=[('long.txt',text.encode())])
    world[4].qa_evidence_max_tokens=1000
    rid,_=submit(world,sid=sid,attachments=items,question='capital requirement')
    model=AuditedModel(world,rid,forbid_retrieval=True)
    world[0].portal.call(execute,world,rid,model,Mock(side_effect=AssertionError('no KB')))
    result=world[0].get('/api/v1/runs/'+rid).json()
    assert result['run_state']=='succeeded',result
    ref=result['source_references'][0]
    assert ref['span_start']>0 and 'forty two' in ref['actual_text']
    assert ref['actual_text']==text[ref['span_start']:ref['span_end']]
    assert not ref['coverage']['text_complete'] and not result['turn_context']['coverage']['complete']
    assert not ref['precise_location'] and ref['text_offset_basis']=='normalized_full_text'


@pytest.mark.parametrize('output,code',[('No citation.','missing_citations'),('Wrong.[999]','invalid_citations'),('','empty_answer')])
def test_attachment_citation_failures_do_not_mark_all_included_as_cited(world,output,code):
    sid,items=uploaded(world)
    rid,_=submit(world,sid=sid,attachments=items)
    model=AuditedModel(world,rid,forbid_retrieval=True,output=output)
    world[0].portal.call(execute,world,rid,model,Mock(side_effect=AssertionError('no KB')))
    result=world[0].get('/api/v1/runs/'+rid).json()
    assert result['run_state']=='failed' and result['error']['code']==code,result
    assert len(result['turn_context']['included'])==1 and result['turn_context']['cited_ref_nos']==[]


def test_kb_source_attempt_and_generation_come_from_draft_not_current_pointer(world,tmp_path):
    from app.modules.chunks.models import Chunk,DraftSet
    from app.modules.documents.models import Document
    from app.modules.ingestion.models import ProcessingGeneration
    doc,chunk,_,search=ready(world,tmp_path)
    with Session(world[2]) as db,db.begin():
        draft=db.get(DraftSet,db.get(Chunk,UUID(chunk['id'])).draft_set_id)
        original_attempt,original_generation=draft.attempt_id,draft.generation_id
        original_hash=db.get(Document,UUID(doc['id'])).sha256
        generation=db.get(ProcessingGeneration,original_generation)
        # Valid unrelated generation, while the active indexed revision remains the old draft.
        current=ProcessingGeneration(id=uuid4(),identity=uuid4().hex,document_id=UUID(doc['id']),
            attempt_id=original_attempt,pipeline_version=generation.pipeline_version,input_sha256='c'*64,
            config_fingerprint=generation.config_fingerprint,config_snapshot=generation.config_snapshot,status='completed')
        db.add(current);db.flush()
        document=db.get(Document,UUID(doc['id']))
        document.processing_generation_id=current.id
        document.current_parsing_attempt_id=uuid4()
    rid,_=submit(world,kbs=[world[3]])
    world[0].portal.call(execute,world,rid,AuditedModel(world,rid),search)
    result=world[0].get('/api/v1/runs/'+rid).json()
    assert result['run_state']=='succeeded',result
    ref=result['source_references'][0]
    assert ref['attempt_id']==str(original_attempt) and ref['generation_id']==str(original_generation)
    assert ref['source_hash']==original_hash and ref['source_hash']!='c'*64
    assert result['knowledge_references'][0]==ref


def test_plain_summary_and_comparison_use_normal_chat_when_no_source_history(world):
    for question in ('总结一下常见排序算法','Compare sorting algorithms'):
        rid,_=submit(world,question=question)
        model=AuditedModel(world,rid,forbid_retrieval=True,output='A generic explanation.')
        world[0].portal.call(execute,world,rid,model,Mock(side_effect=AssertionError('no KB')))
        result=world[0].get('/api/v1/runs/'+rid).json()
        assert result['run_state']=='succeeded' and model.generated==1,result
        assert result['turn_context']['prompt_messages'] and result['source_references']==[]


def test_notice_filename_numbers_are_not_model_citations(world,monkeypatch):
    from unit.chat_attachments.attachment_support import parsed
    sid,items=uploaded(world,files=[('partial[999].txt',b'partial source')],ready=False)
    parse_attachment(world,items[0]['id'],output=parsed('partial evidence',partial=True),monkeypatch=monkeypatch)
    rid,_=submit(world,sid=sid,attachments=items)
    model=AuditedModel(world,rid,forbid_retrieval=True,output='Supported.[1]')
    world[0].portal.call(execute,world,rid,model,Mock(side_effect=AssertionError('no KB')))
    result=world[0].get('/api/v1/runs/'+rid).json()
    assert result['run_state']=='succeeded',result
    assert '[999]' in result['content'] and result['turn_context']['cited_ref_nos']==[1]


def test_json_path_indices_are_not_citations_in_model_answer(world):
    sid, items = uploaded(world)
    rid, _ = submit(world, sid=sid, attachments=items)
    output = '字段 $.items[0].id 与 $.items[1].id 是数组路径。结论[1]'
    model = AuditedModel(world, rid, forbid_retrieval=True, output=output)
    world[0].portal.call(execute, world, rid, model, Mock(side_effect=AssertionError('no KB')))
    result = world[0].get('/api/v1/runs/' + rid).json()
    assert result['run_state'] == 'succeeded', result
    assert result['content'] == output
    assert result['turn_context']['cited_ref_nos'] == [1]


@pytest.mark.parametrize('output,cited,code', [
    ('$.items[0].id 与 $.items[1].id。事实[1][2]', [1, 2], None),
    ('`示例[999]` 中文[1]', [1], None),
    ('``示例 ` [999]`` 中文[1]', [1], None),
    (chr(10).join(['```json', '{"ids": [999]}', '```', '中文[2]']), [2], None),
    (chr(10).join(['~~~json', '[999]', '~~~', '中文[1]']), [1], None),
    (chr(92) + '[999] 中文[1]', [1], None),
    ('$.items[0].id 与 $.items[1].id', [], 'missing_citations'),
    ('`示例[1]`', [], 'missing_citations'),
    ('中文[1] 未知[999]', [], 'invalid_citations'),
    ('[123456789012345678901234567890123456789012345678901234567890123456789]', [], 'invalid_citations'),
])
def test_citation_grammar_survives_character_chunks_and_sse_recovery(world, output, cited, code):
    class CharacterModel(AuditedModel):
        async def stream(self, messages, *, max_output_tokens=None):
            async for part in super().stream(messages, max_output_tokens=max_output_tokens):
                for character in part:
                    yield character

    sid, items = uploaded(world, files=[('one.txt', b'first source'), ('two.txt', b'second source')])
    rid, _ = submit(world, sid=sid, attachments=items)
    model = CharacterModel(world, rid, forbid_retrieval=True, output=output)
    world[0].portal.call(execute, world, rid, model, Mock(side_effect=AssertionError('no KB')))
    result = world[0].get('/api/v1/runs/' + rid).json()
    assert result['run_state'] == ('failed' if code else 'succeeded'), result
    assert result['error'].get('code') == code
    assert result['content'] == output
    assert result['turn_context']['cited_ref_nos'] == cited
    assert world[0].get(f'/api/v1/runs/{rid}/context').json() == result['turn_context']
    raw = world[0].get(f'/api/v1/runs/{rid}/events').text
    frames = [frame.splitlines() for frame in raw.split(chr(10) * 2) if frame.strip()]
    events = [(next(line[7:] for line in frame if line.startswith('event: ')),
               json.loads(next(line[6:] for line in frame if line.startswith('data: ')))) for frame in frames]
    assert ''.join(value['data']['delta'] for kind, value in events if kind == 'answer_delta') == output
    assert [value['seq'] for _, value in events] == sorted({value['seq'] for _, value in events})
    assert [value['data']['cited_ref_nos'] for kind, value in events if kind == 'context'][-1] == cited
    snapshot = world[0].get(f'/api/v1/runs/{rid}/events?after={rid}:99999').text
    data = json.loads(next(line[6:] for line in snapshot.splitlines() if line.startswith('data: ')))['data']
    assert data['message']['content'] == output and data['message']['turn_context']['cited_ref_nos'] == cited


@pytest.mark.parametrize('restriction', ['none', 'budget', 'partial'])
def test_foundation_full_document_coverage_is_enforced_without_question_keywords(world, monkeypatch, restriction):
    from app.processing.normalization.output import ParsedOutput
    from app.modules.qa.attachment_context import task_kind
    source = 'START_MARKER ' + 'source details ' * 110 + ' END_MARKER'
    question = 'Process the selected input'
    assert task_kind(question) != 'full_text' and len(source) > 1200
    sid, items = uploaded(world, files=[('source.txt', source.encode())], ready=restriction != 'partial')
    if restriction == 'partial':
        locator = dict(kind='line', line_start=1, line_end=1)
        output = ParsedOutput(markdown=source, resources={}, units=[dict(text=source, locator=locator)],
            segments=[dict(locator=locator, status='ok'), dict(locator=dict(kind='line',
                line_start=2, line_end=2), status='failed', error_code='recognition_failed')], diagnostics=[],
            raw_artifact=dict(data=source.encode(), extension='md', media_type='text/markdown'))
        parse_attachment(world, items[0]['id'], output=output, monkeypatch=monkeypatch)
    world[4].qa_routing_policy = 'foundation_v1'
    world[4].qa_evidence_max_tokens = 500 if restriction == 'budget' else 10000
    rid, _ = submit(world, sid=sid, attachments=items, kbs=[world[3]], question=question)

    class FullDocument(PlannedSectionModel):
        async def invoke(self, messages, **kwargs):
            response = await super().invoke(messages, **kwargs)
            if 'input' in json.loads(messages[-1]['content']):
                return response
            proposal = json.loads(response)
            proposal['tasks'][0]['evidence'].update(coverage='full_document', sections=[])
            return json.dumps(proposal)

    model = FullDocument(world, rid)
    search = Mock(side_effect=AssertionError('Specified attachment input must not retrieve KB'))
    world[0].portal.call(execute, world, rid, model, search)
    result = world[0].get('/api/v1/runs/' + rid).json()
    task = result['result_context']['task_results'][0]
    assert task['coverage']['task'] == 'full_text'
    assert result['turn_context']['included'] == result['turn_context']['prompt_messages'] == []
    assert model.generated == 0 and task['coverage']['generation_authorized'] is False
    if restriction == 'none':
        assert result['run_state'] == 'failed' and task['outcome'] == 'technical_error', result
        ref, = reviewed_references(world, rid)
        assert ref['actual_text'] == source and ref['span_start'] == 0 and ref['span_end'] == len(source)
        assert ref['coverage']['text_complete'] is True
        assert result['error']['code'] == 'semantic_review_unverified'
    else:
        assert result['run_state'] == 'succeeded' and task['outcome'] == 'coverage_gap', result
        assert task['coverage']['complete'] is False
        assert task['coverage']['model_call_planned'] is False
    search.assert_not_called()
