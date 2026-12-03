from app.modules.skill_runtime.calculators import profit, quote_compare
from app.modules.skill_runtime.verify import verify_answer, remove_unverified_sentences
import pytest


def profit_args():
    return dict(price='19.99', site_currency='USD', fx_rate='7.20', purchase_cost='18.50',
        weight_kg='.62', length_cm=30, width_cm=12, height_cm=8, volumetric_divisor=6000,
        freight_rate_per_kg=12, referral_rate='.15', referral_min_fee='.30', ad_rate='.08',
        return_rate='.03', target_margin='.20', fulfillment_fee_bands=[{'max_kg': 1, 'fee': '4.10'}])


def quote_result():
    return quote_compare({'quantity': 2000, 'as_of_date': '2026-11-11', 'quotes': [
        {'supplier_id': supplier, 'currency': 'CNY', 'moq': 500, 'lead_time_days': lead,
         'valid_until': '2026-12-31', 'tiers': [{'min_qty': 1, 'unit_price': price}]}
        for supplier, price, lead in [('S001', '18.50', 25), ('S002', '17.90', 35), ('S003', '17.50', 20)]]})


def trace(result, tool='calc.quote_compare'):
    return {'inputs': {'quantity': 2000}, 'steps': [
        {'id': 'C1', 'kind': 'calc', 'tool': tool, 'status': 'ran', 'result': result},
        {'id': 'E1', 'kind': 'mcp', 'status': 'ran', 'result': {'records': [
            {'supplier_id': supplier} for supplier in ('S001', 'S002', 'S003')]}}]}


def test_quote_supplier_total_is_bound_to_its_record():
    result = trace(quote_result())
    assert verify_answer('S001 总价为 35000.00 CNY。[C1]', result, [])
    assert not verify_answer('S001 总价为 37000.00 CNY。[C1]', result, [])


def test_profit_prose_cannot_use_another_cost_as_profit():
    result = trace(profit(profit_args()), 'calc.profit')
    assert verify_answer('利润为 4.10 USD。[C1]', result, [])
    assert not verify_answer('利润为 7.09 USD，毛利率 35.47%。[C1]', result, [])


def test_quote_difference_is_calculated_and_cannot_borrow_quantity():
    result = quote_result()
    comparisons = result['outputs'].get('comparisons', [])
    row = next((item for item in comparisons if item['supplier_id'] == 'S001'
                and item['compared_to'] == 'S003'), None)
    assert row is not None and row['total_difference'] == '2000.00'
    checked = trace(result)
    assert verify_answer('S001 较 S002 总价高 2000.00 CNY。[C1]', checked, [])
    assert not verify_answer('S001 较 S003 总价高 2000.00 CNY。[C1]', checked, [])


def test_fallback_removes_empty_sections_tables_and_renumbers_lists():
    result = trace(profit(profit_args()), 'calc.profit')
    answer = ('### 比价表\n| 项目 | 数值 |\n|---|---|\n| 利润 | 7.50 USD |\n'
        '### 结论\n错误利润 7.50 USD。[C1]\n'
        '### 待办\n1. 错误金额 7.50 USD。[C1]\n2. 请补充报价资料。\n4. 核对合同。\n')
    cleaned, removed = remove_unverified_sentences(answer, result, [])
    assert removed >= 3
    assert '### 比价表' not in cleaned and '### 结论' not in cleaned
    assert '|---|' not in cleaned
    assert '1. 请补充报价资料。' in cleaned and '2. 核对合同。' in cleaned


@pytest.mark.parametrize('answer,valid', [
    ('S001 总价为 37000.00 USD。[C1]', False),
    ('| 供应商 | 总价 (USD) |\n|---|---|\n| S001 | 37000.00 |', False),
    ('| 供应商 | 总价 (CNY) |\n|---|---|\n| S001 | 35000.00 |', False),
    ('| 供应商 | 总价 (CNY) |\n|---|---|\n| S001 | 37000.00 |', True),
    ('S003 比 S001 便宜 2000.00 CNY。[C1]', True),
    ('S003 比 S001 节省 5.41%。[C1]', True),
    ('S003 比 S001 便宜 2000.00 USD。[C1]', False),
    ('S001 比 S003 节省 5.41%。[C1]', False),
    ('S001 相比 S002 总价差 2000.00，节省比例 -3.35%。[C1]', False),
    ('S001 相比 S002 总价差 1200.00，节省比例 -5.71%。[C1]', False),
    ('S001 总价为 37000.00 CNY, 单价为 18.50 CNY。[C1]', True),
])
def test_quote_fields_currencies_and_comparison_direction(answer, valid):
    assert bool(verify_answer(answer, trace(quote_result()), [])) is not valid


def test_table_fallback_keeps_supplier_binding_when_removing_rows():
    answer = '| 供应商 | 总价 (CNY) |\n|---|---|\n| S001 | 35000.00 |\n| S003 | 35000.00 |\n'
    cleaned, removed = remove_unverified_sentences(answer, trace(quote_result()), [])
    assert removed == 1
    assert 'S001' not in cleaned and 'S003' in cleaned


@pytest.mark.parametrize('amount,savings,valid', [('2000.00', '-3.35%', False),
    ('1200.00', '-3.35%', True), ('1200.00', '-5.71%', False)])
def test_comparison_table_binds_both_suppliers(amount, savings, valid):
    answer = ('| 供应商 | 对比对象 | 总差价 | 节省比例 |\n|---|---|---|---|\n'
        f'| S001 | S002 | CNY {amount} | {savings} |')
    assert bool(verify_answer(answer, trace(quote_result()), [])) is not valid


def test_comparisons_handle_zero_one_and_duplicate_suppliers():
    inputs = quote_result()['inputs']
    for quotes in ([], inputs['quotes'][:1]):
        assert quote_compare({**inputs, 'quotes': quotes})['outputs']['comparisons'] == []
    for quotes in ([inputs['quotes'][0]] * 2, [inputs['quotes'][0]] * 51):
        assert 'error' in quote_compare({**inputs, 'quotes': quotes})


def test_comparison_with_rounded_zero_total_keeps_valid_quote_results():
    inputs = quote_result()['inputs']
    quotes = [{**quote, 'moq': 1, 'tiers': [{'min_qty': 1, 'unit_price': price}]}
        for quote, price in zip(inputs['quotes'][:2], ('0.001', '1.00'))]
    result = quote_compare({**inputs, 'quantity': 1, 'quotes': quotes})
    assert 'error' not in result
    assert result['outputs']['cheapest']['total'] == '0.00'
    comparison = next(row for row in result['outputs']['comparisons']
        if row['compared_to'] == 'S001')
    assert comparison['total_difference'] == '1.00'
    assert comparison['savings_pct'] is None
    assert result['warnings'] == ['comparison_zero_total']
    checked = trace(result)
    assert verify_answer('S002 比 S001 节省 100%。[C1]', checked, [])


def test_target_margin_and_original_procurement_currency_are_not_site_profit():
    result = trace(profit(profit_args()), 'calc.profit')
    result['steps'].append(dict(id='E2', kind='mcp', status='ran', result={'records':[dict(
        record_id='LAMP-001', sku='LAMP-001', purchase_cost='18.50', currency='CNY')]}))
    assert not verify_answer('目标毛利率 20%，实际毛利率 35.47%。[C1]', result, [])
    assert not verify_answer('采购成本 18.50 CNY。[E2]', result, [])
    assert verify_answer('采购成本 18.50 USD。[E2]', result, [])


def test_erp_citation_does_not_bypass_supplier_amount_binding():
    # Financial provenance still applies when a knowledge or ERP citation shares the line.
    result = trace(quote_result())
    assert verify_answer('S001 总价 35000.00 CNY。[E1]', result, [])
    assert not verify_answer('S001 总价 37000.00 CNY。[E1][C1]', result, [])
