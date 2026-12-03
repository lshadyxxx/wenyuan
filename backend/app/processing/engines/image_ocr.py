"""Shared required image transcription, also reusable by scanned-page OCR."""
from dataclasses import dataclass
import json
from typing import Literal, Protocol

from app.core.parsing_errors import ParserError
from app.processing.normalization.output import ParsedOutput


class VisionClient(Protocol):
    """Injected transcription dependency; implementations own their transport."""

    def transcribe(self, content: bytes, media_type: str) -> str: ...


def vision_availability(settings):
    missing = [name for name in ('vision_model_base_url', 'vision_model_name', 'vision_model_api_key')
               if not getattr(settings, name, '').strip()]
    return '视觉模型缺少配置：' + '、'.join(missing) if missing else None


@dataclass(frozen=True)
class Recognition:
    status: Literal['ok', 'empty', 'failed']
    text: str = ''
    error_code: str | None = None


def recognize_image(content, media_type, settings, *, client: VisionClient | None = None):
    if vision_availability(settings) or client is None:
        return Recognition('failed', error_code='vision_not_configured')
    try:
        text = client.transcribe(content, media_type)
        return Recognition('ok', text) if text else Recognition('empty')
    except ParserError as error:
        return Recognition('failed', error_code=error.code)


def parse_image(source, settings, *, client: VisionClient | None = None):
    if source.format not in {'png', 'jpg'}:
        raise ParserError('unsupported_parser_format', '图片识别仅支持 PNG/JPG')
    media_type = 'image/png' if source.format == 'png' else 'image/jpeg'
    resource = 'images/original.' + source.format
    locator = {'kind': 'image', 'resource': resource}
    result = recognize_image(source.content, media_type, settings, client=client)
    segment = {'locator': locator, 'status': result.status}
    if result.error_code:
        segment['error_code'] = result.error_code
    diagnostics = [] if result.status != 'failed' else [{
        'code': 'recognition_failed', 'message': '图片文字识别失败，原图已保留；可使用原引擎重试',
        'severity': 'error', 'locator': locator, 'details': {'error_code': result.error_code},
    }]
    raw = json.dumps({'status': result.status, 'text': result.text, 'error_code': result.error_code},
                     ensure_ascii=False).encode('utf-8')
    return ParsedOutput(markdown=result.text, resources={resource: source.content},
        units=[{'text': result.text, 'locator': locator}] if result.status == 'ok' else [],
        segments=[segment], diagnostics=diagnostics,
        raw_artifact={'data': raw, 'extension': 'json', 'media_type': 'application/json'})
