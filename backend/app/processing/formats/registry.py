"""Single source of truth for format declarations and verified engine capabilities.

Engine modules call register_verified after their real-format acceptance tests pass.
Configuration readiness never substitutes for verification or a live service check.
"""
from dataclasses import dataclass
from pathlib import PurePath
from typing import Callable, Iterable, Literal

Format = Literal["pdf", "docx", "xlsx", "pptx", "txt", "csv", "json", "markdown", "html", "png", "jpg", 'xml', 'yaml', 'log', 'gif', 'bmp', 'tiff', 'webp', 'doc', 'xls', 'ppt', 'docm', 'xlsm', 'pptm', 'odt', 'ods', 'odp', 'rtf', 'epub', 'mhtml', 'xmind']
Engine = Literal["lightweight", "builtin", "markitdown", "mineru_cloud"]
ENGINE_IDS = ("lightweight", "builtin", "markitdown", "mineru_cloud")


@dataclass(frozen=True)
class FormatDefinition:
    format: Format
    extensions: tuple[str, ...]
    media_type: str
    default_engine: Engine
    engines: tuple[Engine, ...]


FORMATS = (
    FormatDefinition("pdf", (".pdf",), "application/pdf", "mineru_cloud", ("builtin", "markitdown", "mineru_cloud")),
    FormatDefinition("docx", (".docx",), "application/vnd.openxmlformats-officedocument.wordprocessingml.document", "builtin", ("builtin", "markitdown", "mineru_cloud")),
    FormatDefinition("xlsx", (".xlsx",), "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", "builtin", ("builtin", "markitdown")),
    FormatDefinition("pptx", (".pptx",), "application/vnd.openxmlformats-officedocument.presentationml.presentation", "markitdown", ("builtin", "markitdown", "mineru_cloud")),
    FormatDefinition("txt", (".txt",), "text/plain", "lightweight", ("lightweight",)),
    FormatDefinition("csv", (".csv",), "text/csv", "lightweight", ("lightweight", "markitdown")),
    FormatDefinition("json", (".json",), "application/json", "lightweight", ("lightweight",)),
    FormatDefinition("markdown", (".md", ".markdown"), "text/markdown", "lightweight", ("lightweight", "builtin", "markitdown")),
    FormatDefinition("html", (".html", ".htm"), "text/html", "builtin", ("builtin",)),
    FormatDefinition("png", (".png",), "image/png", "mineru_cloud", ("lightweight", "builtin", "mineru_cloud")),
    FormatDefinition("jpg", (".jpg", ".jpeg"), "image/jpeg", "mineru_cloud", ("lightweight", "builtin", "mineru_cloud")),
    FormatDefinition('xml', ('.xml',), 'application/xml', 'lightweight', ('lightweight',)),
    FormatDefinition('yaml', ('.yaml', '.yml'), 'application/yaml', 'lightweight', ('lightweight',)),
    FormatDefinition('log', ('.log',), 'text/plain', 'lightweight', ('lightweight',)),
    FormatDefinition('gif', ('.gif',), 'image/gif', 'builtin', ('builtin',)),
    FormatDefinition('bmp', ('.bmp',), 'image/bmp', 'builtin', ('builtin',)),
    FormatDefinition('tiff', ('.tiff',), 'image/tiff', 'builtin', ('builtin',)),
    FormatDefinition('webp', ('.webp',), 'image/webp', 'builtin', ('builtin',)),
    FormatDefinition('doc', ('.doc',), 'application/msword', 'builtin', ('builtin',)),
    FormatDefinition('xls', ('.xls',), 'application/vnd.ms-excel', 'builtin', ('builtin',)),
    FormatDefinition('ppt', ('.ppt',), 'application/vnd.ms-powerpoint', 'builtin', ('builtin',)),
    FormatDefinition('docm', ('.docm',), 'application/vnd.ms-word.document.macroEnabled.12', 'builtin', ('builtin',)),
    FormatDefinition('xlsm', ('.xlsm',), 'application/vnd.ms-excel.sheet.macroEnabled.12', 'builtin', ('builtin',)),
    FormatDefinition('pptm', ('.pptm',), 'application/vnd.ms-powerpoint.presentation.macroEnabled.12', 'builtin', ('builtin',)),
    FormatDefinition('odt', ('.odt',), 'application/vnd.oasis.opendocument.text', 'builtin', ('builtin',)),
    FormatDefinition('ods', ('.ods',), 'application/vnd.oasis.opendocument.spreadsheet', 'builtin', ('builtin',)),
    FormatDefinition('odp', ('.odp',), 'application/vnd.oasis.opendocument.presentation', 'builtin', ('builtin',)),
    FormatDefinition('rtf', ('.rtf',), 'application/rtf', 'builtin', ('builtin',)),
    FormatDefinition('epub', ('.epub',), 'application/epub+zip', 'builtin', ('builtin',)),
    FormatDefinition('mhtml', ('.mhtml',), 'multipart/related', 'builtin', ('builtin',)),
    FormatDefinition('xmind', ('.xmind',), 'application/x-xmind', 'builtin', ('builtin',)),
)
BY_FORMAT = {item.format: item for item in FORMATS}
BY_EXTENSION = {ext: item for item in FORMATS for ext in item.extensions}


@dataclass(frozen=True)
class Combination:
    declared: bool
    verified: bool
    available: bool
    reason: str | None


# Each engine owns its verified format set and local dependency/configuration check.
AvailabilityCheck = Callable[[object], str | None]
_verified: dict[str, frozenset[str]] = {}
_checks: dict[str, AvailabilityCheck | dict[str, AvailabilityCheck]] = {}
OptionsProvider = Callable[[str, object], dict]
_options: dict[str, OptionsProvider] = {}
_unverified_reasons: dict[tuple[str, str], str] = {}


def register_options(engine: Engine, provider: OptionsProvider):
    """Engine-owned format options; unrelated to verification and readiness."""
    if engine not in ENGINE_IDS:
        raise ValueError("Cannot register options for an unknown engine")
    _options[engine] = provider


def register_verified(engine: Engine, formats: Iterable[Format], *, availability: AvailabilityCheck | dict[str, AvailabilityCheck]):
    verified = frozenset(formats)
    if engine not in ENGINE_IDS or any(fmt not in BY_FORMAT or engine not in BY_FORMAT[fmt].engines for fmt in verified):
        raise ValueError("Cannot verify an undeclared format/engine combination")
    if isinstance(availability, dict) and set(availability) != verified:
        raise ValueError("Provide an availability check for every verified format")
    _verified[engine] = verified
    _checks[engine] = availability


def register_unverified_reason(engine: Engine, formats: Iterable[Format], *, reason: str):
    """Retain a declared, closed route with its actual acceptance blocker."""
    if not reason.strip() or engine not in ENGINE_IDS:
        raise ValueError('A declared engine and nonblank verification reason are required')
    for format in formats:
        if format not in BY_FORMAT or engine not in BY_FORMAT[format].engines:
            raise ValueError('Cannot describe an undeclared format/engine combination')
        _unverified_reasons[(format, engine)] = reason


def combination(format: str, engine: str, settings) -> Combination:
    # Engine packages own registration. Querying the registry must not depend
    # on an HTTP/worker entrypoint having imported them first. Imports are cached.
    from app.processing.engines import registry as _engine_registry
    definition = BY_FORMAT.get(format)
    if definition is None or engine not in definition.engines:
        return Combination(False, False, False, "未声明该格式与解析引擎组合")
    if format not in _verified.get(engine, ()):
        return Combination(True, False, False, _unverified_reasons.get((format, engine), "该格式与解析引擎组合尚未验证，暂未开放"))
    checks = _checks[engine]
    check = checks[format] if isinstance(checks, dict) else checks
    reason = check(settings)
    return Combination(True, True, reason is None, reason)


def format_for_filename(filename: str) -> FormatDefinition | None:
    return BY_EXTENSION.get(PurePath(filename).suffix.lower())


def format_capabilities(settings) -> list[dict]:
    result = []
    for item in FORMATS:
        engines = []
        for engine in item.engines:
            state = combination(item.format, engine, settings)
            value = {"engine": engine, "available": state.available, "reason": state.reason, "options": {}}
            if engine in _options:
                value["options"] = _options[engine](item.format, settings)
            engines.append(value)
        result.append({"format": item.format, "extensions": item.extensions,
                       "default_engine": item.default_engine, "engines": engines})
    return result


def engine_capabilities(settings) -> dict[str, dict]:
    result = {}
    for engine in ENGINE_IDS:
        states = [combination(item.format, engine, settings) for item in FORMATS if engine in item.engines]
        available = any(state.available for state in states)
        verified = any(state.verified for state in states)
        reason = None if available else next((state.reason for state in states if state.verified), states[0].reason)
        result[engine] = {"available": available, "verified": verified, "reason": reason}
    return result
