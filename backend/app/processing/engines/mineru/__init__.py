"""MinerU remote transport and ZIP-to-ParsedOutput adapter."""
from datetime import UTC, datetime, timedelta
from urllib.parse import parse_qs, urlsplit
from app.processing.normalization.result import mineru_zip_to_output
from .. import ParserInput, RemoteParserEngine
from app.processing.formats.registry import register_options, register_verified, register_unverified_reason
from app.processing.formats.mineru import availability
from .output import non_pdf_zip_to_output

# Keep historical Office adapters available for frozen raw/envelope replay.
# New Office submissions remain closed until real source coverage passes Q28.
FORMAT_HANDLERS = {'pdf': mineru_zip_to_output,
                   **{format: non_pdf_zip_to_output for format in ('png', 'jpg', 'docx', 'pptx')}}


def valid_upload_link(url):
    """Only known, still-valid signed links may be used for an explicit recovery."""
    try:
        query = parse_qs(urlsplit(url).query)
        if 'Expires' in query:
            expiry = datetime.fromtimestamp(int(query['Expires'][0]), UTC)
        else:
            expiry = datetime.strptime(query['x-oss-date'][0], '%Y%m%dT%H%M%SZ').replace(tzinfo=UTC)
            expiry += timedelta(seconds=int(query['x-oss-expires'][0]))
        return expiry > datetime.now(UTC)
    except (KeyError, ValueError, TypeError, OverflowError, OSError):
        return False


class MinerUEngine(RemoteParserEngine):
    name = 'mineru_cloud'
    adapter_version = 'mineru-cloud-v2'

    def __init__(self, settings, *, client=None, vision_client=None):
        super().__init__(settings)
        self.client = client
        self.vision_client = vision_client

    def supports(self, format):
        return format in FORMAT_HANDLERS

    def check_available(self):
        return None if (self.settings.mineru_base_url.strip() and self.settings.mineru_api_key.strip()) else '请在服务端配置 MinerU 地址和密钥后重试'

    def create(self, attempt_id, filename, mode):
        return self.client.create(attempt_id, filename, mode)

    def upload(self, url, content):
        return self.client.upload(url, content)

    def poll(self, batch_id, attempt_id, filename):
        return self.client.poll(batch_id, attempt_id, filename)

    def download(self, url):
        return self.client.download(url)

    def to_output(self, data: bytes, source: ParserInput):
        if source.format == 'pdf':
            return mineru_zip_to_output(data, source.page_count, self.settings)
        return non_pdf_zip_to_output(data, source.page_count, self.settings, source=source, vision_client=self.vision_client)

    def valid_upload_link(self, url):
        return valid_upload_link(url)


# Both modes completed real-provider probes for precisely these formats.
FORMAT_MODES = {format: ('vlm', 'pipeline') for format in FORMAT_HANDLERS}


def format_options(format, settings):
    modes = FORMAT_MODES.get(format, ())
    if not modes:
        return {}
    default = settings.mineru_default_mode
    return {'mineru_mode': {'values': list(modes), 'default': default if default in modes else modes[0]}}


register_options('mineru_cloud', format_options)

# Real F6 coverage passes for PDF and both canonical image formats only.
register_verified('mineru_cloud', ('pdf', 'png', 'jpg'), availability=availability)
register_unverified_reason('mineru_cloud', ('docx', 'pptx'),
    reason='MinerU Office 来源覆盖验收未通过，暂未开放；请使用该格式的其他可用引擎。')
