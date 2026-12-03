"""Engine-independent extraction contract consumed before normalization and chunking."""
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.processing.normalization.source import SourceLocator


DiagnosticCode = Literal[
    'encoding_selected', 'encoding_fallback', 'encoding_failed',
    'formula_cache_missing', 'hidden_region', 'resource_missing',
    'resource_ambiguous', 'recognition_failed',
    'coverage_limited', 'conversion_applied', 'safety_content_omitted',
]
DIAGNOSTIC_CODES = (
    'encoding_selected', 'encoding_fallback', 'encoding_failed',
    'formula_cache_missing', 'hidden_region', 'resource_missing',
    'resource_ambiguous', 'recognition_failed',
    'coverage_limited', 'conversion_applied', 'safety_content_omitted',
)


class OutputModel(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)


class SourceUnit(OutputModel):
    text: str
    locator: SourceLocator
    source_id: str | None = None

    def alignment_unit(self):
        # Keep legacy PDF locations byte-compatible; API reads add the kind tag.
        locator = self.locator.model_dump(exclude_none=True)
        if self.locator.kind == 'page':
            locator.pop('kind')
        else:
            locator = {'locator': locator}
        if self.source_id is not None:
            locator['source_id'] = self.source_id
        return {'text': self.text, 'locator': locator}


class ParseSegment(OutputModel):
    locator: SourceLocator
    status: Literal['ok', 'failed', 'empty']
    error_code: str | None = None
    # MinerU's reported/unverified is coverage evidence, never an OCR verdict.
    provider_status: Literal['reported', 'unverified'] | None = None

    @model_validator(mode='after')
    def failure_reason(self):
        if self.status == 'failed' and not (self.error_code and self.error_code.strip()):
            raise ValueError('failed segments require an error_code')
        if self.status != 'failed' and self.error_code is not None:
            raise ValueError('only failed segments have an error_code')
        return self


class ParseDiagnostic(OutputModel):
    code: DiagnosticCode
    message: str = Field(min_length=1)
    severity: Literal['info', 'warning', 'error'] = 'warning'
    locator: SourceLocator | None = None
    # Encoding choice and provenance, formula cells, hidden columns, reference names.
    details: dict[str, str | int | bool] = Field(default_factory=dict)


class RawArtifact(OutputModel):
    data: bytes = Field(min_length=1)
    extension: str = Field(pattern=r'^[a-z0-9]+$')
    media_type: str = Field(min_length=1)

    @property
    def name(self):
        return '__raw_result.' + self.extension


class ParsedOutput(OutputModel):
    markdown: str
    resources: dict[str, bytes]
    units: list[SourceUnit]
    segments: list[ParseSegment] = Field(min_length=1)
    diagnostics: list[ParseDiagnostic]
    raw_artifact: RawArtifact
    # Auxiliary provider files remain immutable evidence, outside resource binding.
    artifacts: dict[str, bytes] = Field(default_factory=dict)
    markdown_name: str = 'full.md'
    warnings: list[str] = Field(default_factory=list)
    reported_pages: int | None = Field(default=None, ge=0)

    @field_validator('markdown_name')
    @classmethod
    def safe_markdown_name(cls, value):
        from app.processing.normalization.result import safe_name
        return safe_name(value)

    @model_validator(mode='after')
    def consistent_content(self):
        from app.processing.normalization.result import safe_name
        for name in self.resources.keys() | self.artifacts.keys():
            if safe_name(name) != name:
                raise ValueError('resource and artifact names must be canonical relative paths')
        if self.resources.keys() & self.artifacts.keys():
            raise ValueError('resources and auxiliary artifacts must have distinct names')
        keys = [segment.locator.model_dump_json(exclude_none=True) for segment in self.segments]
        if len(set(keys)) != len(keys):
            raise ValueError('segment locators must be unique')
        return self

    @property
    def outcome(self) -> Literal['succeeded', 'partially_succeeded', 'failed']:
        # Valid empty segments do not make a document with no usable body succeed.
        if not self.markdown.strip() or not any(s.status == 'ok' for s in self.segments):
            return 'failed'
        # Legacy unknown page coverage is retained, never advertised as a verified
        # full-document success. This does not turn missing layout into OCR failure.
        incomplete = any(s.status == 'failed' or s.provider_status == 'unverified' for s in self.segments)
        return 'partially_succeeded' if incomplete else 'succeeded'

    @property
    def files(self):
        return {**self.artifacts, **self.resources}

    def alignment_units(self):
        return [unit.alignment_unit() for unit in self.units]


def serialize_output(output):
    """Lossless internal replay envelope; bytes use base64, never UTF-8 guesses."""
    import base64
    import json
    value = output.model_dump(mode='python')
    value['resources'] = {k: base64.b64encode(v).decode('ascii') for k, v in output.resources.items()}
    value['artifacts'] = {k: base64.b64encode(v).decode('ascii') for k, v in output.artifacts.items()}
    value['raw_artifact']['data'] = base64.b64encode(output.raw_artifact.data).decode('ascii')
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':')).encode('utf-8')


def deserialize_output(data):
    import base64
    import json
    value = json.loads(data)
    for key in ('resources', 'artifacts'):
        value[key] = {k: base64.b64decode(v, validate=True) for k, v in value[key].items()}
    value['raw_artifact']['data'] = base64.b64decode(value['raw_artifact']['data'], validate=True)
    return ParsedOutput.model_validate(value)
