"""Fixed engine identities, with format dispatch owned by each package."""
from app.core.parsing_errors import ParserError
from .builtin import BuiltinEngine
from .lightweight import LightweightEngine
from .markitdown import MarkItDownEngine
from .mineru import MinerUEngine

ENGINES = {engine.name: engine for engine in (LightweightEngine, BuiltinEngine, MarkItDownEngine, MinerUEngine)}


def get_engine(name, settings, *, client=None, vision_client=None):
    factory = ENGINES.get(name)
    if factory is None:
        raise ParserError('unsupported_parser_engine', '所选解析引擎未接入')
    if name == 'mineru_cloud':
        return factory(settings, client=client, vision_client=vision_client)
    if name in {'lightweight', 'builtin'} and vision_client is not None:
        return factory(settings, vision_client=vision_client)
    return factory(settings)


def parser_route(snapshot, format):
    """Only historical PDF snapshots may omit an explicit engine."""
    route = snapshot.get('parser') or snapshot.get('parsers', {}).get(format)
    if route is None and format == 'pdf':
        return {'format': 'pdf', 'engine': 'mineru_cloud',
                'options': {'mineru_mode': snapshot.get('mineru_mode')}}
    if not isinstance(route, dict) or route.get('format') != format or not route.get('engine'):
        raise ParserError('unsupported_parser_engine', '有效配置中缺少该文档的解析路由')
    return route
