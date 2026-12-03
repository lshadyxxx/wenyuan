"""Bounded in-memory containers. Never extract files or resolve a network URL."""
from dataclasses import dataclass, field
from io import BytesIO
import json
import re
import stat
import time
import unicodedata
from zipfile import BadZipFile, ZIP_DEFLATED, ZIP_STORED, ZipFile



class ArchiveInvalid(ValueError):
    code = 'invalid_file'


class ArchiveLimit(ArchiveInvalid):
    code = 'archive_limits_exceeded'


class ArchiveEncrypted(ArchiveInvalid):
    code = 'encrypted_file'


class ArchiveMismatch(ArchiveInvalid):
    code = 'file_type_mismatch'


def safe_path(name):
    if (not isinstance(name, str) or not name or len(name) > 500
            or unicodedata.normalize('NFC', name) != name
            or any(ord(c) < 32 or 127 <= ord(c) <= 159 for c in name)
            or any(c in name for c in '\\:%?#<>"|*')):
        raise ArchiveInvalid('unsafe or aliased member path')
    for part in name.split('/'):
        if (not part or part in {'.', '..'} or part.endswith((' ', '.'))
                or re.fullmatch(r'(?:CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9])(?:\..*)?', part, re.I)):
            raise ArchiveInvalid('unsafe member component')
    return name


@dataclass
class Bounds:
    input_bytes: int = 104857600
    expanded_bytes: int = 268435456
    entries: int = 2000
    text_chars: int = 2000000
    image_pixels: int = 40000000
    seconds: float = 30.0
    ratio: int = 300
    nodes: int = 50000
    depth: int = 128
    started: float = field(default_factory=time.monotonic)
    expanded: int = 0

    @classmethod
    def settings(cls, settings):
        return cls(input_bytes=settings.parser_max_zip_bytes,
                   expanded_bytes=settings.parser_max_expanded_bytes,
                   entries=settings.parser_max_archive_files,
                   text_chars=settings.parser_max_text_codepoints,
                   image_pixels=getattr(settings, 'upload_probe_max_image_pixels', 40000000),
                   seconds=min(30.0, settings.parser_local_timeout_seconds))

    @classmethod
    def probe(cls, limits):
        return cls(input_bytes=limits.get('max_input_bytes', limits['max_expanded_bytes']),
                   expanded_bytes=limits['max_expanded_bytes'], entries=limits['max_archive_entries'],
                   image_pixels=limits.get('max_image_pixels', 40000000),
                   text_chars=min(2000000, limits['max_expanded_bytes']),
                   seconds=min(10.0, limits.get('max_seconds', 10.0)))

    def check(self):
        if time.monotonic() - self.started > self.seconds:
            raise ArchiveLimit('container time budget')

    def input(self, data):
        self.check()
        if not data:
            raise ArchiveInvalid('empty container')
        if len(data) > self.input_bytes:
            raise ArchiveLimit('input bytes')

    def consume(self, size):
        self.expanded += size
        self.check()
        if self.expanded > self.expanded_bytes:
            raise ArchiveLimit('expanded cumulative bytes')


def read_zip(data, bounds):
    bounds.input(data)
    if not data.startswith(b'PK\x03\x04'):
        raise ArchiveMismatch('not a ZIP container')
    try:
        with ZipFile(BytesIO(data)) as archive:
            infos = archive.infolist()
            if len(infos) > bounds.entries:
                raise ArchiveLimit('entry count')
            files, identities, declared, prefixes = {}, set(), 0, {}
            for info in infos:
                bounds.check()
                raw_name = info.orig_filename
                name = safe_path(raw_name[:-1] if info.is_dir() else raw_name)
                components = name.split('/')
                for size in range(1, len(components) + 1):
                    prefix = '/'.join(components[:size])
                    if prefixes.setdefault(prefix.casefold(), prefix) != prefix:
                        raise ArchiveInvalid('case-aliased path component')
                identity = name.casefold()
                if identity in identities:
                    raise ArchiveInvalid('duplicate or case-aliased member')
                identities.add(identity)
                mode = info.external_attr >> 16
                if stat.S_IFMT(mode) not in {0, stat.S_IFREG, stat.S_IFDIR}:
                    raise ArchiveInvalid('non-regular ZIP member')
                if info.flag_bits & (1 | 64):
                    raise ArchiveEncrypted('encrypted ZIP')
                if info.compress_type not in {ZIP_STORED, ZIP_DEFLATED}:
                    raise ArchiveInvalid('unsupported ZIP compression')
                declared += info.file_size
                if declared > bounds.expanded_bytes or info.file_size > max(1, info.compress_size) * bounds.ratio:
                    raise ArchiveLimit('declared expansion or compression ratio')
                if info.is_dir():
                    if info.file_size:
                        raise ArchiveInvalid('nonempty directory')
                    continue
                chunks, actual = [], 0
                with archive.open(info) as stream:
                    while chunk := stream.read(65536):
                        actual += len(chunk)
                        bounds.consume(len(chunk))
                        if actual > info.file_size or actual > max(1, info.compress_size) * bounds.ratio:
                            raise ArchiveLimit('actual ZIP expansion')
                        chunks.append(chunk)
                if actual != info.file_size:
                    raise ArchiveInvalid('truncated member')
                files[name] = b''.join(chunks)
            # File/directory prefix aliases are unsafe on ordinary filesystems.
            file_names = {name.casefold() for name in files}
            for name in files:
                parts = name.casefold().split('/')
                if any('/'.join(parts[:i]) in file_names for i in range(1, len(parts))):
                    raise ArchiveInvalid('file/directory alias')
            return files
    except ArchiveInvalid:
        raise
    except (BadZipFile, RuntimeError, ValueError, NotImplementedError, EOFError, OSError) as error:
        raise ArchiveInvalid('unreadable ZIP') from error


def xml(data, bounds):
    from defusedxml import ElementTree
    from defusedxml.common import DefusedXmlException
    bounds.check()
    try:
        root = ElementTree.fromstring(data, forbid_dtd=True, forbid_entities=True, forbid_external=True)
    except (ElementTree.ParseError, DefusedXmlException, UnicodeError, ValueError) as error:
        raise ArchiveInvalid('invalid or unsafe XML') from error
    stack, count, chars = [(root, 0)], 0, 0
    while stack:
        node, depth = stack.pop()
        count += 1
        chars += len(node.text or '') + len(node.tail or '') + sum(len(str(v)) for v in node.attrib.values())
        if depth > bounds.depth or count > bounds.nodes or chars > bounds.text_chars:
            raise ArchiveLimit('XML structure budget')
        stack.extend((child, depth + 1) for child in node)
        bounds.check()
    return root


def json_document(data, bounds):
    def unique(pairs):
        value = {}
        for key, item in pairs:
            if key in value:
                raise ArchiveInvalid('duplicate JSON key')
            value[key] = item
        return value
    try:
        document = json.loads(data.decode('utf-8-sig'), object_pairs_hook=unique,
                              parse_constant=lambda _: (_ for _ in ()).throw(ArchiveInvalid('nonfinite JSON')))
    except (ValueError, UnicodeError, RecursionError) as error:
        raise ArchiveInvalid('invalid JSON') from error
    stack, count, chars = [(document, 0)], 0, 0
    while stack:
        item, depth = stack.pop()
        count += 1
        if isinstance(item, str):
            chars += len(item)
        elif isinstance(item, dict):
            stack.extend((v, depth + 1) for v in item.values())
            chars += sum(map(len, item))
        elif isinstance(item, list):
            stack.extend((v, depth + 1) for v in item)
        if depth > bounds.depth or count > bounds.nodes or chars > bounds.text_chars:
            raise ArchiveLimit('JSON structure budget')
        bounds.check()
    return document


def local_name(tag):
    return tag.rsplit('}', 1)[-1]
