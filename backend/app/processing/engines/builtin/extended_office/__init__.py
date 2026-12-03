"""Extended Office exports. F5 owns registration in the shared dispatch tables."""
import importlib

from app.core.parsing_errors import ParserError


def availability(format, settings):
    if format not in FORMAT_HANDLERS:
        return '扩展 Office handler 不支持该格式'
    try:
        importlib.import_module('defusedxml')
        if format in {'xls', 'doc', 'ppt'}:
            xlrd = importlib.import_module('xlrd')
            if xlrd.__version__ != '2.0.2':
                return 'XLS/CFB 结构读取需要固定 xlrd 2.0.2'
        if format == 'xlsm':
            importlib.import_module('openpyxl')
    except (ImportError, OSError):
        return '扩展 Office 依赖缺失，请安装项目固定依赖（XLS/CFB: xlrd 2.0.2）'
    if format in {'doc', 'ppt', 'rtf'}:
        from .conversion import runtime_reason
        return runtime_reason(settings)
    return None


def parse(source, settings):
    handler = FORMAT_HANDLERS.get(source.format)
    if handler is None:
        raise ParserError('unsupported_parser_format', '扩展 Office 不支持该格式')
    return handler(source, settings)


def parse_legacy_excel(source, settings):
    from .xls import parse
    return parse(source, settings)


def parse_legacy(source, settings):
    from .conversion import parse
    return parse(source, settings)


def parse_macro(source, settings):
    from .ooxml import parse
    return parse(source, settings)


def parse_odf(source, settings):
    from .odf import parse
    return parse(source, settings)


FORMAT_HANDLERS = {
    'doc': parse_legacy, 'xls': parse_legacy_excel, 'ppt': parse_legacy,
    'docm': parse_macro, 'xlsm': parse_macro, 'pptm': parse_macro,
    'odt': parse_odf, 'ods': parse_odf, 'odp': parse_odf, 'rtf': parse_legacy,
}

__all__ = ['FORMAT_HANDLERS', 'parse', 'availability']
