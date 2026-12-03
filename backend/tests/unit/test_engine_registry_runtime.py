from io import BytesIO

import pytest
from pydantic import ValidationError

from app.core.config import Settings
from app.core.parsing_errors import ParserError
from app.processing.engines import ParserInput
from app.processing.engines.registry import ENGINES, get_engine, parser_route
from app.processing.engines.errors import ERROR_CODES, public_error_message
from app.processing.formats import FORMATS


def test_four_engines_are_registered_and_empty_packages_support_no_formats():
    settings = Settings(_env_file=None)
    assert set(ENGINES) == {'lightweight', 'builtin', 'markitdown', 'mineru_cloud'}
    for name in ('builtin',):
        engine = get_engine(name, settings)
        assert engine.name == name and engine.kind == 'local'
        assert (engine.check_available() is None) == (name == 'builtin')
        implemented = {
            'lightweight': {'png', 'jpg'},
            'builtin': {'pdf', 'docx', 'html', 'markdown', 'png', 'jpg', 'xlsx', 'epub', 'mhtml', 'xmind', 'gif', 'bmp', 'tiff', 'webp', 'doc', 'xls', 'ppt', 'docm', 'xlsm', 'pptm', 'odt', 'ods', 'odp', 'rtf'},
            'markitdown': set(),
        }
        assert all(not engine.supports(item.format) for item in FORMATS
                   if item.format not in implemented[name])
        with pytest.raises(ParserError) as caught:
            engine.parse(ParserInput(b'text', 'a.txt', 'txt', None))
        assert caught.value.code == 'unsupported_parser_format'
    mineru = get_engine('mineru_cloud', settings)
    assert mineru.kind == 'remote' and mineru.supports('pdf')
    assert all(mineru.supports(format) for format in ('docx', 'pptx', 'png', 'jpg'))


def test_adding_format_handler_in_own_package_needs_no_registry_changes(monkeypatch):
    from app.processing.engines.lightweight import FORMAT_HANDLERS
    from app.processing.normalization.output import ParsedOutput
    output = ParsedOutput(markdown='正文', resources={}, units=[], diagnostics=[],
        segments=[{'locator': {'kind': 'line', 'line_start': 1, 'line_end': 1}, 'status': 'ok'}],
        raw_artifact={'data': b'raw', 'extension': 'txt', 'media_type': 'text/plain'})
    monkeypatch.setitem(FORMAT_HANDLERS, 'txt', lambda source, settings: output)
    engine = get_engine('lightweight', Settings(_env_file=None))
    assert engine.supports('txt') and engine.check_available() is None
    assert engine.parse(ParserInput(b'raw', 'a.txt', 'txt', None)) is output


def test_only_historical_pdf_snapshots_can_default_to_mineru():
    assert parser_route({'mineru_mode': 'pipeline'}, 'pdf')['engine'] == 'mineru_cloud'
    with pytest.raises(ParserError):
        parser_route({}, 'txt')
    with pytest.raises(ParserError):
        get_engine('missing', Settings(_env_file=None))
    route = {'format': 'pdf', 'engine': 'builtin', 'options': {}}
    assert parser_route({'parsers': {'pdf': route}}, 'pdf') == route


def test_parser_errors_include_local_codes_without_losing_mineru_errors():
    from app.integrations.mineru import ERROR_CODES as mineru
    assert mineru <= ERROR_CODES
    assert 'parser_local_timeout' in ERROR_CODES
    assert '本地解析' in public_error_message('parser_local_timeout')
    assert 'MinerU' not in public_error_message('parser_not_configured')


@pytest.mark.parametrize('value', [0, -1, 301])
def test_local_timeout_config_is_bounded(value):
    with pytest.raises(ValidationError):
        Settings(_env_file=None, parser_local_timeout_seconds=value)
