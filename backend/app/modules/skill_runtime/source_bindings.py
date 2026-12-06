"""Evidence-bound calculator admission. Unsupported prose fails closed.

The Chinese rule adapter recognizes explicit field/value/unit clauses, never
numeric membership anywhere in a document. Unscoped rules require a user
confirmation bound to the complete evidence digest and business inputs.
"""
from decimal import Decimal, InvalidOperation
import hashlib
import json
import re

NUMBER = r'(\d+(?:\.\d+)?)'
EXCLUDED_RULE_TEXT = re.compile(r'不适用|已废止|仅供参考|示例值|假设|不得使用|不再适用')
RATE_RULES = {
    'referral_rate':r'平台佣金(?:为|是)(?:售价的)?\s*'+NUMBER+r'\s*%',
    'ad_rate':r'广告预留(?:为|是)(?:售价的)?\s*'+NUMBER+r'\s*%',
    'return_rate':r'退货预留(?:为|是)(?:售价的)?\s*'+NUMBER+r'\s*%',
    'target_margin':r'(?:新品)?目标毛利率(?:最低为|为|是)\s*'+NUMBER+r'\s*%',
}


def same(actual, expected):
    if isinstance(expected, (list,dict)):
        if type(actual) is not type(expected):return False
        if isinstance(expected,list):return len(actual)==len(expected) and all(same(a,b) for a,b in zip(actual,expected))
        return set(actual)==set(expected) and all(same(actual[k],v) for k,v in expected.items())
    try:
        return not isinstance(actual,bool) and Decimal(str(actual)).is_finite() and Decimal(str(actual))==Decimal(str(expected))
    except (InvalidOperation,ValueError,TypeError):return actual==expected


def scope_digest(inputs, references):
    evidence=[(str(r.get('revision_id') or r.get('index_id') or r['ref_no']),r['actual_text']) for r in references]
    return hashlib.sha256(json.dumps(dict(inputs=inputs,evidence=evidence),sort_keys=True,ensure_ascii=False).encode()).hexdigest()


def bind_reorder_review(args, inputs, references, records, bind, issue, bindings):
    def collect(tool, matches, source_field):
        return [dict(value=row[source_field], source=step['id'], record_id=row.get('record_id'),
            as_of=step['result'].get('as_of'), field=source_field)
            for step, row in records('demo-hub.' + tool) if matches(row) and source_field in row]

    reorder_id = args.get('reorder_id')
    same_reorder = lambda row: bool(reorder_id) and row.get('reorder_id') == reorder_id
    sku_candidates = collect('pur_list_reorders', same_reorder, 'sku')
    sku = sku_candidates[0]['value'] if sku_candidates else None
    if any(not same(candidate['value'], sku) for candidate in sku_candidates):
        issue('sku', 'source_conflict')
        sku = None
    same_sku = lambda row: bool(sku) and row.get('sku') == sku
    for field, source_field in (('reorder_id', 'reorder_id'), ('demand_quantity', 'quantity'),
            ('suggested_quantity', 'suggested_quantity')):
        bind(field, collect('pur_list_reorders', same_reorder, source_field))
    if 'approved_quantity' in inputs or 'approved_quantity' in args:
        bind('approved_quantity', [dict(value=inputs.get('approved_quantity'), source='user', field='approved_quantity')])
    for field in ('stock', 'in_transit', 'undelivered', 'avg_sale_7d', 'avg_sale_30d'):
        bind(field, collect('wms_get_stock_turnover', same_sku, field))
    for field in ('order_days', 'pickup_days', 'safety_days', 'target_coverage_days'):
        bind(field, collect('scm_get_replenish_params', same_sku, field))
    bind('existing_batches', collect('pur_get_contract_batches', same_sku, 'batch_numbers'))

    supplier = bind('supplier_id', collect('fac_get_quotes', same_reorder, 'supplier_id'))
    reorder_suppliers = collect('pur_list_reorders', same_reorder, 'supplier_id')
    if not reorder_suppliers or any(not row['value'] for row in reorder_suppliers):
        issue('supplier_id', 'source_missing')
    elif supplier is not None and any(row['value'] != supplier for row in reorder_suppliers):
        issue('supplier_id', 'supplier_mismatch')
    for field in ('unit_price', 'delivery_days', 'moq', 'box_quantity', 'box_length_cm', 'box_width_cm', 'box_height_cm'):
        bind(field, collect('fac_get_quotes', same_reorder, field))
    quote_currency = bind('currency', collect('fac_get_quotes', same_reorder, 'currency'))

    accounting_fields = ('platform', 'currency', 'estimation_price', 'gross_profit_delivered',
        'gross_profit_pickup', 'refund_ratio', 'ad_ratio')
    accounting = {}
    accounting_sources = []
    for step, row in records('demo-hub.fin_get_reorder_accounting'):
        if not same_reorder(row):
            continue
        if any(field not in row for field in accounting_fields):
            issue('accounting', 'source_missing')
            continue
        value = {field: row[field] for field in accounting_fields}
        platform = value['platform']
        if not isinstance(platform, str) or not platform:
            issue('accounting', 'source_missing')
            continue
        if platform in accounting and not same(value, accounting[platform]):
            issue('accounting', 'source_conflict', platform=platform)
        accounting[platform] = value
        accounting_sources.append(dict(value=value, source=step['id'], record_id=row.get('record_id'),
            as_of=step['result'].get('as_of'), field='accounting'))
    supplied = args.get('accounting')
    if not accounting:
        issue('accounting', 'source_missing')
    else:
        bindings['accounting'] = accounting_sources
        if (not isinstance(supplied, list) or len(supplied) != len(accounting)
                or not all(isinstance(row, dict) and isinstance(row.get('platform'), str) for row in supplied)
                or not same({row['platform']: row for row in supplied}, accounting)):
            issue('accounting', 'source_value_mismatch', expected=list(accounting.values()))

    currencies = {row['currency'] for row in accounting.values() if isinstance(row['currency'], str)}
    accounting_currency = next(iter(currencies)) if len(currencies) == 1 else None
    bind('fx_rate', collect('fin_get_fx_rate', lambda row: bool(accounting_currency and quote_currency)
        and row.get('from_currency') == accounting_currency and row.get('to_currency') == quote_currency, 'fx_rate'))

    for field, pattern in (
        ('variance_threshold', r'数量差异阈值为\s*' + NUMBER + r'\s*%'),
        ('low_margin_rate', r'毛利率低于\s*' + NUMBER + r'\s*%\s*时提示低毛利'),
    ):
        candidates = [dict(value=str(Decimal(match[1]) / 100), source=f"K{ref['ref_no']}",
            quote=match[0], start=match.start(), end=match.end(), revision_id=str(ref.get('revision_id') or ''))
            for ref in references if not EXCLUDED_RULE_TEXT.search(ref['actual_text'])
            for match in re.finditer(pattern, ref['actual_text'])]
        bind(field, candidates)


def validate(tool, args, inputs, steps, references, *, confirmed_scope=None):
    report={'issues':[], 'bindings':{}, 'scope_confirmation':[], 'scope_digest':scope_digest(inputs,references)}
    if tool not in ('calc.profit','calc.quote_compare','calc.reorder_review'):return report
    def issue(field, code, **detail):report['issues'].append(dict(field=field,code=code,**detail))
    def bind(field, candidates):
        if not candidates:
            issue(field,'source_missing');return None
        expected=candidates[0]['value']
        if any(not same(row['value'],expected) for row in candidates):
            issue(field,'source_conflict');return None
        report['bindings'][field]=candidates
        if not same(args.get(field),expected):issue(field,'source_value_mismatch',expected=expected)
        return expected
    records=lambda name:[(s,r) for s in steps if s.get('status')=='ran' and s.get('tool')==name
        and not s.get('truncated') for r in s.get('result',{}).get('records',[]) if isinstance(r,dict)]
    if tool == 'calc.reorder_review':
        bind_reorder_review(args, inputs, references, records, bind, issue, report['bindings'])
        return report
    def erp(field,name,condition):
        candidates=[dict(value=r[field],source=s['id'],record_id=r.get('record_id'),as_of=s['result'].get('as_of'),field=field)
            for s,r in records(name) if field in r and condition(r)]
        return bind(field,candidates)
    for field in (('price',) if tool=='calc.profit' else ('quantity',)):
        bind(field,[dict(value=inputs[field],source='user',field=field)] if field in inputs else [])
    if tool=='calc.quote_compare':
        original=[r for _,r in records('demo-erp.get_supplier_quotes')]
        supplied=args.get('quotes',[])
        if not isinstance(supplied,list):issue('quotes','invalid_quotes');return report
        for quote in supplied:
            matches=[r for r in original if r.get('supplier_id')==quote.get('supplier_id')]
            if not matches or not any(all(same(quote.get(k),r.get(k)) for k in
                ('currency','moq','lead_time_days','valid_until','tiers')) for r in matches):
                issue('quotes','source_value_mismatch',supplier_id=quote.get('supplier_id'))
        if not supplied:issue('quotes','source_missing')
        report['bindings']['quotes']=[dict(source=s['id'],record_id=r.get('record_id')) for s,r in records('demo-erp.get_supplier_quotes')]
        return report
    for field in ('weight_kg','length_cm','width_cm','height_cm'):
        erp(field,'demo-erp.get_product',lambda r:r.get('sku')==inputs.get('sku'))
    erp('purchase_cost','demo-erp.get_purchase_cost',lambda r:r.get('sku')==inputs.get('sku'))
    currencies={r.get('currency') for _,r in records('demo-erp.get_purchase_cost') if r.get('sku')==inputs.get('sku')}
    if len(currencies)!=1 or not next(iter(currencies),None):issue('purchase_currency','source_missing_or_conflicting')
    purchase_currency=next(iter(currencies),None)
    def rule(field,pattern,convert=lambda m:m[1], *, scope=True):
        candidates=[]
        for ref in references:
            text=ref['actual_text']
            if EXCLUDED_RULE_TEXT.search(text):continue
            sites=set(re.findall(r'\b[a-z][a-z0-9]+-(?:us|jp|uk|de|fr|ca|au)\b',text,re.I))
            if sites and inputs.get('site') not in sites:continue
            for match in re.finditer(pattern,text):
                candidates.append(dict(value=convert(match),source='K'+str(ref['ref_no']),
                    quote=match[0],start=match.start(),end=match.end(),revision_id=str(ref.get('revision_id') or ''),scoped=inputs.get('site') in sites))
        value=bind(field,candidates)
        if candidates and scope and not all(c['scoped'] for c in candidates) and confirmed_scope!=report['scope_digest']:
            report['scope_confirmation'].append(dict(field=field,sources=candidates))
        return value
    currency=rule('site_currency',r'币种(?:为|是)?\s*([A-Z]{3})')
    for field,pattern in RATE_RULES.items():
        if field=='target_margin' and field in inputs:
            bind(field,[dict(value=inputs[field],source='user',field=field)]);continue
        rule(field,pattern,lambda m:str(Decimal(m[1])/100))
    rule('referral_min_fee',r'(?:单件)?最低佣金\s*'+NUMBER+r'\s*([A-Z]{3})',lambda m:m[1] if m[2]==currency else 'currency_conflict')
    bands=[]
    for ref in references:
        if inputs.get('site','') not in ref['actual_text']:continue
        if EXCLUDED_RULE_TEXT.search(ref['actual_text']):continue
        matches=list(re.finditer(r'(?:计费重)?不超过\s*'+NUMBER+r'\s*kg\s*时为\s*'+NUMBER+r'\s*([A-Z]{3})',ref['actual_text']))
        if matches:
            bands.append(dict(value=[{'max_kg':m[1],'fee':m[2]} for m in matches if m[3]==currency],source='K'+str(ref['ref_no']),
                quote='; '.join(m[0] for m in matches),revision_id=str(ref.get('revision_id') or '')))
    bind('fulfillment_fee_bands',bands)
    # Channel and destination are evidence facts too, not model-selected bypasses.
    channels=set();destinations=set();route_sources=[]
    for ref in references:
        if EXCLUDED_RULE_TEXT.search(ref['actual_text']):continue
        sites=set(re.findall(r'\b[a-z][a-z0-9]+-(?:us|jp|uk|de|fr|ca|au)\b',ref['actual_text'],re.I))
        if sites and inputs.get('site') not in sites:continue
        routes=re.findall(r'默认头程渠道为\s*([a-z_]+)',ref['actual_text'])
        targets=re.findall(r'目的地代码\s*([A-Z]{2})',ref['actual_text'])
        channels.update(routes);destinations.update(targets)
        if routes or targets:
            route_sources.append(dict(source='K'+str(ref['ref_no']),quote=ref['actual_text'],scoped=inputs.get('site') in sites))
    if len(channels)!=1 or len(destinations)!=1:issue('freight_route','source_missing_or_conflicting')
    if route_sources and not all(s['scoped'] for s in route_sources) and confirmed_scope!=report['scope_digest']:
        report['scope_confirmation'].append(dict(field='freight_route',sources=route_sources))
    valid_route=lambda r:r.get('channel') in channels and r.get('destination') in destinations and r.get('currency')==purchase_currency
    erp('freight_rate_per_kg','demo-erp.get_freight_rate',valid_route)
    erp('volumetric_divisor','demo-erp.get_freight_rate',valid_route)
    erp('fx_rate','demo-erp.get_fx_rate',lambda r:r.get('from_currency')==currency and r.get('to_currency')==purchase_currency)
    if currency!=args.get('site_currency'):issue('site_currency','source_value_mismatch',expected=currency)
    return report
