"""Local Markdown pipeline: source table conventions, embedded images, no I/O."""
import base64
import binascii
import codecs
import hashlib
import re
import unicodedata
from urllib.parse import unquote_to_bytes

from app.core.parsing_errors import ParserError
from app.processing.normalization.output import ParsedOutput
from app.processing.normalization.result import image_is_readable


def decode_text(data, *, html=False, encoding=None):
    """BOM wins; explicit declarations never silently fall back."""
    selected = next((name for bom, name in (
        (codecs.BOM_UTF32_LE, 'utf-32'), (codecs.BOM_UTF32_BE, 'utf-32'),
        (codecs.BOM_UTF8, 'utf-8-sig'), (codecs.BOM_UTF16_LE, 'utf-16'),
        (codecs.BOM_UTF16_BE, 'utf-16')) if data.startswith(bom)), None)
    provenance = 'bom' if selected else 'override' if encoding else 'default'
    selected = selected or encoding
    if not selected and html:
        # Inspect declarations, not arbitrary charset= strings in body content.
        head = data[:65536].decode('ascii', errors='ignore')
        from bs4 import BeautifulSoup
        for meta in BeautifulSoup(head, 'html.parser').find_all('meta'):
            declared = meta.get('charset')
            if not declared and str(meta.get('http-equiv', '')).lower() == 'content-type':
                match = re.search(r'charset\s*=\s*["\']?([\w.-]+)', str(meta.get('content', '')), re.I)
                declared = match.group(1) if match else None
            if declared:
                selected, provenance = str(declared), 'meta_charset'
                break
    for candidate in (selected,) if selected else ('utf-8', 'gb18030', 'big5'):
        try:
            canonical = codecs.lookup(candidate).name
            text = data.decode(candidate, errors='strict')
            if any((unicodedata.category(c) == 'Cc' and c not in '\t\r\n\f') or c == '�' for c in text):
                raise UnicodeError('unreadable characters')
        except (UnicodeError, LookupError, ValueError, TypeError):
            if selected:
                break
            continue
        fallback = not selected and candidate != 'utf-8'
        origin = 'candidate_fallback' if fallback else provenance
        diagnostics = [{'code': 'encoding_selected', 'severity': 'info',
            'message': '已按明确编码读取正文', 'details': {'encoding': canonical, 'source': origin}}]
        if fallback:
            diagnostics.append({'code': 'encoding_fallback', 'message': '正文采用候选编码回退，请核对或改选编码',
                'details': {'encoding': canonical, 'source': origin}})
        return text.replace('\r\n', '\n').replace('\r', '\n'), diagnostics
    raise ParserError('invalid_markdown', '正文无法按声明或明确候选编码可靠解码')


def format_tables(text):
    """Port MarkdownTableUtil conventions, retaining each original line number."""
    rows = []
    for number, line in enumerate(text.split('\n'), 1):
        stripped = line.lstrip(' \t')
        if stripped.startswith('|') and line.rstrip(' \t').endswith('|') and stripped.strip() != '|':
            cells = stripped.strip().split('|')[1:-1]
            cells = [c.strip() for c in cells]
            if cells:
                if all(re.fullmatch('[:-]+', c) for c in cells):
                    cells = [(':' if c.startswith(':') else '') + '---' + (':' if c.endswith(':') else '') for c in cells]
                line = line[:len(line) - len(stripped)] + '| ' + ' | '.join(cells) + ' |'
        rows.append((line, number))
    out, at = [], 0
    def cells(line):
        parts = line.strip().split('|')
        if parts and not parts[0].strip():
            parts = parts[1:]
        if parts and not parts[-1].strip():
            parts = parts[:-1]
        return [c.strip() for c in parts]
    def is_row(line):
        return line.strip().startswith('|') and '|' in line.strip()[1:]
    def separator(line):
        return all(re.fullmatch(':?-{3,}:?', c) for c in cells(line))
    while at < len(rows):
        if not is_row(rows[at][0]):
            out.append(rows[at]); at += 1
            continue
        block = []
        while at < len(rows) and is_row(rows[at][0]):
            block.append(rows[at]); at += 1
        while block and all(c == '' for c in cells(block[0][0])):
            block.pop(0)
        if block and separator(block[0][0]):
            block.pop(0)
        if len(block) >= 2 and not separator(block[1][0]):
            block.insert(1, ('| ' + ' | '.join('---' for _ in cells(block[0][0])) + ' |', block[0][1]))
        out.extend(block)
    return out


class Images:
    """Content-addressed embedded resources with one status per resource."""
    def __init__(self, settings):
        self.settings = settings
        self.resources, self.states, self.diagnostics = {}, {}, []
        self.total_bytes = 0

    def fail(self, reference, code='resource_missing'):
        name = 'images/missing-' + hashlib.sha256(reference.encode()).hexdigest()[:24]
        self.states[name] = {'locator': {'kind': 'image', 'resource': name}, 'status': 'failed', 'error_code': code}
        self.diagnostics.append({'code': 'resource_missing', 'message': '图片无法提取，正文仍保留，请检查原资源',
            'locator': {'kind': 'image', 'resource': name}, 'details': {'reference': reference[:500]}})
        return ''

    def add(self, data, extension, reference):
        if not image_is_readable(data):
            return self.fail(reference, 'unreadable_image')
        extension = extension.lower().lstrip('.')
        if extension not in {'png', 'jpg', 'jpeg', 'gif', 'webp', 'bmp', 'tif', 'tiff'}:
            return self.fail(reference, 'unsupported_image')
        name = 'images/' + hashlib.sha256(data).hexdigest() + '.' + extension
        if name not in self.resources:
            if len(self.resources) >= self.settings.parser_max_archive_files or self.total_bytes + len(data) > self.settings.parser_max_expanded_bytes:
                raise ParserError('archive_budget_exceeded', '图片资源超出处理上限')
            self.resources[name] = data
            self.total_bytes += len(data)
            self.states[name] = {'locator': {'kind': 'image', 'resource': name}, 'status': 'ok'}
        return name

    def data_uri(self, uri):
        try:
            header, payload = uri.split(',', 1)
            match = re.fullmatch(r'data:image/([\w.+-]+)((?:;[^,]*)?)', header, re.I)
            if not match:
                raise ValueError
            # Enforce the decoded budget before allocating a base64 output.
            if len(payload) > 4 * self.settings.parser_max_expanded_bytes:
                raise ParserError('archive_budget_exceeded', '内嵌图片超过处理上限')
            data = base64.b64decode(unquote_to_bytes(payload), validate=True) if ';base64' in match.group(2).lower() else unquote_to_bytes(payload)
            return self.add(data, match.group(1), 'data:' + hashlib.sha256(uri.encode()).hexdigest())
        except (ValueError, binascii.Error):
            return self.fail('data:' + hashlib.sha256(uri.encode()).hexdigest(), 'invalid_image_data')


def body_text(text):
    """Image references alone do not constitute extracted body (Q22/Q27)."""
    return re.sub(r'!\[[^\]]*\]\([^)]*\)', '', text).strip()


def parse(source, settings):
    text, diagnostics = decode_text(source.content, encoding=source.options.get('encoding'))
    images = Images(settings)
    rows = format_tables(text)
    output, units, segments = [], [], []
    pattern = re.compile(r'!\[(.*?)\]\((data:image/[^)]+)\)')
    for line, number in rows:
        def replace(match):
            name = images.data_uri(match.group(2))
            return f'![{match.group(1)}]({name})' if name else match.group(1)
        line = pattern.sub(replace, line)
        output.append(line)
        locator = {'kind': 'line', 'line_start': number, 'line_end': number}
        evidence = body_text(line)
        if evidence:
            units.append({'text': evidence, 'locator': locator})
        if not segments or segments[-1]['locator'] != locator:
            segments.append({'locator': locator, 'status': 'ok' if body_text(line) else 'empty'})
    markdown = '\n'.join(output)
    if not markdown.strip() or not any(re.search(r'[^\s|:\-]', body_text(line)) for line in output):
        raise ParserError('invalid_markdown', 'Markdown 没有可用正文')
    if len(markdown) > settings.parser_max_text_codepoints:
        raise ParserError('invalid_markdown', '正文超过处理上限')
    return ParsedOutput(markdown=markdown, resources=images.resources, units=units,
        segments=segments + list(images.states.values()), diagnostics=diagnostics + images.diagnostics,
        raw_artifact={'data': source.content, 'extension': 'md', 'media_type': 'text/markdown'})
