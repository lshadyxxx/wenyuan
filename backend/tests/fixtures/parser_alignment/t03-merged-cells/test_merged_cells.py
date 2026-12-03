"""TB-1: preserve supplier evidence without inventing missing merged cells.

Run explicitly: pytest tests/fixtures/parser_alignment/t03-merged-cells -q
The in-memory ZIP below contains only the saved synthetic table excerpt; it
is not the original provider ZIP and supplies no invented source locations.
"""
from hashlib import sha256
from html.parser import HTMLParser
from io import BytesIO
import json
from pathlib import Path
from zipfile import ZipFile

import pytest

from app.core.config import Settings
from app.processing.chunking.config import resolve_config
from app.processing.chunking.core import chunk_document
from app.processing.normalization.pipeline import normalize_tables, process_result


FIXTURE = Path(__file__).parent
EXPECTED = json.loads((FIXTURE / 'expectations.json').read_bytes())


class TableCells(HTMLParser):
    """Read actual cells/spans, independently of the production converter."""

    def __init__(self, text):
        super().__init__(convert_charrefs=True)
        self.tables = []
        self.rows = None
        self.row = None
        self.cell = None
        self.feed(text)
        self.close()

    def handle_starttag(self, tag, attrs):
        if tag == 'table':
            self.rows = []
        elif tag == 'tr' and self.rows is not None:
            self.row = []
        elif tag in {'td', 'th'} and self.row is not None:
            self.cell = {'text': '', 'attrs': dict(attrs)}

    def handle_data(self, data):
        if self.cell is not None:
            self.cell['text'] += data

    def handle_endtag(self, tag):
        if tag in {'td', 'th'} and self.cell is not None:
            self.row.append(self.cell)
            self.cell = None
        elif tag == 'tr' and self.row is not None:
            self.rows.append(self.row)
            self.row = None
        elif tag == 'table' and self.rows is not None:
            self.tables.append(self.rows)
            self.rows = None


def logical_rows(text):
    tables = TableCells(text).tables
    assert len(tables) == 1, 'T03 must remain one complete HTML table'
    grid = {}
    for row_number, row in enumerate(tables[0]):
        column = 0
        for cell in row:
            while (row_number, column) in grid:
                column += 1
            rowspan = int(cell['attrs'].get('rowspan', '1'))
            colspan = int(cell['attrs'].get('colspan', '1'))
            for down in range(rowspan):
                for across in range(colspan):
                    grid[row_number + down, column + across] = cell['text'].strip()
            column += colspan
    return [[grid.get((row, col), '') for col in range(5)]
            for row in range(len(tables[0]))]


def rooms(text):
    return {row[2]: row[0] for row in logical_rows(text)[1:]}


@pytest.fixture(scope='module')
def parsed():
    archive = BytesIO()
    with ZipFile(archive, 'w') as output:
        output.writestr('full.md', (FIXTURE / 'upstream-table.html').read_bytes())
    return process_result(archive.getvalue(), 2, Settings(_env_file=None),
                          lambda name: pytest.fail('T03 has no image resources'))


def test_saved_excerpt_keeps_original_evidence_and_known_semantic_failures():
    raw = (FIXTURE / 'upstream-table.html').read_bytes()
    assert sha256(raw).hexdigest() == EXPECTED['table_sha256']
    assert rooms(raw.decode('utf-8')) == EXPECTED['observed_rooms']
    failures = [asset for asset, value in rooms(raw.decode('utf-8')).items()
                if value != EXPECTED['expected_rooms'][asset]]
    assert failures == ['EQ-001', 'EQ-003'] == EXPECTED['known_failures']


def test_existing_spans_and_blank_cells_survive_real_normalization(parsed):
    raw = (FIXTURE / 'upstream-table.html').read_text(encoding='utf-8')
    text = parsed['markdown']
    assert TableCells(text).tables == TableCells(raw).tables
    assert rooms(text) == EXPECTED['observed_rooms']
    assert {row[2]: row[3] for row in logical_rows(text)[1:]} == EXPECTED['expected_results']
    assert normalize_tables(text) == text
    assert parsed['files']['full.md'] == (FIXTURE / 'upstream-table.html').read_bytes()
    assert parsed['locations'] == []
    assert 'source_page_not_reliably_mapped' in parsed['warnings']


@pytest.mark.parametrize('strategy', ['auto', 'heading', 'heuristic', 'legacy'])
@pytest.mark.parametrize('parent_child', [False, True])
def test_each_child_retains_t03_structure_and_unresolved_blanks(parsed, strategy, parent_child):
    config = resolve_config({'strategy': strategy, 'parent_child_enabled': parent_child,
                             'child_size': 64, 'chunk_size': 64, 'chunk_overlap': 0})
    result = chunk_document(parsed['markdown'], config)
    hits = [child['content'] for child in result['chunks'] if 'EQ-001' in child['content']]
    assert len(hits) == 1
    assert TableCells(hits[0]).tables == TableCells(parsed['markdown']).tables
    assert rooms(hits[0]) == EXPECTED['observed_rooms']
    assert hits[0].count('EQ-005') == 1


@pytest.mark.parametrize('attribute', ['rowspan', 'colspan'])
@pytest.mark.parametrize('value', ['"2"', "'3'", '12'])
def test_available_merge_attributes_keep_html_and_cell_content(attribute, value):
    table = ('<table class="layout"><tr><th>区域</th><th>设备</th></tr>'
             f'<tr><td style="color:red" {attribute}={value}>机房A</td>'
             '<td>EQ-001</td></tr></table>')
    text = normalize_tables(table)
    assert text.strip().startswith('<table>')
    cells = TableCells(text).tables[0]
    assert cells[1][0] == {'text': '机房A', 'attrs': {attribute: value.strip(chr(34) + chr(39))}}
    assert cells[1][1]['text'] == 'EQ-001'
    assert 'layout' not in text and 'style=' not in text
    assert normalize_tables(text) == text


def test_plain_tables_and_fenced_examples_keep_existing_behavior():
    example = '```html\n<table><tr><td rowspan="3">示例</td></tr></table>\n```'
    plain = '<table><tr><th>设备</th></tr><tr><td>EQ-001</td></tr></table>'
    text = normalize_tables(example + '\n\n' + plain)
    assert example in text
    assert '| 设备     |\n|--------|\n| EQ-001 |' in text


@pytest.mark.parametrize('asset', ['EQ-001', 'EQ-003'])
@pytest.mark.xfail(strict=True, raises=AssertionError, reason='Q18 unresolved: saved MinerU Markdown lacks room A span; never infer it')
def test_upstream_t03_room_semantics_remain_unresolved(parsed, asset):
    assert rooms(parsed['markdown'])[asset] == EXPECTED['expected_rooms'][asset]

@pytest.mark.parametrize('index', range(6))
def test_real_saved_provider_structures_still_lack_room_a(index):
    evidence = json.loads((FIXTURE / 'upstream-structures-20261027.json').read_bytes())
    assert evidence['synthetic'] is True
    assert evidence['input_sha256'] == '327ac5eb364166cc089a70f23ecf6c81737cf1b97e43c76ccd9ec353e23e375e'
    table = evidence['tables'][index]['table']
    assert rooms(table) == EXPECTED['observed_rooms']
    assert rooms(normalize_tables(table)) == EXPECTED['observed_rooms']
    assert [asset for asset, value in rooms(table).items()
            if value != EXPECTED['expected_rooms'][asset]] == ['EQ-001', 'EQ-003']