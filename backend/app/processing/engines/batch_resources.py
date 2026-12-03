"""Markdown same-upload resources: metadata matching, never filesystem/network I/O."""
import hashlib
import re
from html import unescape
from pathlib import PurePosixPath, PureWindowsPath
from urllib.parse import unquote, urlsplit

from app.core.parsing_errors import ParserError
from app.processing.normalization.output import ParseDiagnostic
from app.processing.normalization.result import image_is_readable


def relative_filename(reference):
    """Only a relative image destination can opt into Q20 filename matching."""
    decoded = unquote(unescape(reference))
    if not decoded or any(ord(c) < 32 or ord(c) == 127 for c in decoded):
        return None
    try:
        parsed = urlsplit(decoded)
    except ValueError:
        return None
    path = parsed.path
    # Parent directories are ignored only inside this batch match. No drive,
    # rooted path, backslash, or URI can enter the normalizer's batch exception.
    if (parsed.scheme or parsed.netloc or not path or path.startswith('/')
            or PureWindowsPath(path).drive or chr(92) in path or ':' in path
            or path.endswith(('/', '/.', '/..')) or path in {'.', '..'}):
        return None
    return PurePosixPath(path).name


def unresolved_batch_reference(target, diagnostics):
    """Require an explicit batch verdict; legacy/remote diagnostics cannot opt in."""
    return relative_filename(target) is not None and any(
        d['code'] in {'resource_missing', 'resource_ambiguous'}
        and d.get('details', {}).get('binding') == 'same_upload_batch'
        and d['details'].get('reference') == target for d in diagnostics)


def bind_batch_resources(output, files, read_original, settings):
    """Attach unique stored originals before saving the replay envelope.

    files contains application-owned source metadata, not paths to open. The
    callback reads only the selected stored original, independent of OCR state.
    Missing or ambiguous optional resources never add failed segments.
    """
    from app.processing.normalization.pipeline import image_targets

    output = output.model_copy(deep=True)
    by_name = {}
    for item in files:
        by_name.setdefault(item['filename'], []).append(item)
    resolved, originals = {}, {}
    total_bytes = sum(map(len, output.files.values()))
    for _, _, _, target in image_targets(output.markdown):
        if target in resolved or target in output.resources:
            continue
        filename = relative_filename(target)
        if filename is None:
            continue
        matches = by_name.get(filename, [])
        code = 'resource_ambiguous' if len(matches) > 1 else 'resource_missing'
        reason = '同批存在重名图片，保留原引用' if len(matches) > 1 else '同批未找到可用图片原件，保留原引用'
        name = None
        if len(matches) == 1 and filename in originals:
            name = originals[filename]
        elif len(matches) == 1:
            item = matches[0]
            if (len(output.files) >= settings.parser_max_archive_files
                    or total_bytes + item['source_size'] > settings.parser_max_expanded_bytes):
                raise ParserError('archive_budget_exceeded', '同批图片资源超出处理上限')
            try:
                data = read_original(item)
            except (OSError, KeyError, ParserError):
                data = b''
            if data and image_is_readable(data):
                suffix = PurePosixPath(filename).suffix.lower()
                name = 'images/batch-' + hashlib.sha256(filename.encode() + bytes([0]) + data).hexdigest() + suffix
                if name not in output.resources:
                    output.resources[name] = data
                    total_bytes += len(data)
            originals[filename] = name
        resolved[target] = name
        if name is None:
            output.diagnostics.append(ParseDiagnostic(code=code, message=reason, details={
                'binding': 'same_upload_batch', 'reference': target,
                'filename': filename, 'matches': len(matches)}))

    def replace(text):
        for start, end, _, target in reversed(image_targets(text)):
            if name := resolved.get(target):
                span = text[start:end]
                if span.startswith('!['):
                    at = span.index(target, span.index('](') + 2)
                    span = span[:at] + name + span[at + len(target):]
                else:
                    pattern = r'''(?i)(?<![a-z0-9_-])src\s*=\s*(?:"[^"]*"|'[^']*'|[^\s>]+)'''
                    span = re.sub(pattern, lambda m: m[0][:m[0].index('=') + 1] + '"' + name + '"', span, count=1)
                text = text[:start] + span + text[end:]
        return text

    output.markdown = replace(output.markdown)
    for unit in output.units:
        unit.text = replace(unit.text)
    return output
