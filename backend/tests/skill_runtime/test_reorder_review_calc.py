from pathlib import Path
import sqlite3
from types import SimpleNamespace

import pytest

from app.modules.capabilities.sources import builtin_entries
from app.modules.skill_runtime.calculators import reorder_review
from app.modules.skill_runtime.graph import model_input_schema


@pytest.fixture
def reorder_inputs():
    seed = Path(__file__).resolve().parents[3] / 'examples/demo-hub-mcp/seed.sql'
    db = sqlite3.connect(':memory:')
    db.row_factory = sqlite3.Row
    db.executescript(seed.read_text(encoding='utf-8'))

    def load(reorder_id='RO-2601', **changes):
        reorder = db.execute('SELECT * FROM reorders WHERE reorder_id=?', (reorder_id,)).fetchone()
        sku = (reorder['sku'],)
        stock = dict(db.execute('SELECT * FROM stock_turnover WHERE sku=?', sku).fetchone())
        plan = dict(db.execute('SELECT * FROM replenish_params WHERE sku=?', sku).fetchone())
        quote = dict(db.execute('SELECT * FROM quotes WHERE reorder_id=?', (reorder_id,)).fetchone())
        accounting = [dict(row) for row in db.execute('SELECT * FROM accounting WHERE reorder_id=? ORDER BY platform', (reorder_id,))]
        for row in accounting:
            del row['reorder_id']
        batches = [row[0] for row in db.execute('SELECT batch_no FROM batches WHERE sku=? ORDER BY batch_no', sku)]
        for row, fields in ((stock, ('sku',)), (plan, ('sku',)), (quote, ('reorder_id', 'supplier_name', 'quote_state'))):
            for field in fields:
                del row[field]
        return dict(reorder_id=reorder_id, demand_quantity=reorder['quantity'], suggested_quantity=reorder['suggested_quantity'],
            **stock, **plan, **quote, accounting=accounting, existing_batches=batches,
            fx_rate=db.execute('SELECT fx_rate FROM fx').fetchone()[0], variance_threshold='0.3', low_margin_rate='0.1',
            as_of_date='2026-12-07') | changes

    yield load
    db.close()


@pytest.mark.parametrize('reorder_id,summary,platforms,risks,contract', [
    ('RO-2601', ('12.4', '7d', '25.81', '58.06', 56, 31, 396, 400, 'material_control', '1.01', '136.11', 'Amazon', 'approve'),
        [('Amazon', 'delivered', '62.30', '13.54', False), ('Wayfair', 'pickup', '71.50', '16.67', False)], [],
        (400, 400, '1.417500', '567.000000', '392000.00', '2027-01-06', 4)),
    ('RO-2602', ('7.5', '30d', '20.00', '46.67', 56, 36, 325, 1200, 'demand', '269.23', '140.28', 'Amazon', 'manual_review'),
        [('Amazon', 'delivered', '58.00', '12.34', False)], [{'code': 'quantity_variance_high'}],
        (1200, 1200, '1.417500', '1701.000000', '1212000.00', '2027-01-06', 2)),
    ('RO-2603', ('9.0', '7d', '22.22', '22.22', 47, 25, 476, 480, 'material_control', '0.84', '16.39', 'Temu', 'reject'),
        [('Amazon', 'delivered', '6.20', '7.75', False), ('Temu', 'pickup', '-1.85', '-11.57', True)],
        [{'code': 'negative_profit', 'platform': 'Temu'}, {'code': 'price_below_purchase', 'platform': 'Temu'}],
        (480, 120, '0.148500', '17.820000', '56640.00', '2027-01-01', 3)),
    ('RO-2604', ('4.0', '30d', '22.50', '37.50', 47, 25, 150, 160, 'material_control', '6.67', '50.69', 'Amazon', 'approve'),
        [('Amazon', 'delivered', '21.60', '14.40', False)], [],
        (160, 160, '0.086400', '13.824000', '58400.00', '2027-01-04', 5)),
])
def test_reorder_review_golden_values(reorder_inputs, reorder_id, summary, platforms, risks, contract):
    inputs = reorder_inputs(reorder_id)
    result = reorder_review(inputs)
    assert result['formula_version'] == 'reorder-review-v1'
    assert result['inputs'] == inputs
    assert result['excluded'] == ['gross_profit_formula']
    assert result['warnings'] == []
    assert result['units']['purchase_price_site'] == 'USD'
    assert result['units']['purchase_amount'] == 'CNY'
    outputs = result['outputs']
    fields = ('daily_sales', 'daily_sales_basis', 'stock_turnover_days', 'overall_turnover_days', 'replenish_lead_days',
        'replenish_gap_days', 'computed_quantity', 'decision_quantity', 'decision_quantity_source', 'quantity_variance_pct',
        'purchase_price_site', 'lowest_profit_platform', 'verdict')
    assert {key: outputs[key] for key in fields} == dict(zip(fields, summary, strict=True))
    assert outputs['replenish_status'] == 'needs_replenishment'
    platform_fields = ('platform', 'basis', 'gross_profit', 'margin_pct', 'below_purchase')
    assert outputs['platforms'] == [row | dict(zip(platform_fields, expected, strict=True))
        for row, expected in zip(inputs['accounting'], platforms, strict=True)]
    assert outputs['risks'] == risks
    contract_fields = ('quantity', 'boxes', 'unit_cube_m3', 'total_cube_m3', 'purchase_amount', 'delivery_date', 'batch_no')
    assert outputs['contract_line'] == dict(zip(contract_fields, contract, strict=True), currency='CNY')


def test_no_sales_and_sufficient_stock(reorder_inputs):
    assert reorder_review(reorder_inputs(avg_sale_7d=0, avg_sale_30d=0)) == {
        'error': {'code': 'no_sales', 'field': 'daily_sales'}}
    result = reorder_review(reorder_inputs(stock=1500))
    outputs = result['outputs']
    assert outputs['computed_quantity'] == 0 and outputs['quantity_variance_pct'] is None
    assert outputs['replenish_status'] == 'normal'
    assert {'code': 'replenishment_not_needed'} in outputs['risks']
    assert 'computed_quantity_zero' in result['warnings']


def test_moq_rounds_to_case_and_approved_quantity_takes_precedence(reorder_inputs):
    result = reorder_review(reorder_inputs(approved_quantity=3, unit_price='10.019', existing_batches=[],
        stock=1090, in_transit=0, moq=51, box_quantity=12, avg_sale_30d='12.4'))
    outputs = result['outputs']
    assert outputs['computed_quantity'] == 60
    assert outputs['daily_sales_basis'] == '7d'
    assert outputs['decision_quantity'] == 3 and outputs['decision_quantity_source'] == 'approved'
    assert outputs['contract_line']['purchase_amount'] == '30.05'
    assert outputs['contract_line']['boxes'] == 1
    assert outputs['contract_line']['batch_no'] == 2
    assert {'code': 'below_moq'} in outputs['risks']
    assert 'quantity_not_box_multiple' in result['warnings']


def test_rejection_takes_precedence(reorder_inputs):
    outputs = reorder_review(reorder_inputs('RO-2603', approved_quantity=1))['outputs']
    assert {'code': 'negative_profit', 'platform': 'Temu'} in outputs['risks']
    assert {'code': 'quantity_variance_high'} in outputs['risks']
    assert outputs['verdict'] == 'reject'


@pytest.mark.parametrize('field,value', [('approved_quantity', True), ('demand_quantity', 3.0), ('stock', False),
    ('suggested_quantity', 4.0), ('existing_batches', [True])])
def test_rejects_non_integer_quantities(reorder_inputs, field, value):
    assert reorder_review(reorder_inputs(**{field: value}))['error']['field'] == field


def test_accounting_platforms_and_currency_must_agree(reorder_inputs):
    inputs = reorder_inputs()
    first, second = inputs['accounting']
    for change, code in (({'platform': first['platform']}, 'duplicate_platform'), ({'currency': 'CNY'}, 'currency_mismatch')):
        result = reorder_review(inputs | {'accounting': [first, second | change]})
        assert result['error'] == {'code': code, 'field': 'accounting'}


def test_reorder_model_schema_hides_application_date():
    tool = next(entry for entry in builtin_entries() if entry['name'] == 'calc.reorder_review')
    schema = tool['manifest']['inputSchema']
    assert schema['additionalProperties'] is False and 'as_of_date' in schema['required']
    visible = model_input_schema(SimpleNamespace(**tool))
    assert 'as_of_date' not in visible['properties']
    assert 'as_of_date' not in visible['required']
    assert 'as_of_date' in schema['properties']
