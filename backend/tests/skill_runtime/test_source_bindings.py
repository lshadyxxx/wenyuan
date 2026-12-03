from pathlib import Path
from copy import deepcopy
from app.modules.skill_runtime.source_bindings import validate
from skill_runtime.test_execution import profit_args


def fixture():
    root=Path(__file__).resolve().parents[3]
    refs=[dict(ref_no=i+1,revision_id='revision-'+str(i),actual_text=(root/'test-data/skill-flows'/name).read_text(encoding='utf-8'))
        for i,name in enumerate(('demomart-fees.md','pricing-sop.md'))]
    records=[('get_product',dict(sku='LAMP-001',weight_kg='.62',length_cm=30,width_cm=12,height_cm=8)),
        ('get_purchase_cost',dict(sku='LAMP-001',purchase_cost='18.50',currency='CNY')),
        ('get_freight_rate',dict(channel='sea_express',destination='US',freight_rate_per_kg=12,volumetric_divisor=6000,currency='CNY')),
        ('get_fx_rate',dict(from_currency='USD',to_currency='CNY',fx_rate='7.20'))]
    steps=[dict(id='E'+str(i+1),tool='demo-erp.'+name,kind='mcp',status='ran',result={'records':[record],'as_of':'2026-11-13','data_label':'demo'})
        for i,(name,record) in enumerate(records)]
    args=profit_args();args['fulfillment_fee_bands']=[{'max_kg':'.5','fee':'3.20'},{'max_kg':1,'fee':'4.10'},{'max_kg':2,'fee':'5.60'},{'max_kg':5,'fee':'8.90'}]
    inputs=dict(sku='LAMP-001',site='demomart-us',price='19.99')
    return args,inputs,steps,refs


def test_unscoped_rules_require_confirmation_bound_to_sources_and_inputs():
    args,inputs,steps,refs=fixture()
    first=validate('calc.profit',args,inputs,steps,refs)
    assert not first['issues'] and first['scope_confirmation']
    second=validate('calc.profit',args,inputs,steps,refs,confirmed_scope=first['scope_digest'])
    assert not second['issues'] and not second['scope_confirmation']
    assert second['bindings']['referral_rate'][0]['quote']=='平台佣金为售价的 15%'
    refs[1]['actual_text']=refs[1]['actual_text'].replace('8%','9%')
    changed=validate('calc.profit',args,inputs,steps,refs,confirmed_scope=first['scope_digest'])
    assert any(i['field']=='ad_rate' for i in changed['issues']) and changed['scope_confirmation']


def test_wrong_rate_units_scope_and_currency_never_pass_by_numeric_membership():
    args,inputs,steps,refs=fixture()
    args['referral_rate']='.08'
    assert any(i['field']=='referral_rate' for i in validate('calc.profit',args,inputs,steps,refs)['issues'])
    args['referral_rate']='.15';args['site_currency']='CNY'
    assert any(i['field']=='site_currency' for i in validate('calc.profit',args,inputs,steps,refs)['issues'])
    args['site_currency']='USD';inputs['site']='demomart-jp'
    assert any(i['field']=='referral_rate' and i['code']=='source_missing' for i in validate('calc.profit',args,inputs,steps,refs)['issues'])
    inputs['site']='demomart-us';refs[0]['actual_text']=refs[0]['actual_text'].replace('0.30 USD','0.30 CNY')
    assert any(i['field']=='referral_min_fee' for i in validate('calc.profit',args,inputs,steps,refs)['issues'])


def test_conflicting_or_missing_sources_block_calculation():
    args,inputs,steps,refs=fixture()
    conflicting=deepcopy(refs[0]);conflicting['ref_no']=3;conflicting['actual_text']=conflicting['actual_text'].replace('15%','18%')
    assert any(i['code']=='source_conflict' for i in validate('calc.profit',args,inputs,steps,[*refs,conflicting])['issues'])
    assert any(i['field']=='fx_rate' for i in validate('calc.profit',args,inputs,steps[:-1],refs)['issues'])
    steps[1]['result']['records'][0]['currency']='JPY'
    assert any(i['field']=='fx_rate' for i in validate('calc.profit',args,inputs,steps,refs)['issues'])


def test_quote_calculation_rejects_fabricated_tier():
    original=dict(supplier_id='S001',currency='CNY',moq=1,lead_time_days=10,valid_until='2026-12-01',tiers=[{'min_qty':1,'unit_price':'20'}])
    steps=[dict(id='E1',tool='demo-erp.get_supplier_quotes',status='ran',result={'records':[original]})]
    args=dict(quantity=10,quotes=[deepcopy(original)])
    assert not validate('calc.quote_compare',args,{'quantity':10},steps,[])['issues']
    args['quotes'][0]['tiers'][0]['unit_price']='1'
    assert validate('calc.quote_compare',args,{'quantity':10},steps,[])['issues']
