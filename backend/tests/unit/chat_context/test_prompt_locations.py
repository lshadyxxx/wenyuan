import json
from types import SimpleNamespace
from app.modules.qa.retrieval import attachment_locations, joint_budget, prompt, render_evidence


def ref(**updates):
    value = dict(source_kind='attachment', filename='map.xmind', ref_no=1,
        actual_text='Root\nDetached Risk', span_start=0, attachment_id='a',
        source_locations=[dict(start=5, end=18, source_id='content.json', mapping='exact',
            locator=dict(kind='json_path', path='$[0].rootTopic.children.detached[0]'))])
    return {**value, **updates}


def test_recorded_detached_path_reaches_exact_model_prompt():
    value=ref()
    content=prompt('游离主题JSON路径是什么？',[],[value],mode='attachment')[-1].content
    assert '$[0].rootTopic.children.detached[0]' in content
    assert 'Detached Risk' in content
    rows=json.loads(attachment_locations(value).split('\n')[-1])
    assert rows == [dict(locator=value['source_locations'][0]['locator'],text='Detached Risk')]


def test_clipped_span_never_leaks_text_outside_included_evidence():
    value=ref(actual_text='Detached',span_start=5)
    rows=json.loads(attachment_locations(value).split('\n')[-1])
    assert rows[0]['text']=='Detached' and rows[0]['partial'] is True
    assert set(rows[0])=={'locator','text','partial'}
    assert 'Risk' not in render_evidence([value])


def test_invalid_or_nonoverlapping_locations_do_not_claim_structure():
    value=ref(source_locations=[dict(start=True,end=7,locator={'kind':'line','start_line':1,'end_line':1}),
        dict(start=99,end=100,locator={'kind':'line','start_line':1,'end_line':1})])
    assert attachment_locations(value)==''
    assert attachment_locations(ref(source_kind='knowledge_base'))==''


def test_structural_metadata_participates_in_evidence_budget():
    value=ref()
    body_cost=len(('[1] 附件：map.xmind\n'+value['actual_text']).encode())
    settings=SimpleNamespace(qa_model_context_tokens=100000,qa_output_max_tokens=100,
        qa_safety_tokens=100,qa_evidence_max_tokens=body_cost)
    selected,_,skipped=joint_budget([value],[],'路径',settings,mode='attachment')
    assert selected==[] and skipped[0]['reason']=='context_budget'
    settings.qa_evidence_max_tokens=10000
    selected,_,skipped=joint_budget([value],[],'路径',settings,mode='attachment')
    assert len(selected)==1 and not skipped
    assert selected[0]['actual_text']==value['actual_text']


def test_plain_line_evidence_retains_its_compact_budget_representation():
    value=ref(source_locations=[dict(start=0,end=18,mapping='exact',locator=dict(kind='line',line_start=1,line_end=2))])
    assert attachment_locations(value)==''
    assert render_evidence([value])=='[1] 附件：map.xmind\n'+value['actual_text']


def test_actual_json_fixture_keeps_first_item_and_total_with_default_budget():
    from pathlib import Path
    from uuid import uuid4
    from app.core.config import Settings
    from app.modules.qa.attachment_context import candidate_spans, coverage_result
    from app.processing.engines.lightweight.handlers import parse_json
    from app.processing.normalization.source import align

    fixture=Path(__file__).resolve().parents[4]/'test-data/json/01-equipment-record.json'
    settings=Settings(_env_file=None)
    source=SimpleNamespace(content=fixture.read_bytes(),format='json')
    parsed=parse_json(source,settings)
    locations=align(parsed.markdown,parsed.alignment_units())
    assert len(parsed.markdown)>1200 and len(locations)==len(parsed.units)
    coverage=SimpleNamespace(complete=True,missing=[],limitations=[],model_dump=lambda **kw:
        dict(complete=True,missing=[],limitations=[]))
    candidate=SimpleNamespace(attachment_id=uuid4(),session_id=uuid4(),attempt_id=uuid4(),
        generation_id=uuid4(),filename=fixture.name,format='json',source_hash='a'*64,
        text=parsed.markdown,source_locations=locations,coverage=coverage)
    question='该附件中第一项物料编号及采购总额分别是什么？请分别引用对应的 JSON 字段依据。'
    refs=candidate_spans(candidate,question)
    selected,_,skipped=joint_budget(refs,[],question,settings,mode='attachment')
    assert len(selected)==len(refs)==2 and skipped==[]
    included=''.join(r['actual_text'] for r in sorted(selected,key=lambda r:r['span_start']))
    assert included==parsed.markdown
    content=prompt(question,[],selected,mode='attachment')[-1].content
    assert 'MAT-001' in content and '2514' in content and '$.items[0]' in content
    assert len(render_evidence(selected).encode('utf-8'))<=settings.qa_evidence_max_tokens==8192
    status,notices,answer=coverage_result(question=question,
        selections=[dict(attachment_id=str(candidate.attachment_id),filename=fixture.name)],
        candidates=[candidate],included=selected,skipped=skipped,kb_ids=[])
    assert status['complete'] and notices==[] and answer==''


def test_pdf_page_intervals_reach_prompt_without_repeating_body_or_inventing_precision():
    value=ref(filename='report.pdf',actual_text='amount 2514 / error 0.50',span_start=100,
        source_locations=[
            dict(start=90,end=111,mapping='region',locator=dict(kind='page',page=4,bbox=[0,0,1,1])),
            dict(start=114,end=123,mapping='exact',locator=dict(kind='page',page=5)),
            dict(start=124,end=130,locator=dict(kind='page',page=6)),
            dict(start=100,end=110,locator=dict(kind='page',page=True))])
    rows=json.loads(attachment_locations(value).split('\n')[-1])
    assert rows==[dict(locator=dict(kind='page',page=4),start=0,end=11,mapping='region',partial=True),
        dict(locator=dict(kind='page',page=5),start=14,end=23)]
    content=prompt('请引用原件页号',[],[value],mode='attachment')[-1].content
    assert '"page":4' in content and '"page":5' in content and '"page":6' not in content
    assert content.count(value['actual_text'])==1
    assert 'region仅表示区域映射' in content


def test_legacy_pdf_page_locations_reach_actual_prompt_with_clipped_intervals():
    # The live MinerU attachment stores these flat records, not tagged locators.
    value=ref(filename='F6-source.pdf',actual_text='A001 total 26,296.00',span_start=100,
        source_locations=[
            dict(start=100,end=104,page=1,bbox=[0,0,1,1],mapping='exact',source_id='mineru:1:table:row:1'),
            dict(start=105,end=119,page=1,mapping='region',source_id='mineru:1:table:row:6'),
            dict(start=95,end=102,page=4,mapping='exact'),
            dict(start=100,end=104,page=True),
            dict(start=100,end=104,page=2,locator=dict(kind='page',page=3)),
            dict(start=100,end=104,page=0),
            dict(start=200,end=205,page=5),
            dict(start=100,end=104,page=1,bbox=[0,0,1])])
    content=prompt('逐项引用实际页',[],[value],mode='attachment')[-1].content
    assert '[1,[[0,4]]]' in content and '[4,[[0,2]]' in content
    rows=json.loads(attachment_locations(value).split(chr(10))[-1])
    assert rows==[
        [1,[[0,4]]],
        [1,[[5,19]],dict(mapping='region')],
        [4,[[0,2]],dict(partial=True)]]
    assert content.count(value['actual_text'])==1


def test_many_pdf_locations_group_only_same_page_and_preserve_every_interval():
    locations=[dict(start=i*3,end=i*3+2,page=1 if i<5 else 2,mapping='region' if i==4 else 'exact') for i in range(6)]
    value=ref(filename='table.pdf',actual_text='012345678901234567',source_locations=locations)
    rows=json.loads(attachment_locations(value).split(chr(10))[-1])
    assert rows==[
        [1,[[0,2],[3,5],[6,8],[9,11]]],
        [1,[[12,14]],dict(mapping='region')],
        [2,[[15,17]]]]
    assert '区间间隙不属该定位' in attachment_locations(value)


def test_retained_live_pdf_facts_and_actual_pages_fit_default_evidence_budget():
    from pathlib import Path
    from app.core.config import Settings
    fixture=Path(__file__).resolve().parents[4]/'test-data/chat-upload35/AC/pdf-prompt-budget.json'
    data=json.loads(fixture.read_text(encoding='utf-8'))
    selected,_,skipped=joint_budget(data['references'],[],data['question'],Settings(_env_file=None),mode='attachment')
    assert len(selected)==5 and skipped==[]
    for fact in ('A001','26,296.00','IN-2026-001','IN-2026-044'):
        assert any(fact in item['actual_text'] for item in selected)
    evidence=render_evidence(selected)
    assert len(evidence.encode('utf-8')) <= 8192
    assert evidence.count('片段已记录定位')==1
    for reference in selected:
        rows=json.loads(attachment_locations(reference,include_legend=False))
        assert rows
        assert all((isinstance(row,list) and row[0] in range(1,6))
            or (isinstance(row,dict) and row['locator']['page'] in range(1,6)) for row in rows)
