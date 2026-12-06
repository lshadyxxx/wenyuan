"""Versioned financial calculations. Model prose has no calculation authority."""
from datetime import date, timedelta
from decimal import Decimal, InvalidOperation, ROUND_CEILING, ROUND_DOWN, ROUND_HALF_UP, localcontext
from functools import wraps
from math import ceil


class InvalidInput(ValueError):
    def __init__(self, code, field):
        self.code, self.field = code, field


def number(value, field, *, positive=False, rate=False):
    try:
        if isinstance(value, bool):
            raise InvalidOperation
        result = Decimal(str(value))
    except (InvalidOperation, ValueError, TypeError):
        raise InvalidInput('invalid_number', field) from None
    if not result.is_finite() or result < 0 or positive and result == 0:
        raise InvalidInput('invalid_number', field)
    if rate and result > 1:
        raise InvalidInput('invalid_rate', field)
    return result


def money(value, *, ceiling=False):
    return str(value.quantize(Decimal('0.01'), rounding=ROUND_CEILING if ceiling else ROUND_HALF_UP))


def calculation(function):
    @wraps(function)
    def run(inputs):
        try:
            with localcontext() as context:
                context.prec = 28
                return function(inputs)
        except InvalidInput as error:
            return {'error': {'code': error.code, 'field': error.field}}
        except KeyError as error:
            return {'error': {'code': 'required', 'field': str(error.args[0])}}
        except (InvalidOperation, ValueError, TypeError, ArithmeticError):
            return {'error': {'code': 'invalid_arg', 'field': 'inputs'}}
    return run


@calculation
def profit(inputs):
    positive = ('price', 'fx_rate', 'weight_kg', 'length_cm', 'width_cm', 'height_cm', 'volumetric_divisor')
    values = {key: number(inputs[key], key, positive=True) for key in positive}
    for key in ('purchase_cost', 'freight_rate_per_kg', 'referral_min_fee'):
        values[key] = number(inputs[key], key)
    for key in ('referral_rate', 'ad_rate', 'return_rate'):
        values[key] = number(inputs[key], key, rate=True)
    target = number(inputs['target_margin'], 'target_margin', rate=True) if inputs.get('target_margin') is not None else None
    bands = inputs['fulfillment_fee_bands']
    if not isinstance(bands, list) or not bands:
        raise InvalidInput('invalid_bands', 'fulfillment_fee_bands')
    parsed = [(number(band['max_kg'], 'max_kg', positive=True), number(band['fee'], 'fee')) for band in bands]
    if any(left[0] >= right[0] for left, right in zip(parsed, parsed[1:])):
        raise InvalidInput('invalid_bands', 'fulfillment_fee_bands')
    volumetric = values['length_cm'] * values['width_cm'] * values['height_cm'] / values['volumetric_divisor']
    weight = max(values['weight_kg'], volumetric)
    fulfillment = next((fee for bound, fee in parsed if weight <= bound), None)
    if fulfillment is None:
        raise InvalidInput('weight_out_of_bands', 'chargeable_kg')
    freight = weight * values['freight_rate_per_kg']
    landed = (values['purchase_cost'] + freight) / values['fx_rate']
    referral = max(values['price'] * values['referral_rate'], values['referral_min_fee'])
    variable = values['price'] * (values['ad_rate'] + values['return_rate'])
    total = landed + fulfillment + referral + variable
    earned = values['price'] - total
    fixed = landed + fulfillment
    warnings = []

    def selling_price(margin, warning):
        denominator = Decimal(1) - values['referral_rate'] - values['ad_rate'] - values['return_rate'] - margin
        if denominator <= 0:
            warnings.append(warning)
            return None
        candidate = fixed / denominator
        if candidate * values['referral_rate'] < values['referral_min_fee']:
            denominator = Decimal(1) - values['ad_rate'] - values['return_rate'] - margin
            if denominator <= 0:
                warnings.append(warning)
                return None
            candidate = (fixed + values['referral_min_fee']) / denominator
            if 'referral_min_fee_applied' not in warnings:
                warnings.append('referral_min_fee_applied')
        return money(candidate, ceiling=True)

    outputs = {
        'volumetric_kg': str(volumetric.normalize()), 'chargeable_kg': str(weight.normalize()),
        'chargeable_basis': 'volumetric' if volumetric > values['weight_kg'] else 'actual',
        'fulfillment_fee': money(fulfillment), 'freight': money(freight), 'landed': money(landed),
        'referral': money(referral), 'variable': money(variable), 'total_cost': money(total),
        'profit': money(earned), 'margin_pct': money(earned / values['price'] * 100),
        'breakeven_price': selling_price(Decimal(0), 'breakeven_unreachable'),
        'target_price': selling_price(target, 'target_margin_unreachable') if target is not None else None,
        'purchase_cost_site': money(values['purchase_cost'] / values['fx_rate']),
        'freight_site': money(freight / values['fx_rate']),
        'advertising': money(values['price'] * values['ad_rate']),
        'returns': money(values['price'] * values['return_rate']),
    }
    return {'formula_version': 'profit-v1', 'inputs': inputs, 'outputs': outputs,
        'units': {'freight': 'purchase_currency', 'volumetric_kg': 'kg', 'chargeable_kg': 'kg',
            'margin_pct': '%', 'monetary_outputs_except_freight': inputs['site_currency']},
        'excluded': ['vat', 'import_duty', 'storage_fee'], 'warnings': warnings}


@calculation
def quote_compare(inputs):
    quantity = inputs['quantity']
    if type(quantity) is not int or quantity <= 0:
        raise InvalidInput('invalid_quantity', 'quantity')
    as_of = date.fromisoformat(inputs['as_of_date'])
    quotes = inputs['quotes']
    if not isinstance(quotes, list) or len(quotes) > 50:
        raise InvalidInput('invalid_quotes', 'quotes')
    if len({quote['currency'] for quote in quotes}) > 1:
        raise InvalidInput('currency_mismatch', 'quotes')
    if len({quote['supplier_id'] for quote in quotes}) != len(quotes):
        raise InvalidInput('duplicate_supplier', 'quotes')
    ranked, ineligible = [], []
    for quote in quotes:
        item = {'supplier_id': quote['supplier_id'], 'currency': quote['currency']}
        moq, lead = quote['moq'], quote['lead_time_days']
        if type(moq) is not int or moq <= 0 or type(lead) is not int or lead < 0:
            raise InvalidInput('invalid_quote', 'quotes')
        valid_until = date.fromisoformat(quote['valid_until'])
        if quantity < moq:
            ineligible.append({**item, 'eligible': False, 'reason': 'below_moq'})
            continue
        if valid_until < as_of:
            ineligible.append({**item, 'eligible': False, 'reason': 'quote_expired'})
            continue
        tiers = quote['tiers']
        for tier in tiers:
            if type(tier['min_qty']) is not int or tier['min_qty'] <= 0:
                raise InvalidInput('invalid_tier', 'tiers')
            number(tier['unit_price'], 'unit_price', positive=True)
        eligible = [tier for tier in tiers if tier['min_qty'] <= quantity]
        if not eligible:
            ineligible.append({**item, 'eligible': False, 'reason': 'no_applicable_tier'})
            continue
        tier = max(eligible, key=lambda value: value['min_qty'])
        unit = number(tier['unit_price'], 'unit_price', positive=True)
        ranked.append({**item, 'eligible': True, 'unit_price': money(unit), 'total': money(unit * quantity),
            'quantity': quantity, 'lead_time_days': lead, 'valid_days_left': (valid_until - as_of).days})
    ranked.sort(key=lambda value: (Decimal(value['total']), value['lead_time_days']))
    comparisons = []
    warnings = []
    for row in ranked:
        for other in ranked:
            if row['supplier_id'] == other['supplier_id']:
                continue
            difference = Decimal(row['total']) - Decimal(other['total'])
            baseline = Decimal(other['total'])
            savings = money(-difference / baseline * 100) if baseline else None
            if savings is None and 'comparison_zero_total' not in warnings:
                warnings.append('comparison_zero_total')
            comparisons.append({'supplier_id': row['supplier_id'], 'compared_to': other['supplier_id'],
                'currency': row['currency'], 'total_difference': money(difference),
                'savings_pct': savings})
    return {'formula_version': 'quote-compare-v1', 'inputs': inputs,
        'outputs': {'ranked': ranked, 'cheapest': ranked[0] if ranked else None,
            'fastest': min(ranked, key=lambda value: value['lead_time_days']) if ranked else None,
            'ineligible': ineligible, 'comparisons': comparisons}, 'excluded': [], 'warnings': warnings}


@calculation
def reorder_review(inputs):
    def integer(value, field, minimum=0):
        if type(value) is not int or value < minimum:
            raise InvalidInput('invalid_integer', field)
        return value

    def text(value, field):
        if not isinstance(value, str) or not value.strip():
            raise InvalidInput('invalid_string', field)
        return value

    def signed_number(value, field):
        try:
            parsed = Decimal(str(value))
        except InvalidOperation:
            raise InvalidInput('invalid_number', field) from None
        if not parsed.is_finite():
            raise InvalidInput('invalid_number', field)
        return parsed

    text(inputs['reorder_id'], 'reorder_id')
    text(inputs['supplier_id'], 'supplier_id')
    currency = text(inputs['currency'], 'currency')
    as_of = date.fromisoformat(inputs['as_of_date'])
    demand = integer(inputs['demand_quantity'], 'demand_quantity', 1)
    suggested = inputs['suggested_quantity']
    if suggested is not None:
        integer(suggested, 'suggested_quantity', 1)
    approved = inputs.get('approved_quantity')
    if approved is not None:
        integer(approved, 'approved_quantity', 1)

    stock = integer(inputs['stock'], 'stock')
    total_stock = stock + integer(inputs['in_transit'], 'in_transit') + integer(inputs['undelivered'], 'undelivered')
    avg_7 = number(inputs['avg_sale_7d'], 'avg_sale_7d')
    avg_30 = number(inputs['avg_sale_30d'], 'avg_sale_30d')
    daily = max(avg_7, avg_30)
    if not daily:
        raise InvalidInput('no_sales', 'daily_sales')
    turnover, overall = stock / daily, total_stock / daily
    lead = sum(integer(inputs[key], key) for key in ('order_days', 'pickup_days', 'safety_days'))
    gap = turnover - lead
    coverage = integer(inputs['target_coverage_days'], 'target_coverage_days', 1)
    moq = integer(inputs['moq'], 'moq', 1)
    box_quantity = integer(inputs['box_quantity'], 'box_quantity', 1)
    need = coverage * daily - total_stock
    computed = ((max(ceil(need), moq) + box_quantity - 1) // box_quantity) * box_quantity if need > 0 else 0
    decision, quantity_source = demand, 'demand'
    if approved is not None:
        decision, quantity_source = approved, 'approved'
    elif suggested is not None:
        decision, quantity_source = suggested, 'material_control'
    variance = Decimal(abs(decision - computed)) / computed * 100 if computed else None
    variance_threshold = number(inputs['variance_threshold'], 'variance_threshold', rate=True) * 100
    low_margin = number(inputs['low_margin_rate'], 'low_margin_rate', rate=True) * 100

    unit_price = number(inputs['unit_price'], 'unit_price', positive=True)
    fx_rate = number(inputs['fx_rate'], 'fx_rate', positive=True)
    purchase_price = money(unit_price / fx_rate)
    accounting = inputs['accounting']
    if not isinstance(accounting, list) or not 1 <= len(accounting) <= 10 or any(not isinstance(row, dict) for row in accounting):
        raise InvalidInput('invalid_accounting', 'accounting')
    site_currency = text(accounting[0]['currency'], 'currency')
    platforms, seen = [], set()
    lowest = None
    for row in accounting:
        platform = text(row['platform'], 'platform')
        if platform in seen:
            raise InvalidInput('duplicate_platform', 'accounting')
        seen.add(platform)
        if row['currency'] != site_currency:
            raise InvalidInput('currency_mismatch', 'accounting')
        estimation = number(row['estimation_price'], 'estimation_price', positive=True)
        delivered = signed_number(row['gross_profit_delivered'], 'gross_profit_delivered')
        pickup = signed_number(row['gross_profit_pickup'], 'gross_profit_pickup')
        basis = 'pickup' if platform in {'Temu', 'Wayfair'} else 'delivered'
        gross_profit = pickup if basis == 'pickup' else delivered
        margin = gross_profit / estimation * 100
        below_purchase = Decimal(money(estimation)) < Decimal(purchase_price)
        number(row['refund_ratio'], 'refund_ratio', rate=True)
        number(row['ad_ratio'], 'ad_ratio', rate=True)
        platforms.append({**row, 'basis': basis, 'gross_profit': money(gross_profit),
            'margin_pct': money(margin), 'below_purchase': below_purchase})
        if lowest is None or gross_profit < lowest[1]:
            lowest = platform, gross_profit, margin, below_purchase

    platform, gross_profit, margin, below_purchase = lowest
    risks = []
    if gross_profit < 0:
        risks.append({'code': 'negative_profit', 'platform': platform})
    if below_purchase:
        risks.append({'code': 'price_below_purchase', 'platform': platform})
    reject = bool(risks)
    if 0 <= margin < low_margin:
        risks.append({'code': 'low_margin', 'platform': platform})
    if variance is not None and variance > variance_threshold:
        risks.append({'code': 'quantity_variance_high'})
    if gap >= 0:
        risks.append({'code': 'replenishment_not_needed'})
    if decision < moq:
        risks.append({'code': 'below_moq'})

    batches = inputs['existing_batches']
    if not isinstance(batches, list) or any(type(batch) is not int for batch in batches):
        raise InvalidInput('invalid_batches', 'existing_batches')
    delivery_days = integer(inputs['delivery_days'], 'delivery_days')
    length, width, height = (number(inputs[key], key, positive=True)
        for key in ('box_length_cm', 'box_width_cm', 'box_height_cm'))
    cube_precision = Decimal('0.000001')
    unit_cube = (length * width * height / 1_000_000).quantize(cube_precision, rounding=ROUND_DOWN)
    boxes = (decision + box_quantity - 1) // box_quantity
    contract = {
        'quantity': decision, 'boxes': boxes, 'unit_cube_m3': format(unit_cube, 'f'),
        'total_cube_m3': format((unit_cube * boxes).quantize(cube_precision, rounding=ROUND_DOWN), 'f'),
        'purchase_amount': str((unit_price * decision).quantize(Decimal('0.01'), rounding=ROUND_DOWN)),
        'currency': currency, 'delivery_date': (as_of + timedelta(days=delivery_days)).isoformat(),
        'batch_no': max(batches) + 1 if batches else 2,
    }
    warnings = []
    if not computed:
        warnings.append('computed_quantity_zero')
    if decision % box_quantity:
        warnings.append('quantity_not_box_multiple')
    return {'formula_version': 'reorder-review-v1', 'inputs': inputs, 'outputs': {
        'daily_sales': str(daily), 'daily_sales_basis': '7d' if avg_7 >= avg_30 else '30d',
        'stock_turnover_days': money(turnover), 'overall_turnover_days': money(overall),
        'replenish_lead_days': lead, 'replenish_gap_days': ceil(abs(gap)),
        'replenish_status': 'needs_replenishment' if gap < 0 else 'normal',
        'computed_quantity': computed, 'decision_quantity': decision, 'decision_quantity_source': quantity_source,
        'quantity_variance_pct': money(variance) if variance is not None else None,
        'purchase_price_site': purchase_price, 'platforms': platforms, 'lowest_profit_platform': platform,
        'risks': risks, 'verdict': 'reject' if reject else 'manual_review' if risks else 'approve', 'contract_line': contract,
    }, 'units': {
        'stock_turnover_days': 'day', 'overall_turnover_days': 'day', 'replenish_lead_days': 'day',
        'replenish_gap_days': 'day', 'quantity_variance_pct': '%', 'margin_pct': '%',
        'purchase_price_site': site_currency, 'estimation_price': site_currency, 'gross_profit': site_currency,
        'gross_profit_delivered': site_currency, 'gross_profit_pickup': site_currency, 'purchase_amount': currency,
    }, 'excluded': ['gross_profit_formula'], 'warnings': warnings}


DATE_INJECTED_CALCULATORS = {'calc.quote_compare', 'calc.reorder_review'}
CALCULATORS = {'calc.profit': profit, 'calc.quote_compare': quote_compare, 'calc.reorder_review': reorder_review}
