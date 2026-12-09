"""Skill suggestion when no Skill is selected: catalog, planning, results, packages."""
import asyncio
import copy
import json
import re
import shutil
from pathlib import Path
from uuid import uuid4

import pytest
import yaml

from app.modules.qa.planning import plan_request, skill_routing_examples, validate_plan
from app.modules.qa.planning_contracts import RequestFacts
from app.modules.qa.task_results import result_context, result_text
from app.modules.skill_runtime.loader import SkillInvalid, load_package
from qa_routing.planning_fixtures import ProposalModel, concept, facts

ROOT = Path(__file__).resolve().parents[3]
REORDER_ID, PROFIT_ID = uuid4(), uuid4()
CATALOG = {
    'skill_1': dict(entry_id=REORDER_ID, name='翻单终审评估', domain='supply_chain',
        description='查询待终审翻单的库存周转、工厂报价与分平台核算，给出终审建议。',
        examples=dict(use=['RO-3108 这张翻单帮我过一下终审'], skip=['翻单终审一般看哪几个指标？'])),
    'skill_2': dict(entry_id=PROFIT_ID, name='新品利润核算', domain='sales',
        description='根据商品、站点和售价核算新品利润。',
        examples=dict(use=['帮我核算 BAG-T7 在美国站卖 29.9 美元的毛利'], skip=['毛利率和加价率有什么区别？'])),
}


def plain_facts(question, catalog=CATALOG, **changes):
    return facts(question, resource_mode='plain', skill_catalog=copy.deepcopy(catalog),
        source_catalog={'msg_1': dict(kind='current_message', text=question)}, **changes)


def reorder_task(task_id='t1', skill_refs=('skill_1',), **evidence):
    proposal = concept()
    task = proposal['tasks'][0]
    task.update(task_id=task_id, action='recommend', domains=['procurement_supply'],
        target='评估 SOFA-M3 的翻单', standalone_question='评估 SOFA-M3 的翻单',
        input_refs=['msg_1'], constraints=[], skill_refs=list(skill_refs),
        conditions=[dict(name='sku', value='SOFA-M3', raw_text='SOFA-M3', status='explicit',
            source_refs=[dict(ref_id='msg_1', quote='SOFA-M3')], applies_to=[task_id])],
        required_capabilities=['business_connector', 'text_generation'])
    task['evidence'].update(dict(basis='input_bound', allowed_source_refs=['msg_1'], freshness='live',
        sections=[], dimensions=[]), **evidence)
    return proposal


def test_matched_task_is_offered_instead_of_reporting_a_capability_gap():
    task = validate_plan(reorder_task(), plain_facts('评估 SOFA-M3 的翻单')).tasks[0]
    assert task.route == 'skill_suggestion' and task.next_step == 'suggest_skill'
    assert task.blockers == [] and task.bound_inputs == [] and task.evidence.allowed_source_refs == []
    assert task.required_capabilities == ['text_generation']
    assert task.skill_options == [dict(entry_id=str(REORDER_ID), name='翻单终审评估',
        description=CATALOG['skill_1']['description'])]
    assert any(c.name == 'sku' and c.value == 'SOFA-M3' for c in task.conditions)


def test_several_candidates_keep_the_planner_order():
    task = validate_plan(reorder_task(skill_refs=('skill_2', 'skill_1')),
        plain_facts('评估 SOFA-M3 的翻单')).tasks[0]
    assert [item['name'] for item in task.skill_options] == ['新品利润核算', '翻单终审评估']


def test_conversation_never_becomes_a_suggestion():
    proposal = reorder_task()
    proposal['tasks'][0].update(action='converse', conditions=[])
    task = validate_plan(proposal, plain_facts('早上好呀，今天有点忙')).tasks[0]
    assert task.route == 'direct_response' and task.next_step == 'execute' and task.skill_refs == []


@pytest.mark.parametrize('catalog', [CATALOG, {}], ids=['ref_outside_catalog', 'no_catalog'])
def test_unknown_skill_reference_is_a_structural_error(catalog):
    with pytest.raises(ValueError, match='unknown_skill_reference'):
        validate_plan(reorder_task(skill_refs=('skill_9',)), plain_facts('评估 SOFA-M3 的翻单', catalog))


def test_unknown_skill_reference_gets_one_repair_then_plan_invalid():
    from app.core.qa_errors import QAFailure
    model = ProposalModel(reorder_task(skill_refs=('skill_9',)))
    with pytest.raises(QAFailure) as error:
        asyncio.run(plan_request(plain_facts('评估 SOFA-M3 的翻单'), model))
    assert error.value.code == 'plan_invalid' and len(model.calls) == 2


def test_independent_task_runs_and_dependent_waits_for_the_skill_choice():
    question = '先查下退货 SOP，再评估 SOFA-M3 的翻单，然后写一句总结'
    lookup = concept()['tasks'][0]
    lookup.update(task_id='t1', constraints=[], input_refs=[], conditions=[], skill_refs=[])
    offered = reorder_task('t2')['tasks'][0]
    summary = copy.deepcopy(lookup)
    summary.update(task_id='t3', action='transform', depends_on=['t2'], target='总结评估结果', input_refs=['msg_1'])
    summary['evidence'].update(basis='input_bound', allowed_source_refs=[])
    value = facts(question, skill_catalog=copy.deepcopy(CATALOG))
    plan = validate_plan(dict(version=1, tasks=[lookup, offered, summary]), value)
    steps = {task.task_id: task.next_step for task in plan.tasks}
    assert steps['t1'] == 'execute' and steps['t2'] == 'suggest_skill'
    assert steps['t3'] == 'request_source'
    assert plan.tasks[2].blockers[-1].code == 'dependency_blocked'


def test_result_carries_options_and_the_question_to_send():
    plan = validate_plan(reorder_task(), plain_facts('评估 SOFA-M3 的翻单'))
    context = result_context(plan)
    item = context['task_results'][0]
    assert item['outcome'] == 'needs_skill_selection'
    assert item['skill_options'] == [dict(entry_id=str(REORDER_ID), name='翻单终审评估')]
    assert item['suggested_question'] == '评估 SOFA-M3 的翻单'
    assert item['limitations'] == ['这个问题可以交给「翻单终审评估」处理：' + CATALOG['skill_1']['description']]
    assert result_text(context) == item['limitations'][0]


def test_mixed_plan_offers_the_task_question_and_labels_other_tasks():
    question = '先查下退货 SOP，再评估 SOFA-M3 的翻单'
    lookup = concept()['tasks'][0]
    lookup.update(task_id='t1', constraints=[], input_refs=[], conditions=[], skill_refs=[])
    offered = reorder_task('t2')['tasks'][0]
    plan = validate_plan(dict(version=1, tasks=[lookup, offered]),
        facts(question, skill_catalog=copy.deepcopy(CATALOG), capabilities={}))
    context = result_context(plan)
    assert context['task_results'][1]['suggested_question'] == '评估 SOFA-M3 的翻单'
    lines = result_text(context).split(chr(10))
    assert lines[0].startswith('t1：') and lines[1].startswith('这个问题可以交给「翻单终审评估」处理')


def test_plain_mode_without_catalog_keeps_reporting_capability_gaps():
    task = validate_plan(reorder_task(skill_refs=()), plain_facts('评估 SOFA-M3 的翻单', {})).tasks[0]
    assert task.next_step == 'report_capability_gap'
    item = result_context(validate_plan(reorder_task(skill_refs=()), plain_facts('评估 SOFA-M3 的翻单', {})))['task_results'][0]
    assert item['outcome'] == 'capability_gap' and item['skill_options'] == [] and item['suggested_question'] is None


def test_prompt_lists_catalog_and_examples_without_entry_ids():
    model = ProposalModel(reorder_task())
    asyncio.run(plan_request(plain_facts('评估 SOFA-M3 的翻单'), model))
    system, payload = model.calls[0][0]['content'], model.calls[0][1]['content']
    assert 'skill_refs' in system and '退款审核' in system and '翻单按指定数量' not in system
    assert '翻单终审评估' in payload and 'RO-3108 这张翻单帮我过一下终审' in payload
    assert str(REORDER_ID) not in payload and str(PROFIT_ID) not in payload


def test_prompt_has_no_skill_rules_without_catalog():
    model = ProposalModel(reorder_task(skill_refs=()))
    asyncio.run(plan_request(plain_facts('评估 SOFA-M3 的翻单', {}), model))
    assert 'skill_catalog 列出' not in model.calls[0][0]['content']


def test_catalog_is_capped():
    many = {f'skill_{index}': {**CATALOG['skill_1'], 'entry_id': uuid4()} for index in range(1, 22)}
    with pytest.raises(ValueError):
        RequestFacts.model_validate(plain_facts('评估', many))


# Packages


def package_copy(tmp_path, name='supplier-quote-compare'):
    target = tmp_path / name
    shutil.copytree(ROOT / 'skills' / name, target)
    return target


def rewrite_examples(directory, value):
    path = directory / 'wenyuan.yaml'
    config = yaml.safe_load(path.read_text(encoding='utf-8'))
    if value is None:
        config.pop('routing_examples')
    else:
        config['routing_examples'] = value
    path.write_text(yaml.safe_dump(config, allow_unicode=True, sort_keys=False), encoding='utf-8')


@pytest.mark.parametrize('name', ['reorder-final-review', 'new-product-profit', 'supplier-quote-compare'])
def test_every_shipped_skill_declares_valid_routing_examples(name):
    examples = load_package(ROOT / 'skills' / name)['manifest']['routing_examples']
    assert 1 <= len(examples['use']) <= 3 and 1 <= len(examples['skip']) <= 3


def test_package_without_examples_still_loads(tmp_path):
    directory = package_copy(tmp_path)
    rewrite_examples(directory, None)
    assert 'routing_examples' not in load_package(directory)['manifest']


@pytest.mark.parametrize('value', [
    [], {'use': ['比价']}, {'use': [], 'skip': ['什么是比价']}, {'use': ['a', 'b', 'c', 'd'], 'skip': ['x']},
    {'use': ['比价', '比价'], 'skip': ['x']}, {'use': ['x' * 61], 'skip': ['y']}, {'use': [' 比价'], 'skip': ['y']},
    {'use': [1], 'skip': ['y']}, {'use': ['x'], 'skip': ['y'], 'extra': ['z']},
])
def test_invalid_routing_examples_reject_the_package(tmp_path, value):
    directory = package_copy(tmp_path)
    rewrite_examples(directory, value)
    with pytest.raises(SkillInvalid, match='invalid_routing_examples'):
        load_package(directory)


# Examples must stay out of every evaluation set.


def _normalize(text):
    return re.sub(r'[\s，。？！?,.!、：:（）()“”"]', '', text)


def test_routing_examples_never_appear_in_evaluation_sets():
    examples = [item['question'] for item in skill_routing_examples()[0]['examples']]
    for directory in sorted((ROOT / 'skills').iterdir()):
        config = yaml.safe_load((directory / 'wenyuan.yaml').read_text(encoding='utf-8'))
        examples += [*config['routing_examples']['use'], *config['routing_examples']['skip']]
    spec = (ROOT / 'docs/specs/skill-suggestion.md').read_text(encoding='utf-8')
    corpus = _normalize(''.join([
        (ROOT / 'backend/tests/qa_routing/cases.v1.json').read_text(encoding='utf-8'),
        (ROOT / 'docs/specs/cross-border-qa-routing-cases.md').read_text(encoding='utf-8'),
        spec.split('## 验收用例', 1)[1].split('\n## ', 1)[0],
    ]))
    leaked = [example for example in examples if _normalize(example) in corpus]
    assert leaked == []


def test_generic_examples_file_is_versioned():
    data, digest = skill_routing_examples()
    assert data['version'] == 'v1' and re.fullmatch('[0-9a-f]{64}', digest)
    assert json.dumps(data, ensure_ascii=False).count('退款审核') >= 3
