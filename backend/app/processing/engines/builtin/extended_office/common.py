"""Shared evidence builder for F3, preserving original identity and seven locators."""
import hashlib
import json

from app.core.parsing_errors import ParserError
from app.processing.formats.probes._checks import ProbeRejected
from app.processing.formats.probes.extended_office import inspect_package, compound_streams, inspect_rtf
from app.processing.normalization.output import ParsedOutput, ParseDiagnostic, RawArtifact
from app.processing.normalization.source_manifest import (
    build_source_manifest, serialize_source_manifest, verify_source_manifest,
)

VERSION = 'extended-office-v1'
MEDIA = {
    'doc': 'application/msword', 'xls': 'application/vnd.ms-excel',
    'ppt': 'application/vnd.ms-powerpoint', 'rtf': 'application/rtf',
    'docm': 'application/vnd.ms-word.document.macroenabled.12',
    'xlsm': 'application/vnd.ms-excel.sheet.macroenabled.12',
    'pptm': 'application/vnd.ms-powerpoint.presentation.macroenabled.12',
    'docx': 'application/vnd.openxmlformats-officedocument.wordprocessingml.document',
    'xlsx': 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
    'pptx': 'application/vnd.openxmlformats-officedocument.presentationml.presentation',
    **{k: 'application/vnd.oasis.opendocument.' + v for k, v in
       [('odt', 'text'), ('ods', 'spreadsheet'), ('odp', 'presentation')]},
}

RAW_MEDIA = {**MEDIA, **{k: MEDIA[k].replace('macroenabled', 'macroEnabled') for k in ('docm', 'xlsm', 'pptm')}}


def limits(settings):
    return {'max_archive_entries': settings.parser_max_archive_files,
            'max_expanded_bytes': settings.parser_max_expanded_bytes}


def checked(source, settings):
    if not source.content or len(source.content) > settings.parser_max_zip_bytes:
        raise ParserError('archive_budget_exceeded', 'Office 原件为空或超过读取预算')
    try:
        if source.format in {'odt', 'ods', 'odp', 'docm', 'xlsm', 'pptm'}:
            return inspect_package(source.content, limits(settings), source.format)
        if source.format == 'rtf':
            inspect_rtf(source.content, limits(settings))
            return None
        return compound_streams(source.content, source.format)
    except ProbeRejected as error:
        raise ParserError('archive_budget_exceeded' if error.code == 'archive_limits_exceeded' else
                          'invalid_layout', 'Office 原件校验未通过：' + error.code) from error


def finding(code, message, locator=None, **details):
    return ParseDiagnostic(code=code, message=message, locator=locator, details=details)


class Builder:
    def __init__(self, source, settings):
        self.source, self.settings = source, settings
        self.units, self.segments, self.diagnostics, self.parts = [], [], [], []
        self.total = 0

    def add(self, text, locator, error=None):
        self.total += len(text)
        if self.total > self.settings.parser_max_text_codepoints:
            raise ParserError('archive_budget_exceeded', 'Office 正文超出读取预算')
        if text.strip():
            self.units.append({'text': text, 'locator': locator})
            self.parts.append(text)
        self.segments.append({'locator': locator, 'status': 'failed' if error else 'ok' if text.strip() else 'empty',
                              **({'error_code': error} if error else {})})

    def output(self):
        if not self.segments:
            kind = self.source.format
            loc = ({'kind': 'sheet_row', 'sheet': '', 'row': 1} if kind in {'xls', 'ods'} else
                   {'kind': 'slide', 'slide': 1, 'part': 'visible'} if kind == 'odp' else
                   {'kind': 'block', 'block_index': 0, 'block_kind': 'paragraph'})
            self.add('', loc)
        return ParsedOutput(markdown='\n\n'.join(self.parts), resources={}, units=self.units,
            segments=self.segments, diagnostics=self.diagnostics, raw_artifact=RawArtifact(
                data=self.source.content, extension=self.source.format, media_type=RAW_MEDIA[self.source.format]))


def finish(output, source, settings, *, derived=None, adapter=VERSION, label=None, metadata=None):
    """Fix all unit AND failed/empty segment mappings before bytes leave extraction."""
    derived = dict(derived or {})
    locators, seen = [], set()
    for item in [*output.units, *output.segments]:
        loc = item.locator.model_dump(exclude_none=True)
        key = json.dumps(loc, sort_keys=True, ensure_ascii=False)
        if key not in seen:
            locators.append(loc)
            seen.add(key)
    if not derived:
        # SourceManifest v1 intentionally has no native Office member mapping.
        # This is an adapter structural representation, never an original page.
        data = json.dumps({'adapter': VERSION, 'format': source.format, 'locators': locators,
                           'units': [u.model_dump(exclude_none=True) for u in output.units]},
                          ensure_ascii=False, sort_keys=True, separators=(',', ':')).encode()
        name = 'derived/' + hashlib.sha256(data).hexdigest() + '.json'
        derived[name] = ('application/json', data)
        label = '原件 native 提取的派生结构表示；仅结构定位，未验证原件版面精确高亮'
    name = next(iter(derived))
    label = label or '派生 Office 读取副本结构定位；原件精确位置与版面未验证'
    entries = [{'locator': loc, 'target': {'kind': 'derived_position', 'artifact': name,
                 'position': loc, 'label': label}} for loc in locators]
    manifest = build_source_manifest(original_filename=source.filename,
        original_media_type=MEDIA[source.format], original_data=source.content,
        adapter_name='extended-office', adapter_version=adapter, entries=entries, derived=derived)
    verify_source_manifest(manifest, original_data=source.content,
        derived_data={k: v[1] for k, v in derived.items()}, locators=locators)
    artifacts = {**output.artifacts, **{k: v[1] for k, v in derived.items()},
                 'source-manifest.json': serialize_source_manifest(manifest)}
    if metadata is not None:
        artifacts['office-adapter.json'] = json.dumps(metadata, ensure_ascii=False, sort_keys=True).encode()
    if len(artifacts) + len(output.resources) > settings.parser_max_archive_files or sum(map(len, artifacts.values())) + sum(map(len, output.resources.values())) > settings.parser_max_expanded_bytes:
        raise ParserError('archive_budget_exceeded', 'Office 派生产物超过预算')
    units = [u.model_copy(update={'source_id': 'derived:' + manifest.derived[0].sha256 + ':' +
             hashlib.sha256(u.locator.model_dump_json(exclude_none=True).encode()).hexdigest()}) for u in output.units]
    return ParsedOutput(**{**output.model_dump(), 'units': units, 'artifacts': artifacts,
        'raw_artifact': RawArtifact(data=source.content, extension=source.format, media_type=RAW_MEDIA[source.format])})
