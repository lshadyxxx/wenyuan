"""Static HTML extraction; no browser, URL loader, or filesystem resolution."""
import re
from html import escape

from app.core.parsing_errors import ParserError
from app.processing.normalization.output import ParsedOutput
from .markdown import Images, body_text, decode_text


def parse(source, settings):
    from bs4 import BeautifulSoup, Comment, NavigableString, Tag
    text, diagnostics = decode_text(source.content, html=True, encoding=source.options.get('encoding'))
    soup = BeautifulSoup(text, 'html.parser')
    if not soup.find(True):
        raise ParserError('invalid_layout', 'HTML 缺少可验证的元素结构')
    for node in list(soup.find_all(string=lambda s: isinstance(s, Comment))):
        node.extract()
    for tag in list(soup.find_all(['script', 'style', 'head', 'template', 'iframe', 'object', 'embed', 'noscript'])):
        tag.decompose()
    images = Images(settings)
    image_alts = {}
    for image in soup.find_all('img'):
        alt, uri = str(image.get('alt', '')), str(image.get('src', ''))
        if uri.lower().startswith('data:'):
            name = images.data_uri(uri)
        else:
            name = images.fail(uri or 'empty-image-source', 'external_resource_not_imported')
        # Delimiters in authored alt remain text, not Markdown/HTML code.
        # Numeric references keep brackets/newlines inside one image token.
        literal_alt = ''.join(f'&#{ord(char)};' if char in '&<>[]`|' or ord(char) in (10, 13, 92) else char
                              for char in alt)
        replacement = NavigableString(f'![{literal_alt}]({name})' if name else literal_alt)
        image_alts[id(replacement)] = alt
        image.replace_with(replacement)
    units, segments, parts = [], [], []
    block = 0

    def source_text(node, *, strip_images=True):
        # Preserve actual authored alt, not generated image syntax or pixels.
        # Keep body_text's existing behavior for all ordinary source strings.
        values, pending = [], []
        clean = body_text if strip_images else str.strip
        for string in node.strings:
            if id(string) in image_alts:
                values.append(clean(' '.join(pending)))
                pending.clear()
                values.append(image_alts[id(string)].strip())
            elif string.strip():
                pending.append(str(string).strip())
        values.append(clean(' '.join(pending)))
        return ' '.join(value for value in values if value)

    def inline(node, *, html=False):
        if isinstance(node, NavigableString):
            # Image tokens are already inert; escape ordinary table text once.
            return str(node) if not html or id(node) in image_alts else escape(str(node))
        if not isinstance(node, Tag):
            return ''
        if node.name == 'br':
            return '\n'
        value = ''.join(inline(child, html=html) for child in node.children)
        if node.name in {'strong', 'b'}:
            return '**' + value + '**'
        if node.name in {'em', 'i'}:
            return '*' + value + '*'
        if node.name == 'code' and node.parent.name != 'pre':
            return '`' + value + '`'
        if node.name == 'a':
            uri = str(node.get('href', ''))
            if re.match(r'^(https?://|mailto:|#)', uri, re.I):
                target = uri.replace(')', '%29')
                return '[' + value + '](' + (escape(target) if html else target) + ')'
        return value

    def table(node):
        rows, evidence = [], []
        caption = node.find('caption', recursive=False)
        if caption:
            content = ' '.join(str(string).strip() if id(string) in image_alts else escape(str(string).strip())
                               for string in caption.strings if string.strip())
            rows.append('<caption>' + content + '</caption>')
            evidence.append(source_text(caption, strip_images=False))
        for row in node.find_all('tr'):
            if row.find_parent('table') is not node:
                continue
            cells, row_text = [], []
            for cell in row.find_all(['td', 'th'], recursive=False):
                attrs = ''
                for key in ('rowspan', 'colspan'):
                    value = str(cell.get(key, '1'))
                    if not value.isdecimal() or not 1 <= int(value) <= 10000:
                        raise ValueError('invalid table span')
                    if int(value) > 1:
                        attrs += f' {key}="{value}"'
                content = inline(cell, html=True).strip()
                cells.append(f'<{cell.name}{attrs}>' + content.replace('\n', '<br>') + f'</{cell.name}>')
                row_text.append(source_text(cell))
            if not cells:
                raise ValueError('table row has no cells')
            rows.append('<tr>' + ''.join(cells) + '</tr>')
            if any(row_text):
                evidence.append(' '.join(row_text))
        if not rows or not evidence:
            return '', []
        return '<table>\n' + '\n'.join(rows) + '\n</table>', evidence

    def emit(node, kind='paragraph', prefix=''):
        nonlocal block
        block += 1
        locator = {'kind': 'block', 'block_index': block, 'block_kind': kind}
        try:
            if kind == 'table':
                value, evidence = table(node)
            elif isinstance(node, Tag) and node.name == 'pre':
                body = node.get_text()
                fence = '`' * max(3, max((len(m.group()) + 1 for m in re.finditer(r'`+', body)), default=3))
                value, evidence = f'{fence}\n{body}\n{fence}', [body]
            else:
                value = inline(node).strip()
                evidence = [source_text(node)]
                value = prefix + value if value else ''
        except (ValueError, TypeError):
            segments.append({'locator': locator, 'status': 'failed', 'error_code': 'table_extraction_failed'})
            return
        if value:
            parts.append(value)
            units.extend({'text': item, 'locator': locator} for item in evidence if item.strip())
        segments.append({'locator': locator, 'status': 'ok' if value and any(s.strip() for s in evidence) else 'empty'})

    block_tags = {'p', 'h1', 'h2', 'h3', 'h4', 'h5', 'h6', 'table', 'pre', 'li', 'blockquote', 'figcaption', 'hr',
                  'div', 'section', 'main', 'article', 'aside', 'header', 'footer', 'figure', 'ul', 'ol', 'dl', 'dt', 'dd'}

    def walk(container, depth=0):
        pending = []
        def flush():
            if pending:
                # Move original nodes: reparsing would lose authored alt identity.
                fragment = soup.new_tag('div')
                for node in pending:
                    fragment.append(node)
                if fragment.get_text(strip=True):
                    emit(fragment)
                pending.clear()
        for node in list(container.children):
            if isinstance(node, Tag) and node.name in block_tags:
                flush()
                if node.name == 'table':
                    emit(node, 'table')
                elif node.name in {'p', 'pre', 'dt', 'dd', 'figcaption'} or re.fullmatch('h[1-6]', node.name):
                    emit(node, prefix=('#' * int(node.name[1]) + ' ') if node.name.startswith('h') and len(node.name) == 2 else '')
                elif node.name == 'li':
                    nested = node.find_all(['ul', 'ol'], recursive=False)
                    for child in nested:
                        child.extract()
                    parent = node.parent
                    if parent.name == 'ol':
                        start = str(parent.get('start', '1'))
                        ordinal = int(start) if start.lstrip('-').isdigit() else 1
                        ordinal += len(node.find_previous_siblings('li'))
                        prefix = f'{ordinal}. '
                    else:
                        prefix = '- '
                    emit(node, prefix='  ' * depth + prefix)
                    for child in nested:
                        walk(child, depth + 1)
                elif node.name == 'hr':
                    pass
                else:
                    walk(node, depth)
            else:
                pending.append(node)
        flush()

    walk(soup.body or soup)
    markdown = '\n\n'.join(parts)
    if not markdown.strip() or not any(s['status'] == 'ok' for s in segments):
        raise ParserError('invalid_markdown', 'HTML 没有可用正文')
    if len(markdown) > settings.parser_max_text_codepoints:
        raise ParserError('invalid_markdown', '正文超过处理上限')
    return ParsedOutput(markdown=markdown, resources=images.resources, units=units,
        segments=segments + list(images.states.values()), diagnostics=diagnostics + images.diagnostics,
        raw_artifact={'data': source.content, 'extension': 'html', 'media_type': 'text/html'})
