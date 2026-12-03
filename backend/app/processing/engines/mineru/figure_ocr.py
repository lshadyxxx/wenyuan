"""Required OCR of MinerU image/figure regions; immutable provider evidence.

Only original PNG/JPG pixels are sent to the fixed OCR model. The shared local
process boundary kills overlong recognition, including a stalled transport.
"""
from dataclasses import dataclass
from io import BytesIO
import hashlib
import json
import math
import time

from PIL import Image

from app.core.parsing_errors import ParserError
from app.processing.engines import ParserInput
from app.processing.engines.image_ocr import parse_image
from app.processing.engines.local import parse_local
from app.processing.normalization.output import ParseDiagnostic, ParseSegment, SourceUnit
from app.processing.normalization.source import box


@dataclass
class FigureOCR:
    settings: object
    client: object

    def parse(self, source):
        return parse_image(source, self.settings, client=self.client)


def policy(settings):
    return {'version': 'mineru-figure-ocr-v1', 'max_regions': 8,
            'max_region_pixels': min(settings.upload_probe_max_image_pixels, 4_000_000),
            'timeout_seconds': min(settings.parser_local_timeout_seconds, 120)}


def supplement(output, source, layout, settings, *, client):
    figures = [(index, item) for index, item in enumerate(layout or [])
               if item.get('type') in {'image', 'figure'}]
    if not figures:
        return output
    if '__mineru-figure-ocr.json' in output.files:
        raise ParserError('artifact_identity_conflict', '供应商产物使用了保留的识别证据名称')
    limits = source.config_snapshot.get('parser_runtime', {}).get('figure_ocr', policy(settings))
    deadline = time.monotonic() + limits['timeout_seconds']
    original_locator = {'kind': 'image', 'resource': output.segments[0].locator.resource}
    audit = {'policy': limits, 'model': settings.vision_model_name.strip(),
             'source_sha256': hashlib.sha256(source.content).hexdigest(), 'regions': []}
    additions, seen = [], set()
    known = {' '.join(text.split()) for text in [*output.markdown.splitlines(), *(unit.text for unit in output.units)]}
    segments = {segment.locator.model_dump_json(exclude_none=True): segment for segment in output.segments}
    with Image.open(BytesIO(source.content)) as image:
        width, height = image.size
        for index, item in figures:
            geometry = box(item.get('bbox'), 1000)
            if tuple(geometry or []) in seen:
                continue
            seen.add(tuple(geometry or []))
            locator = {**original_locator, 'bbox': geometry or [0., 0., 1., 1.]}
            error = None
            bounds = None if geometry is None else (math.floor(geometry[0] * width),
                math.floor(geometry[1] * height), math.ceil(geometry[2] * width), math.ceil(geometry[3] * height))
            if bounds is None or item.get('page_idx', 0) != 0:
                error = 'invalid_layout'
            elif len(audit['regions']) >= limits['max_regions']:
                error = 'archive_budget_exceeded'
            elif width * height > settings.upload_probe_max_image_pixels or (bounds[2] - bounds[0]) * (bounds[3] - bounds[1]) > limits['max_region_pixels']:
                error = 'archive_budget_exceeded'
            elif time.monotonic() >= deadline:
                error = 'vision_timeout'
            text, status = '', 'failed'
            if error is None:
                with image.crop(bounds) as crop, crop.convert('RGB') as rgb:
                    buffer = BytesIO()
                    rgb.save(buffer, format='PNG')
                try:
                    recognized = parse_local(FigureOCR(settings, client),
                        ParserInput(buffer.getvalue(), 'figure.png', 'png', None),
                        min(60, max(.001, deadline - time.monotonic())))
                    text, status = recognized.markdown, 'ok'
                    if len(output.markdown) + sum(map(len, additions)) + len(text) + len(additions) + 2 > settings.parser_max_text_codepoints:
                        text, status, error = '', 'failed', 'vision_invalid_output'
                except ParserError as failure:
                    if failure.code == 'no_text_content':
                        status = 'empty'
                    else:
                        error = 'vision_timeout' if failure.code == 'parser_local_timeout' else failure.code
            record = {'source_id': 'mineru:vision:' + str(index), 'provider_index': index,
                'method': 'vision_ocr', 'locator': locator, 'status': status, 'text': text}
            if error:
                record['error_code'] = error
            audit['regions'].append(record)
            segment = ParseSegment(locator=locator, status=status, error_code=error)
            key = segment.locator.model_dump_json(exclude_none=True)
            if key not in segments or status == 'failed':
                segments[key] = segment
            if error:
                output.diagnostics.append(ParseDiagnostic(code='recognition_failed',
                    message='图形区域文字补充识别失败；原件和成功正文已保留，完整入库前需接受缺失内容',
                    severity='error', locator=locator, details={'error_code': error, 'method': 'vision_ocr',
                        'source_id': record['source_id']}))
            if status == 'ok':
                extra = chr(10).join(line for line in text.splitlines()
                    if line.strip() and ' '.join(line.split()) not in known)
                record['added_text'] = extra
                if extra:
                    additions.append(extra)
                    output.units.append(SourceUnit(text=extra, locator=locator, source_id=record['source_id']))
    output.segments = list(segments.values())
    output.markdown = chr(10).join([output.markdown, *additions]).strip()
    output.artifacts['__mineru-figure-ocr.json'] = json.dumps(audit, ensure_ascii=False, sort_keys=True).encode('utf-8')
    return output
