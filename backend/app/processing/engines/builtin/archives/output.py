"""Archive source mapping, raster validation and deterministic output assembly."""
import hashlib
from html import escape
from io import BytesIO
import json
import re
import warnings

from PIL import Image

from app.processing.normalization.output import ParsedOutput
from app.processing.normalization.source_manifest import (
    SOURCE_MANIFEST_NAME, build_source_manifest, serialize_source_manifest, verify_source_manifest)
from .safety import ArchiveInvalid, ArchiveLimit, safe_path

RASTER = {'PNG': ('image/png', 'png'), 'JPEG': ('image/jpeg', 'jpg'),
          'GIF': ('image/gif', 'gif'), 'WEBP': ('image/webp', 'webp'),
          'BMP': ('image/bmp', 'bmp'), 'TIFF': ('image/tiff', 'tiff')}
MEDIA = {'epub': 'application/epub+zip', 'mhtml': 'multipart/related', 'xmind': 'application/x-xmind'}


def plain(value):
    """Escape source text as Markdown text, never interpret it as active HTML."""
    value = str(value).replace('\x00', '')
    value = re.sub(r'[\x01-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f]', '', value)
    return re.sub(r'([\\`*_{}\[\]()!|])', r'\\\1', escape(value, quote=False))


def image_markdown(name, alt):
    # The shared image-span reader expects a single line without literal square
    # brackets, including escaped ones. Entities preserve the visible caption.
    caption = plain(' '.join(alt.split())).replace(chr(92) + '[', '&#91;').replace(chr(92) + ']', '&#93;')
    return '![' + caption + '](' + name + ')'


class Output:
    def __init__(self, source, container, bounds):
        self.source, self.container, self.bounds = source, container, bounds
        self.units, self.segments, self.entries, self.parts, self.diagnostics = [], [], [], [], []
        self.resources, self.resource_media, self.members, self.mapped = {}, {}, {}, set()
        self.resource_source, self.resource_pixels = {}, 0
        self.member_identity = {}
        self.block, self.chars = 0, 0
        self.namespace = 'f4-derived'
        while any(name == self.namespace or name.startswith(self.namespace + '/')
                  for name in container.members) or source.filename.startswith(self.namespace + '/'):
            self.namespace += '-'

    def diagnostic(self, code, message, locator=None, **details):
        item = {'code': code, 'message': message, 'details': details}
        if locator is not None:
            item['locator'] = locator
        self.diagnostics.append(item)

    def mapping(self, locator, member):
        key = json.dumps(locator, sort_keys=True)
        if key in self.mapped:
            return
        self.mapped.add(key)
        data = self.container.members[member]
        self.members[member] = data
        if member not in self.member_identity:
            self.member_identity[member] = {
                'filename': member, 'media_type': self.container.media.get(member, 'application/octet-stream'),
                'sha256': hashlib.sha256(data).hexdigest()}
        self.entries.append({'locator': locator, 'target': {
            'kind': 'archive_member', 'member': self.member_identity[member]}})

    def emit(self, text, member, *, rendered=None, prefix='', locator=None, table=False):
        self.bounds.check()
        if locator is None:
            locator = {'kind': 'block', 'block_index': self.block,
                       'block_kind': 'table' if table else 'paragraph'}
            self.block += 1
        text = text.replace('\x00', '').strip()
        self.chars += len(text) + len(rendered or '')
        if self.chars > self.bounds.text_chars or len(self.segments) >= self.bounds.nodes:
            raise ArchiveLimit('output text or segment budget')
        self.mapping(locator, member)
        self.segments.append({'locator': locator, 'status': 'ok' if text else 'empty'})
        if text:
            self.units.append({'text': text, 'locator': locator, 'source_id': member})
            self.parts.append(prefix + (plain(text) if rendered is None else rendered))
        elif rendered:
            self.parts.append(rendered)
        return locator

    def image(self, member, alt=''):
        self.bounds.check()
        if member in self.resource_source:
            name = self.resource_source[member]
            return image_markdown(name, alt)
        data = self.container.members[member]
        declared = self.container.media.get(member, '')
        if declared == 'image/svg+xml':
            self.diagnostic('safety_content_omitted', 'SVG active content is not rendered', member=member)
            return plain(alt)
        try:
            with warnings.catch_warnings():
                warnings.simplefilter('error', Image.DecompressionBombWarning)
                with Image.open(BytesIO(data)) as image:
                    kind = image.format
                    if image.width * image.height > self.bounds.image_pixels:
                        raise ArchiveLimit('image pixel budget')
                    if kind not in RASTER:
                        raise ArchiveInvalid('unsupported image')
                    media, extension = RASTER[kind]
                    if declared != media:
                        raise ArchiveInvalid('image signature does not match declared media type')
                    pixels = image.width * image.height
                    if self.resource_pixels + pixels > self.bounds.image_pixels:
                        raise ArchiveLimit('cumulative image pixels')
                    image.verify()
                with Image.open(BytesIO(data)) as image:
                    image.load()
                    animated = getattr(image, 'n_frames', 1) > 1
        except ArchiveLimit:
            raise
        except Exception:
            self.diagnostic('safety_content_omitted', 'Invalid or unsupported inline image omitted', member=member)
            return plain(alt)
        self.resource_pixels += pixels
        # One identity per original member, even when two members have equal bytes.
        digest = hashlib.sha256(member.encode('utf-8')).hexdigest()[:24]
        name = self.namespace + '/images/' + digest + '.' + extension
        self.resources[name], self.resource_media[name] = data, media
        self.resource_source[member] = name
        locator = {'kind': 'image', 'resource': name}
        self.mapping(locator, member)
        self.segments.append({'locator': locator, 'status': 'empty'})
        if animated:
            self.diagnostic('coverage_limited', 'Inline image text is not OCRed; preview may show only its first frame/page', locator)
        return image_markdown(name, alt)

    def finish(self):
        for message in self.container.omissions:
            self.diagnostic('coverage_limited', message)
        markdown = '\n\n'.join(self.parts)
        if len(markdown) > self.bounds.text_chars:
            raise ArchiveLimit('Markdown codepoint budget')
        safe_path(self.source.filename)
        if SOURCE_MANIFEST_NAME in self.members:
            raise ArchiveInvalid('source manifest filename is reserved')
        artifacts = dict(self.members)
        if self.source.format == 'mhtml':
            artifacts.update(self.container.members)
        metadata_name = self.namespace + '/container.json'
        artifacts[metadata_name] = json.dumps(self.container.metadata, ensure_ascii=False, sort_keys=True).encode('utf-8')
        derived = {name: (self.resource_media[name], data) for name, data in self.resources.items()}
        derived[metadata_name] = ('application/json', artifacts[metadata_name])
        manifest = build_source_manifest(
            original_filename=self.source.filename, original_media_type=MEDIA[self.source.format],
            original_data=self.source.content, adapter_name='builtin-archives-' + self.source.format,
            adapter_version='f4-v1', entries=self.entries, derived=derived)
        artifacts[SOURCE_MANIFEST_NAME] = serialize_source_manifest(manifest)
        output = ParsedOutput(markdown=markdown, resources=self.resources, units=self.units,
            segments=self.segments, diagnostics=self.diagnostics, artifacts=artifacts,
            raw_artifact={'data': self.source.content, 'extension': self.source.format,
                          'media_type': MEDIA[self.source.format]})
        locators = [item.locator for item in [*output.units, *output.segments]]
        locators += [item.locator for item in output.diagnostics if item.locator is not None]
        verify_source_manifest(manifest, original_data=self.source.content, derived_data=output.files,
                               member_data=output.files, locators=locators)
        if (len(output.files) > self.bounds.entries
                or sum(map(len, output.files.values())) > self.bounds.expanded_bytes):
            raise ArchiveLimit('output artifacts budget')
        self.bounds.check()
        return output
