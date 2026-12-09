"""Real configured Skill and MCP discovery plus pure builtin tools."""
import asyncio
from app.modules.skill_runtime.loader import discover
from app.modules.skill_runtime.mcp_client import McpConnections


def builtin_entries():
    number = {'type': ['number', 'string']}
    profit_fields = {name: number for name in ('price', 'fx_rate', 'purchase_cost', 'weight_kg',
        'length_cm', 'width_cm', 'height_cm', 'volumetric_divisor', 'freight_rate_per_kg',
        'referral_rate', 'referral_min_fee', 'ad_rate', 'return_rate', 'target_margin')}
    profit_fields['site_currency'] = {'type': 'string'}
    profit_fields['fulfillment_fee_bands'] = {'type': 'array', 'minItems': 1, 'items': {
        'type': 'object', 'properties': {'max_kg': number, 'fee': number}, 'required': ['max_kg', 'fee']}}
    accounting_fields = {name: number for name in ('estimation_price', 'gross_profit_delivered',
        'gross_profit_pickup', 'refund_ratio', 'ad_ratio')}
    accounting_fields.update({name: {'type': 'string', 'minLength': 1} for name in ('platform', 'currency')})
    accounting_fields['currency'] = {**accounting_fields['currency'], 'description': '该平台售价币种，取 fin_get_reorder_accounting 记录的 currency'}
    reorder_fields = {name: number for name in ('avg_sale_7d', 'avg_sale_30d', 'unit_price', 'box_length_cm',
        'box_width_cm', 'box_height_cm', 'fx_rate', 'variance_threshold', 'low_margin_rate')}
    reorder_fields.update({name: {'type': 'string', 'minLength': 1} for name in ('reorder_id', 'supplier_id', 'currency', 'as_of_date')})
    # Platform rows carry their own selling currency, so the top-level fields need to say which record they come from.
    reorder_fields['currency'] = {**reorder_fields['currency'],
        'description': '工厂报价币种，取 fac_get_quotes 记录的 currency，不是平台售价币种'}
    reorder_fields['fx_rate'] = {**reorder_fields['fx_rate'],
        'description': 'fin_get_fx_rate 记录的 fx_rate（平台售价币种换算到工厂报价币种），原样传入'}
    reorder_fields.update({name: {'type': 'integer', 'minimum': 0} for name in
        ('stock', 'in_transit', 'undelivered', 'order_days', 'pickup_days', 'safety_days', 'delivery_days')})
    reorder_fields.update({name: {'type': 'integer', 'minimum': 1} for name in
        ('demand_quantity', 'target_coverage_days', 'moq', 'box_quantity')})
    reorder_fields.update({name: {'type': ['integer', 'null'], 'minimum': 1} for name in
        ('suggested_quantity', 'approved_quantity')})
    reorder_fields['existing_batches'] = {'type': 'array', 'items': {'type': 'integer'}}
    reorder_fields['accounting'] = {'type': 'array', 'minItems': 1, 'maxItems': 10, 'items': {
        'type': 'object', 'properties': accounting_fields, 'required': list(accounting_fields), 'additionalProperties': False}}
    definitions = [
        ('calc.profit', '新品利润与目标售价核算', {'type': 'object', 'properties': profit_fields,
            'required': [key for key in profit_fields if key != 'target_margin'], 'additionalProperties': False}),
        ('calc.quote_compare', '供应商阶梯报价核算', {'type': 'object', 'properties': {
            'quantity': {'type': 'integer', 'minimum': 1}, 'as_of_date': {'type': 'string'},
            'quotes': {'type': 'array', 'maxItems': 50, 'items': {'type': 'object', 'properties': {
                'supplier_id': {'type': 'string'}, 'currency': {'type': 'string'},
                'moq': {'type': 'integer', 'minimum': 1},
                'lead_time_days': {'type': 'integer', 'minimum': 0},
                'valid_until': {'type': 'string'},
                'tiers': {'type': 'array', 'minItems': 1, 'items': {'type': 'object',
                    'properties': {'min_qty': {'type': 'integer', 'minimum': 1}, 'unit_price': number},
                    'required': ['min_qty', 'unit_price']}}},
                'required': ['supplier_id','currency','moq','lead_time_days','valid_until','tiers']}}},
            'required': ['quantity', 'as_of_date', 'quotes'], 'additionalProperties': False}),
        ('calc.reorder_review', '翻单终审评估核算', {'type': 'object', 'properties': reorder_fields,
            'required': [key for key in reorder_fields if key != 'approved_quantity'], 'additionalProperties': False}),
        ('kb.search', '冻结范围内的知识检索', {'type': 'object',
            'properties': {'query': {'type': 'string', 'minLength': 1, 'maxLength': 4000}},
            'required': ['query'], 'additionalProperties': False}),
    ]
    return [{'source': 'builtin', 'name': name, 'description': title, 'access': 'read',
        'status': 'registered', 'manifest': {'inputSchema': schema, 'annotations': {'title': title, 'readOnlyHint': True}}}
        for name, title, schema in definitions]


async def discover_sources(settings):
    entries, unavailable = discover(settings), {}
    for config in settings.mcp_servers:
        try:
            async with McpConnections(settings) as client:
                tools = await asyncio.wait_for(client.discover(config['id']), float(config.get('timeout_seconds', 15)))
            for tool in tools:
                annotations = tool.get('annotations') or {}
                entries.append({'source': 'mcp', 'name': config['id'] + '.' + tool['name'],
                    'server_id': config['id'], 'origin_path': config['url'],
                    'description': tool.get('description', '')[:512], 'manifest': tool,
                    'status': 'registered', 'access': 'read' if annotations.get('readOnlyHint') is True else 'write'})
        except Exception:
            unavailable[config['id']] = 'connector_unavailable'
    return entries, unavailable
