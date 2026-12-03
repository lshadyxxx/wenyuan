"""MinerU cloud transport. No task loops or implicit submission retries."""
from app.core.parsing_errors import ParserError
import ipaddress
import json
import logging
import socket
import time
from pathlib import PurePath
from urllib.parse import quote, urlsplit

import urllib3

# Compatibility exports; the engine error table is now the shared authority.
from app.processing.engines.errors import MINERU_ERROR_CODES as ERROR_CODES, mineru_error_message as public_error_message
from app.processing.engines.mineru import valid_upload_link

logger = logging.getLogger(__name__)


def configured(settings):
    return bool(settings.mineru_base_url.strip() and settings.mineru_api_key.strip())


class MinerUClient:
    def __init__(self, settings):
        self.settings = settings
        self.base = settings.mineru_base_url.rstrip('/')

    def _request(self, method, url, *, body=None, authenticated=False, limit=1048576, media_type=None):
        parts = urlsplit(url)
        if parts.scheme not in {'https', 'http'} or not parts.hostname or parts.username or parts.password or parts.fragment:
            raise ParserError('invalid_provider_url', '解析服务返回了无效地址')
        if parts.scheme != 'https' and not self.settings.parser_allow_private_urls:
            raise ParserError('insecure_provider_url', '解析服务地址必须使用 HTTPS')
        try:
            port = parts.port or (443 if parts.scheme == 'https' else 80)
            # Retry only DNS preflight; never replay a provider POST or PUT.
            for resolution_attempt in range(3):
                try:
                    addresses = socket.getaddrinfo(parts.hostname, port, type=socket.SOCK_STREAM)
                    break
                except socket.gaierror:
                    if resolution_attempt == 2:
                        raise
                    time.sleep(0.2 * (resolution_attempt + 1))
            ips = list(dict.fromkeys(item[4][0] for item in addresses))
            if not ips or (not self.settings.parser_allow_private_urls and any(not ipaddress.ip_address(ip).is_global for ip in ips)):
                raise ParserError('unsafe_provider_url', '解析服务地址未通过网络安全检查')
            # Pin the checked address; TLS still verifies the original hostname.
            timeout = urllib3.Timeout(connect=self.settings.mineru_connect_seconds, read=self.settings.mineru_request_seconds, total=self.settings.mineru_request_seconds)
            options = dict(port=port, timeout=timeout, retries=False, maxsize=1, block=True)
            pool = (urllib3.HTTPSConnectionPool(ips[0], assert_hostname=parts.hostname, server_hostname=parts.hostname, **options)
                    if parts.scheme == 'https' else urllib3.HTTPConnectionPool(ips[0], **options))
            host = parts.hostname if port in {80,443} else f'{parts.hostname}:{port}'
            headers = {'Host': host}
            if media_type is not None:
                headers['Content-Type'] = media_type
            if authenticated:
                headers['Authorization'] = 'Bearer ' + self.settings.mineru_api_key.strip()
                headers['Content-Type'] = 'application/json'
            response = None
            started = time.monotonic()
            try:
                response = pool.urlopen(method, parts.path + ('?' + parts.query if parts.query else ''), body=body,
                    headers=headers, preload_content=False, redirect=False, retries=False, pool_timeout=self.settings.mineru_connect_seconds)
                if response.status >= 300:
                    raise ParserError('provider_http_error', f'解析服务请求失败（HTTP {response.status}）', response.status in {408,429} or response.status >= 500)
                result = bytearray()
                while True:
                    chunk = response.read(min(65536, limit + 1 - len(result)))
                    if not chunk:
                        return bytes(result)
                    result.extend(chunk)
                    if len(result) > limit:
                        raise ParserError('provider_response_too_large', '解析服务返回内容超过接收上限')
                    if time.monotonic() - started > self.settings.mineru_request_seconds:
                        raise ParserError('provider_timeout', '解析服务请求超时', True)
            finally:
                if response is not None:
                    response.close()
                    response.release_conn()
                pool.close()
        except ParserError:
            raise
        except Exception as error:
            code = 'provider_dns_error' if isinstance(error, socket.gaierror) else 'provider_unavailable'
            if isinstance(error, (TimeoutError, urllib3.exceptions.TimeoutError)):
                code = 'provider_timeout'
            if isinstance(error, urllib3.exceptions.SSLError):
                code = 'provider_tls_error'
            # Never log exception text: it may contain signed URLs or credentials.
            logger.warning('MinerU transport failed code=%s method=%s error_type=%s', code, method, type(error).__name__)
            raise ParserError(code, public_error_message(code), code != 'provider_tls_error') from None

    def _json(self, method, path, payload=None):
        raw = self._request(method, self.base + path, body=json.dumps(payload).encode() if payload is not None else None, authenticated=True)
        try:
            result = json.loads(raw)
            if not isinstance(result, dict) or result.get('code') != 0 or not isinstance(result.get('data'), dict):
                raise ValueError
            return result['data']
        except (ValueError, TypeError):
            raise ParserError('provider_invalid_response', '解析服务返回错误或不完整的响应') from None

    def create(self, attempt_id, filename, mode):
        if mode not in {'vlm', 'pipeline'} or PurePath(filename).suffix.lower() not in {'.pdf', '.png', '.jpg', '.jpeg', '.docx', '.pptx'}:
            raise ParserError('unsupported_parser_format', '此解析路径仅接受 PDF、PNG/JPG、DOCX/PPTX 与已支持模式')
        data = self._json('POST', '/file-urls/batch', {
            'files': [{'name':filename, 'data_id':str(attempt_id)}], 'model_version':mode,
            'is_ocr':True, 'enable_formula':True, 'enable_table':True, 'language':'ch'})
        batch, urls = data.get('batch_id'), data.get('file_urls')
        if not isinstance(batch,str) or not 1 <= len(batch) <= 128 or not isinstance(urls,list) or len(urls) != 1 or not isinstance(urls[0],str):
            raise ParserError('provider_invalid_response', '解析服务未返回有效任务与上传地址')
        return batch, urls[0]

    def upload(self, url, content, *, media_type=None):
        # Signed upload URLs may sign an empty Content-Type. Do not infer a MIME
        # header from the extension; use only one explicitly required by provider.
        options = {'media_type': media_type} if media_type is not None else {}
        self._request('PUT', url, body=content, limit=1048576, **options)

    def poll(self, batch_id, attempt_id, filename):
        data = self._json('GET', '/extract-results/batch/' + quote(batch_id,safe=''))
        items = data.get('extract_result', [])
        if isinstance(items,dict):
            items = [items]
        if not isinstance(items,list):
            raise ParserError('provider_invalid_response', '解析任务状态结构无效')
        if not items:
            return {'state':'pending'}
        matching = [item for item in items if isinstance(item,dict) and (
            item.get('data_id') == str(attempt_id) or (not item.get('data_id') and item.get('file_name') == filename))]
        if len(matching) != 1:
            raise ParserError('provider_document_mismatch', '解析结果与当前原文件关联不一致')
        item = matching[0]
        if item.get('state') not in {'pending','waiting-file','running','converting','done','failed'}:
            raise ParserError('provider_invalid_response', '解析服务返回未知处理状态')
        return item

    def download(self, url):
        return self._request('GET',url,limit=self.settings.parser_max_zip_bytes)
