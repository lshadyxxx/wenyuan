"""Split large HTML tables at actual row-group boundaries, never inside cells.

Headers are copied from the same table. No missing cell or span is inferred.
Unsupported/malformed layouts remain intact for explicit downstream limits.
"""
import re
from html.parser import HTMLParser

LIMIT = 7500


class Rows(HTMLParser):
    def __init__(self, text):
        super().__init__(convert_charrefs=False)
        self.text = text
        self.lines = [0] + [m.end() for m in re.finditer('\n', text)]
        self.rows = []
        self.row = None
        self.header = False
        self.depth = 0
        self.unsupported = False
        self.opening = ''

    def at(self):
        line, col = self.getpos()
        return self.lines[line - 1] + col

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == 'table':
            self.depth += 1
            if self.depth > 1: self.unsupported = True
            else: self.opening = self.get_starttag_text()
        elif tag == 'thead': self.header = True
        elif tag == 'tfoot': self.unsupported = True
        elif tag == 'tr':
            if self.row is not None: self.unsupported = True
            self.row = dict(start=self.at(), header=self.header, span=1)
        elif tag in {'td', 'th'} and self.row is not None:
            if tag == 'th': self.row['header'] = True
            try:
                span = int(attrs.get('rowspan', '1'))
                if span < 1: self.unsupported = True
                self.row['span'] = max(self.row['span'], span)
            except ValueError: self.unsupported = True

    def handle_endtag(self, tag):
        if tag == 'table': self.depth -= 1
        elif tag == 'thead': self.header = False
        elif tag == 'tr' and self.row is not None:
            self.row['end'] = self.text.index('>', self.at()) + 1
            self.rows.append(self.row)
            self.row = None


def split_large_table(text, limit=LIMIT):
    if len(text) <= limit: return text
    reader = Rows(text)
    try:
        reader.feed(text); reader.close()
    except (ValueError, AssertionError): return text
    if reader.unsupported or reader.row is not None or reader.depth or not reader.rows: return text
    # Only whitespace and section wrappers may be discarded between rows.
    remainder, last = '', 0
    for row in reader.rows:
        remainder += text[last:row['start']]; last = row['end']
    remainder += text[last:]
    if re.sub(r'</?(?:table|thead|tbody)\b[^>]*>', '', remainder, flags=re.I).strip(): return text
    count = 0
    while count < len(reader.rows) and reader.rows[count]['header']: count += 1
    headers, body = reader.rows[:count], reader.rows[count:]
    if not body or any(row['header'] for row in body): return text
    if any(i + row['span'] > count for i, row in enumerate(headers)): return text
    header = ''.join('\n' + text[row['start']:row['end']] for row in headers)
    prefix = reader.opening + ('<thead>' + header + '</thead>' if header else '') + '<tbody>'
    suffix = '</tbody></table>'
    groups, start, end = [], 0, 0
    for i, row in enumerate(body):
        end = max(end, i + row['span'])
        if end > len(body): return text
        if i + 1 == end:
            groups.append(''.join('\n' + text[r['start']:r['end']] for r in body[start:end])); start = end
    if start != len(body): return text
    pieces, current = [], ''
    for group in groups:
        if current and len(prefix) + len(current) + len(group) + len(suffix) > limit:
            pieces.append(prefix + current + suffix); current = ''
        current += group
    if current: pieces.append(prefix + current + suffix)
    return '\n\n'.join(pieces)