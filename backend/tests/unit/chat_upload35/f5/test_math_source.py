import pytest

from app.processing.normalization.source import OFFICE_TABLE_SOURCE, align, key, math_projection, remap, visible


@pytest.mark.parametrize(('original', 'provider'), [
    ('验收标准：温度误差 ≤ 0.50 °C，连续运行时间不少于24小时。',
     r'验收标准：温度误差 $\leq 0.50^{\circ}C$ ，连续运行时间不少于 24 小时。'),
    ('温度误差 ≤ 0.50 °C', r'温度误差 $\leqslant$ 0.50 $' + r'{}^{\circ}$ C'),
    ('温度误差 ≥ 0.50 ℃', r'温度误差 $\geqslant 0.50^{\circ}\mathrm{C}$'),
    ('阈值 ≥ -0.50 °C', r'阈值 $\geq -0.50^{\circ}C$'),
])
def test_real_provider_equivalence_preserves_raw_offsets(original, provider):
    assert key(original) == key(provider) == visible(provider)[0]
    norm, starts, ends = visible(provider)
    assert len(norm) == len(starts) == len(ends)
    assert all(0 <= begin < end <= len(provider) for begin, end in zip(starts, ends))
    result = align(provider, [{'text': original, 'locator': {'kind': 'block', 'block_index': 7, 'block_kind': 'paragraph'}}])
    assert len(result) == 1
    assert key(provider[result[0]['start']:result[0]['end']]) == key(original)
    assert provider[result[0]['start']:result[0]['end']] == provider


@pytest.mark.parametrize('provider', [
    r'温度误差 $\geq 0.50^{\circ}C$',
    r'温度误差 $\leq 0.05^{\circ}C$',
    r'温度误差 $\leq -0.50^{\circ}C$',
    r'温度误差 $\leq 0.50C$',
    r'温度误差 $\unknown 0.50^{\circ}C$',
    r'温度误差 $\leq 0.50^{\circ}F$',
])
def test_no_guessing_changed_facts_or_unknown_commands(provider):
    original = '温度误差 ≤ 0.50 °C'
    assert key(original) != visible(provider)[0]
    assert align(provider, [{'text': original, 'locator': {'block_index': 1}}]) == []


@pytest.mark.parametrize('text', [
    r'$$\leq 0.50$$', r'$\unknown 0.50$', r'$\leq 0.50',
    '$' + '0' * 257 + '$', '$0.50\nC$', r'\$\leq 0.50$',
    r'$\leqfoo 0.50$', r'$\mathrm{F}$', r'$\frac{1}{2}$',
])
def test_only_bounded_complete_inline_math_is_projected(text):
    assert math_projection(text, text.index('$')) is None


def test_repeated_math_does_not_make_source_identity_unambiguous():
    original = '温度误差 ≤ 0.50 °C'
    provider = r'温度误差 $\leq 0.50^{\circ}C$'
    assert align(provider + '\n\n' + provider, [{'text': original, 'locator': {'block_index': 1}}]) == []


def test_temperature_degree_is_not_silently_discarded():
    assert key('0.50 ℃') == key('0.50 °C')
    assert key('0.50 C') != key('0.50 °C')


def table_unit(text, index=1):
    return {'text': text, 'locator': {'locator': {'kind': 'slide', 'slide': index, 'part': 'visible'}, 'source_id': OFFICE_TABLE_SOURCE}}


def test_table_cells_cannot_be_concatenated_into_different_facts():
    original = '设备\t数量\t单价\nUPS\t12\t85.50'
    good = '<table><tr><th>设备</th><th>数量</th><th>单价</th></tr><tr><td>UPS</td><td>12</td><td>85.50</td></tr></table>'
    bad = good.replace('<td>12</td><td>85.50</td>', '<td>1</td><td>285.50</td>')
    assert len(align(good, [table_unit(original)])) == 1
    assert align(bad, [table_unit(original)]) == []


def test_table_validation_survives_html_to_gfm_remap():
    original = '设备\t数量\nUPS\t12'
    html = '<table><tr><th>设备</th><th>数量</th></tr><tr><td>UPS</td><td>12</td></tr></table>'
    gfm = '| 设备 | 数量 |\n| --- | --- |\n| UPS | 12 |\n'
    locations = align(html, [table_unit(original)])
    assert len(remap(locations, html, gfm)) == 1
    assert remap(locations, html, gfm.replace('UPS | 12', 'UPS1 | 2')) == []


@pytest.mark.parametrize('markup', [
    '<table><tr><td colspan="2">设备</td></tr><tr><td>UPS</td><td>12</td></tr></table>',
    '<table><tr><td>设备</td><td>数量</td></tr><tr><td>UPS12</td></tr></table>',
    '<table><tr><td>设备</td><td>数量</td></tr><tr><td>UPS<script>x</script></td><td>12</td></tr></table>',
])
def test_unproven_table_structure_stays_unmapped(markup):
    assert align(markup, [table_unit('设备\t数量\nUPS\t12')]) == []


def test_identical_original_office_locators_are_ambiguous_even_when_counts_match():
    text = '完全相同的来源事实 12'
    units = [{'text': text, 'locator': {'locator': {'kind': 'slide', 'slide': n, 'part': 'visible'}}} for n in (1, 2)]
    assert align(text + '\n\n' + text, units) == []
    table = '<table><tr><td>设备</td><td>数量</td></tr><tr><td>UPS</td><td>12</td></tr></table>'
    assert align(table + '\n\n' + table, [table_unit('设备\t数量\nUPS\t12', n) for n in (1, 2)]) == []


def test_unverified_native_merge_cannot_fall_back_to_flat_text():
    unit = table_unit("设备\t数量\nUPS\t12")
    unit["locator"]["source_id"] += ":unverified"
    assert align("设备数量UPS12", [unit]) == []


def test_verified_office_td_table_keeps_real_shape_without_synthetic_header():
    from app.processing.normalization.pipeline import normalize_tables
    original = "设备\t数量\nUPS\t12"
    html = "<table><tr><td>设备</td><td>数量</td></tr><tr><td>UPS</td><td>12</td></tr></table>"
    locations = align(html, [table_unit(original)])
    normalized = normalize_tables(html, preserve_ranges=[(v["start"], v["end"]) for v in locations])
    assert "<table>" in normalized
    assert len(remap(locations, html, normalized)) == 1
    assert "<table>" not in normalize_tables(html)
