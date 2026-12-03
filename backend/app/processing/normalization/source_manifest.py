"""Versioned provenance stored as immutable ParsedOutput.artifacts bytes.

Locators keep the existing seven-kind vocabulary. Page numbers on a TIFF are
original image pages, archive members are bounded logical paths, and converted
Office positions explicitly identify a derived file rather than an original page.
This module performs no filesystem, archive extraction, network or parser I/O.
"""
from collections.abc import Iterable, Mapping
import hashlib
import json
import re
from typing import Annotated, Any, Literal, get_args
import unicodedata

from pydantic import BaseModel, ConfigDict, Field, create_model, field_validator, model_validator

from app.processing.normalization.source import LOCATOR_ADAPTER, SourceLocator

__all__ = [
    'SOURCE_MANIFEST_NAME', 'SourceArtifact', 'SourceAdapter', 'OriginalPage',
    'ArchiveMember', 'DerivedPosition', 'ManifestEntry', 'SourceManifest',
    'build_source_manifest', 'serialize_source_manifest', 'load_source_manifest',
    'lookup_source_manifest', 'verify_source_manifest',
]

SOURCE_MANIFEST_NAME = 'source-manifest.json'
Sha256 = Annotated[str, Field(pattern=r'^[0-9a-f]{64}$')]
MediaType = Annotated[str, Field(pattern=r'^[a-z0-9][a-z0-9!#$&^_.+-]*/[a-z0-9][a-z0-9!#$&^_.+-]*$')]


def _canonical_path(value: str) -> str:
    # Reject aliases rather than silently canonicalizing two identities into one.
    if type(value) is not str or not value or len(value) > 500 or unicodedata.normalize('NFC', value) != value:
        raise ValueError('path must be a nonempty NFC canonical relative path of at most 500 characters')
    if any(ord(char) < 32 or 127 <= ord(char) <= 159 for char in value) or any(char in value for char in '\\:%?#<>"|*'):
        raise ValueError('path contains unsafe, encoded or platform-dependent characters')
    for part in value.split('/'):
        if not part or part in {'.', '..'} or part.endswith((' ', '.')):
            raise ValueError('path must have canonical nonempty relative components')
        if re.fullmatch(r'(?:CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9])(?:\..*)?', part, re.IGNORECASE):
            raise ValueError('path contains a reserved device name')
    return value


class _ManifestModel(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True, frozen=True, revalidate_instances='always')


class SourceArtifact(_ManifestModel):
    filename: str
    media_type: MediaType
    sha256: Sha256

    _safe_filename = field_validator('filename')(_canonical_path)


class SourceAdapter(_ManifestModel):
    name: str = Field(min_length=1)
    version: str = Field(min_length=1)

    @field_validator('name', 'version')
    @classmethod
    def clean_identity(cls, value):
        if value != value.strip() or any(ord(char) < 32 or 127 <= ord(char) <= 159 for char in value):
            raise ValueError('adapter identity must be nonblank and have no padding or control characters')
        return value


class _ImmutableList(list):
    """Keep the shared bbox list shape without exposing an editable manifest."""

    def _deny(self, *args, **kwargs):
        raise TypeError('manifest locator coordinates are immutable')

    __setitem__ = __delitem__ = __iadd__ = __imul__ = _deny
    append = clear = extend = insert = pop = remove = reverse = sort = _deny

    def __copy__(self):
        return self

    def __deepcopy__(self, memo):
        return self


# Frozen subclasses reuse every existing locator field and validator. They do
# not add locator kinds or alter the shared mutable extraction contract.
_FROZEN_LOCATORS = {
    kind: create_model('_Manifest' + kind.__name__, __base__=kind, __config__=ConfigDict(frozen=True))
    for kind in get_args(SourceLocator)
}


def _check_locator_paths(value):
    raw = value.model_dump(mode='python') if isinstance(value, BaseModel) else value
    if isinstance(raw, Mapping) and raw.get('kind') == 'image':
        _canonical_path(raw.get('resource', ''))
    return value


def _freeze_locator(value):
    # Dump/revalidate detaches caller-owned models and catches model_copy updates.
    raw = value.model_dump(mode='python', exclude_none=True)
    parsed = LOCATOR_ADAPTER.validate_python(raw)
    if parsed.kind == 'image':
        _canonical_path(parsed.resource)
        if parsed.resource != raw['resource']:
            raise ValueError('image resource must already be a canonical relative path')
    frozen = _FROZEN_LOCATORS[type(parsed)].model_validate(parsed.model_dump())
    if getattr(frozen, 'bbox', None) is not None:
        object.__setattr__(frozen, 'bbox', _ImmutableList(frozen.bbox))
    return frozen


class OriginalPage(_ManifestModel):
    kind: Literal['original_page'] = 'original_page'
    page_number: int = Field(ge=1)


class ArchiveMember(_ManifestModel):
    kind: Literal['archive_member'] = 'archive_member'
    member: SourceArtifact


class DerivedPosition(_ManifestModel):
    kind: Literal['derived_position'] = 'derived_position'
    artifact: str
    position: SourceLocator
    label: str = Field(min_length=1)

    _safe_artifact = field_validator('artifact')(_canonical_path)
    _check_position = field_validator('position', mode='before')(_check_locator_paths)
    _snapshot_position = field_validator('position')(_freeze_locator)

    @field_validator('label')
    @classmethod
    def explicit_label(cls, value):
        if not value.strip() or any(ord(char) < 32 for char in value):
            raise ValueError('derived position requires a readable precision/limitation label')
        return value


ManifestTarget = Annotated[OriginalPage | ArchiveMember | DerivedPosition, Field(discriminator='kind')]


class ManifestEntry(_ManifestModel):
    locator: SourceLocator
    target: ManifestTarget

    _check_locator = field_validator('locator', mode='before')(_check_locator_paths)
    _snapshot_locator = field_validator('locator')(_freeze_locator)


def _locator_key(locator: SourceLocator) -> str:
    return json.dumps(locator.model_dump(mode='json', exclude_none=True), sort_keys=True, separators=(',', ':'))


class SourceManifest(_ManifestModel):
    version: Literal[1] = 1
    original: SourceArtifact
    adapter: SourceAdapter
    derived: tuple[SourceArtifact, ...] = ()
    entries: tuple[ManifestEntry, ...] = ()

    @field_validator('version', mode='before')
    @classmethod
    def integer_version(cls, value):
        if type(value) is not int:
            raise ValueError('manifest version must be the integer 1')
        return value

    @model_validator(mode='after')
    def consistent_mapping(self):
        artifacts = {artifact.filename: artifact for artifact in self.derived}
        if len(artifacts) != len(self.derived) or self.original.filename in artifacts:
            raise ValueError('original and derived artifact filenames must be distinct and unique')
        if SOURCE_MANIFEST_NAME in artifacts or self.original.filename == SOURCE_MANIFEST_NAME:
            raise ValueError('manifest filename is reserved and cannot identify input/derived bytes')
        seen, members, image_origins = set(), {}, {}
        for entry in self.entries:
            key = _locator_key(entry.locator)
            if key in seen:
                raise ValueError('each locator must have exactly one mapping; duplicate locator')
            seen.add(key)
            locator, target = entry.locator, entry.target
            if locator.kind == 'page' and self.original.media_type != 'application/pdf':
                raise ValueError('non-PDF originals cannot use a PDF page locator')
            if locator.kind == 'image' and locator.resource not in artifacts:
                raise ValueError('image locator must reference a declared derived artifact')
            if locator.kind == 'image' and not artifacts[locator.resource].media_type.startswith('image/'):
                raise ValueError('image locator must reference an image media_type')
            if isinstance(target, OriginalPage):
                if self.original.media_type not in {'application/pdf', 'image/tiff'}:
                    raise ValueError('original_page is only valid for PDF or actual TIFF pages')
                if self.original.media_type == 'image/tiff' and locator.kind != 'image':
                    raise ValueError('TIFF original pages require image locators')
                if locator.kind == 'page' and locator.page != target.page_number:
                    raise ValueError('PDF locator page does not match original page_number')
            elif isinstance(target, ArchiveMember):
                if self.original.media_type not in {'application/epub+zip', 'multipart/related', 'message/rfc822', 'application/x-xmind', 'application/vnd.xmind.workbook', 'application/vnd.xmind'}:
                    raise ValueError('archive_member requires an EPUB, MHTML or XMind original')
                previous = members.setdefault(target.member.filename, target.member)
                if previous != target.member:
                    raise ValueError('archive member identity conflicts across mappings')
            else:
                if target.artifact not in artifacts:
                    raise ValueError('derived position references an undeclared artifact')
                if target.position.kind == 'page' and artifacts[target.artifact].media_type != 'application/pdf':
                    raise ValueError('derived page position requires a derived PDF')
                if target.position.kind == 'image':
                    if target.position.resource != target.artifact or not artifacts[target.artifact].media_type.startswith('image/'):
                        raise ValueError('derived image position must reference its own image artifact')
            if locator.kind == 'image':
                origin = target.artifact if isinstance(target, DerivedPosition) else target.model_dump_json(exclude_none=True)
                if image_origins.setdefault(locator.resource, origin) != origin:
                    raise ValueError('one image artifact cannot identify conflicting source positions')
        return self

    @property
    def sha256(self) -> str:
        """Content identity of canonical manifest bytes, not the original file hash."""
        return hashlib.sha256(serialize_source_manifest(self)).hexdigest()


def _artifact(filename: str, media_type: str, data: bytes) -> SourceArtifact:
    if type(data) is not bytes:
        raise TypeError('artifact data must be immutable bytes')
    return SourceArtifact(filename=filename, media_type=media_type, sha256=hashlib.sha256(data).hexdigest())


def build_source_manifest(
    *, original_filename: str, original_media_type: str, original_data: bytes,
    adapter_name: str, adapter_version: str,
    entries: Iterable[ManifestEntry | Mapping[str, Any]],
    derived: Mapping[str, tuple[str, bytes]] | None = None,
) -> SourceManifest:
    """Hash supplied immutable original/derived bytes; never read paths or extract.

    `derived` maps canonical filename to (media_type, bytes). Entries are models
    or strict dictionaries. Archive member hashes must come from the adapter's
    safe decoded member bytes and are checked by verify_source_manifest.
    """
    return SourceManifest(
        original=_artifact(original_filename, original_media_type, original_data),
        adapter=SourceAdapter(name=adapter_name, version=adapter_version),
        derived=tuple(_artifact(name, media_type, data) for name, (media_type, data) in sorted((derived or {}).items())),
        entries=tuple(ManifestEntry.model_validate(entry) for entry in entries),
    )


def serialize_source_manifest(manifest: SourceManifest) -> bytes:
    """Return deterministic UTF-8 JSON bytes suitable for ParsedOutput.artifacts."""
    if not isinstance(manifest, SourceManifest):
        raise TypeError('manifest must be a SourceManifest')
    # Pydantic's model_copy/model_construct deliberately skip validation. Recheck
    # their output at the persistence boundary rather than trusting an instance.
    checked = SourceManifest.model_validate(manifest)
    return json.dumps(checked.model_dump(mode='json'), ensure_ascii=False, sort_keys=True, separators=(',', ':')).encode('utf-8')


def _unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError('duplicate JSON object key in source manifest')
        result[key] = value
    return result


def load_source_manifest(data: bytes | str, *, expected_sha256: str | None = None) -> SourceManifest:
    """Load v1 strictly. Optional SHA-256 pins exact saved bytes before decoding.

    This validates schema and references only; call verify_source_manifest with
    original/derived/member bytes to prove their identities and page bounds.
    """
    if type(data) not in {bytes, str}:
        raise TypeError('manifest data must be bytes or str')
    raw = data.encode('utf-8') if isinstance(data, str) else data
    if expected_sha256 is not None:
        if type(expected_sha256) is not str or re.fullmatch(r'[0-9a-f]{64}', expected_sha256) is None:
            raise ValueError('expected_sha256 must be 64 lowercase hexadecimal characters')
        if hashlib.sha256(raw).hexdigest() != expected_sha256:
            raise ValueError('source manifest sha256 mismatch')
    # Reject ambiguous duplicate keys before JSON-mode validation (which preserves
    # strict tuples as JSON arrays without enabling Python coercion).
    json.loads(raw, object_pairs_hook=_unique_object)
    return SourceManifest.model_validate_json(raw)


def lookup_source_manifest(manifest: SourceManifest, locator: SourceLocator | Mapping[str, Any]) -> ManifestEntry | None:
    """Exact lookup, including bbox; never borrow a neighbouring locator's origin."""
    raw = locator.model_dump(mode='python') if isinstance(locator, BaseModel) else locator
    _check_locator_paths(raw)
    validated = LOCATOR_ADAPTER.validate_python(raw)
    key = _locator_key(validated)
    return next((entry for entry in manifest.entries if _locator_key(entry.locator) == key), None)


def verify_source_manifest(
    manifest: SourceManifest, *, original_data: bytes, derived_data: Mapping[str, bytes],
    member_data: Mapping[str, bytes] | None = None, original_page_count: int | None = None,
    expected_original_sha256: str | None = None,
    locators: Iterable[SourceLocator | Mapping[str, Any]] | None = None,
) -> None:
    """Verify bytes and page bounds from a caller's safely decoded source.

    All declared derived bytes and referenced decoded members are required.
    Page mappings require an actual decoded page count. This does not execute
    extraction, prove OCR text quality or verify a converter's semantic accuracy.
    """
    checked = SourceManifest.model_validate(manifest)
    if expected_original_sha256 is not None:
        if type(expected_original_sha256) is not str or re.fullmatch(r'[0-9a-f]{64}', expected_original_sha256) is None:
            raise ValueError('expected_original_sha256 must be 64 lowercase hexadecimal characters')
        if checked.original.sha256 != expected_original_sha256:
            raise ValueError('original sha256 does not match the expected source identity')
    if locators is not None:
        for locator in locators:
            if lookup_source_manifest(checked, locator) is None:
                raise ValueError('output locator has no source manifest mapping')

    def check(artifact, data):
        if type(data) is not bytes:
            raise TypeError('verification data must be immutable bytes')
        if hashlib.sha256(data).hexdigest() != artifact.sha256:
            raise ValueError(f'sha256 mismatch: {artifact.filename}')

    check(checked.original, original_data)
    for artifact in checked.derived:
        if artifact.filename not in derived_data:
            raise ValueError(f'missing derived artifact: {artifact.filename}')
        check(artifact, derived_data[artifact.filename])
    verified_members = set()
    for entry in checked.entries:
        if isinstance(entry.target, OriginalPage):
            if type(original_page_count) is not int or original_page_count < entry.target.page_number:
                raise ValueError('original page mapping requires a verified positive page count covering page_number')
        elif isinstance(entry.target, ArchiveMember) and entry.target.member.filename not in verified_members:
            member = entry.target.member
            if member_data is None or member.filename not in member_data:
                raise ValueError(f'missing archive member: {member.filename}')
            check(member, member_data[member.filename])
            verified_members.add(member.filename)
