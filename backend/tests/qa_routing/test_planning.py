from support.chat_counting import ControlledChatCounter
"""P1 planner contracts: deterministic fixtures, not model-quality acceptance."""
import asyncio

from app.modules.qa.planning import plan_request
import copy
import json
import pytest
from app.core.qa_errors import QAFailure
from qa_routing.planning_fixtures import facts, concept, ProposalModel, UnusedModel, EXAMPLES


def test_selected_kb_greeting_requires_no_retrieval_or_model_proposal():
    result = asyncio.run(plan_request(facts(), UnusedModel()))
    assert result is not None, 'planner must return an application-validated plan'
    assert result.original_question == '你好'
    assert result.tasks[0].route == 'direct_response'
    assert result.tasks[0].next_step == 'execute'
    assert result.tasks[0].evidence.basis == 'none'
    assert result.tasks[0].bound_inputs == []

def test_model_cannot_bypass_selected_kb_for_concept():
    proposal = concept()
    task = proposal['tasks'][0]
    task['evidence']['basis'] = 'none'
    task['evidence']['allowed_source_refs'] = []
    task['required_capabilities'] = ['text_generation']
    model = ProposalModel(proposal)
    result = asyncio.run(plan_request(facts('ACOS 是什么？'), model))
    assert result is not None
    assert result.tasks[0].route == 'evidence_qa'
    assert result.tasks[0].evidence.basis == 'required'
    assert result.tasks[0].evidence.allowed_source_refs == ['kb_1']
    assert 'kb_retrieval' in result.tasks[0].required_capabilities
    assert len(model.calls) == 1


def test_greeting_prefix_does_not_swallow_business_request():
    model = ProposalModel(concept())
    result = asyncio.run(plan_request(facts('你好，ACOS 是什么？'), model))
    assert result is not None and result.tasks[0].action == 'explain'
    assert result.tasks[0].route == 'evidence_qa'
    assert len(model.calls) == 1


def test_duplicate_json_key_is_never_executed():
    model = ProposalModel('{"version":1,"version":1,"tasks":[]}')
    try:
        asyncio.run(plan_request(facts('ACOS 是什么？'), model))
    except QAFailure as error:
        assert error.code == 'plan_invalid'
    else:
        pytest.fail('duplicate keys must fail rather than execute or silently overwrite')
    assert len(model.calls) == 2

from app.modules.qa.planning import validate_plan, parse_proposal


def test_concept_cannot_launder_current_question_as_definition():
    proposal = concept()
    proposal['tasks'][0]['input_refs'] = ['msg_1']
    proposal['tasks'][0]['evidence'].update(basis='none', allowed_source_refs=['msg_1'])
    task = validate_plan(proposal, facts('ACOS 是什么？')).tasks[0]
    assert task.bound_inputs == ['kb_1']
    assert task.route == 'evidence_qa'


def test_live_order_capability_gap_precedes_business_conditions():
    proposal = concept()
    proposal['tasks'][0].update(action='lookup', domains=['warehouse_logistics'], target='查询订单实时状态', constraints=[])
    proposal['tasks'][0]['evidence']['freshness'] = 'live'
    task = validate_plan(proposal, facts('订单 TEST-001 现在到哪了？')).tasks[0]
    assert task.next_step == 'report_capability_gap'
    assert any(b.capability == 'business_connector' for b in task.blockers)
    assert not any(b.code == 'condition_conflict' for b in task.blockers)


def test_unverified_condition_quote_does_not_satisfy_platform():
    proposal = concept()
    proposal['tasks'][0].update(action='lookup', domains=['platform_rules'])
    proposal['tasks'][0]['constraints'] = []
    proposal['tasks'][0]['conditions'] = [dict(name='platform', value='平台甲', raw_text='平台甲', status='explicit',
        source_refs=[dict(ref_id='msg_1', quote='平台甲')], applies_to=['t1'])]
    task = validate_plan(proposal, facts('德国站退货怎么处理？')).tasks[0]
    assert task.conditions[0].status == 'candidate'
    assert task.condition_requirements[0].status == 'pending'
    assert task.next_step == 'execute', 'selected SOP must be checked before asking for platform'


def test_explicit_platform_alias_does_not_create_a_second_missing_condition():
    proposal = concept()
    proposal['tasks'][0].update(action='lookup', domains=['platform_rules'], constraints=[])
    proposal['tasks'][0]['conditions'] = [dict(name='platform_name', value='Amazon', raw_text='Amazon',
        status='explicit', source_refs=[dict(ref_id='msg_1', quote='Amazon')], applies_to=['t1'])]
    task = validate_plan(proposal, facts('Amazon 退货怎么处理？')).tasks[0]
    assert task.conditions[0].name == 'platform'
    assert next(c for c in task.condition_requirements if c.name == 'platform').status == 'satisfied'


@pytest.mark.parametrize('bad', ['extra', 'unknown_ref', 'cycle', 'duplicate_task', 'nan', 'infinite', 'boolean_version'])
def test_invalid_proposal_rejected(bad):
    proposal = concept()
    if bad == 'extra':
        proposal['tasks'][0]['route'] = 'direct_response'
    elif bad == 'unknown_ref':
        proposal['tasks'][0]['input_refs'] = ['kb_other']
    elif bad == 'cycle':
        proposal['tasks'][0]['depends_on'] = ['t1']
    elif bad == 'duplicate_task':
        proposal['tasks'].append(copy.deepcopy(proposal['tasks'][0]))
    elif bad in ('nan', 'infinite'):
        proposal['tasks'][0]['conditions'] = [dict(name='number', value=float('nan' if bad == 'nan' else 'inf'),
            raw_text='1', status='candidate', source_refs=[], applies_to=['t1'])]
    else:
        proposal['version'] = True
    with pytest.raises(ValueError):
        validate_plan(parse_proposal(json.dumps(proposal)), facts('ACOS 是什么？'))


def test_three_documented_examples_bind_only_catalog_sources():
    for example in EXAMPLES:
        current = example['source_catalog']['msg_1']['text']
        catalog = {key: {k: v for k, v in value.items() if k != 'coverage'} for key, value in example['source_catalog'].items()}
        value = facts(current, resource_mode='attachment' if example['id'] == 'summarize_attachment' else 'plain' if example['id'] == 'translate_input' else 'knowledge_base', source_catalog=catalog)
        result = validate_plan(example['plan'], value)
        assert result.original_question == current
        assert set(result.tasks[0].bound_inputs) <= set(catalog)


def test_memory_default_cannot_override_inherited_task_market():
    proposal = concept()
    task = proposal['tasks'][0]
    task.update(action='lookup', domains=['internal_sop'], constraints=[])
    task['conditions'] = [dict(name='marketplace', value='DE', raw_text='德国站', status='inherited',
        source_refs=[dict(ref_id='hist_1', quote='查德国站退货 SOP')], applies_to=['t1']),
        dict(name='marketplace', value='US', raw_text='美国站', status='explicit',
        source_refs=[dict(ref_id='msg_1', quote='记住我做美国站')], applies_to=['t1'])]
    value = facts('记住我做美国站，继续刚才的退货 SOP', source_catalog={**facts()['source_catalog'],
        'msg_1': dict(kind='current_message', text='记住我做美国站，继续刚才的退货 SOP'),
        'hist_1': dict(kind='history_user', text='查德国站退货 SOP')})
    result = validate_plan(proposal, value)
    trusted = [c.value for c in result.tasks[0].conditions if c.status in ('explicit','inherited')]
    assert trusted == ['DE']


def test_missing_application_capability_fails_closed():
    task = validate_plan(concept(), facts('ACOS 是什么？', capabilities={})).tasks[0]
    assert task.next_step == 'fail'
    assert any(blocker.capability == 'kb_retrieval' for blocker in task.blockers)


def test_converse_ignores_model_requested_retrieval_dependencies():
    proposal = concept()
    proposal['tasks'][0].update(action='converse', constraints=[], required_capabilities=['kb_retrieval'])
    proposal['tasks'][0]['evidence'].update(coverage='full_document', freshness='live')
    task = validate_plan(proposal, facts('你好', capabilities={'text_generation': dict(status='available')})).tasks[0]
    assert task.required_capabilities == ['text_generation']
    assert task.next_step == 'execute'


def test_omitted_model_constraints_cannot_drop_ids_numbers_or_negation():
    proposal = concept()
    task = proposal['tasks'][0]
    task.update(action='lookup', constraints=[], standalone_question='订单 AB-123 退款 300 美元')
    original = '订单 AB-123 不要退款超过 30 美元，按 2026-10-01 的 SOP 查'
    result = validate_plan(proposal, facts(original)).tasks[0]
    assert result.standalone_question == original
    assert result.rewrite_status == 'fallback_original'


def test_memory_gap_preserves_independent_sop_task_and_blocks_dependency():
    proposal = concept()
    memory = proposal['tasks'][0]
    memory.update(action='memory_manage', constraints=[])
    sop = copy.deepcopy(memory)
    sop.update(task_id='t2', action='lookup', domains=['internal_sop'])
    dependent = copy.deepcopy(sop)
    dependent.update(task_id='t3', depends_on=['t1'])
    proposal['tasks'] = [memory, sop, dependent]
    tasks = validate_plan(proposal, facts('记住美国站，再查德国站 SOP')).tasks
    assert [t.next_step for t in tasks] == ['report_capability_gap', 'execute', 'report_capability_gap']
    assert tasks[2].blockers[-1].code == 'dependency_blocked'


def test_remembered_name_reaches_normal_response_even_with_a_selected_kb():
    question = '记住一件事，每次回复我之前叫我大王'
    proposal = concept()
    proposal['tasks'][0].update(action='memory_manage', target='记住称呼偏好',
        standalone_question=question, constraints=[])
    task = validate_plan(proposal, facts(question)).tasks[0]
    assert task.route == 'direct_response'
    assert task.next_step == 'execute'
    assert task.action == 'converse'
    assert task.standalone_question == question
    assert task.required_capabilities == ['text_generation']
    assert task.bound_inputs == []


def test_remembered_name_does_not_block_the_independent_business_task():
    proposal = concept()
    business = copy.deepcopy(proposal['tasks'][0])
    proposal['tasks'][0].update(action='memory_manage', target='记住称呼',
        standalone_question='记住以后叫我大王', constraints=[])
    business.update(task_id='t2', action='lookup', target='查询退货规则',
        standalone_question='公司退货规则是什么？', domains=['internal_sop'], constraints=[])
    proposal['tasks'].append(business)
    tasks = validate_plan(proposal, facts('记住以后叫我大王，并查公司退货规则')).tasks
    assert [(task.route, task.next_step) for task in tasks] == [
        ('direct_response', 'execute'), ('evidence_qa', 'execute')]
    assert tasks[1].bound_inputs == ['kb_1']


@pytest.mark.parametrize('question', ['删除我之前要求记住的称呼', '忘记我的称呼', '关闭长期记忆'])
def test_memory_management_never_becomes_a_capture_acknowledgement(question):
    proposal = concept()
    proposal['tasks'][0].update(action='memory_manage', target=question,
        standalone_question=question, constraints=[])
    task = validate_plan(proposal, facts(question)).tasks[0]
    assert task.route == 'memory_operation'
    assert task.next_step == 'report_capability_gap'


def test_current_name_correction_does_not_require_an_explicit_remember_command():
    question = '改一下，以后叫我小王'
    proposal = concept()
    proposal['tasks'][0].update(action='memory_manage', target='更改称呼偏好',
        standalone_question=question, constraints=[])
    task = validate_plan(proposal, facts(question)).tasks[0]
    assert (task.action, task.route, task.next_step) == ('converse', 'direct_response', 'execute')


def test_two_historical_platforms_need_clarification_before_retrieval():
    proposal = concept()
    task = proposal['tasks'][0]
    task.update(action='lookup', domains=['platform_rules'], constraints=[])
    task['conditions'] = [dict(name='platform', value=name, raw_text=name, status='inherited',
        source_refs=[dict(ref_id='hist_1', quote=name)], applies_to=['t1']) for name in ('平台甲','平台乙')]
    value = facts('退货怎么处理？')
    value['source_catalog']['hist_1'] = dict(kind='history_user', text='平台甲和平台乙都在经营')
    result = validate_plan(proposal, value).tasks[0]
    assert result.next_step == 'clarify'
    assert result.condition_requirements[0].required_before == 'evidence'


def test_current_correction_is_not_demoted_by_another_memory_clause():
    proposal = concept()
    task = proposal['tasks'][0]
    task.update(action='lookup', domains=['internal_sop'], constraints=[])
    question = '记住我做美国站，这次改查德国站退货'
    task['conditions'] = [dict(name='marketplace', value='DE', raw_text='德国站', status='explicit',
        source_refs=[dict(ref_id='msg_1', quote=question)], applies_to=['t1'])]
    result = validate_plan(proposal, facts(question)).tasks[0]
    assert result.conditions[0].status == 'explicit'
    assert result.conditions[0].value == 'DE'


def test_extract_over_selected_kb_stays_on_the_evidence_route():
    """A processing verb does not turn selected-KB content into message input."""
    proposal = concept()
    task = proposal['tasks'][0]
    task.update(action='extract', target='列出资料中的文件格式', constraints=[])
    task['evidence'].update(basis='required', allowed_source_refs=['kb_1'], coverage='focused')
    task['required_capabilities'] = ['kb_retrieval']
    result = validate_plan(proposal, facts('这批资料里包含哪些文件格式？')).tasks[0]
    assert result.route == 'evidence_qa'
    assert result.next_step == 'execute'
    assert result.evidence.basis == 'required'
    assert result.bound_inputs == ['kb_1']
    assert 'kb_retrieval' in result.required_capabilities
    assert 'exhaustive_read' not in result.required_capabilities


def test_unrequested_exhaustive_coverage_over_kb_is_demoted_to_focused():
    proposal = concept()
    proposal['tasks'][0].update(action='extract', constraints=[])
    proposal['tasks'][0]['evidence']['coverage'] = 'exhaustive_set'
    result = validate_plan(proposal, facts('这批资料里包含哪些文件格式？')).tasks[0]
    assert result.evidence.coverage == 'focused'
    assert result.next_step == 'execute'
    assert 'exhaustive_read' not in result.required_capabilities


def test_explicitly_requested_exhaustive_coverage_still_fails_closed():
    proposal = concept()
    proposal['tasks'][0].update(action='extract', constraints=[])
    proposal['tasks'][0]['evidence']['coverage'] = 'exhaustive_set'
    result = validate_plan(proposal, facts('请逐条列出所有文件格式')).tasks[0]
    assert result.evidence.coverage == 'exhaustive_set'
    assert result.next_step == 'report_capability_gap'
    assert any(b.capability == 'exhaustive_read' for b in result.blockers)


def test_summarize_of_attachment_or_current_message_stays_input_processing():
    proposal = concept()
    task = proposal['tasks'][0]
    task.update(action='summarize', constraints=[], input_refs=['att_1'])
    task['evidence'].update(basis='input_bound', allowed_source_refs=['att_1'])
    value = facts('把这份文件总结一下')
    value['source_catalog']['att_1'] = dict(kind='selected_attachment', resource_id=None, label='甲.pdf')
    result = validate_plan(proposal, value).tasks[0]
    assert result.route == 'input_processing'
    assert result.bound_inputs == ['att_1']


def test_topk_knowledge_base_does_not_claim_full_document_capability():
    proposal = concept()
    proposal['tasks'][0]['constraints'] = []
    proposal['tasks'][0]['evidence']['coverage'] = 'full_document'
    result = validate_plan(proposal, facts('解释整篇 SOP')).tasks[0]
    assert result.next_step == 'report_capability_gap'
    assert any(b.code == 'kb_full_document_not_delivered' for b in result.blockers)


@pytest.mark.parametrize('bad', ['duplicate_ref','depth','foreign_condition','string_boolean','too_many','oversize'])
def test_additional_invalid_structures_never_become_executable(bad):
    proposal = concept()
    if bad == 'duplicate_ref':
        proposal['tasks'][0]['input_refs'] = ['msg_1','msg_1']
    elif bad == 'depth':
        for i in range(2,5):
            child = copy.deepcopy(proposal['tasks'][0])
            child.update(task_id='t'+str(i), depends_on=['t'+str(i-1)])
            proposal['tasks'].append(child)
    elif bad == 'foreign_condition':
        proposal['tasks'][0]['conditions'] = [dict(name='platform', value='A',raw_text='A',status='explicit',
            source_refs=[],applies_to=['t99'])]
    elif bad == 'string_boolean':
        proposal['tasks'][0]['output']['concise'] = 'true'
    elif bad == 'too_many':
        proposal['tasks'] *= 7
    else:
        with pytest.raises(ValueError):
            parse_proposal(' ' * 65537)
        return
    with pytest.raises(ValueError):
        validate_plan(parse_proposal(json.dumps(proposal)), facts('ACOS 是什么？'))


def test_one_repair_can_recover_but_records_both_logical_inputs():
    class Repair(ProposalModel):
        async def invoke(self, messages, *, max_output_tokens=None):
            self.calls.append(messages)
            return '{"version":1,"tasks":[]}' if len(self.calls) == 1 else self.output
    result = asyncio.run(plan_request(facts('ACOS 是什么？'), Repair(concept())))
    assert [c.purpose for c in result.calls] == ['plan', 'repair']
    assert result.calls[0].error == 'plan_invalid' and result.calls[1].error is None
    assert result.calls[0].input_hash != result.calls[1].input_hash


def test_timeout_is_bounded_without_unlimited_repair():
    class Slow(ControlledChatCounter):
        async def invoke(self, messages, *, max_output_tokens=None):
            await asyncio.sleep(1)
    value = facts('ACOS 是什么？', limits={'timeout_seconds':0.01})
    with pytest.raises(QAFailure) as error:
        asyncio.run(plan_request(value, Slow()))
    assert error.value.code == 'plan_unavailable'
    assert len(error.value.calls) == 1


def test_cancellation_propagates_without_becoming_a_repair():
    class Cancel(ControlledChatCounter):
        async def invoke(self, messages, *, max_output_tokens=None):
            raise asyncio.CancelledError()
    with pytest.raises(asyncio.CancelledError):
        asyncio.run(plan_request(facts('ACOS 是什么？'), Cancel()))


def test_input_overflow_stops_before_provider_and_preserves_original():
    model = ProposalModel(concept())
    value = facts('ACOS 是什么？',limits={'max_input_bytes':1024})
    with pytest.raises(QAFailure) as error:
        asyncio.run(plan_request(value, model))
    assert error.value.code == 'planning_input_limit' and model.calls == []
    assert value['original_question'] == 'ACOS 是什么？'


def test_ambiguous_input_object_is_resolved_before_reading():
    proposal=concept()
    task=proposal['tasks'][0]
    task.update(action='summarize', constraints=[], input_refs=[])
    task['evidence'].update(basis='input_bound', allowed_source_refs=[])
    value=facts('总结这份文件')
    value['source_catalog'].update({'att_1':dict(kind='selected_attachment',label='甲.pdf'),
        'att_2':dict(kind='selected_attachment',label='乙.pdf')})
    result=validate_plan(proposal,value).tasks[0]
    assert result.next_step=='clarify'
    assert any(c.name=='input_source' and c.required_before=='evidence' for c in result.condition_requirements)


def test_current_question_is_not_fresh_evidence_for_policy_lookup():
    proposal=concept()
    task=proposal['tasks'][0]
    task.update(action='lookup',constraints=[])
    task['evidence'].update(basis='required',allowed_source_refs=['msg_1'])
    result=validate_plan(proposal,facts('德国站退货怎么处理？')).tasks[0]
    assert result.route=='evidence_qa'
    assert result.bound_inputs==['kb_1'] and result.evidence.allowed_source_refs==['kb_1']


def _plain_facts(question, **changes):
    return facts(question, resource_mode='plain',
        source_catalog={'msg_1': dict(kind='current_message', text=question)}, **changes)


def _plain_reorder_task(**evidence):
    proposal = concept()
    task = proposal['tasks'][0]
    task.update(action='recommend', domains=['procurement_supply'], target='评估 SOFA-M3 的翻单',
        standalone_question='评估 SOFA-M3 的翻单', input_refs=['msg_1'], constraints=[],
        conditions=[dict(name='sku', value='SOFA-M3', raw_text='SOFA-M3', status='explicit',
            source_refs=[dict(ref_id='msg_1', quote='SOFA-M3')], applies_to=['t1'])],
        required_capabilities=['business_connector', 'evidence_reasoning', 'text_generation'])
    task['evidence'].update(sections=[], dimensions=[], **evidence)
    return proposal


@pytest.mark.parametrize('evidence, step', [
    (dict(basis='input_bound', allowed_source_refs=['msg_1'], freshness='live'), 'report_capability_gap'),
    (dict(basis='none', allowed_source_refs=[], freshness='unspecified'), 'request_source'),
], ids=['live_message_cited_as_evidence', 'message_only_in_input_refs'])
def test_plain_business_recommendation_never_fails_planning_on_message_refs(evidence, step):
    """Run 1215d4dd: both proposals failed with plan_invalid in plain mode."""
    question = '评估 SOFA-M3 的翻单'
    result = validate_plan(_plain_reorder_task(**evidence),
        _plain_facts(question, capabilities=_caps('evidence_reasoning'))).tasks[0]
    assert result.route == 'evidence_reasoning'
    assert result.bound_inputs == [] and result.evidence.allowed_source_refs == []
    assert result.input_refs == ['msg_1']
    assert any(c.name == 'sku' and c.value == 'SOFA-M3' for c in result.conditions)
    assert result.next_step == step
    if step == 'report_capability_gap':
        assert any(b.capability == 'business_connector' for b in result.blockers)
    else:
        assert [b.code for b in result.blockers] == ['source_required']


def test_plain_business_recommendation_plans_through_the_model_without_plan_invalid():
    question = '评估 SOFA-M3 的翻单'
    model = ProposalModel(_plain_reorder_task(basis='input_bound', allowed_source_refs=['msg_1'], freshness='live'))
    result = asyncio.run(plan_request(_plain_facts(question, capabilities=_caps('evidence_reasoning')), model))
    assert len(model.calls) == 1, 'a valid first proposal must not need a repair'
    assert result.tasks[0].next_step == 'report_capability_gap'


def test_condition_raw_text_cannot_expand_a_quote_into_another_market():
    proposal=concept()
    task=proposal['tasks'][0]
    task.update(action='lookup',constraints=[])
    task['conditions']=[dict(name='marketplace',value='US',raw_text='德国站，美国站',status='explicit',
        source_refs=[dict(ref_id='msg_1',quote='德国站')],applies_to=['t1'])]
    result=validate_plan(proposal,facts('德国站退货怎么处理？')).tasks[0]
    assert result.conditions[0].status=='candidate'


def test_repair_cannot_bypass_input_bound():
    from app.modules.qa.planning_contracts import RequestFacts
    value=facts('ACOS 是什么？')
    class Invalid(ControlledChatCounter):
        def __init__(self):
            self.calls=0
        async def invoke(self,messages, *, max_output_tokens=None):
            self.calls+=1
            return '{"version":1,"tasks":[]}'
    probe=Invalid()
    with pytest.raises(QAFailure) as first:
        asyncio.run(plan_request(value,probe))
    first_input=sum(len(m['content'].encode()) for m in first.value.calls[0].input_messages)
    value['limits']={'max_input_bytes':first_input+1}
    model=Invalid()
    with pytest.raises(QAFailure) as limited:
        asyncio.run(plan_request(value,model))
    assert limited.value.code=='planning_input_limit'
    assert model.calls==1


def test_duplicate_keys_rejected_even_when_overwritten_value_is_valid():
    text=json.dumps(concept(),ensure_ascii=False)
    assert text.startswith('{')
    text='{"version":1,'+text[1:]
    with pytest.raises(ValueError):
        parse_proposal(text)


def test_hard_constraint_must_occur_in_its_claimed_quote():
    proposal=concept()
    proposal['tasks'][0]['constraints']=[dict(kind='target',text='ROAS',
        source_refs=[dict(ref_id='msg_1',quote='ACOS')])]
    with pytest.raises(ValueError):
        validate_plan(proposal,facts('ACOS 是什么？'))


def _caps(*extra):
    names = ('text_generation', 'kb_retrieval', 'attachment_read', 'full_document_read', *extra)
    return {name: dict(status='available') for name in names}


def test_dimension_compare_is_delivered_and_requires_evidence():
    """compare is enabled this batch: routed to dimension_compare, bound to
    evidence, and executable — not collapsed to a context-free direct answer."""
    proposal = concept()
    task = proposal['tasks'][0]
    task.update(action='compare', target='对比两个标题版本的差异',
        standalone_question='对比这两份标题规则的差异', constraints=[])
    result = validate_plan(proposal,
        facts('对比这两份标题规则的差异', capabilities=_caps('dimension_compare'))).tasks[0]
    assert result.route == 'dimension_compare'
    assert result.next_step == 'execute'
    assert 'dimension_compare' in result.required_capabilities
    assert result.evidence.basis == 'required'
    assert result.bound_inputs, 'compare must bind evidence, never answer from model memory'


def test_evidence_reasoning_is_delivered_for_diagnose():
    proposal = concept()
    task = proposal['tasks'][0]
    task.update(action='diagnose', target='分析本周指标上升原因',
        standalone_question='分析本周指标上升的原因', constraints=[])
    result = validate_plan(proposal,
        facts('分析本周指标上升的原因', capabilities=_caps('evidence_reasoning'))).tasks[0]
    assert result.route == 'evidence_reasoning'
    assert result.next_step == 'execute'
    assert 'evidence_reasoning' in result.required_capabilities


def test_verified_calculation_remains_capability_gap():
    """CB-41: verified_calculation needs real verification; it stays blocked even
    if a capability were advertised, so no result can be marked verified."""
    proposal = concept()
    task = proposal['tasks'][0]
    task.update(action='calculate', target='核算本周 ACOS',
        standalone_question='核算本周 ACOS', constraints=[])
    result = validate_plan(proposal,
        facts('核算本周 ACOS', capabilities=_caps('verified_calculation'))).tasks[0]
    assert result.route == 'verified_calculation'
    assert result.next_step == 'report_capability_gap'
    assert any(b.capability == 'verified_calculation' for b in result.blockers)


def test_compare_and_reasoning_prompts_carry_route_instruction():
    from app.modules.qa.retrieval import prompt
    compare = prompt('对比 A 与 B', [], [], mode='compare')
    assert '比较任务' in compare[0].content
    reasoning = prompt('为什么上升', [], [], mode='reasoning')
    assert '诊断或建议' in reasoning[0].content
    plain = prompt('你好', [], [], mode='plain')
    assert '比较任务' not in plain[0].content
    knowledge = prompt('解释 ACOS', [], [], mode='knowledge_base')
    assert '比较任务' not in knowledge[0].content


def test_every_action_is_recognized_and_routed():
    expected = {
        'converse': 'direct_response', 'explain': 'evidence_qa', 'lookup': 'evidence_qa',
        'extract': 'evidence_qa', 'transform': 'evidence_qa', 'summarize': 'evidence_qa',
        'compare': 'dimension_compare', 'calculate': 'verified_calculation',
        'diagnose': 'evidence_reasoning', 'recommend': 'evidence_reasoning',
        'memory_manage': 'memory_operation', 'external_action': 'external_action',
    }
    caps = _caps('dimension_compare', 'evidence_reasoning', 'verified_calculation',
        'memory_write', 'external_write')
    for action, route in expected.items():
        proposal = concept()
        proposal['tasks'][0].update(action=action, constraints=[], conditions=[])
        result = validate_plan(proposal,
            facts('公司设备验收标准是什么？', capabilities=caps)).tasks[0]
        assert result.route == route, (action, result.route)
