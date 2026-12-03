"""Page-local PDF extraction; RT-1 owns failed-page task orchestration.

parse_pages(..., pages={2, 5}) touches only those original 1-based pages and
returns only their evidence. Callers retain successful pages and merge this
output into a new independently reviewed generation. No storage or transport
client is constructed here; required OCR uses the EN-5 injected protocol.
"""
from hashlib import sha256
from importlib.util import find_spec
from contextlib import closing
from io import BytesIO
import json
import math
from threading import RLock

from app.core.parsing_errors import ParserError
from app.processing.engines.image_ocr import Recognition, VisionClient, recognize_image
from app.processing.normalization.output import ParsedOutput

# PDFium is process-global and not thread-safe, including direct in-process use.
_PDFIUM_LOCK = RLock()
_ARTIFACTS = dict.fromkeys([0xad, *range(0x200b, 0x2010), 0xfeff, 0xfffe, 0xffff])


def availability(settings):
    if find_spec('pypdfium2') is None:
        return '内置 PDF 缺少 pypdfium2，请按 pyproject.toml 安装服务端依赖'
    return None


def _native_text(page, limit):
    with closing(page.get_textpage()) as textpage:
        if textpage.count_chars() > limit:
            raise ParserError('invalid_markdown', 'PDF 页面文字超过处理上限')
        text = textpage.get_text_bounded(errors='strict')
    return text.translate(_ARTIFACTS).replace(chr(13) + chr(10), chr(10)).replace(chr(13), chr(10)).strip()


def _is_scanned(page, text):
    # Source PDFParser thresholds: image area dominates even with an embedded
    # OCR text layer; genuinely blank native pages do not require model calls.
    import pypdfium2.raw as raw
    width, height = page.get_size()
    if not all(math.isfinite(v) and v > 0 for v in (width, height)):
        raise ParserError('invalid_layout', 'PDF 页面尺寸无效')
    area = 0.0
    for image in page.get_objects(filter=[raw.FPDF_PAGEOBJ_IMAGE]):
        left, bottom, right, top = image.get_bounds()
        area += abs((right - left) * (top - bottom))
    ratio = area / (width * height)
    return ratio >= 0.5 or (len(text) < 10 and ratio >= 0.1)


def _render_page(page, settings):
    width, height = page.get_size()
    if not all(math.isfinite(v) and v > 0 for v in (width, height)):
        raise ParserError('invalid_layout', 'PDF 页面尺寸无效')
    # Bound decoded bitmap memory before the native allocation. Large pages are
    # downscaled; compressed resources are checked separately after rendering.
    pixels = min(settings.upload_probe_max_image_pixels, settings.parser_max_expanded_bytes // 4)
    if pixels < 1:
        raise ParserError('archive_budget_exceeded', 'PDF 页面渲染超过像素限制')
    scale = min(2.0, math.sqrt(pixels / (width * height)) * 0.99,
                16384 / width, 16384 / height)
    if math.ceil(width * scale) * math.ceil(height * scale) > pixels:
        raise ParserError('archive_budget_exceeded', 'PDF 页面渲染超过像素限制')
    with closing(page.render(scale=scale)) as bitmap:
        with bitmap.to_pil() as image:
            stream = BytesIO()
            image.save(stream, format='PNG')
    return stream.getvalue()


def parse_pages(source, settings, *, pages: set[int] | None = None, client: VisionClient | None = None):
    """Process all pages or exactly a nonempty set of original 1-based pages.

    Reject invalid selections before touching any page. Subset output is page
    evidence for RT-1, not a claim of full-document coverage. No unselected page
    is opened, extracted, rendered or sent to the model.
    """
    if source.format != 'pdf':
        raise ParserError('unsupported_parser_format', '内置 PDF 仅支持 PDF')
    if availability(settings):
        raise ParserError('parser_not_configured', '内置 PDF 渲染依赖不可用')
    import pypdfium2 as pdfium
    force = source.options.get('pdf_force_scanned', False)
    if type(force) is not bool:
        raise ParserError('invalid_layout', 'pdf_force_scanned 必须是布尔值')
    with _PDFIUM_LOCK:
        try:
            document = pdfium.PdfDocument(source.content)
        except (pdfium.PdfiumError, ValueError, OSError):
            raise ParserError('invalid_archive', 'PDF 损坏或加密，无法读取') from None
        with document:
            count = len(document)
            if (type(source.page_count) is not int or source.page_count != count
                    or not 1 <= count <= settings.mineru_max_pages):
                raise ParserError('invalid_source_page', 'PDF 页数与原文校验结果不一致或超过限制')
            if pages is not None and (not pages or any(type(n) is not int or not 1 <= n <= count for n in pages)):
                raise ParserError('invalid_source_page', '请选择有效的原 PDF 页码')
            selected = sorted(set(range(1, count + 1)) if pages is None else set(pages))
            parts, units, segments, diagnostics, records, resources = [], [], [], [], [], {}
            total_text, resource_bytes = 0, 0
            for number in selected:
                locator = {'kind': 'page', 'page': number}
                mode, resource = 'native', None
                try:
                    with closing(document[number - 1]) as page:
                        text = '' if force else _native_text(page, settings.parser_max_text_codepoints)
                        if force or _is_scanned(page, text):
                            mode = 'scanned'
                            data = _render_page(page, settings)
                            resource = f'images/page-{number:04d}.png'
                            resource_bytes += len(data)
                            if (resource_bytes > settings.parser_max_expanded_bytes
                                    or len(resources) + 1 > settings.parser_max_archive_files):
                                raise ParserError('archive_budget_exceeded', 'PDF 页面资源超过处理上限')
                            resources[resource] = data
                            result = recognize_image(data, 'image/png', settings, client=client)
                        else:
                            result = Recognition('ok', text) if text else Recognition('empty')
                except ParserError as error:
                    if error.code in {'archive_budget_exceeded', 'invalid_markdown'}:
                        raise
                    result = Recognition('failed', error_code=error.code)
                except (pdfium.PdfiumError, ValueError, OSError, UnicodeError, OverflowError):
                    result = Recognition('failed', error_code='recognition_failed')
                segment = {'locator': locator, 'status': result.status}
                if result.error_code:
                    segment['error_code'] = result.error_code
                    diagnostics.append({'code': 'recognition_failed', 'severity': 'error',
                        'message': f'第 {number} 页文字提取失败，成功页已保留；可使用原引擎重试失败页',
                        'locator': locator, 'details': {'error_code': result.error_code}})
                segments.append(segment)
                if result.status == 'ok':
                    total_text += len(result.text) + (2 if parts else 0)
                    if total_text > settings.parser_max_text_codepoints:
                        raise ParserError('invalid_markdown', 'PDF 正文超过处理上限')
                    parts.append(result.text)
                    units.append({'text': result.text, 'locator': locator})
                records.append({'page': number, 'mode': mode, 'resource': resource,
                                'status': result.status, 'text': result.text, 'error_code': result.error_code})
            raw = json.dumps({'version': 'builtin-pdf-v1', 'source_sha256': sha256(source.content).hexdigest(),
                'page_count': count, 'pdf_force_scanned': force, 'pages': records}, ensure_ascii=False).encode('utf-8')
            if len(raw) > settings.parser_max_zip_bytes:
                raise ParserError('archive_budget_exceeded', 'PDF 原始解析结果超过大小限制')
            return ParsedOutput(markdown=(chr(10) * 2).join(parts), resources=resources, units=units,
                segments=segments, diagnostics=diagnostics, reported_pages=sum(s['status'] != 'failed' for s in segments),
                raw_artifact={'data': raw, 'extension': 'json', 'media_type': 'application/json'})


def parse(source, settings, *, client: VisionClient | None = None):
    return parse_pages(source, settings, client=client)


def failed_pages(segments, page_count):
    """Require complete page-local evidence; empty pages are successful evidence."""
    if (type(page_count) is not int or page_count < 1 or len(segments) != page_count
            or any(s.locator.kind != 'page' for s in segments)
            or {s.locator.page for s in segments} != set(range(1, page_count + 1))):
        raise ParserError('invalid_layout', '历史 PDF 页段信息不完整')
    pages = {s.locator.page for s in segments if s.status == 'failed'}
    if not pages:
        raise ParserError('invalid_source_page', '当前解析结果没有失败页')
    return pages


class FailedPageRetry:
    """Picklable local engine adapter; the same timeout bounds extraction + merge.

    The saved envelope is immutable parser evidence, never edited draft content.
    Merge before local-worker validation so an all-failed/empty retry subset
    still keeps the successful body and can return to partial-result review.
    """
    name, kind = 'builtin', 'local'

    def __init__(self, settings, previous, pages, client):
        self.settings, self.previous, self.pages, self.client = settings, previous, pages, client

    def parse(self, source):
        previous, settings = self.previous, self.settings
        pages = failed_pages(previous.segments, source.page_count)
        if (any(type(n) is not int for n in self.pages) or set(self.pages) != pages):
            raise ParserError('invalid_source_page', '重试范围必须等于历史失败页集合')
        try:
            raw = json.loads(previous.raw_artifact.data)
            records = raw['pages']
            valid = (raw['version'] == 'builtin-pdf-v1'
                and raw['source_sha256'] == sha256(source.content).hexdigest()
                and raw['page_count'] == source.page_count
                and raw['pdf_force_scanned'] == source.options.get('pdf_force_scanned', False)
                and len(records) == source.page_count
                and [r['page'] for r in records] == list(range(1, source.page_count + 1))
                and [r['status'] for r in records] == [s.status for s in previous.segments])
        except (ValueError, TypeError, KeyError):
            valid = False
        if not valid:
            raise ParserError('invalid_layout', '历史 PDF 结果与原文或页段不匹配')
        output = parse_pages(source, settings, pages=pages, client=self.client)
        fresh_records = {r['page']: r for r in json.loads(output.raw_artifact.data)['pages']}
        raw['pages'] = [fresh_records.get(r['page'], r) for r in records]
        evidence = json.dumps(raw, ensure_ascii=False).encode('utf-8')
        if len(evidence) > settings.parser_max_zip_bytes:
            raise ParserError('archive_budget_exceeded', 'PDF 原始解析结果超过大小限制')
        units = sorted([u for u in previous.units if u.locator.page not in pages] + output.units,
            key=lambda u: u.locator.page)
        segments = sorted([s for s in previous.segments if s.locator.page not in pages] + output.segments,
            key=lambda s: s.locator.page)
        replaced = {r['resource'] for r in records if r['page'] in pages and r.get('resource')}
        return ParsedOutput(markdown=(chr(10) * 2).join(u.text for u in units), units=units, segments=segments,
            resources={**{k: v for k, v in previous.resources.items() if k not in replaced}, **output.resources},
            diagnostics=[d for d in previous.diagnostics if not d.locator or d.locator.page not in pages] + output.diagnostics,
            artifacts=previous.artifacts, warnings=previous.warnings,
            reported_pages=sum(s.status != 'failed' for s in segments),
            raw_artifact={'data': evidence, 'extension': 'json', 'media_type': 'application/json'})
