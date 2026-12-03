"""Validate provider artifacts without trusting paths or inventing page numbers."""
import hashlib
import json
import mimetypes
import re
import stat
import warnings
from io import BytesIO
from pathlib import PurePosixPath
from urllib.parse import unquote, urlsplit
from zipfile import BadZipFile, ZipFile

from PIL import Image
from app.processing.chunking.core import normalize_text
from app.core.parsing_errors import ParserError

IMAGE_EXTENSIONS = {'.png','.jpg','.jpeg','.webp','.gif','.bmp','.tif','.tiff'}


def safe_name(name):
    if not isinstance(name,str) or not name or len(name) > 500 or chr(92) in name or chr(0) in name:
        raise ParserError('invalid_artifact_path','解析产物包含无效文件路径')
    path = PurePosixPath(name)
    if path.is_absolute() or '..' in path.parts or ':' in name:
        raise ParserError('invalid_artifact_path','解析产物包含不安全文件路径')
    return str(path)


def read_archive(data, settings):
    if len(data) > settings.parser_max_zip_bytes:
        raise ParserError('archive_budget_exceeded','解析结果 ZIP 超过大小限制')
    try:
        with ZipFile(BytesIO(data)) as archive:
            entries = [entry for entry in archive.infolist() if not entry.is_dir()]
            if len(entries) > settings.parser_max_archive_files or sum(entry.file_size for entry in entries) > settings.parser_max_expanded_bytes:
                raise ParserError('archive_budget_exceeded','解析产物超出文件数或解压大小限制')
            files = {}
            for entry in entries:
                name = safe_name(entry.filename)
                if name in files or stat.S_ISLNK(entry.external_attr >> 16) or entry.flag_bits & 1:
                    raise ParserError('invalid_archive','解析产物包含重复、加密或链接文件')
                if entry.file_size > max(1048576,entry.compress_size * 300):
                    raise ParserError('archive_budget_exceeded','解析产物压缩比例超过限制')
                files[name] = archive.read(entry)
            return files
    except ParserError:
        raise
    except (BadZipFile,RuntimeError,ValueError,NotImplementedError,EOFError):
        raise ParserError('invalid_archive','解析结果不是可读取的完整 ZIP 文件') from None


def image_is_readable(data):
    try:
        with warnings.catch_warnings():
            warnings.simplefilter('error', Image.DecompressionBombWarning)
            with Image.open(BytesIO(data)) as image:
                if image.width * image.height > 40000000:
                    return False
                image.verify()
        return True
    except Exception:
        return False


def _read_mineru_result(data, page_count, settings):
    if type(page_count) is not int or page_count < 1:
        invalid_page_count()
    files = read_archive(data,settings)
    candidates = [name for name in files if PurePosixPath(name).name == 'full.md']
    if len(candidates) != 1:
        candidates = [name for name in files if name.lower().endswith('.md')]
    if len(candidates) != 1:
        raise ParserError('ambiguous_markdown','解析产物必须包含一份明确的正文 Markdown')
    markdown_name = candidates[0]
    raw_text = files[markdown_name].decode('utf-8-sig',errors='ignore')
    markdown = normalize_text(raw_text.replace(chr(0),''))
    if not markdown.strip() or len(markdown) > settings.parser_max_text_codepoints:
        raise ParserError('invalid_markdown','解析正文为空或超过处理上限')
    result_warnings, locations, pages = [], [], set()
    from app.processing.normalization.source import align, layout_units, mineru_page_layout_units
    if markdown.encode('utf-8') != files[markdown_name].removeprefix(bytes([239,187,191])):
        result_warnings.append('parser_text_cleaned_or_normalized')
    content_names = [name for name in files if name.endswith('content_list.json')]
    middle_names = [name for name in files if name.endswith('middle_json.json')]
    page_names = [name for name in files if PurePosixPath(name).name == 'layout.json']
    if len(content_names) > 1 or len(middle_names) > 1 or len(page_names) > 1:
        raise ParserError('ambiguous_layout','解析产物包含多个无法确定归属的来源清单')
    layout, units, page_layout = None, [], None
    for name in page_names + middle_names + content_names:
        try:
            candidate = json.loads(files[name])
            if isinstance(candidate,str):
                candidate = json.loads(candidate)
        except (ValueError,UnicodeDecodeError):
            raise ParserError('invalid_layout','解析来源清单不是有效 JSON') from None
        if name in page_names:
            page_layout = mineru_page_layout_units(candidate, page_count)
            if page_layout is None:
                result_warnings.append('unsupported_layout_schema')
                continue
            layout = candidate
            break
        if name in middle_names and not (isinstance(candidate,dict) and candidate.get('schema') == 'docvortex.middle' and candidate.get('schema_version') == '2.0'):
            result_warnings.append('unsupported_layout_schema')
            continue
        layout = candidate
        break
    if layout is not None:
        units,pages = page_layout if page_layout is not None else layout_units(layout,page_count)
        locations = align(markdown,units)
    if not locations:
        result_warnings.append('source_page_not_reliably_mapped')
    if len(pages) != page_count:
        result_warnings.append('page_coverage_not_verified')
    images = {name: image_is_readable(value) for name,value in files.items() if PurePosixPath(name).suffix.lower() in IMAGE_EXTENSIONS}
    if any(not valid for valid in images.values()):
        result_warnings.append('unreadable_images')
    for target in re.findall(r'!\[[^\]]*\]\(([^)]+)\)',markdown):
        target = target.strip().strip('<>')
        if urlsplit(target).scheme:
            result_warnings.append('external_image_not_imported')
            continue
        relative = unquote(target.split('#',1)[0])
        try:
            name = safe_name(str(PurePosixPath(markdown_name).parent / relative))
            if name not in images or not images[name]:
                result_warnings.append('missing_or_unreadable_image')
        except ParserError:
            result_warnings.append('missing_or_unreadable_image')
    return {'markdown':markdown,'markdown_name':markdown_name,'locations':locations,'warnings':sorted(set(result_warnings)),
            'page_states':[{'page':page,'status':'reported' if page in pages else 'unverified'} for page in range(1,page_count+1)],
            'parsed_pages':len(pages) if layout is not None else None,'files':files,'readable_images':images,
            'layout_blocks':len(units), 'units':units}


def invalid_page_count():
    raise ParserError('invalid_source_page', 'PDF 解析需要已验证的原文页数')


def mineru_zip_to_output(data, page_count, settings):
    """Adapt the existing ZIP reader, keeping its text/resource/coverage semantics."""
    from app.processing.normalization.output import ParsedOutput
    result = _read_mineru_result(data, page_count, settings)
    units = []
    for unit in result['units']:
        locator = dict(unit['locator'])
        source_id = locator.pop('source_id', None)
        units.append({'text': unit['text'], 'locator': {'kind': 'page', **locator}, 'source_id': source_id})
    # reported/unverified describes layout coverage, not an extraction failure.
    # A completed MinerU result supplies no explicit per-page failure verdicts.
    # Preserve its accepted body and expose unknown coverage via provider_status/warnings.
    segments = [{'locator': {'kind': 'page', 'page': state['page']},
        'status': 'ok',
        'provider_status': state['status']} for state in result['page_states']]
    return ParsedOutput(markdown=result['markdown'], markdown_name=result['markdown_name'],
        resources={name: value for name, value in result['files'].items() if name in result['readable_images']},
        artifacts={name: value for name, value in result['files'].items() if name not in result['readable_images']},
        units=units, segments=segments, diagnostics=[], warnings=result['warnings'],
        reported_pages=result['parsed_pages'],
        raw_artifact={'data': data, 'extension': 'zip', 'media_type': 'application/zip'})


def validate_output_manifest(output, *, original_data=None, expected_original_sha256=None, settings=None):
    """Verify saved provenance using original bytes and retained decoded members."""
    from app.processing.normalization.source_manifest import (
        SOURCE_MANIFEST_NAME, load_source_manifest, verify_source_manifest,
    )
    payload = output.artifacts.get(SOURCE_MANIFEST_NAME)
    if payload is None:
        return None
    try:
        manifest = load_source_manifest(payload)
        retained_original = output.artifacts.get('source-original.bin', output.raw_artifact.data)
        if hashlib.sha256(retained_original).hexdigest() != manifest.original.sha256:
            raise ValueError('retained original identity mismatch')
        original = retained_original if original_data is None else original_data
        if hashlib.sha256(original).hexdigest() != manifest.original.sha256:
            raise ValueError('submitted original identity mismatch')
        page_count = None
        if any(entry.target.kind == 'original_page' for entry in manifest.entries):
            if manifest.original.media_type == 'image/tiff':
                with warnings.catch_warnings():
                    warnings.simplefilter('error', Image.DecompressionBombWarning)
                    with Image.open(BytesIO(original)) as image:
                        if image.format != 'TIFF':
                            raise ValueError('TIFF source media mismatch')
                        page_count = image.n_frames
                        if settings is not None and page_count > settings.parser_max_archive_files:
                            raise ValueError('TIFF page budget exceeded')
            else:
                from pypdf import PdfReader
                page_count = len(PdfReader(BytesIO(original)).pages)
        locators = [item.locator for item in [*output.units, *output.segments, *output.diagnostics] if item.locator is not None]
        verify_source_manifest(manifest, original_data=original, derived_data=output.files,
            member_data=output.files, original_page_count=page_count,
            expected_original_sha256=expected_original_sha256, locators=locators)
        return manifest
    except (ValueError, TypeError, KeyError, OSError, EOFError) as error:
        raise ParserError('invalid_layout', '来源清单、原件或派生产物校验失败') from error


def validate_result(data, page_count, settings):
    """Validate common output; bytes remain the backwards-compatible MinerU entry."""
    from app.processing.normalization.output import ParsedOutput
    from app.processing.normalization.source import align
    from pydantic import ValidationError
    try:
        output = ParsedOutput.model_validate(data.model_dump()) if isinstance(data, ParsedOutput) else mineru_zip_to_output(data, page_count, settings)
    except (ValidationError, ValueError, TypeError) as error:
        raise ParserError('invalid_layout', '解析产出不符合共享契约') from error
    if output.outcome == 'failed':
        failed = next((segment for segment in output.segments if segment.status == 'failed'), None)
        if failed is not None:
            raise ParserError(failed.error_code, '内容识别失败，可使用原引擎重试', True)
        if all(segment.status == 'empty' for segment in output.segments):
            raise ParserError('no_text_content', '已完成识别，未发现可提取文字')
        raise ParserError('invalid_markdown', '解析结果无可用正文或没有成功段')
    if len(output.markdown) > settings.parser_max_text_codepoints:
        raise ParserError('invalid_markdown', '解析正文超过处理上限')
    files = output.files
    if len(files) > settings.parser_max_archive_files or sum(map(len, files.values())) > settings.parser_max_expanded_bytes:
        raise ParserError('archive_budget_exceeded', '解析产物超出文件数或大小限制')
    validate_output_manifest(output, settings=settings)
    units = output.alignment_units()
    locations = align(output.markdown, output)
    images = {name: image_is_readable(value) for name, value in output.resources.items()}
    page_segments = [s for s in output.segments if s.locator.kind == 'page']
    page_locators = [item.locator for item in [*output.segments, *output.units] if item.locator.kind == 'page']
    if page_locators and (type(page_count) is not int or any(loc.page > page_count for loc in page_locators)):
        invalid_page_count()
    warnings = list(output.warnings)
    # Structured diagnostics are separate so existing PDF warning lists do not drift.
    warnings.extend(d.code for d in output.diagnostics if d.severity != 'info')
    return {'markdown': output.markdown, 'markdown_name': output.markdown_name,
        'locations': locations, 'warnings': sorted(set(warnings)),
        'page_states': [{'page': s.locator.page, 'status': s.provider_status or s.status} for s in page_segments],
        'parsed_pages': output.reported_pages, 'files': files, 'readable_images': images,
        'layout_blocks': len(units), 'segments': [s.model_dump(exclude_none=True) for s in output.segments],
        'diagnostics': [d.model_dump(exclude_none=True) for d in output.diagnostics],
        'parse_outcome': output.outcome, 'output': output}


def chunk_locations(chunk, locations):
    hits = [dict(item,start=max(item['start'],chunk['start']),end=min(item['end'],chunk['end']))
            for item in locations if item['start'] < chunk['end'] and chunk['start'] < item['end']]
    from app.processing.normalization.source import visible
    from html import unescape
    def evidence(value):
        value = re.sub(r'!\[[^\]\n]*\]\([^)\n]*\)', ' ', value)
        value = re.sub(r'\[([^\]\n]*)\]\([^)\n]*\)', r'\1', value)
        value = re.sub(r'</?[a-zA-Z][^>\n]*>|<!--.*?-->', ' ', value)
        return visible(unescape(value))[0]
    uncovered, cursor = False, chunk['start']
    for item in hits:
        if item['start'] > cursor:
            uncovered = uncovered or bool(evidence(chunk['content'][cursor-chunk['start']:item['start']-chunk['start']]))
        cursor = max(cursor,item['end'])
    uncovered = uncovered or bool(evidence(chunk['content'][cursor-chunk['start']:]))
    if uncovered:
        hits = [dict(item,partial=True) for item in hits]
    return hits,([] if hits and not uncovered else ['source_page_not_reliably_mapped'])


def artifact_metadata(name,data):
    extension = PurePosixPath(name).suffix.lower()
    media_type = mimetypes.guess_type(name)[0] or 'application/octet-stream'
    kind = 'image' if extension in IMAGE_EXTENSIONS else 'json' if extension == '.json' else 'markdown' if extension == '.md' else 'raw'
    return kind,media_type,hashlib.sha256(data).hexdigest()
