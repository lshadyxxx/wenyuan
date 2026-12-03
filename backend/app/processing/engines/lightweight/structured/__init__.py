"""F1 exports only; shared LightweightEngine registration belongs to F5."""
from .handlers import parse

FORMAT_HANDLERS = dict.fromkeys(('xml', 'yaml', 'log'), parse)


def availability(settings):
    try:
        import yaml  # noqa: F401
        import defusedxml.ElementTree  # noqa: F401
    except ImportError:
        return '结构文本解析依赖不可用，请安装固定版本的 PyYAML 和 defusedxml'
    return None
