from app.modules.skill_runtime.calculation_inputs import input_issues


def test_inverted_exchange_rate_is_rejected_before_calculation():
    steps = [dict(kind='mcp', status='ran', result=dict(records=[dict(
        from_currency='USD', to_currency='CNY', fx_rate='7.20')]))]
    issues = input_issues('calc.profit', dict(price='19.99', site_currency='USD', fx_rate='.138889'),
        dict(price=19.99), steps)
    assert issues == [dict(field='fx_rate', expected='7.20', source='erp')]
    assert not input_issues('calc.profit', dict(price='19.99', site_currency='USD', fx_rate='7.2'),
        dict(price=19.99), steps)


def test_calculation_cannot_use_an_old_price_or_quantity():
    assert input_issues('calc.profit', dict(price=19.99), dict(price=24.99), []) == [
        dict(field='price', expected=24.99, source='user')]
    assert input_issues('calc.quote_compare', dict(quantity=2000), dict(quantity=800), []) == [
        dict(field='quantity', expected=800, source='user')]
