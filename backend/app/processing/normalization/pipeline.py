"""Versioned, source-grounded transformations; raw files are never changed.

HTML parsing uses the standard library. Complex cells retain semantic HTML
as the Go converter's fallback does; rendering/sanitizing belongs to 04-D.
"""
import re
import hashlib
from base64 import urlsafe_b64encode
from contextlib import nullcontext
from html.parser import HTMLParser

from app.processing.normalization.result import validate_result
from app.processing.normalization.source import remap

PIPELINE_VERSION = 'source-result-v8'
TABLE = re.compile(r'<table\b[^>]*>.*?</table>', re.I | re.S)
FENCE = re.compile(r'(?:```|~~~)[^\n]*\n.*?(?:```|~~~)', re.S)
LAYOUT = re.compile(r'''\s+(?:style|class|align|valign|width|height|bgcolor)\s*=\s*(?:"[^"]*"|'[^']*'|[^\s>]+)''', re.I | re.S)
SPAN = re.compile(r'''\b(?:row|col)span\s*=\s*["']?(?:[2-9]|\d{2,})''', re.I)
ESCAPED_IMAGE = re.compile(r'!\\\[(.*?)\\?\]\(([^()\n]*(?:\([^)]*\)[^()\n]*)*)\)')


class TableReader(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.rows, self.cell, self.row = [], None, None
        self.complex = False
        self.stack = []
        self.in_thead = False
        self.headers, self.alignments = [], []
        self.row_header, self.row_alignments = 0, []
        self.caption, self.in_caption = [], False
        self.in_code = False

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == 'table' and attrs.get('role') == 'presentation':
            self.complex = True
        if tag == 'thead':
            self.in_thead = True
        elif tag == 'caption':
            self.in_caption = True
        elif tag == 'tr':
            self.row = []
            self.row_header, self.row_alignments = (2 if self.in_thead else 0), []
        elif tag in {'td','th'}:
            self.cell = []
            if tag == 'th':
                self.row_header = max(self.row_header, 1)
            self.row_alignments.append(attrs.get('align',''))
        elif self.cell is not None:
            if tag in {'br','ul','ol','li','table','pre','script','style','iframe','hr','blockquote','h1','h2','h3','h4','h5','h6'}:
                self.complex = True
            if tag in {'p', 'div'}:
                self.cell.append('\n\n')
            elif tag in {'b','strong','i','em','code'}:
                marker = {'b':'**','strong':'**','i':'*','em':'*','code':'`'}[tag]
                self.cell.append(marker)
                if tag == 'code':
                    self.in_code = True
            elif tag == 'img':
                self.cell.append(f"![{attrs.get('alt','')}]({attrs.get('src','')})")
            elif tag == 'a':
                self.cell.append('[')
                self.stack.append(attrs.get('href',''))

    def handle_endtag(self, tag):
        if tag == 'thead':
            self.in_thead = False
        elif tag == 'caption':
            self.in_caption = False
        elif tag in {'td','th'} and self.cell is not None:
            # Collapse adjacent inline-node whitespace, retaining literal code.
            content = re.sub(r'(`+).*?\1| {2,}', lambda m: m.group() if m.group(1) else ' ', ''.join(self.cell).strip(), flags=re.S)
            if '\n' in content:
                self.complex = True
            if self.row is not None:
                self.row.append(content)
            self.cell = None
        elif tag == 'tr' and self.row is not None:
            self.rows.append(self.row)
            self.headers.append(self.row_header)
            self.alignments.append(self.row_alignments)
            self.row = None
        elif self.cell is not None:
            if tag in {'p', 'div'}:
                self.cell.append('\n\n')
            elif tag in {'b','strong','i','em','code'}:
                self.cell.append({'b':'**','strong':'**','i':'*','em':'*','code':'`'}[tag])
                if tag == 'code':
                    self.in_code = False
            elif tag == 'a' and self.stack:
                self.cell.append('](' + self.stack.pop() + ')')

    def handle_data(self, data):
        if self.cell is not None:
            if not self.in_code:
                data = re.sub(r'\s+', ' ', data).replace('<','&lt;').replace('>','&gt;')
                # Source base/commonmark text escaping and table pipe escaping;
                # generated inline markup is kept separate from text nodes.
                data = re.sub(r'\\|\||[*_](?=\S)|\[(?=[^\n]*\])', lambda m: '\\' + m.group(), data)
            self.cell.append(data)
        elif self.in_caption:
            self.caption.append(re.sub(r'\s+', ' ', data))


def normalize_one(block, *, caption_first=False):
    reader = TableReader()
    # Generated Markdown image labels already encode literal delimiters. Keep
    # those entities through HTMLParser's decode step and table text escaping.
    # Otherwise an authored ] becomes image syntax and breaks resource binding.
    protected = block
    for start, end, alt, target in reversed(image_targets(block)):
        if block[start:start+2] == '![' and '&' in alt:
            label_end = start + 2 + len(alt)
            protected = protected[:start+2] + alt.replace('&', '&amp;') + protected[label_end:]
    reader.feed(protected)
    if not SPAN.search(block) and not reader.complex and any(reader.rows):
        # html-to-markdown/v2's default table plugin keeps an empty header when
        # no th/thead exists and pads by Unicode rune count, before image binding.
        header = reader.headers.index(max(reader.headers)) if any(reader.headers) else None
        rows = [reader.rows[header] if header is not None else [],
            *(row for i,row in enumerate(reader.rows) if i != header)]
        alignments = reader.alignments[header if header is not None else 0]
        widths = [max(1, *(len(row[i]) for row in rows if i < len(row))) for i in range(max(map(len,rows)))]
        lines = ['| ' + ' | '.join((row[i] if i < len(row) else '').ljust(width) for i,width in enumerate(widths)) + ' |' for row in rows]
        separators = []
        for i,width in enumerate(widths):
            alignment = alignments[i] if i < len(alignments) else ''
            separators.append((':' if alignment in {'left','center'} else '-') + '-' * width + (':' if alignment in {'right','center'} else '-'))
        lines.insert(1, '|' + '|'.join(separators) + '|')
        caption = ''.join(reader.caption).strip()
        # Source unescapes image syntax after calculating column widths.
        value = '\n'.join(lines)
        if caption:
            value = caption + '\n\n' + value if caption_first else value + '\n\n' + caption
        return ESCAPED_IMAGE.sub(r'![\1](\2)', value)
    return re.sub(r'(?<!\n)<tr\b', '\n<tr', LAYOUT.sub('',block), flags=re.I).strip()


def normalize_tables(text, counts=None, preserve_ranges=(), *, caption_first=False):
    fences = [m.span() for m in FENCE.finditer(text)]
    output, last = '', 0
    for match in TABLE.finditer(text):
        output += text[last:match.start()]
        if any(a <= match.start() < b for a,b in fences):
            output += match.group()
            last = match.end()
            continue
        # Verified native Office matrices keep their real HTML header/cell shape;
        # generic td-only conversion would insert a synthetic blank GFM header.
        preserve = any(begin <= match.start() and match.end() <= end for begin, end in preserve_ranges)
        normalized = LAYOUT.sub('', match.group()).strip() if preserve else normalize_one(match.group(), caption_first=caption_first)
        if normalized.lower().startswith('<table'):
            from app.processing.normalization.large_tables import split_large_table
            normalized = split_large_table(normalized)
        if counts is not None:
            key = 'tables_retained_html' if normalized.lower().startswith('<table') else 'tables_converted_gfm'
            counts[key] = counts.get(key, 0) + 1
            counts['html_tables'] = counts.get('html_tables', 0) + 1
        output = output.rstrip('\n') + '\n\n' + normalized + '\n\n'
        last = match.end()
        while last < len(text) and text[last] == '\n':
            last += 1
    return output + text[last:]


def process_result(data, page_count, settings, resource_url, observe=None):
    stage = observe or (lambda name: nullcontext({}))
    with stage('structure') as counts:
        result = validate_result(data, page_count, settings)
        counts.update(archive_files=len(result['files']), source_segments=len(result['segments']),
            layout_blocks=result['layout_blocks'], markdown_codepoints=len(result['markdown']),
            image_files=len(result['readable_images']), readable_image_files=sum(result['readable_images'].values()),
            unreadable_image_files=sum(not v for v in result['readable_images'].values()))
        if page_count is not None:
            counts['source_pages'] = page_count
        if result['parsed_pages'] is not None:
            counts['reported_pages'] = result['parsed_pages']
    old = result['markdown']
    with stage('tables') as counts:
        counts.update(html_tables=0, tables_converted_gfm=0, tables_retained_html=0)
        preserve_ranges = [(item['start'], item['end']) for item in result['locations']
            if item.get('source_id') == 'mineru:office:table']
        # Builtin HTML units follow original caption-before-row DOM order.
        # Other producers retain the source converter's default presentation.
        result['markdown'] = normalize_tables(old, counts, preserve_ranges,
            caption_first=result['output'].raw_artifact.extension == 'html')
    with stage('image_binding') as counts:
        result['markdown'],result['resources'] = resolve_images(result['markdown'],result,resource_url)
        resources = result['resources']
        counts.update(image_references=len(resources), bound_image_references=sum(r['state'] == 'stored' for r in resources),
            referenced_image_files=len({r['name'] for r in resources if r['state'] == 'stored'}))
        for state, metric in {'filtered_icon':'filtered', 'missing':'missing', 'unreadable':'unreadable',
                'unsafe_path':'unsafe', 'external_not_imported':'external', 'unsupported_image_type':'unsupported'}.items():
            counts[metric + '_image_references'] = sum(r['state'] == state for r in resources)
    with stage('source_mapping') as counts:
        result['locations'] = remap(result['locations'], old, result['markdown'])
        for resource in result['resources']:
            at = resource['start']
            resource['source_locations'] = [dict(v) for v in result['locations'] if v['start'] <= at < v['end']]
        counts.update(mapped_blocks=len(result['locations']), bbox_blocks=sum(bool(v.get('bbox')) for v in result['locations']))
    result['warnings'] = sorted(set(result['warnings'] + ['image_' + r['state'] for r in result['resources'] if r['state'] != 'stored']))
    result['pipeline_version'] = PIPELINE_VERSION
    return result

def image_targets(text):
    """Yield complete Markdown/HTML image spans outside fenced examples."""
    fences = [m.span() for m in FENCE.finditer(text)]
    def outside(at):
        return not any(a <= at < b for a,b in fences)
    spans = []
    for match in re.finditer(r'!\[([^\]\n]*)\]\(',text):
        if not outside(match.start()):
            continue
        i, depth, escape = match.end(), 1, False
        while i < len(text) and text[i] != '\n':
            value = text[i]
            if escape:
                escape = False
            elif value == '\\':
                escape = True
            elif value == '(':
                depth += 1
            elif value == ')':
                depth -= 1
                if depth == 0:
                    raw = text[match.end():i].strip()
                    if raw.startswith('<') and '>' in raw:
                        target = raw[1:raw.index('>')]
                    else:
                        target = re.split(r'''\s+["']''',raw,maxsplit=1)[0]
                    spans.append((match.start(),i+1,match.group(1),target))
                    break
            i += 1
    for match in re.finditer(r'<img\b[^>]*>',text,re.I):
        if outside(match.start()):
            reader = ImageTag(); reader.feed(match.group())
            spans.append((match.start(),match.end(),reader.alt,reader.src))
    return sorted(spans)


class ImageTag(HTMLParser):
    src = ''
    alt = ''
    def handle_starttag(self,tag,attrs):
        attrs = dict(attrs)
        self.src,self.alt = attrs.get('src',''),attrs.get('alt','')


def resolve_images(text, result, resource_url):
    from html import unescape
    from io import BytesIO
    from pathlib import PurePosixPath
    from urllib.parse import unquote, urlsplit
    from PIL import Image
    from app.core.parsing_errors import ParserError
    from app.processing.normalization.result import safe_name
    from app.processing.engines.batch_resources import unresolved_batch_reference
    resources, replacements = [], []
    for start,end,alt,target in image_targets(text):
        name, url, media, width, height = None,None,None,None,None
        decoded = unquote(unescape(target))
        parsed = urlsplit(decoded)
        batch_unresolved = unresolved_batch_reference(target, result.get('diagnostics', []))
        if batch_unresolved:
            state = 'missing'
        elif parsed.scheme or parsed.netloc:
            state = 'external_not_imported'
        else:
            try:
                # Validate the relative component before joining: no traversal
                # within even this archive, Windows drives or absolute paths.
                relative = safe_name(parsed.path)
                name = safe_name(str(PurePosixPath(result['markdown_name']).parent / relative))
                if name not in result['files']:
                    state = 'missing'
                elif not result['readable_images'].get(name,False):
                    state = 'unreadable'
                else:
                    with Image.open(BytesIO(result['files'][name])) as image:
                        width,height = image.size
                        media = Image.MIME.get(image.format)
                    if media not in {'image/png','image/jpeg','image/webp','image/gif','image/bmp','image/tiff'}:
                        state = 'unsupported_image_type'
                    elif width < 64 and height < 64:
                        state = 'filtered_icon'
                    else:
                        state = 'stored'
                        url = resource_url(name)
            except (ParserError,ValueError):
                state = 'unsafe_path'
        # The transport URL is generation-scoped, but must not inflate evidence
        # before chunking. The manifest resolves this opaque, fixed-width handle
        # to the validated private URL at the rendering boundary.
        reference = 'resource://' + urlsafe_b64encode(hashlib.sha256(name.encode()).digest()[:16]).decode().rstrip('=') if url else None
        resources.append({'name':name,'state':state,'reference':reference,'url':url,'media_type':media,'width':width,'height':height,'start':start})
        # Match the source resolver's safe unresolved references (including
        # filtered icons). Only manifest-bound resources may load in preview.
        # Unsafe and external destinations still degrade to plain captions.
        escaped_alt = alt.replace('[',r'\[').replace(']',r'\]')
        replacement = f'![{escaped_alt}]({reference})' if reference else alt
        if batch_unresolved or state in {'filtered_icon', 'missing', 'unreadable', 'unsupported_image_type'}:
            replacement = text[start:end]
        replacements.append((start,end,replacement))
    delta = 0
    for resource,(start,end,replacement) in zip(resources,replacements):
        resource['start'],resource['end'] = start+delta,start+delta+len(replacement)
        delta += len(replacement)-(end-start)
    for start,end,replacement in reversed(replacements):
        text = text[:start]+replacement+text[end:]
    return text,resources
