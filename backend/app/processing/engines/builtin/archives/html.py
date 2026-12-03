"""Static HTML to safe Markdown with archive-local resource binding."""
import codecs
import re

from bs4 import BeautifulSoup, Comment, NavigableString, Tag

from .output import plain
from .safety import ArchiveInvalid, ArchiveLimit


DANGEROUS = {'script', 'style', 'head', 'template', 'iframe', 'object', 'embed',
             'noscript', 'svg', 'math', 'form', 'input', 'button', 'base', 'link', 'meta'}
BLOCK = {'p', 'div', 'section', 'article', 'main', 'aside', 'header', 'footer', 'figure',
         'figcaption', 'blockquote', 'ul', 'ol', 'li', 'dl', 'dt', 'dd', 'table', 'pre',
         'h1', 'h2', 'h3', 'h4', 'h5', 'h6'}


def decode_html(data, member, container):
    encoding = None
    if container.metadata.get('format') == 'mhtml':
        encoding = next(item['charset'] for item in container.metadata['parts'] if item['member'] == member)
    if encoding:
        try:
            codec = codecs.lookup(encoding)
            if codec.name not in {'utf-8', 'utf-8-sig', 'ascii', 'iso8859-1', 'cp1252',
                                   'gb2312', 'gbk', 'gb18030', 'big5', 'shift_jis',
                                   'iso2022_jp', 'euc_jp', 'euc_kr', 'utf-16', 'utf-16-le', 'utf-16-be'}:
                raise ArchiveInvalid('unsupported MIME text charset')
            return data.decode(codec.name, errors='strict')
        except (LookupError, UnicodeError) as error:
            raise ArchiveInvalid('invalid MIME text charset') from error
    if data.startswith((b'\xff\xfe', b'\xfe\xff')):
        return data.decode('utf-16', errors='strict')
    declared = re.search(rb'(?:encoding\s*=\s*["\']|charset\s*=\s*["\']?)([a-zA-Z0-9_-]+)', data[:4096], re.I)
    if declared:
        encoding = declared.group(1).decode('ascii')
        try:
            return data.decode(encoding, errors='strict')
        except (LookupError, UnicodeError) as error:
            raise ArchiveInvalid('invalid HTML declared encoding') from error
    try:
        return data.decode('utf-8-sig', errors='strict')
    except UnicodeError as error:
        raise ArchiveInvalid('HTML without charset must be UTF-8') from error


def check_tree(soup, bounds):
    stack, count = [(soup, 0)], 0
    while stack:
        node, depth = stack.pop()
        count += 1
        if depth > bounds.depth or count > bounds.nodes:
            raise ArchiveLimit('HTML tree budget')
        if isinstance(node, Tag):
            stack.extend((child, depth + 1) for child in node.children)
        bounds.check()


def extract_html(output, member):
    bounds, container = output.bounds, output.container
    try:
        text = decode_html(container.members[member], member, container)
    except UnicodeError as error:
        raise ArchiveInvalid('invalid HTML encoding') from error
    if len(text) > bounds.text_chars:
        raise ArchiveLimit('HTML codepoint budget')
    soup = BeautifulSoup(text, 'html.parser')
    if not soup.find(True):
        raise ArchiveInvalid('HTML requires element structure')
    check_tree(soup, bounds)
    omitted = any(node.name in DANGEROUS - {'head', 'meta', 'link'} for node in soup.find_all(True))
    for node in list(soup.find_all(string=lambda s: isinstance(s, Comment))):
        node.extract()
    for node in list(soup.find_all(DANGEROUS)):
        if node.parent is not None:
            # Removing metadata is normal; executable/active structures are disclosed.
            omitted = omitted or node.name not in {'head', 'meta', 'link'}
            node.decompose()
    if omitted:
        output.diagnostic('safety_content_omitted', 'Scripts, styles and active HTML structures omitted', member=member)

    def inline(node):
        bounds.check()
        if isinstance(node, NavigableString):
            return plain(str(node)), str(node)
        if not isinstance(node, Tag):
            return '', ''
        if node.name == 'br':
            return '\n', '\n'
        if node.name == 'img':
            alt, reference = str(node.get('alt', '')), str(node.get('src', ''))
            target = container.resolve(member, reference)
            if target and container.media.get(target, '').startswith('image/'):
                return output.image(target, alt), alt
            output.diagnostic('safety_content_omitted', 'Uncaptured or unsafe image reference omitted', member=member)
            return plain(alt), alt
        pairs = [inline(child) for child in node.children]
        rendered, evidence = ''.join(p[0] for p in pairs), ''.join(p[1] for p in pairs)
        if node.name == 'a':
            reference = str(node.get('href', ''))
            # Captured chapter links keep their visible label. Navigation is by
            # manifest block; no untrusted URL is exposed to a Markdown renderer.
            target = container.resolve(member, reference)
            if target or reference.startswith('#'):
                container.metadata.setdefault('links', []).append({
                    'member': member, 'target_member': target or member,
                    'reference': reference, 'label': evidence})
            if reference and not target and not reference.startswith('#'):
                output.diagnostic('safety_content_omitted', 'External or unsafe link target omitted; visible label retained', member=member)
        if node.name in {'strong', 'b'}:
            rendered = '**' + rendered + '**'
        elif node.name in {'em', 'i'}:
            rendered = '*' + rendered + '*'
        return rendered, evidence

    def emit(nodes, prefix='', table=False):
        if table:
            rows, evidence = [], []
            for row in nodes[0].find_all('tr'):
                if row.find_parent('table') is not nodes[0]:
                    continue
                cells, texts = [], []
                for cell in row.find_all(['td', 'th'], recursive=False):
                    rendered, text = inline(cell)
                    attrs = ''
                    for key in ('rowspan', 'colspan'):
                        value = str(cell.get(key, '1'))
                        if not value.isdecimal() or not 1 <= int(value) <= 1000:
                            raise ArchiveInvalid('invalid HTML table span')
                        if int(value) != 1:
                            attrs += ' ' + key + '="' + value + '"'
                    cells.append('<' + cell.name + attrs + '>' + rendered.replace(chr(10), '<br>') + '</' + cell.name + '>')
                    texts.append(text.strip())
                if cells:
                    rows.append('<tr>' + ''.join(cells) + '</tr>')
                    evidence.extend(texts)
            output.emit(' '.join(evidence), member, rendered='<table>' + ''.join(rows) + '</table>', table=True)
            return
        pairs = [inline(node) for node in nodes]
        rendered = ''.join(p[0] for p in pairs).strip()
        evidence = ''.join(p[1] for p in pairs).strip()
        output.emit(evidence, member, rendered=rendered, prefix=prefix)

    def walk(node, depth=0):
        pending = []
        def flush():
            if pending:
                if any(str(n).strip() for n in pending):
                    emit(pending)
                pending.clear()
        for child in list(node.children):
            bounds.check()
            if isinstance(child, Tag) and child.name in BLOCK:
                flush()
                if child.name == 'table':
                    emit([child], table=True)
                elif re.fullmatch('h[1-6]', child.name):
                    emit([child], prefix='#' * int(child.name[1]) + ' ')
                elif child.name in {'p', 'pre', 'figcaption', 'dt', 'dd'}:
                    emit([child])
                elif child.name == 'li':
                    nested = child.find_all(['ul', 'ol'], recursive=False)
                    for item in nested:
                        item.extract()
                    emit([child], prefix='  ' * depth + '- ')
                    for item in nested:
                        walk(item, depth + 1)
                else:
                    walk(child, depth)
            else:
                pending.append(child)
        flush()

    before = len(output.segments)
    walk(soup.body or soup)
    if len(output.segments) == before:
        output.emit('', member)
