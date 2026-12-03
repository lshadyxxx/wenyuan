"""Pre-merge provider layout preserves original cross-page table identities."""
from copy import deepcopy
from io import BytesIO
import json
from pathlib import Path
from zipfile import ZipFile

import pytest

from app.core.config import Settings
from app.core.parsing_errors import ParserError
from app.processing.normalization.pipeline import process_result
from app.processing.normalization.result import validate_result
from app.processing.normalization.source import align, mineru_page_layout_units

FIXTURE = Path(__file__).resolve().parents[5] / 'test-data/chat-upload35/F5/mineru-3.4.4-cross-page.zip'


def original():
    with ZipFile(FIXTURE) as archive:
        return json.loads(archive.read('layout.json'))


def test_actual_retained_layout_preserves_every_row_and_page_after_normalization():
    raw = FIXTURE.read_bytes()
    result = validate_result(raw, 5, Settings(_env_file=None))
    normalized = process_result(raw, 5, Settings(_env_file=None), lambda name: '/controlled/' + name)
    assert {item['page'] for item in result['locations']} == {1, 2, 3, 4, 5}
    for document in (result, normalized):
        for row in range(1, 45):
            identifier = f'IN-2026-{row:03d}'
            at = document['markdown'].index(identifier)
            locations = [v for v in document['locations'] if v['start'] <= at < v['end']]
            assert locations, (identifier, row)
            assert {v['page'] for v in locations} == ({4} if row <= 25 else {5}), identifier
    assert result['output'].raw_artifact.data == raw
    assert result['parse_outcome'] == 'succeeded'
    assert all(0 <= v <= 1 for item in result['locations'] for v in item.get('bbox', []))


def test_page_identity_comes_from_explicit_page_index_not_array_offset():
    layout = original()
    layout['pdf_info'] = [layout['pdf_info'][4]]
    units, pages = mineru_page_layout_units(layout, 5)
    assert pages == {5}
    assert all(unit['locator']['page'] == 5 for unit in units)
    assert any('IN-2026-026' in unit['text'] for unit in units)


@pytest.mark.parametrize('change', ['duplicate', 'reordered', 'bool_page', 'out_of_bounds', 'missing_page', 'bad_box', 'bad_size', 'bad_index', 'bad_spans'])
def test_malformed_explicit_page_layout_is_rejected(change):
    layout = original()
    if change == 'duplicate': layout['pdf_info'].append(deepcopy(layout['pdf_info'][-1]))
    elif change == 'reordered': layout['pdf_info'].reverse()
    elif change == 'bool_page': layout['pdf_info'][0]['page_idx'] = False
    elif change == 'out_of_bounds': layout['pdf_info'][-1]['page_idx'] = 5
    elif change == 'missing_page': del layout['pdf_info'][0]['page_idx']
    elif change == 'bad_box': layout['pdf_info'][0]['preproc_blocks'][0]['bbox'] = [-1, 0, 10, 10]
    elif change == 'bad_size': layout['pdf_info'][0]['page_size'] = [0, 100]
    elif change == 'bad_index': layout['pdf_info'][0]['preproc_blocks'][0]['index'] = True
    elif change == 'bad_spans': layout['pdf_info'][0]['preproc_blocks'][0]['lines'][0]['spans'] = None
    with pytest.raises(ParserError) as caught:
        mineru_page_layout_units(layout, 5)
    assert caught.value.code in {'invalid_source_page', 'invalid_layout'}


def test_unknown_version_does_not_guess_page_or_prefer_unrecognized_layout():
    layout = original()
    layout['_version_name'] = 'unverified-version'
    assert mineru_page_layout_units(layout, 5) is None
    with ZipFile(FIXTURE) as archive:
        files = {name: archive.read(name) for name in archive.namelist()}
    files['layout.json'] = json.dumps(layout).encode()
    data = BytesIO()
    with ZipFile(data, 'w') as archive:
        for name, payload in files.items(): archive.writestr(name, payload)
    output = validate_result(data.getvalue(), 5, Settings(_env_file=None))
    assert 'unsupported_layout_schema' in output['warnings']
    assert not any(v['page'] == 5 for v in output['locations'])


@pytest.mark.parametrize('markdown', ['| 1 | 12.50 | 26 | 311.25 |', '<tr><td>1</td><td>12.50</td></tr><tr><td>26</td><td>311.25</td></tr>'])
def test_numeric_units_use_explicit_cell_boundaries(markdown):
    units = [{'text': '1 12.50', 'locator': {'page': 4}}, {'text': '26 311.25', 'locator': {'page': 5}}]
    assert [loc['page'] for loc in align(markdown, units)] == [4, 5]


@pytest.mark.parametrize('markdown', ['11 12.50', '1 12.500', '1 12.50 0', '11.250'])
def test_partial_numeric_token_is_never_mapped(markdown):
    assert align(markdown, [{'text': '1 12.50', 'locator': {'page': 1}}]) == []
