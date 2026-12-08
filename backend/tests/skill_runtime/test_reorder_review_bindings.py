from copy import deepcopy
from pathlib import Path

import pytest

from app.modules.skill_runtime.calculation_inputs import input_issues
from app.modules.skill_runtime.calculators import reorder_review
from app.modules.skill_runtime.completion import evaluate
from app.modules.skill_runtime.loader import load_package
from app.modules.skill_runtime.source_bindings import validate
from app.modules.skill_runtime.verify import verify_answer
from skill_runtime.test_demo_hub_mcp import demo_hub

ROOT = Path(__file__).resolve().parents[3]
TOOL = 'calc.reorder_review'


def reorder_calls(reorder_id, sku, *, keyword=None):
    return [
        ('pur_list_reorders', {'keyword': keyword or reorder_id}),
        ('wms_get_stock_turnover', {'sku': sku}),
        ('scm_get_replenish_params', {'sku': sku}),
        ('pur_get_contract_batches', {'sku': sku}),
        ('fac_get_quotes', {'reorder_id': reorder_id}),
        ('fin_get_reorder_accounting', {'reorder_id': reorder_id}),
        ('fin_get_fx_rate', {'from_currency': 'USD', 'to_currency': 'CNY'}),
    ]


def calc_args(hub, reorder_id, sku):
    order, stock, plan, batches, quote, accounting, fx = [getattr(hub, name)(**args)['records']
        for name, args in reorder_calls(reorder_id, sku)]
    accounting_fields = ('platform', 'estimation_price', 'currency', 'gross_profit_delivered', 'gross_profit_pickup', 'refund_ratio', 'ad_ratio')
    quote_fields = ('supplier_id', 'unit_price', 'currency', 'delivery_days', 'moq', 'box_quantity',
        'box_length_cm', 'box_width_cm', 'box_height_cm')
    return dict(reorder_id=reorder_id, demand_quantity=order[0]['quantity'], suggested_quantity=order[0]['suggested_quantity'],
        **{key: stock[0][key] for key in ('stock', 'in_transit', 'undelivered', 'avg_sale_7d', 'avg_sale_30d')},
        **{key: plan[0][key] for key in ('order_days', 'pickup_days', 'safety_days', 'target_coverage_days')},
        **{key: quote[0][key] for key in quote_fields}, fx_rate=fx[0]['fx_rate'],
        accounting=[{key: row[key] for key in accounting_fields} for row in accounting],
        existing_batches=batches[0]['batch_numbers'], variance_threshold='0.3', low_margin_rate='0.1')


@pytest.fixture
def evidence(demo_hub):
    reorder_id, sku = 'RO-2601', 'SOFA-M3-GRY'
    steps = [dict(id=f'E{index}', tool='demo-hub.' + name, kind='mcp', status='ran', result=getattr(demo_hub, name)(**args))
        for index, (name, args) in enumerate(reorder_calls(reorder_id, sku), 1)]
    args = calc_args(demo_hub, reorder_id, sku) | {'as_of_date': demo_hub.BASE_DATE.isoformat()}
    references = [dict(ref_no=1, revision_id='sop-v1',
        actual_text=(ROOT / 'test-data/skill-flows/reorder-review-sop.md').read_text(encoding='utf-8'))]
    return args, {'reorder_keyword': reorder_id}, steps, references


def test_binds_all_business_fields_without_scope_confirmation(evidence):
    args, inputs, steps, references = evidence
    args['approved_quantity'] = inputs['approved_quantity'] = 300
    args['accounting'].reverse()
    report = validate(TOOL, args, inputs, steps, references)
    assert not report['issues'] and not report['scope_confirmation']
    assert report['bindings'].keys() == args.keys() - {'as_of_date'}
    assert report['bindings']['approved_quantity'][0]['source'] == 'user'
    assert report['bindings']['low_margin_rate'][0]['quote'] == '毛利率低于 10% 时提示低毛利'
    assert report['bindings']['variance_threshold'][0]['quote'] == '数量差异阈值为 30%'
    assert report['bindings']['accounting'][1]['record_id'] == 'RO-2601:Wayfair'


@pytest.mark.parametrize('field,change', [
    ('unit_price', lambda value: '1.00'),
    ('accounting', lambda value: value[:1]),
    ('accounting', lambda value: value + value[:1]),
    ('accounting', lambda value: [value[0] | {'gross_profit_delivered': '1.00'}, value[1]]),
    ('approved_quantity', lambda value: 400),
])
def test_rejects_fabricated_or_incomplete_inputs(evidence, field, change):
    args, inputs, steps, references = evidence
    args[field] = change(args.get(field))
    assert any(issue['field'] == field and issue['code'] == 'source_value_mismatch'
        for issue in validate(TOOL, args, inputs, steps, references)['issues'])


def test_quote_supplier_must_match_reorder(evidence):
    args, inputs, steps, references = evidence
    quote = next(step for step in steps if step['tool'] == 'demo-hub.fac_get_quotes')
    quote['result']['records'][0]['supplier_id'] = args['supplier_id'] = 'F203'
    assert {'field': 'supplier_id', 'code': 'supplier_mismatch'} in validate(TOOL, args, inputs, steps, references)['issues']


@pytest.mark.parametrize('text,expected', [
    ('毛利率低于 10% 时提示低毛利', {'variance_threshold': 'source_missing'}),
    ('数量差异阈值为 30%。数量差异阈值为 40%。毛利率低于 10% 时提示低毛利', {'variance_threshold': 'source_conflict'}),
    ('示例值。数量差异阈值为 30%。毛利率低于 10% 时提示低毛利',
        {'variance_threshold': 'source_missing', 'low_margin_rate': 'source_missing'}),
])
def test_missing_conflicting_and_excluded_kb_rules(evidence, text, expected):
    args, inputs, steps, references = evidence
    references[0]['actual_text'] = text
    assert {issue['field']: issue['code'] for issue in validate(TOOL, args, inputs, steps, references)['issues']} == expected


def test_approved_quantity_follows_user_input(evidence):
    args, inputs, steps, references = evidence
    assert not input_issues(TOOL, args, inputs, steps)
    args['approved_quantity'] = None
    assert not input_issues(TOOL, args, inputs, steps)
    assert not validate(TOOL, args, inputs, steps, references)['issues']
    args['approved_quantity'] = 400
    assert input_issues(TOOL, args, inputs, steps) == [dict(field='approved_quantity', expected=None, source='user')]
    inputs['approved_quantity'] = 300
    assert input_issues(TOOL, args, inputs, steps) == [dict(field='approved_quantity', expected=300, source='user')]
    args['approved_quantity'] = 300
    assert not input_issues(TOOL, args, inputs, steps)


@pytest.mark.parametrize('problem,missing', [(None, []), ('state', ['翻单不在待终审状态：RO-2601']),
    ('accounting', ['缺少平台核算：Wayfair']), ('verdict', ['缺少翻单终审结论'])])
def test_completion_checks_state_platforms_and_verdict(evidence, problem, missing):
    args, inputs, steps, references = evidence
    if problem == 'state':
        steps[0]['result']['records'][0]['state'] = 3
    if problem == 'accounting':
        args['accounting'].pop()
        next(step for step in steps if step['tool'] == 'demo-hub.fin_get_reorder_accounting')['result']['records'].pop()
    result = reorder_review(args)
    if problem == 'verdict':
        del result['outputs']['verdict']
    steps.append(dict(id='C1', kind='calc', tool=TOOL, status='ran', result=result,
        source_binding=validate(TOOL, args, inputs, steps, references)))
    completion = evaluate(load_package(ROOT / 'skills/reorder-final-review'), dict(inputs=inputs, steps=steps), references, verified=True)
    assert completion['outcome'] == ('partial' if missing else 'complete')
    assert completion['missing_requirements'] == missing


def test_verifies_reorder_verdict_and_label_values(evidence):
    args, inputs, steps, references = evidence
    steps.append(dict(id='C1', kind='calc', tool=TOOL, status='ran', result=reorder_review(args)))
    trace = dict(inputs=inputs, steps=steps)
    answer = ('RO-2601 建议通过 [E1][C1]\n计算建议量 396 件，终审数量 400 件。采购金额 CNY 392,000.00。\n'
        '在库周转 25.81 天，补货时效 56 天，数量差异 1.01%。[C1]')
    assert not verify_answer(answer, trace, references)
    assert any(issue['code'] == 'bound_amount_mismatch' and issue['value'] == 'computed_quantity'
        for issue in verify_answer(answer.replace('计算建议量 396', '计算建议量 400'), trace, references))
    rejection = deepcopy(trace)
    rejection['steps'][-1]['result']['outputs']['verdict'] = 'reject'
    assert any(issue['code'] == 'verdict_mismatch' for issue in verify_answer(answer, rejection, references))


@pytest.mark.parametrize('verdict,answer,expected', [
    ('reject', 'RO-2603 不建议通过，建议驳回。', []),
    ('approve', '建议驳回。', ['建议驳回']),
    ('reject', '建议通过。', ['建议通过']),
    ('reject', '不建议通过。结论：建议通过。', ['建议通过']),
    ('manual_review', '不建议通过。', ['建议通过']),
    ('manual_review', '不 建议通过。', ['建议通过']),
    ('manual_review', '不需人工判断。', ['需人工判断']),
    ('manual_review', '不建议通过，不需人工判断。', ['建议通过', '需人工判断']),
    ('manual_review', '需人工判断。不 需人工判断。', ['需人工判断']),
    ('manual_review', '不建议驳回，需人工判断。', []),
    ('manual_review', '不建议通过。\n需人工判断。', ['建议通过']),
    ('approve', '建议通过，不需人工判断。', []),
])
def test_reorder_verdict_matches_affirmative_labels(evidence, verdict, answer, expected):
    args, inputs, steps, references = evidence
    steps[0]['result']['records'].append({'reorder_id': 'RO-2603', 'record_id': 'RO-2603'})
    result = reorder_review(args)
    result['outputs']['verdict'] = verdict
    steps.append(dict(id='C1', kind='calc', tool=TOOL, status='ran', result=result))
    issues = verify_answer(answer, dict(inputs=inputs, steps=steps), references)
    assert issues == [dict(code='verdict_mismatch', value=label, expected=verdict) for label in expected]


@pytest.mark.parametrize('failed_calculation', [False, True])
def test_reorder_answer_requires_successful_calculation_for_derived_claims(evidence, failed_calculation):
    _, inputs, steps, references = evidence
    quote = next(step for step in steps if step['tool'] == 'demo-hub.fac_get_quotes')
    quote['result']['records'] = []
    steps[0]['result']['records'][0]['suggested_quantity'] = 260
    if failed_calculation:
        steps.append(dict(id='C1', kind='calc', tool=TOOL, status='failed', result=dict(error=dict(code='invalid_arg'))))
    answer = ('物控建议 260 [E1]。已有合同批次 1、2、3 [E4]。\n批次应为 2。\n'
        '| 终审数量 | 260 件 |\n不建议驳回，需人工判断。')
    trace = dict(skill=dict(name='reorder-final-review'), inputs=inputs, steps=steps)
    assert verify_answer(answer, trace, references) == [
        dict(code='calculation_missing', value='batch_no'),
        dict(code='calculation_missing', value='decision_quantity'),
        dict(code='calculation_missing', value='需人工判断')]
    if not failed_calculation:
        trace['skill']['name'] = 'other-skill'
        assert not verify_answer(answer, trace, references)


@pytest.mark.parametrize('label', ['合同行批次', '本次批次', '批次应为', '新批次', '批次号', '批次'])
def test_reorder_batch_compares_new_batch_and_preserves_historical_batches(evidence, label):
    args, inputs, steps, references = evidence
    result = reorder_review(args)
    steps.append(dict(id='C1', kind='calc', tool=TOOL, status='ran', result=result))
    trace = dict(inputs=inputs, steps=steps)
    assert result['outputs']['contract_line']['batch_no'] == 4
    answer = f'已有合同批次 1、2、3 [E4]，{label} 4 [C1]。\n| 批次号 | 4 | [C1] |'
    assert not verify_answer(answer, trace, references)
    assert verify_answer(answer.replace(f'{label} 4', f'{label} 3'), trace, references) == [
        dict(code='bound_amount_mismatch', value='batch_no', expected='4')]


HISTORICAL_BATCH_LINES = [
    '合同批次 1、2、3 [E4]。',
    '| 合同批次 | 1、2、3 | [E4] |',
    '已交批次 1、2、3 [E4]。',
    '批次 1 已交货、批次 2 已交货 [E4]。',
    '已有合同批次 1、2、3 [E4]。',
    '批次号 2、3 [E4]。',
]


@pytest.mark.parametrize('calculated', [True, False])
@pytest.mark.parametrize('line', HISTORICAL_BATCH_LINES)
def test_reorder_batch_ignores_historical_batch_lists(evidence, line, calculated):
    args, inputs, steps, references = evidence
    if calculated:
        steps.append(dict(id='C1', kind='calc', tool=TOOL, status='ran', result=reorder_review(args)))
    trace = dict(skill=dict(name='reorder-final-review'), inputs=inputs, steps=steps)
    assert not [issue for issue in verify_answer(line, trace, references) if issue.get('value') == 'batch_no']


@pytest.mark.parametrize('line,expected', [
    ('已有最大批次 2、3，新批次号 4 [E4] [C1]。', []),
    ('| 批次号 | 4（已有批次 2、3） | [C1] [E4] |', []),
    ('新批次号 5 [C1]。', ['bound_amount_mismatch']),
    ('批次应为 5。', ['bound_amount_mismatch']),
    ('| 批次号 | 5 |', ['bound_amount_mismatch']),
])
def test_reorder_batch_checks_new_contract_line_batch(evidence, line, expected):
    args, inputs, steps, references = evidence
    steps.append(dict(id='C1', kind='calc', tool=TOOL, status='ran', result=reorder_review(args)))
    trace = dict(skill=dict(name='reorder-final-review'), inputs=inputs, steps=steps)
    assert [issue['code'] for issue in verify_answer(line, trace, references)
        if issue.get('value') == 'batch_no'] == expected


@pytest.mark.parametrize('line', ['批次应为 2。', '新批次号 2。'])
def test_reorder_batch_without_calculation_is_missing(evidence, line):
    _, inputs, steps, references = evidence
    trace = dict(skill=dict(name='reorder-final-review'), inputs=inputs, steps=steps)
    assert [issue for issue in verify_answer(line, trace, references) if issue.get('value') == 'batch_no'] == [
        dict(code='calculation_missing', value='batch_no')]
