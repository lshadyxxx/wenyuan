from support.paths import PARSER_FIXTURES
import json
import pytest
from app.processing.normalization.result import validate_result
from app.core.config import Settings

FIXTURES = PARSER_FIXTURES

def test_plain_html_table_preserves_source_empty_header_and_aligned_columns():
    from app.processing.normalization.pipeline import normalize_tables
    text = '<table><tr><td>SKU</td><td>价格</td></tr><tr><td>A😀01</td><td>12.50</td></tr></table>'
    assert normalize_tables(text).strip() == (
        '|      |       |\n|------|-------|\n| SKU  | 价格    |\n| A😀01 | 12.50 |')

@pytest.mark.parametrize('case', json.loads((FIXTURES / 'table-cases.json').read_text(encoding='utf-8')), ids=lambda case: case['id'])
def test_table_headers_ragged_rows_captions_and_fallback_match_source_converter(case):
    from app.processing.normalization.pipeline import normalize_tables
    assert normalize_tables(case['html']) == case['expected']

def test_resource_transport_paths_do_not_change_chunk_input_or_source_mapping():
    from app.processing.normalization.pipeline import process_result
    from app.processing.chunking.config import resolve_config
    from app.processing.chunking.core import chunk_document
    data = (FIXTURES / 'rich-legacy/result.zip').read_bytes()
    results = [process_result(data, 2, Settings(_env_file=None), lambda name: url)
        for url in ['/private/short', '/private/' + 'x' * 200]]
    first, second = results
    resource = next(r for r in first['resources'] if r['state'] == 'stored')
    reference = resource.get('reference')
    assert isinstance(reference, str) and reference.startswith('resource://') and len(reference) == 33
    assert reference in first['markdown'] and '/private/' not in first['markdown']
    assert first['markdown'] == second['markdown']
    assert first['locations'] == second['locations']
    assert chunk_document(first['markdown'], resolve_config({})) == chunk_document(second['markdown'], resolve_config({}))
    assert resource['url'] == '/private/short'
    assert first['markdown'][resource['start']:resource['end']] == f'![物流示意]({reference})'

def test_structure_text_uses_code_caption_and_normalized_coordinates():
    result = validate_result((FIXTURES / 'rich-legacy/result.zip').read_bytes(), 2, Settings(_env_file=None))
    for text, page in [('print("SKU-1024", 19.95)', 2), ('图示说明：按订单路由。', 1)]:
        start = result['markdown'].index(text)
        hits = [v for v in result['locations'] if v['start'] <= start < v['end']]
        assert hits and hits[0]['page'] == page
        assert all(0 <= value <= 1 for value in hits[0]['bbox'])

def test_tables_normalize_before_chunking_and_remap_source():
    from app.processing.normalization.pipeline import process_result
    result = process_result((FIXTURES / 'rich-legacy/result.zip').read_bytes(), 2, Settings(_env_file=None), lambda name: '/controlled/' + name)
    text = result['markdown']
    assert '|          |       |\n|----------|-------|\n| SKU      | Price |\n| ABC-1024 | 19.95 |' in text
    assert '<table>\n<tr><td colspan="2">合计</td></tr>\n<tr><td>欧元</td><td>42.50</td></tr></table>' in text
    start = text.index('ABC-1024')
    assert any(v['start'] <= start < v['end'] and v['page'] == 1 for v in result['locations'])

def test_fenced_html_is_unchanged_and_table_processing_is_idempotent():
    from app.processing.normalization.pipeline import normalize_tables
    example = '```html\n<table style="width:2"><tr><td>x</td></tr></table>\n```'
    value = example + '\n\n<table><tr><td>A</td></tr><tr><td>B</td></tr></table>'
    result = normalize_tables(value)
    assert example in result
    assert '|   |\n|---|\n| A |\n| B |' in result
    assert normalize_tables(result) == result

def test_middle_json_and_repeated_text_follow_source_ambiguity_rules():
    settings = Settings(_env_file=None)
    middle = validate_result((FIXTURES / 'middle-v2/result.zip').read_bytes(), 1, settings)
    assert len(middle['locations']) == 2
    assert middle['locations'][0]['bbox'] == [0.1, 0.1, 0.9, 0.2]
    repeated = validate_result((FIXTURES / 'ambiguous-repeat/result.zip').read_bytes(), 1, settings)
    assert repeated['locations'] == []

def test_images_are_bound_or_explained_without_unsafe_targets():
    from io import BytesIO
    from zipfile import ZipFile
    from PIL import Image
    from app.processing.normalization.pipeline import process_result
    image = BytesIO(); Image.new('RGB',(120,40)).save(image,format='PNG')
    icon = BytesIO(); Image.new('RGB',(10,10)).save(icon,format='PNG')
    archive = BytesIO()
    with ZipFile(archive,'w') as z:
        z.writestr('doc/full.md','![ok](images/a.png)\n![icon](images/i.png)\n![bad](images/b.png)\n![missing](images/m.png)\n![escape](%2e%2e/a.png)\n![remote](https://evil.invalid/a)\n<img src="images/a.png"/>')
        z.writestr('doc/images/a.png',image.getvalue())
        z.writestr('doc/images/i.png',icon.getvalue())
        z.writestr('doc/images/b.png',b'bad')
    result = process_result(archive.getvalue(),1,Settings(_env_file=None),lambda name:'/private/image/1')
    assert result.get('resources') and [r['state'] for r in result['resources']] == ['stored','filtered_icon','unreadable','missing','unsafe_path','external_not_imported','stored']
    assert result['markdown'].count('resource://') == 2
    assert all(r['url'] == '/private/image/1' for r in result['resources'] if r['state'] == 'stored')
    assert 'https://evil' not in result['markdown'] and '%2e%2e' not in result['markdown']
    # The source resolver keeps safe unresolved references as evidence. Rendering
    # must explain these without fetching them; unsafe/remote paths are removed.
    assert '![icon](images/i.png)' in result['markdown']
    assert '![bad](images/b.png)' in result['markdown']
    assert '![missing](images/m.png)' in result['markdown']

def test_provider_invalid_utf8_and_nul_are_cleaned_without_changing_raw_bytes():
    from io import BytesIO
    from zipfile import ZipFile
    from app.processing.normalization.pipeline import process_result
    output=BytesIO()
    raw='真实正文。'.encode()+b'\x00\xff'+'保留内容。'.encode()
    with ZipFile(output,'w') as z:z.writestr('full.md',raw)
    try:
        result=process_result(output.getvalue(),1,Settings(_env_file=None),lambda name:'/image')
    except Exception:
        result={}
    assert result.get('markdown')=='真实正文。保留内容。'
    assert result['files']['full.md']==raw

def test_location_gaps_ignore_markup_and_partial_visible_text_stays_unknown():
    from app.processing.normalization.result import chunk_locations
    text='![图注](images/a.png)\n\n正文内容。'
    at=text.index('正文')
    hits,warnings=chunk_locations({'start':0,'end':len(text),'content':text},[{'start':at,'end':len(text),'page':1,'mapping':'exact'}])
    assert warnings==[]
    text='未知条款。\n\n已知条款。'
    at=text.index('已知')
    hits,warnings=chunk_locations({'start':0,'end':len(text),'content':text},[{'start':at,'end':len(text),'page':1,'mapping':'exact'}])
    assert warnings==['source_page_not_reliably_mapped']
    assert hits[0].get('partial') is True

def test_resource_offsets_and_source_binding_follow_rewritten_markdown():
    from io import BytesIO
    from zipfile import ZipFile
    from PIL import Image
    from app.processing.normalization.pipeline import process_result
    import json
    image=BytesIO();Image.new('RGB',(100,100)).save(image,format='PNG')
    text='![示意图](images/a.png)\n\n![第二图](images/a.png)\n\n来源正文。'
    data=BytesIO()
    with ZipFile(data,'w') as z:
        z.writestr('full.md',text)
        z.writestr('images/a.png',image.getvalue())
        z.writestr('content_list.json',json.dumps([{'text':'示意图','page_idx':0},{'text':'第二图','page_idx':0},{'text':'来源正文。','page_idx':0}]))
    result=process_result(data.getvalue(),1,Settings(_env_file=None),lambda name:'/private/'+('x'*100))
    for resource in result['resources']:
        assert result['markdown'][resource['start']:resource.get('end',resource['start'])].startswith('![')
        assert resource.get('source_locations') and resource['source_locations'][0]['page']==1

def test_merged_cells_stay_html_even_when_rows_have_equal_cell_counts():
    from app.processing.normalization.pipeline import normalize_tables
    value='<table class="layout"><tr><td rowspan="2">订单</td><td>金额</td></tr><tr><td>保留</td><td>19.95</td></tr></table>'
    result=normalize_tables(value)
    assert '<td rowspan="2">订单</td>' in result
    assert 'class=' not in result
    assert result.count('\n<tr')==2
    assert normalize_tables(result)==result
