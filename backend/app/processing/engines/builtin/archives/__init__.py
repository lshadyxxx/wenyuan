"""Standalone F4 exports. F5 owns shared registration and verification flags."""
from app.core.parsing_errors import ParserError
from app.processing.engines import ParserInput
from app.processing.normalization.output import ParsedOutput

from .safety import ArchiveEncrypted, ArchiveInvalid, ArchiveLimit, ArchiveMismatch, Bounds, read_zip

FORMAT_NAMES = ('epub', 'mhtml', 'xmind')


def parse_bounded(source, bounds):
    from .containers import epub, mhtml
    from .html import extract_html
    from .output import Output
    from .xmind import extract_xmind, xmind
    if source.format not in FORMAT_NAMES:
        raise ArchiveMismatch('unsupported archive format')
    if source.format == 'mhtml':
        container = mhtml(source.content, bounds)
    else:
        files = read_zip(source.content, bounds)
        container = epub(files, bounds) if source.format == 'epub' else xmind(files, bounds)
    output = Output(source, container, bounds)
    if source.format == 'xmind':
        extract_xmind(output)
    else:
        for member in container.bodies:
            extract_html(output, member)
    return output.finish()


def parse(source: ParserInput, settings) -> ParsedOutput:
    try:
        return parse_bounded(source, Bounds.settings(settings))
    except ArchiveLimit as error:
        raise ParserError('archive_budget_exceeded', '归档输入、展开、结构或时间超过安全上限') from error
    except ArchiveEncrypted as error:
        raise ParserError('encrypted_file', '不支持加密归档，请解密后重新上传') from error
    except ArchiveMismatch as error:
        raise ParserError('file_type_mismatch', '实际容器内容与格式不符') from error
    except (ArchiveInvalid, ValueError, TypeError, RecursionError) as error:
        raise ParserError('invalid_archive', '归档损坏、不安全或内部版本不受支持') from error


def availability(settings):
    try:
        import bs4  # noqa: F401
        import defusedxml.ElementTree  # noqa: F401
        import PIL.Image  # noqa: F401
    except ImportError:
        return '归档解析需要现有 beautifulsoup4、defusedxml 和 Pillow 依赖'
    return None


FORMAT_HANDLERS = dict.fromkeys(FORMAT_NAMES, parse)

__all__ = ['FORMAT_HANDLERS', 'parse', 'availability']
