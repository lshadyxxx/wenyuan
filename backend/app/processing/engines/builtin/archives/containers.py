"""EPUB package/spine and MHTML decoded logical members."""
import base64
import binascii
from dataclasses import dataclass, field
from email import policy
from email.parser import BytesParser
import posixpath
import quopri
import re
from urllib.parse import unquote, urljoin, urlsplit

from .safety import (ArchiveEncrypted, ArchiveInvalid, ArchiveLimit, ArchiveMismatch,
                     local_name, safe_path, xml)

EPUB_NS = 'http://www.idpf.org/2007/opf'
CONTAINER_NS = 'urn:oasis:names:tc:opendocument:xmlns:container'


@dataclass
class Container:
    members: dict[str, bytes]
    media: dict[str, str]
    bodies: list[str] = field(default_factory=list)
    aliases: dict[str, str] = field(default_factory=dict)
    metadata: dict = field(default_factory=dict)
    omissions: list[str] = field(default_factory=list)

    def resolve(self, base, reference):
        """Return only a captured member. No URL/file loader exists here."""
        if not reference or any(ord(c) < 32 for c in reference) or '\\' in reference:
            return None
        if self.metadata.get('format') == 'mhtml':
            if reference.startswith('cid:'):
                return self.aliases.get(reference)
            origin = self.metadata['locations'].get(base, '')
            return self.aliases.get(urljoin(origin, reference).split('#', 1)[0])
        parsed = urlsplit(reference)
        if parsed.scheme or parsed.netloc or parsed.query or parsed.path.startswith('/'):
            return None
        try:
            path = unquote(parsed.path, errors='strict')
            if '%' in path or '\\' in path or path.startswith('/'):
                return None
            name = safe_path(posixpath.normpath(posixpath.join(posixpath.dirname(base), path)))
        except (ValueError, UnicodeError, ArchiveInvalid):
            return None
        return name if name in self.members else None


def epub(files, bounds):
    if files.get('mimetype') != b'application/epub+zip' or 'META-INF/container.xml' not in files:
        raise ArchiveMismatch('not an EPUB package')
    if 'META-INF/encryption.xml' in files:
        encryption = xml(files['META-INF/encryption.xml'], bounds)
        if any(local_name(node.tag) == 'EncryptedData' for node in encryption.iter()):
            raise ArchiveEncrypted('EPUB encrypted resources are unsupported')
    container = xml(files['META-INF/container.xml'], bounds)
    if container.tag != '{' + CONTAINER_NS + '}container':
        raise ArchiveInvalid('invalid EPUB container namespace')
    roots = container.findall('.//{' + CONTAINER_NS + '}rootfile')
    if not roots:
        raise ArchiveInvalid('missing EPUB rootfile')
    root_path = safe_path(roots[0].get('full-path', ''))
    if roots[0].get('media-type') != 'application/oebps-package+xml' or root_path not in files:
        raise ArchiveInvalid('missing EPUB OPF')
    root = xml(files[root_path], bounds)
    if root.tag != '{' + EPUB_NS + '}package' or root.get('version') not in {'2.0', '3.0'}:
        raise ArchiveInvalid('supported EPUB package versions are 2.0 and 3.0')
    result = Container(files, {}, metadata={'format': 'epub', 'version': root.get('version'), 'opf': root_path})
    if len(roots) > 1:
        result.omissions.append('Only the first declared EPUB rendition is extracted')
    items, paths = {}, set()
    for item in root.findall('./{' + EPUB_NS + '}manifest/{' + EPUB_NS + '}item'):
        identity, href, media = item.get('id', ''), item.get('href', ''), item.get('media-type', '')
        parsed = urlsplit(href)
        if not identity or identity in items or not href or parsed.scheme or parsed.netloc or parsed.query or parsed.fragment:
            raise ArchiveInvalid('invalid EPUB manifest identity or href')
        name = result.resolve(root_path, href)
        if name is None or name in paths or not re.fullmatch(r'[a-z0-9][a-z0-9!#$&^_.+-]*/[a-z0-9][a-z0-9!#$&^_.+-]*', media):
            raise ArchiveInvalid('missing, aliased or invalid EPUB manifest member')
        items[identity] = name
        paths.add(name)
        result.media[name] = media
    seen = set()
    for item in root.findall('./{' + EPUB_NS + '}spine/{' + EPUB_NS + '}itemref'):
        identity = item.get('idref')
        if identity not in items or identity in seen:
            raise ArchiveInvalid('invalid EPUB spine reference')
        seen.add(identity)
        name = items[identity]
        if result.media[name] not in {'application/xhtml+xml', 'text/html'}:
            raise ArchiveInvalid('EPUB spine supports XHTML/HTML members only')
        if result.media[name] == 'application/xhtml+xml':
            chapter = xml(files[name], bounds)
            if local_name(chapter.tag) != 'html':
                raise ArchiveInvalid('invalid XHTML chapter')
        result.bodies.append(name)
    if not result.bodies:
        raise ArchiveInvalid('EPUB has no spine members')
    result.metadata['spine'] = list(result.bodies)
    if any(media in {'application/xhtml+xml', 'text/html'} and name not in result.bodies
           for name, media in result.media.items()):
        result.omissions.append('Only EPUB spine chapters are extracted; non-spine HTML is retained in the original')
    return result

MIME_EXTENSIONS = {'text/html': 'html', 'application/xhtml+xml': 'xhtml',
                   'text/plain': 'txt', 'image/png': 'png', 'image/jpeg': 'jpg',
                   'image/gif': 'gif', 'image/webp': 'webp', 'image/bmp': 'bmp',
                   'image/tiff': 'tiff', 'image/svg+xml': 'svg', 'text/css': 'css'}


def mhtml(data, bounds):
    bounds.input(data)
    if data.count(b'\n--') > 2 * bounds.entries + 2:
        raise ArchiveLimit('MIME preflight part budget')
    if len(re.split(rb'\r?\n\r?\n', data, maxsplit=1)[0]) > 65536:
        raise ArchiveLimit('MIME root header budget')
    try:
        message = BytesParser(policy=policy.default).parsebytes(data)
    except (ValueError, RecursionError) as error:
        raise ArchiveInvalid('unreadable MIME') from error
    if message.get_content_type() in {'multipart/encrypted', 'application/pkcs7-mime'}:
        raise ArchiveEncrypted('encrypted MIME')
    if message.get_content_type() != 'multipart/related' or not message.is_multipart():
        raise ArchiveMismatch('MHTML requires multipart/related')
    if message.get('MIME-Version') != '1.0':
        raise ArchiveInvalid('MHTML missing MIME-Version 1.0')
    stack, leaves, count = [(message, 0)], [], 0
    while stack:
        part, depth = stack.pop()
        count += 1
        bounds.check()
        if count > bounds.entries or depth > min(32, bounds.depth):
            raise ArchiveLimit('MIME part count or nesting')
        if part.defects or any(getattr(header, 'defects', ()) for header in part.values()) or any(len(part.get_all(header, [])) > 1 for header in (
                'Content-Type', 'Content-Transfer-Encoding', 'Content-ID', 'Content-Location', 'Content-Base')):
            raise ArchiveInvalid('MIME defects or duplicate identity headers')
        if part.get_content_type() in {'multipart/encrypted', 'application/pkcs7-mime'}:
            raise ArchiveEncrypted('encrypted MIME part')
        if part.is_multipart():
            if part.get_content_maintype() != 'multipart':
                raise ArchiveInvalid('encapsulated MIME messages unsupported')
            stack.extend((child, depth + 1) for child in reversed(part.get_payload()))
        else:
            leaves.append(part)
    members, media, aliases, metadata = {}, {}, {}, []
    part_names, locations = {}, {}
    for index, part in enumerate(leaves, 1):
        bounds.check()
        mime = part.get_content_type()
        encoding = str(part.get('Content-Transfer-Encoding', '7bit')).lower().strip()
        try:
            payload = part.get_payload(decode=False)
            if not isinstance(payload, str):
                raise ArchiveInvalid('invalid MIME payload')
            raw = (part.get_payload(decode=True) if encoding in {'7bit', '8bit', 'binary'}
                   else payload.encode('ascii', 'surrogateescape'))
            if encoding == 'base64':
                decoded = base64.b64decode(re.sub(rb'\s+', b'', raw), validate=True)
            elif encoding == 'quoted-printable':
                if re.search(rb'=(?![0-9a-fA-F]{2}|\r?\n)', raw):
                    raise ArchiveInvalid('invalid quoted-printable payload')
                decoded = quopri.decodestring(raw)
            elif encoding in {'7bit', '8bit', 'binary'}:
                if encoding == '7bit' and any(c >= 128 for c in raw):
                    raise ArchiveInvalid('non-ASCII 7bit payload')
                decoded = raw
            else:
                raise ArchiveInvalid('unsupported MIME transfer encoding')
        except (UnicodeError, ValueError, binascii.Error) as error:
            raise ArchiveInvalid('invalid MIME transfer payload') from error
        bounds.consume(len(decoded))
        name = f'mime/part-{index:04d}.' + MIME_EXTENSIONS.get(mime, 'bin')
        members[name], media[name], part_names[id(part)] = decoded, mime, name
        cid = str(part.get('Content-ID', '')).strip()
        if cid and not re.fullmatch(r'<[^<>\s]+>', cid):
            raise ArchiveInvalid('invalid Content-ID')
        location = str(part.get('Content-Location', '')).strip()
        if location and (any(ord(c) < 32 for c in location) or '\\' in location):
            raise ArchiveInvalid('invalid Content-Location')
        base = str(message.get('Content-Base', '') or message.get('Content-Location', ''))
        location = urljoin(base, location).split('#', 1)[0] if location else ''
        locations[name] = location
        for alias in ([f'cid:{cid[1:-1]}'] if cid else []) + ([location] if location else []):
            if alias in aliases:
                raise ArchiveInvalid('ambiguous MIME member alias')
            aliases[alias] = name
        metadata.append({'member': name, 'content_id': cid, 'content_location': location,
                         'media_type': mime, 'charset': part.get_content_charset()})
    start = message.get_param('start')
    if start:
        matches = [part for part in message.walk() if part.get('Content-ID') == start]
        if len(matches) != 1:
            raise ArchiveInvalid('missing or ambiguous MIME start part')
        root = matches[0]
    else:
        root = message.get_payload()[0]
    candidates = [part for part in root.walk() if not part.is_multipart()
                  and part.get_content_type() in {'text/html', 'application/xhtml+xml'}]
    if not candidates:
        raise ArchiveInvalid('MHTML has no HTML root body')
    selected = candidates[-1] if root.get_content_type() == 'multipart/alternative' else candidates[0]
    main = part_names[id(selected)]
    result = Container(members, media, bodies=[main], aliases=aliases,
                       metadata={'format': 'mhtml', 'locations': locations, 'parts': metadata,
                                 'main_member': main})
    if sum(mime in {'text/html', 'application/xhtml+xml'} for mime in media.values()) > 1:
        result.omissions.append('Only the MIME-selected main HTML body is extracted; other HTML parts are retained')
    return result
