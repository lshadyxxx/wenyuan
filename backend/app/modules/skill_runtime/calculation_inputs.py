"""Validate calculator arguments against current user parameters and ERP fields."""
from decimal import Decimal, InvalidOperation


def matching(value, expected):
    try:
        return Decimal(str(value)) == Decimal(str(expected))
    except InvalidOperation:
        return value == expected


def input_issues(tool, args, inputs, steps):
    if tool == 'calc.reorder_review':
        expected = inputs.get('approved_quantity')
        return [] if matching(args.get('approved_quantity'), expected) else [
            dict(field='approved_quantity', expected=expected, source='user')]
    if tool not in ('calc.profit', 'calc.quote_compare'):
        return []
    fields = ('price', 'target_margin') if tool == 'calc.profit' else ('quantity',)
    issues = [dict(field=key, expected=inputs[key], source='user') for key in fields
        if key in inputs and not matching(args.get(key), inputs[key])]
    if tool != 'calc.profit':
        return issues
    erp_fields = ('purchase_cost', 'weight_kg', 'length_cm', 'width_cm', 'height_cm',
        'freight_rate_per_kg', 'volumetric_divisor', 'fx_rate')
    for key in erp_fields:
        records = [record for step in steps if step['kind'] == 'mcp' and step['status'] == 'ran'
            and not step.get('truncated') for record in step['result'].get('records', [])
            if key in record and ('sku' not in record or record['sku'] == inputs.get('sku'))]
        if key == 'fx_rate':
            records = [record for record in records if record.get('from_currency') == args.get('site_currency')]
        if records and not matching(args.get(key), records[-1][key]):
            issues.append(dict(field=key, expected=records[-1][key], source='erp'))
    return issues
