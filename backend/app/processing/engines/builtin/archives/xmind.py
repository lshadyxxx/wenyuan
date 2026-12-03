"""Two explicit XMind families: JSON sheets/rootTopic and XML content 2.0."""
from .containers import Container
from .safety import ArchiveInvalid, ArchiveMismatch, json_document, local_name, xml

CONTENT_NS = 'urn:xmind:xmap:xmlns:content:2.0'
XHTML_NS = 'http://www.w3.org/1999/xhtml'


def xmind(files, bounds):
    if 'content.json' in files:
        document = json_document(files['content.json'], bounds)
        if not isinstance(document, list) or not document:
            raise ArchiveInvalid('XMind JSON requires a nonempty sheet array')
        result = Container(files, {'content.json': 'application/json'},
                           metadata={'format': 'xmind', 'family': 'content.json sheets/rootTopic', 'hierarchy': []})
        result.document = document
        result.member = 'content.json'
        if 'content.xml' in files:
            result.omissions.append('JSON content is authoritative; legacy XML fallback is not merged')
        for sheet in document:
            if not isinstance(sheet, dict) or not isinstance(sheet.get('rootTopic'), dict):
                raise ArchiveInvalid('XMind JSON sheet requires rootTopic')
        for _ in json_topics(result, bounds):
            pass
    elif 'content.xml' in files:
        root = xml(files['content.xml'], bounds)
        if root.tag != '{' + CONTENT_NS + '}xmap-content' or root.get('version') != '2.0':
            raise ArchiveInvalid('XMind legacy supports content XML namespace/version 2.0 only')
        sheets = root.findall('{' + CONTENT_NS + '}sheet')
        if not sheets or any(sheet.find('{' + CONTENT_NS + '}topic') is None for sheet in sheets):
            raise ArchiveInvalid('XMind XML requires sheets with root topics')
        result = Container(files, {'content.xml': 'application/xml'},
                           metadata={'format': 'xmind', 'family': 'content.xml 2.0', 'hierarchy': []})
        result.document = root
        result.member = 'content.xml'
    else:
        raise ArchiveMismatch('not a supported XMind container')
    for name in files:
        if name.startswith('resources/'):
            extension = name.rsplit('.', 1)[-1].lower()
            media = {'png': 'image/png', 'jpg': 'image/jpeg', 'jpeg': 'image/jpeg',
                     'gif': 'image/gif', 'webp': 'image/webp', 'bmp': 'image/bmp',
                     'tiff': 'image/tiff', 'svg': 'image/svg+xml'}.get(extension)
            if media:
                result.media[name] = media
    return result


def checked_text(value, name):
    if not isinstance(value, str):
        raise ArchiveInvalid('XMind ' + name + ' must be text')
    return value


def json_topics(container, bounds):
    for index, sheet in enumerate(container.document):
        sheet_path = f'$[{index}]'
        yield {'path': sheet_path + '.title', 'title': checked_text(sheet.get('title', ''), 'sheet title'),
               'depth': 0, 'parent': None, 'sheet': index, 'kind': 'sheet'}
        stack = [(sheet['rootTopic'], sheet_path + '.rootTopic', 0, None, 'attached')]
        while stack:
            topic, path, depth, parent, relation = stack.pop()
            bounds.check()
            if depth > bounds.depth or not isinstance(topic, dict):
                raise ArchiveInvalid('invalid XMind topic hierarchy')
            title = checked_text(topic.get('title', ''), 'topic title')
            labels = topic.get('labels', [])
            if isinstance(labels, str):
                labels = [labels]
            notes = topic.get('notes', {})
            if not isinstance(labels, list) or any(not isinstance(v, str) for v in labels) or not isinstance(notes, dict):
                raise ArchiveInvalid('invalid XMind labels or notes')
            plain, html = notes.get('plain', {}), notes.get('html', {})
            if not isinstance(plain, dict) or not isinstance(html, dict):
                raise ArchiveInvalid('invalid XMind notes')
            image = topic.get('image', {})
            if not isinstance(image, dict):
                raise ArchiveInvalid('invalid XMind image')
            yield {'path': path, 'title': title, 'depth': depth, 'parent': parent, 'sheet': index,
                   'relation': relation, 'kind': 'topic', 'labels': labels,
                   'notes': checked_text(plain.get('content', ''), 'plain notes'),
                   'html_notes': checked_text(html.get('content', ''), 'HTML notes'),
                   'image': checked_text(image.get('src', ''), 'image source'),
                   'href': checked_text(topic.get('href', ''), 'hyperlink')}
            children = topic.get('children', {})
            if not isinstance(children, dict):
                raise ArchiveInvalid('invalid XMind children')
            tasks = []
            for kind, topics in children.items():
                if kind not in {'attached', 'detached', 'summary', 'callout'} or not isinstance(topics, list):
                    raise ArchiveInvalid('unsupported XMind children schema')
                tasks.extend((child, path + f'.children.{kind}[{i}]', depth + 1, path, kind)
                             for i, child in enumerate(topics))
            stack.extend(reversed(tasks))


def xml_topics(container, bounds):
    ns = '{' + CONTENT_NS + '}'
    def text(node, name):
        child = node.find(ns + name)
        return ''.join(child.itertext()) if child is not None else ''
    for sheet_index, sheet in enumerate(container.document.findall(ns + 'sheet')):
        yield {'title': text(sheet, 'title'), 'depth': 0, 'parent': None,
               'sheet': sheet_index, 'kind': 'sheet', 'path': f'sheet[{sheet_index}]'}
        root = sheet.find(ns + 'topic')
        stack = [(root, 0, None, f'sheet[{sheet_index}]/topic', 'attached')]
        while stack:
            topic, depth, parent, path, relation = stack.pop()
            bounds.check()
            notes = topic.find(ns + 'notes')
            note_text, html_notes = '', ''
            if notes is not None:
                plain_node = notes.find(ns + 'plain')
                if plain_node is not None:
                    note_text = ''.join(plain_node.itertext())
                elif list(notes):
                    from xml.etree.ElementTree import tostring
                    html_notes = ''.join(tostring(child, encoding='unicode') for child in notes)
            image = topic.find('{' + XHTML_NS + '}img')
            href = next((value for key, value in topic.attrib.items() if local_name(key) == 'href'), '')
            yield {'title': text(topic, 'title'), 'depth': depth, 'parent': parent, 'sheet': sheet_index,
                   'kind': 'topic', 'path': path, 'relation': relation,
                   'labels': [''.join(label.itertext()) for label in topic.findall(ns + 'labels/' + ns + 'label')],
                   'notes': note_text, 'html_notes': html_notes,
                   'image': next((value for key, value in image.attrib.items() if local_name(key) in {'src', 'href'}), '') if image is not None else '', 'href': href}
            tasks = []
            for group_index, group in enumerate(topic.findall(ns + 'children/' + ns + 'topics')):
                kind = group.get('type', 'attached')
                if kind not in {'attached', 'detached', 'summary', 'callout'}:
                    raise ArchiveInvalid('unsupported XMind XML topic relation')
                tasks.extend((child, depth + 1, path, path + f'/children[{group_index}]/topic[{i}]', kind)
                             for i, child in enumerate(group.findall(ns + 'topic')))
            stack.extend(reversed(tasks))


def extract_xmind(output):
    from bs4 import BeautifulSoup
    from .html import DANGEROUS, check_tree
    container = output.container
    topics = json_topics(container, output.bounds) if container.member.endswith('.json') else xml_topics(container, output.bounds)
    for topic in topics:
        is_json = container.member.endswith('.json')
        locator = {'kind': 'json_path', 'path': topic['path']} if is_json else None
        prefix = '# ' if topic['kind'] == 'sheet' else '  ' * topic['depth'] + '- '
        locator = output.emit(topic['title'], container.member, prefix=prefix, locator=locator)
        container.metadata['hierarchy'].append({key: topic[key] for key in ('path', 'parent', 'depth', 'sheet', 'kind')}
                                               | {'locator': locator, 'relation': topic.get('relation', 'sheet')})
        extras = []
        if topic.get('labels'):
            extras.append(('.labels', ', '.join(topic['labels'])))
        if topic.get('notes'):
            extras.append(('.notes.plain.content', topic['notes']))
        elif topic.get('html_notes'):
            soup = BeautifulSoup(topic['html_notes'], 'html.parser')
            check_tree(soup, output.bounds)
            # ElementTree serializes legacy XHTML with namespace prefixes.
            # Strip only those names, then sanitize every active local tag.
            for node in soup.find_all(True):
                node.name = node.name.rsplit(':', 1)[-1].lower()
            for node in list(soup.find_all(DANGEROUS)):
                if node.parent is not None:
                    node.decompose()
            extras.append(('.notes.html.content', soup.get_text(' ', strip=True)))
            output.diagnostic('safety_content_omitted', 'Rich XMind notes converted to text; active structures omitted', locator)
        for suffix, text in extras:
            extra_locator = {'kind': 'json_path', 'path': topic['path'] + suffix} if is_json else None
            output.emit(text, container.member, prefix='  ' * (topic['depth'] + 1), locator=extra_locator)
        if topic.get('href'):
            output.diagnostic('safety_content_omitted', 'XMind hyperlink target omitted; topic title retained', locator)
        image = topic.get('image', '')
        if image:
            reference = image.removeprefix('xap:')
            target = container.resolve(container.member, reference)
            if target and target in container.media:
                output.parts.append(output.image(target, 'Topic image'))
            else:
                output.diagnostic('safety_content_omitted', 'Uncaptured XMind image omitted', locator)
    output.diagnostic('coverage_limited', 'XMind extraction preserves sheet/topic hierarchy, titles, notes, labels and safe images; layout, relationships, boundaries, markers and attachments are not interpreted')
