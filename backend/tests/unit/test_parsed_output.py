"""Shared extraction and source-location contracts, without any format engine dependency."""
import hashlib
import json

import pytest
from pydantic import ValidationError

from app.core.config import Settings
from app.core.parsing_errors import ParserError
from app.modules.chunks.views import SourceLocation
from app.processing.chunking.config import ChunkConfig
from app.processing.chunking.core import chunk_document
from app.processing.normalization.output import (
    ParsedOutput, ParseDiagnostic, DIAGNOSTIC_CODES, serialize_output, deserialize_output,
)
from app.processing.normalization.pipeline import process_result
from app.processing.normalization.result import chunk_locations, mineru_zip_to_output
from app.processing.normalization.source import valid_source_location
from support.paths import PARSER_FIXTURES


LOCATORS = [
    {'kind': 'page', 'page': 1},
    {'kind': 'sheet_row', 'sheet': '设备😀', 'row': 2, 'hidden': True},
    {'kind': 'sheet_row', 'sheet': '', 'row': 1},
    {'kind': 'slide', 'slide': 2, 'part': 'visible'},
    {'kind': 'slide', 'slide': 2, 'part': 'notes'},
    {'kind': 'block', 'block_index': 0, 'block_kind': 'paragraph'},
    {'kind': 'block', 'block_index': 3, 'block_kind': 'table'},
    {'kind': 'line', 'line_start': 1, 'line_end': 5},
    {'kind': 'json_path', 'path': '$.items[0].名称'},
    {'kind': 'image', 'resource': 'images/设备.png', 'bbox': [0.1, 0.2, 0.8, 0.9]},
]


def output_value(locator=None, statuses=('ok',), text='已验证的设备检验结果。'):
    locator = locator or {'kind': 'line', 'line_start': 1, 'line_end': 1}
    segments = []
    for index, status in enumerate(statuses):
        target = locator if index == 0 else {'kind': 'line', 'line_start': index + 1, 'line_end': index + 1}
        segments.append({'locator': target, 'status': status, **({'error_code': 'recognition_failed'} if status == 'failed' else {})})
    return dict(markdown=text, resources={}, units=[{'text': text, 'locator': locator}],
        segments=segments, diagnostics=[], raw_artifact={'data': b'raw', 'extension': 'txt', 'media_type': 'text/plain'})


@pytest.mark.parametrize('locator', LOCATORS)
def test_locator_preserves_structural_identity_and_no_fake_page(locator):
    model = SourceLocation(start=0, end=10, mapping='exact', locator=locator)
    assert model.locator.model_dump(exclude_none=True) == locator
    assert model.page == (1 if locator['kind'] == 'page' else None)
    assert valid_source_location(model.model_dump(), 2)
    assert valid_source_location(model.model_dump(), None) == (locator['kind'] != 'page')


def test_legacy_pages_get_a_tag_and_preserve_bbox_mapping_partial():
    location = SourceLocation(start=0, end=10, page=2, bbox=[0.1, 0.2, 0.7, 0.8], mapping='region', partial=True)
    assert location.locator.kind == 'page' and location.locator.page == 2
    assert location.bbox == location.locator.bbox
    assert not valid_source_location(location.model_dump(), 2)
    assert location.mapping == 'region'


@pytest.mark.parametrize('locator', [
    {'kind': 'unknown', 'page': 1}, {'kind': 'page'}, {'kind': 'page', 'page': 0},
    {'kind': 'page', 'page': True}, {'kind': 'page', 'page': '1'},
    {'kind': 'page', 'page': 1, 'bbox': [0, 0, 2, 1]},
    {'kind': 'sheet_row', 'row': 1}, {'kind': 'sheet_row', 'sheet': '', 'row': 0},
    {'kind': 'slide', 'slide': 1}, {'kind': 'slide', 'slide': 1, 'part': 'other'},
    {'kind': 'block', 'block_index': -1, 'block_kind': 'paragraph'},
    {'kind': 'block', 'block_index': 0},
    {'kind': 'line', 'line_start': 5, 'line_end': 3},
    {'kind': 'json_path', 'path': ''}, {'kind': 'image', 'resource': ''},
])
def test_invalid_locator_is_rejected_not_coerced(locator):
    assert not valid_source_location({'locator': locator}, None)
    with pytest.raises(ValidationError):
        SourceLocation(start=0, end=10, mapping='exact', locator=locator)


def test_pdf_bounds_alias_conflicts_and_unknown_kind_never_borrow_page():
    assert not valid_source_location({'page': 2}, 1)
    assert not valid_source_location({'page': 1}, None)
    assert not valid_source_location({'page': 1, 'locator': {'kind': 'unknown'}}, 1)
    assert not valid_source_location({'page': 1, 'locator': {'kind': 'page', 'page': 2}}, 2)
    assert not valid_source_location({'page': 1, 'locator': LOCATORS[1]}, 1)


@pytest.mark.parametrize('statuses,text,outcome', [
    (('ok',), '正文', 'succeeded'), (('ok', 'empty'), '正文', 'succeeded'),
    (('ok', 'failed'), '正文', 'partially_succeeded'),
    (('failed',), '残留文字', 'failed'), (('empty',), '', 'failed'),
    (('ok',), '   ', 'failed'),
])
def test_segment_outcome_rejects_empty_success_and_preserves_partial_results(statuses, text, outcome):
    output = ParsedOutput(**output_value(statuses=statuses, text=text))
    assert output.outcome == outcome
    if outcome == 'failed':
        with pytest.raises(ParserError):
            process_result(output, None, Settings(_env_file=None), lambda name: '/private/' + name)


@pytest.mark.parametrize('change', [
    {'segments': []},
    {'segments': [{'locator': LOCATORS[0], 'status': 'reported'}]},
    {'segments': [{'locator': LOCATORS[0], 'status': 'failed'}]},
    {'segments': [{'locator': LOCATORS[0], 'status': 'ok', 'error_code': 'failure'}]},
    {'units': [{'text': '正文', 'locator': {'kind': 'unknown'}}]},
    {'resources': {'../outside.png': b'bad'}},
])
def test_output_contract_rejects_invalid_structures(change):
    with pytest.raises((ValidationError, ParserError)):
        ParsedOutput(**{**output_value(), **change})


def test_diagnostics_use_a_fixed_vocabulary_with_encoding_and_source_details():
    assert set(DIAGNOSTIC_CODES) == {'encoding_selected', 'encoding_fallback', 'encoding_failed',
        'formula_cache_missing', 'hidden_region', 'resource_missing', 'resource_ambiguous', 'recognition_failed', 'coverage_limited', 'conversion_applied', 'safety_content_omitted'}
    for code in DIAGNOSTIC_CODES:
        item = ParseDiagnostic(code=code, message='诊断信息', locator=LOCATORS[1], details={'encoding': 'GB18030', 'source': 'fallback'})
        assert item.locator.sheet == '设备😀'
    with pytest.raises(ValidationError):
        ParseDiagnostic(code='unstable', message='error')


def test_binary_replay_envelope_is_lossless_and_deterministic():
    value = output_value()
    value['raw_artifact']['data'] = bytes(range(256))
    value['resources'] = {'images/a.png': bytes(range(256))}
    output = ParsedOutput(**value)
    assert output.raw_artifact.name == '__raw_result.txt'
    assert deserialize_output(serialize_output(output)) == output
    assert serialize_output(output) == serialize_output(output)


@pytest.mark.parametrize('locator', LOCATORS[1:])
def test_structural_alignment_and_table_remapping_preserve_locator(locator):
    text = '<table><tr><td>设备检测</td></tr><tr><td>合格结论</td></tr></table>'
    value = output_value(locator=locator, text=text)
    value['units'][0]['text'] = '设备检测 合格结论'
    output = ParsedOutput(**value)
    result = process_result(output, None, Settings(_env_file=None), lambda name: '/private/' + name)
    assert result['markdown'].lstrip().startswith('|')
    assert result['locations'] and result['locations'][0]['locator'] == locator
    assert all('page' not in loc for loc in result['locations'])
    assert result['page_states'] == [] and result['parsed_pages'] is None


# Captured from the unchanged PF-1 base: includes processed text/resources/warnings,
# every parent/child body, offsets, context, mapping and all four chunking strategies.
PDF_BASELINES = {
    'rich-legacy': 'b0326957eb74a1107688dc61f98a7764bfd062dc0298834aa55f657d41902be4',
    'heading-boundaries': '80d783db65037de8615851e060d48cb5a14b61d26fbce89d497e2232e1f3489b',
    'middle-v2': '1819198cc242be08bba1ed2c0b7de62d10998f43e1acf91936769992f9e7d3dd',
    'unknown-schema': 'eb3af35b45f075712f7779958eb885867c9b374a4a85e133fe930807b71554d1',
    'ambiguous-repeat': 'ebbfd0cff7278812909affc9129d6f5e297efb71c89ddd1871d189d8087443e9',
}


@pytest.mark.parametrize('case', json.loads((PARSER_FIXTURES / 'manifest.json').read_text(encoding='utf-8'))['cases'], ids=lambda c: c['id'])
def test_all_04a_pdf_drafts_match_pre_pf1_baseline(case):
    data = (PARSER_FIXTURES / case['archive']['path']).read_bytes()
    assert hashlib.sha256(data).hexdigest() == case['archive']['sha256']
    output = mineru_zip_to_output(data, case['page_count'], Settings(_env_file=None))
    assert output.raw_artifact.data == data
    assert all(s.locator.kind == 'page' and s.status in {'ok', 'failed', 'empty'} for s in output.segments)
    parsed = process_result(output, case['page_count'], Settings(_env_file=None), lambda name: '/private/' + name)
    direct = process_result(data, case['page_count'], Settings(_env_file=None), lambda name: '/private/' + name)
    assert parsed['markdown'] == direct['markdown'] and parsed['locations'] == direct['locations']
    view = {k: parsed[k] for k in ['markdown', 'locations', 'warnings', 'page_states', 'parsed_pages', 'resources']}
    view['drafts'] = {}
    for strategy in ['auto', 'heading', 'heuristic', 'legacy']:
        split = chunk_document(parsed['markdown'], ChunkConfig.model_validate({**case['config'], 'strategy': strategy}))
        # The v4 identity records whitespace-only chunk removal. Compare all
        # behavior against the unchanged v3 digest; no body/range is excluded.
        assert split['core_version'] == 'python-chunker-v4'
        split['core_version'] = 'python-chunker-v3'
        view['drafts'][strategy] = {'split': split, 'sources': {kind: [chunk_locations(c, parsed['locations']) for c in split[key]]
            for kind, key in [('parents', 'parents'), ('children', 'chunks')]}}
    digest = hashlib.sha256(json.dumps(view, ensure_ascii=False, sort_keys=True, separators=(',', ':')).encode()).hexdigest()
    assert digest == PDF_BASELINES[case['id']]


def test_page_units_cannot_evade_pdf_bounds_via_a_structural_segment():
    value = output_value()
    value['units'][0]['locator'] = {'kind': 'page', 'page': 2}
    for page_count in (None, 1):
        with pytest.raises(ParserError) as caught:
            process_result(ParsedOutput(**value), page_count, Settings(_env_file=None), lambda name: '/private/' + name)
        assert caught.value.code == 'invalid_source_page'


def test_unverified_mineru_coverage_keeps_drafts_without_claiming_full_success():
    data = (PARSER_FIXTURES / 'unknown-schema/result.zip').read_bytes()
    output = mineru_zip_to_output(data, 1, Settings(_env_file=None))
    assert output.segments[0].provider_status == 'unverified'
    assert output.outcome == 'partially_succeeded'
    result = process_result(output, 1, Settings(_env_file=None), lambda name: '/private/' + name)
    assert result['markdown'] and result['locations'] == []
    assert 'page_coverage_not_verified' in result['warnings']


def test_alignment_accepts_shared_output_without_losing_speaker_note_identity():
    from app.processing.normalization.source import align
    locator = {'kind': 'slide', 'slide': 3, 'part': 'notes'}
    output = ParsedOutput(**output_value(locator=locator))
    locations = align(output.markdown, output)
    assert len(locations) == 1 and locations[0]['locator'] == locator


def test_output_raw_artifact_and_segments_cannot_be_missing_or_duplicated():
    value = output_value()
    value['raw_artifact']['data'] = b''
    with pytest.raises(ValidationError):
        ParsedOutput(**value)
    value = output_value()
    value['segments'].append(dict(value['segments'][0]))
    with pytest.raises(ValidationError):
        ParsedOutput(**value)
