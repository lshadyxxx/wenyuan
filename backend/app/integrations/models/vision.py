"""Bounded OpenAI-compatible vision OCR; provider payloads never enter logs."""
import base64
import json
import re
import unicodedata
from urllib.parse import urlsplit

import httpx

from app.core.parsing_errors import ParserError


OCR_PROMPT = (
    'You are an OCR assistant. Transcribe only text that is visibly present in the image, '
    'preserving its original language.\n'
    'The image may be a screenshot, photograph, diagram, or document. For scattered labels, '
    'buttons, scores, and other UI text, output plain text in reading order, one item per line. '
    'Do not force this content into a table.\n'
    'Use Markdown tables only when the image contains a real table with readable cells. Never '
    'output empty table cells, invented layout, repeated filler, or descriptions of the image.\n'
    'Preserve readable numbers and symbols. Do not guess unreadable text. Stop after all visible '
    'text has been transcribed; repeat text only when it visibly appears more than once.\n'
    'Output only the extracted text, without explanations, HTML tags, or code fences. If no text '
    'is recognizable, reply only: No text content.'
)


def availability(settings):
    missing = [name for name in ('vision_model_base_url', 'vision_model_name', 'vision_model_api_key')
               if not getattr(settings, name, '').strip()]
    return '视觉模型缺少配置：' + '、'.join(missing) if missing else None


def _invalid_output():
    raise ParserError('vision_invalid_output', '视觉模型返回无效识别结果', True)


def _repetitive(text):
    """Source OCR guard: reject decoding loops covering >=80% of the response."""
    text = ' '.join(text.split())
    if len(text) < 512:
        return False
    coverage = [0] * (len(text) + 1)
    for period in range(1, min(64, len(text) // 32) + 1):
        matched = 0
        for i in range(period, len(text) + 1):
            if i < len(text) and text[i] == text[i - period]:
                matched += 1
                continue
            span = matched + period
            if span >= max(512, period * 32):
                coverage[i - span] += 1
                coverage[i] -= 1
            matched = 0
    active = repeated = 0
    for delta in coverage[:-1]:
        active += delta
        repeated += active > 0
    return repeated * 5 >= len(text) * 4


def validate_ocr_text(raw, max_codepoints):
    if not isinstance(raw, str) or len(raw) > max_codepoints:
        _invalid_output()
    text = raw.replace('\r\n', '\n').replace('\r', '\n').strip()
    fence = re.fullmatch(r'```(?:markdown|text)?\s*\n(.*?)\n\s*```', text, re.S | re.I)
    if fence:
        text = fence[1].strip()
    # Only explicit no-text replies count as empty; blank/refusal is a failure.
    if text.casefold().rstrip('.。!！?？') in {
        'no text content', 'no text', '无文字内容', '图片中没有文字', '图片中没有可识别的文字',
    }:
        return ''
    if (text.casefold().rstrip('.。!！?？') in {'无法识别', 'i cannot read the image', 'i cannot process images'}
            or not text or '\ufffd' in text or any(unicodedata.category(c) in {'Cc', 'Cs'} and c not in '\n\t' for c in text)
            or re.search(r'</?[a-zA-Z][^>]*>|```', text)
            or not any(unicodedata.category(c)[0] in {'L', 'N', 'S'} and c not in '|~`' for c in text)
            or _repetitive(text)):
        _invalid_output()
    return text


class VisionClient:
    def __init__(self, settings):
        # Configuration only: instances cross the local parser pickle boundary.
        self.settings = settings

    def transcribe(self, content, media_type):
        if availability(self.settings):
            raise ParserError('vision_not_configured', '请在服务端配置视觉模型地址、名称和密钥后重试')
        base = self.settings.vision_model_base_url.strip().rstrip('/')
        try:
            parts = urlsplit(base)
            if parts.scheme not in {'https', 'http'} or not parts.hostname or parts.username or parts.password or parts.query or parts.fragment:
                raise ValueError
            parts.port
        except ValueError:
            raise ParserError('vision_not_configured', '视觉模型地址无效，请检查服务端配置') from None
        if media_type not in {'image/png', 'image/jpeg'} or not content:
            _invalid_output()
        payload = {
            'model': self.settings.vision_model_name.strip(), 'stream': False,
            'temperature': 0, 'max_tokens': 8192,
            'messages': [
                {'role': 'system', 'content': OCR_PROMPT},
                {'role': 'user', 'content': [{'type': 'image_url', 'image_url': {
                    'url': 'data:' + media_type + ';base64,' + base64.b64encode(content).decode('ascii')}}]},
            ],
        }
        limit = min(self.settings.parser_max_text_codepoints * 12 + 65536,
                    self.settings.parser_max_zip_bytes)
        try:
            with httpx.Client(timeout=min(self.settings.parser_local_timeout_seconds, 60),
                              follow_redirects=False) as http, http.stream('POST', base + '/chat/completions',
                    headers={'Authorization': 'Bearer ' + self.settings.vision_model_api_key.strip()},
                    json=payload) as response:
                if response.status_code in {401, 403}:
                    raise ParserError('vision_authentication_failed', '视觉模型鉴权失败，请检查服务端密钥')
                if response.status_code == 429:
                    raise ParserError('vision_rate_limited', '视觉模型请求受限，请稍后重试', True)
                if response.status_code == 408:
                    raise ParserError('vision_timeout', '视觉模型识别超时，可使用原引擎重试', True)
                if response.status_code != 200:
                    raise ParserError('vision_unavailable', '视觉模型服务不可用，请检查服务端配置或稍后重试',
                                      response.status_code >= 500)
                raw = bytearray()
                for chunk in response.iter_bytes(chunk_size=65536):
                    raw.extend(chunk)
                    if len(raw) > limit:
                        _invalid_output()
            body = json.loads(raw)
            choices = body['choices']
            if not isinstance(choices, list) or len(choices) != 1 or choices[0]['finish_reason'] != 'stop':
                _invalid_output()
            message = choices[0]['message']
            if message.get('refusal') or message.get('tool_calls'):
                _invalid_output()
            return validate_ocr_text(message['content'], self.settings.parser_max_text_codepoints)
        except ParserError:
            raise
        except httpx.TimeoutException:
            raise ParserError('vision_timeout', '视觉模型识别超时，可使用原引擎重试', True) from None
        except httpx.HTTPError:
            raise ParserError('vision_unavailable', '视觉模型连接失败，可使用原引擎重试', True) from None
        except (ValueError, TypeError, KeyError, IndexError, AttributeError, UnicodeError):
            _invalid_output()
