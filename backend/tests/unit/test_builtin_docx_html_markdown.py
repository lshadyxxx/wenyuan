"""EN-2: real builtin fixtures, source block conventions, and bounded failure."""
import base64
from io import BytesIO
import json
from pathlib import Path
from zipfile import ZipFile

import pytest

from app.core.config import Settings
from app.core.parsing_errors import ParserError
from app.processing.engines import ParserInput
from app.processing.engines.builtin import BuiltinEngine
from app.processing.normalization.output import deserialize_output, serialize_output
from app.processing.normalization.result import validate_result

ROOT = Path(__file__).resolve().parents[3]
SETTINGS = Settings(_env_file=None)
W = 'http://schemas.openxmlformats.org/wordprocessingml/2006/main'
R = 'http://schemas.openxmlformats.org/officeDocument/2006/relationships'


def extract(content, format='html', options=None, settings=SETTINGS):
    return BuiltinEngine(settings).parse(ParserInput(content, 'sample.' + format, format, None, options or {}))


def package(body, *, extra=None):
    output = BytesIO()
    with ZipFile(output, 'w') as z:
        z.writestr('[Content_Types].xml', '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"><Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/></Types>')
        z.writestr('_rels/.rels', f'<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rId1" Type="{R}/officeDocument" Target="word/document.xml"/></Relationships>')
        z.writestr('word/document.xml', f'<w:document xmlns:w="{W}" xmlns:r="{R}" xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main"><w:body>{body}</w:body></w:document>')
        for name, data in (extra or {}).items():
            z.writestr(name, data)
    return output.getvalue()


def p(text):
    return f'<w:p><w:r><w:t>{text}</w:t></w:r></w:p>'


@pytest.mark.parametrize('format,directory', [('docx', 'docx'), ('html', 'html'), ('markdown', 'md')])
def test_real_fixture_expected_fields_resources_locators_and_replay(format, directory):
    sample = next((ROOT / 'test-data' / directory).glob('*.' + directory))
    output = extract(sample.read_bytes(), format)
    expected = json.loads((ROOT / 'test-data/expected/01-basic-formats.json').read_text(encoding='utf-8'))
    assert output.outcome == 'succeeded'
    assert expected['title'] in output.markdown
    assert expected['test_id'] in output.markdown
    assert '2514.00' in output.markdown and '0.50' in output.markdown
    for item in expected['items']:
        assert item['id'] in output.markdown and item['name'] in output.markdown
        assert format_value(item['amount']) in output.markdown
    assert output.reported_pages is None
    assert {unit.locator.kind for unit in output.units} == ({'line'} if format == 'markdown' else {'block'})
    assert deserialize_output(serialize_output(output)) == output
    validated = validate_result(output, None, SETTINGS)
    assert validated['locations'] and validated['parsed_pages'] is None
    assert all('page' not in item for item in validated['locations'])
    if format != 'markdown':
        assert len(output.resources) == 1 and all(validated['readable_images'].values())
        assert all(name in output.markdown for name in output.resources)
        assert all('WK-IMAGE-001' not in u.text for u in output.units)  # embedded pixels were not OCRed
    else:
        assert '../png/01-equipment-inspection.png' in output.markdown


def format_value(value):
    return f'{value:.2f}'


def test_docx_empty_paragraph_sdt_table_rows_and_deleted_text_match_source_blocks():
    table = '<w:tbl><w:tr><w:tc>' + p('甲') + '</w:tc><w:tc>' + p('乙') + '</w:tc></w:tr><w:tr><w:tc>' + p('丙') + '</w:tc><w:tc>' + p('丁') + '</w:tc></w:tr></w:tbl>'
    data = package('<w:p/>' + p('第一段') + '<w:sdt><w:sdtPr><w:alias w:val="不应提取"/></w:sdtPr><w:sdtContent>' + p('控件正文') + '</w:sdtContent></w:sdt>' + table + '<w:p><w:del><w:r><w:delText>已删除</w:delText></w:r></w:del><w:r><w:instrText>PAGE</w:instrText><w:t>末段</w:t></w:r></w:p>')
    output = extract(data, 'docx')
    assert [(u.text, u.locator.block_index) for u in output.units] == [('第一段', 1), ('控件正文', 2), ('甲 乙', 3), ('丙 丁', 3), ('末段', 4)]
    assert output.segments[0].status == 'empty'
    assert '已删除' not in output.markdown and 'PAGE' not in output.markdown
    assert output.markdown.index('控件正文') < output.markdown.index('<table>') < output.markdown.index('末段')


def test_docx_heading_and_native_numbering_in_document_order():
    styles = f'<w:styles xmlns:w="{W}"><w:style w:styleId="Heading1"><w:name w:val="heading 1"/><w:pPr><w:outlineLvl w:val="0"/></w:pPr></w:style></w:styles>'
    numbering = f'<w:numbering xmlns:w="{W}"><w:abstractNum w:abstractNumId="0"><w:lvl w:ilvl="0"><w:start w:val="3"/><w:numFmt w:val="decimal"/></w:lvl></w:abstractNum><w:num w:numId="1"><w:abstractNumId w:val="0"/></w:num></w:numbering>'
    def numbered(text):
        return '<w:p><w:pPr><w:numPr><w:ilvl w:val="0"/><w:numId w:val="1"/></w:numPr></w:pPr><w:r><w:t>' + text + '</w:t></w:r></w:p>'
    data = package('<w:p><w:pPr><w:pStyle w:val="Heading1"/></w:pPr><w:r><w:t>标题</w:t></w:r></w:p>' + numbered('甲项') + p('中间正文') + numbered('乙项'),
        extra={'word/styles.xml': styles, 'word/numbering.xml': numbering})
    output = extract(data, 'docx')
    assert output.markdown == '# 标题\n\n3. 甲项\n\n中间正文\n\n4. 乙项'


@pytest.mark.parametrize('data', [b'broken zip', b'\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1EncryptedPackage', package('<w:p>')])
def test_invalid_or_encrypted_docx_fails_during_parse(data):
    with pytest.raises(ParserError):
        extract(data, 'docx')


def test_docx_partial_table_failure_and_bad_image_do_not_hide_good_body():
    body = p('完整正文') + '<w:tbl><w:tr><w:tc><w:tcPr><w:gridSpan w:val="bad"/></w:tcPr>' + p('坏表') + '</w:tc></w:tr></w:tbl><w:p><w:r><w:drawing><a:blip r:embed="missing"/></w:drawing></w:r></w:p>' + p('末尾正文')
    output = extract(package(body), 'docx')
    assert output.outcome == 'partially_succeeded'
    failed = [s for s in output.segments if s.status == 'failed']
    assert {s.locator.kind for s in failed} == {'block', 'image'}
    assert failed[0].locator.block_index == 1
    assert '完整正文' in output.markdown and '末尾正文' in output.markdown and '坏表' not in output.markdown


@pytest.mark.parametrize('encoding,head,origin', [
    ('utf-8-sig', '<meta charset=gbk>', 'bom'), ('utf-16', '<meta charset=gbk>', 'bom'),
    ('gb18030', '<meta charset=gb18030>', 'meta_charset'),
    ('gbk', '<meta http-equiv=Content-Type content="text/html; charset=gbk">', 'meta_charset'),
    ('gb18030', '', 'candidate_fallback')])
def test_html_charset_bom_and_fallback_diagnostics(encoding, head, origin):
    result = extract(('<html><head>' + head + '</head><body><p>中文采购记录</p></body></html>').encode(encoding))
    assert result.markdown == '中文采购记录'
    assert result.diagnostics[0].details['source'] == origin
    assert any(d.code == 'encoding_fallback' for d in result.diagnostics) == (origin == 'candidate_fallback')


@pytest.mark.parametrize('body', [b'<meta charset=unknown><p>body</p>', b'<meta charset=utf-8><p>\xff</p>', b'\xff', b'<script>secret()</script>', b'<html><body></body></html>', b'plain text'])
def test_html_unreadable_or_empty_body_is_failed(body):
    with pytest.raises(ParserError):
        extract(body)


def test_html_removes_active_content_preserves_structure_and_never_resolves_urls(monkeypatch):
    import socket
    monkeypatch.setattr(socket, 'socket', lambda *a, **k: pytest.fail('network access forbidden'))
    png = (ROOT / 'test-data/png/01-equipment-inspection.png').read_bytes()
    html = '<h1>标题</h1><script>secret()</script><style>evil css</style><p>正文</p><ol start=3><li>甲项</li><li>乙项</li></ol><table><tr><td colspan=2>合并格</td></tr></table><img src="data:image/png;base64,' + base64.b64encode(png).decode() + '"><img alt="远程图" src="http://127.0.0.1/private"><img src="file:///C:/secret.png">'
    output = extract(html.encode())
    assert 'secret()' not in output.markdown and 'evil css' not in output.markdown
    assert '3. 甲项' in output.markdown and '4. 乙项' in output.markdown
    assert 'colspan="2"' in output.markdown
    assert len(output.resources) == 1 and output.outcome == 'partially_succeeded'
    assert len([s for s in output.segments if s.status == 'failed']) == 2
    assert any(u.locator.block_kind == 'table' for u in output.units)


def test_html_local_bad_table_and_invalid_data_image_report_segments():
    output = extract(b'<p>good body</p><table><tr><td rowspan=bad>bad</td></tr></table><img src="data:image/png;base64,!!!">')
    assert output.outcome == 'partially_succeeded'
    assert {s.locator.kind for s in output.segments if s.status == 'failed'} == {'block', 'image'}


def test_markdown_source_table_conventions_and_base64_pipeline():
    source = '| | |\n|---|---|\n|Name|Value|\n|A|0|\n\n|Left|Right|\n|:-|--:|\n|B||\n'
    output = extract(source.encode(), 'markdown')
    assert output.markdown == '| Name | Value |\n| --- | --- |\n| A | 0 |\n\n| Left | Right |\n| :--- | ---: |\n| B |  |\n'
    assert output.units[0].locator.line_start == 3
    png = (ROOT / 'test-data/png/01-equipment-inspection.png').read_bytes()
    result = extract(('正文\n![图](data:image/png;base64,' + base64.b64encode(png).decode() + ')').encode(), 'markdown')
    assert len(result.resources) == 1 and 'data:' not in result.markdown
    failed = extract(b'body\n![bad](data:image/png;base64,!!!)', 'markdown')
    assert failed.outcome == 'partially_succeeded'


def test_resource_and_text_budgets_are_enforced():
    with pytest.raises(ParserError):
        extract(b'<p>' + b'x' * 1100 + b'</p>', settings=Settings(_env_file=None, parser_max_text_codepoints=1024))
    with pytest.raises(ParserError):
        extract(b'\x00\xff', 'markdown')


def test_docx_merged_cells_and_table_image_are_preserved_without_duplicating_text():
    png = (ROOT / 'test-data/png/01-equipment-inspection.png').read_bytes()
    # Build a valid continuation row and an image-bearing cell.
    table = '<w:tbl><w:tr><w:tc><w:tcPr><w:gridSpan w:val="2"/><w:vMerge w:val="restart"/></w:tcPr>' + p('合并区域') + '</w:tc><w:tc>' + p('右上') + '</w:tc></w:tr><w:tr><w:tc><w:tcPr><w:gridSpan w:val="2"/><w:vMerge/></w:tcPr><w:p/></w:tc><w:tc>' + p('右下') + '<w:p><w:r><w:drawing><a:blip r:embed="rImage"/></w:drawing></w:r></w:p></w:tc></w:tr></w:tbl>'
    rels = f'<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rImage" Type="{R}/image" Target="media/sample.png"/></Relationships>'
    output = extract(package(table, extra={'word/_rels/document.xml.rels': rels, 'word/media/sample.png': png}), 'docx')
    assert output.outcome == 'succeeded'
    assert 'colspan="2" rowspan="2"' in output.markdown
    assert output.markdown.count('合并区域') == 1
    assert len(output.resources) == 1 and all(name in output.markdown for name in output.resources)
    assert [u.locator.block_index for u in output.units] == [0, 0]


@pytest.mark.parametrize('format', ['html', 'markdown'])
def test_embedded_image_alone_cannot_generate_blank_success_draft(format):
    png = (ROOT / 'test-data/png/01-equipment-inspection.png').read_bytes()
    uri = 'data:image/png;base64,' + base64.b64encode(png).decode()
    content = '<img src="' + uri + '">' if format == 'html' else '![](' + uri + ')'
    with pytest.raises(ParserError):
        extract(content.encode(), format)


def test_markdown_preserves_trailing_empty_columns_and_source_line_offsets():
    output = extract(b'|Name|Value|\n|A||\n|B|0|', 'markdown')
    assert output.markdown == '| Name | Value |\n| --- | --- |\n| A |  |\n| B | 0 |'
    assert [u.locator.line_start for u in output.units] == [1, 1, 2, 3]


def test_docx_rejects_entities_and_missing_package_parts():
    data = package(p('safe'))
    output = BytesIO()
    with ZipFile(BytesIO(data)) as src, ZipFile(output, 'w') as dst:
        for name in src.namelist():
            content = src.read(name)
            if name == 'word/document.xml':
                content = b'<!DOCTYPE w:document [<!ENTITY boom "expanded">]>' + content
            dst.writestr(name, content)
    with pytest.raises(ParserError) as caught:
        extract(output.getvalue(), 'docx')
    assert caught.value.code == 'invalid_layout'


def test_docx_old_attempt_retry_retains_coordinates_for_legacy_projection():
    original = ParserInput(package(p('第一段') + p('第二段')), 'old.docx', 'docx', None,
        config_snapshot={'parser_runtime': {'adapter_version': 'builtin-v1'}})
    output = BuiltinEngine(SETTINGS).parse(original)
    assert [unit.locator.block_index for unit in output.units] == [1, 2]


@pytest.mark.parametrize('engine', ['builtin', 'markitdown', 'mineru_cloud'])
def test_docx_engines_share_original_blocks_including_empty_paragraphs(engine):
    from app.processing.engines.registry import get_engine
    table = '<w:tbl><w:tr><w:tc>' + p('表格唯一内容') + '</w:tc></w:tr></w:tbl>'
    data = package(p('相邻甲') + p('相邻乙') + '<w:p/>' +
        p('控件正文') + table)
    original = ParserInput(data, 'blocks.docx', 'docx', None)
    parser = get_engine(engine, SETTINGS)
    if engine == 'mineru_cloud':
        archive = BytesIO()
        with ZipFile(archive, 'w') as zipped:
            zipped.writestr('full.md', (chr(10) * 2).join(['相邻甲', '相邻乙', '控件正文', '表格唯一内容']))
        output = parser.to_output(archive.getvalue(), original)
    else:
        output = parser.parse(original)
    assert [(u.locator.block_index, u.locator.block_kind) for u in output.units] == [
        (0, 'paragraph'), (1, 'paragraph'), (3, 'paragraph'), (4, 'table')]
    assert all(text in u.text for text, u in zip(['相邻甲', '相邻乙', '控件正文', '表格唯一内容'], output.units, strict=True))
    assert [(s.locator.block_index, s.status) for s in output.segments] == [
        (0, 'ok'), (1, 'ok'), (2, 'empty'), (3, 'ok'), (4, 'ok')]
