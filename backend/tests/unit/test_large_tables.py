from collections import Counter
import re

import pytest

from app.processing.normalization.large_tables import split_large_table
from app.processing.normalization.pipeline import normalize_tables
from app.processing.chunking.config import resolve_config
from app.processing.chunking.core import chunk_document


def large_table():
    header = '<thead><tr><th>组</th><th>设备</th><th>说明</th></tr></thead>'
    rows = []
    for i in range(120):
        room = '<td rowspan="2">组' + str(i // 2) + '</td>' if i % 2 == 0 else ''
        rows.append('<tr>' + room + '<td>ROW-' + str(i).zfill(4) + '</td><td><p>' + '检查温度与误差' * 8 + '</p></td></tr>')
    return '<table>' + header + '<tbody>' + ''.join(rows) + '</tbody></table>', header


@pytest.mark.parametrize('strategy', ['auto', 'heading', 'heuristic', 'legacy'])
@pytest.mark.parametrize('parent_child', [False, True])
def test_large_table_keeps_closed_pieces_headers_and_every_row(strategy, parent_child):
    original, header = large_table()
    assert len(original) > 7500
    normalized = normalize_tables(original)
    assert normalize_tables(normalized) == normalized
    result = chunk_document(normalized, resolve_config({'strategy': strategy,
        'parent_child_enabled': parent_child, 'chunk_size': 384, 'child_size': 128,
        'parent_size': 1024, 'chunk_overlap': 0}))
    assert all(c['content'].strip() for c in result['chunks'])
    chunks = result['chunks']
    assert len(chunks) > 1
    ids = []
    for chunk in chunks:
        text = chunk['content'].strip()
        assert text.startswith('<table>') and text.endswith('</table>')
        assert text.count('<table>') == text.count('</table>') == 1
        assert header.replace('<tr>', '\n<tr>') in text
        found = re.findall(r'ROW-(\d{4})', text)
        assert len(found) % 2 == 0
        assert int(found[0]) % 2 == 0
        assert text.count('rowspan="2"') == len(found) // 2
        ids.extend(found)
        assert len(text) <= 7500
        assert chunk['content'] == normalized[chunk['start']:chunk['end']]
    assert Counter(ids) == Counter(str(i).zfill(4) for i in range(120))


@pytest.mark.parametrize('table', [
    '<table><tr><td>short</td></tr></table>',
    '<table><caption>Keep me</caption><tr><td>' + 'X' * 8000 + '</td></tr></table>',
    '<table><tr><td rowspan="0">' + 'X' * 8000 + '</td></tr></table>',
    '<table><tr><td><table><tr><td>' + 'X' * 8000 + '</td></tr></table></td></tr></table>',
])
def test_unsupported_or_small_tables_are_never_reconstructed(table):
    assert split_large_table(table) == table


def test_complete_oversized_row_group_is_not_silently_cut_by_normalizer():
    text = '<table><thead><tr><th>ID</th></tr></thead><tr><td>' + 'X' * 8000 + '</td></tr></table>'
    result = split_large_table(text)
    assert result.count('X') == 8000
    assert result.startswith('<table>') and result.endswith('</table>')


def test_formula_and_code_are_byte_preserved_outside_large_table():
    table, _ = large_table()
    formula = '$$\n' + r'\frac{a_{1}+\sqrt{b^2-4ac}}{2a} \leq 0.50' + '\n$$'
    code = '```python\n# keep literal <table> and $ signs\nprint("EQ-001")\n```'
    source = normalize_tables(table + '\n\n' + formula + '\n\n' + code)
    result = chunk_document(source, resolve_config({'parent_child_enabled':False,'chunk_size':128,'chunk_overlap':0}))
    for value in (formula, code):
        assert sum(value in c['content'] for c in result['chunks']) == 1
