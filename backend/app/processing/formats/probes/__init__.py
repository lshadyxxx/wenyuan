"""Upload probes are selected by canonical format, never by client media type."""
from typing import BinaryIO

from app.core.errors import ApiError
from ..registry import format_for_filename
from .types import ValidatedFile
from .pdf import validate_pdf
from .docx import validate_docx
from .xlsx import validate_xlsx
from .pptx import validate_pptx
from .png import validate_png
from .jpg import validate_jpg
from .txt import validate_txt
from .markdown import validate_markdown
from .csv import validate_csv
from .json import validate_json
from .html import validate_html
from .structured_text import validate_xml, validate_yaml, validate_log
from .archives import validate_epub, validate_mhtml, validate_xmind
from .extended_images import validate_gif, validate_bmp, validate_tiff, validate_webp
from .extended_office import (validate_doc, validate_xls, validate_ppt, validate_docm,
    validate_xlsm, validate_pptm, validate_odt, validate_ods, validate_odp, validate_rtf)


def upload_format(filename: str | None):
    name = (filename or "").strip()
    if not name or len(name) > 255 or any(ord(char) < 32 for char in name) or any(char in name for char in ("/", chr(92))):
        raise ApiError(422, "invalid_pdf_filename", "文件名不允许路径或控制字符，且不得超过 255 字符")
    definition = format_for_filename(name)
    if definition is None:
        raise ApiError(422, "unsupported_format", "该文件格式暂未开放", {"filename": name})
    return definition


def validate_file(stream: BinaryIO, filename: str | None, max_bytes: int, timeout: float) -> ValidatedFile:
    definition = upload_format(filename)
    probe = PROBES.get(definition.format)
    if probe is None:
        raise ApiError(422, "format_not_open", "该文件格式暂未开放", {"format": definition.format, "filename": filename})
    return probe(stream, filename, max_bytes, timeout)


PROBES = {
    "pdf": validate_pdf,
    "docx": validate_docx,
    "xlsx": validate_xlsx,
    "pptx": validate_pptx,
    "png": validate_png,
    "jpg": validate_jpg,
    "txt": validate_txt,
    "markdown": validate_markdown,
    "csv": validate_csv,
    "json": validate_json,
    "html": validate_html,
    "xml": validate_xml, "yaml": validate_yaml, "log": validate_log,
    "epub": validate_epub, "mhtml": validate_mhtml, "xmind": validate_xmind,
    "gif": validate_gif, "bmp": validate_bmp, "tiff": validate_tiff, "webp": validate_webp,
    "doc": validate_doc, "xls": validate_xls, "ppt": validate_ppt,
    "docm": validate_docm, "xlsm": validate_xlsm, "pptm": validate_pptm,
    "odt": validate_odt, "ods": validate_ods, "odp": validate_odp, "rtf": validate_rtf,
}
