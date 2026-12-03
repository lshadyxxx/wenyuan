"""Versioned financial calculations. Model prose has no calculation authority."""
from datetime import date
from decimal import Decimal, InvalidOperation, ROUND_CEILING, ROUND_HALF_UP, localcontext
from functools import wraps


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


CALCULATORS = {'calc.profit': profit, 'calc.quote_compare': quote_compare}
