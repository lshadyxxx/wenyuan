"""Independent acceptance citation oracle; intentionally no production helper import."""
import re


def prose_only(text):
    chars=list(text)
    fence=None
    offset=0
    def hide(a,b):
        for i in range(a,b):
            if chars[i] not in '\r\n':
                chars[i]=' '
    for line in text.splitlines(keepends=True):
        mark=re.match(r' {0,3}(`{3,}|~{3,})(.*)',line)
        if fence:
            hide(offset,offset+len(line))
            if mark and mark[1][0]==fence[0] and len(mark[1])>=fence[1] and not mark[2].strip():
                fence=None
        elif mark and (mark[1][0]!='`' or '`' not in mark[2]):
            fence=(mark[1][0],len(mark[1]))
            hide(offset,offset+len(line))
        offset+=len(line)
    body=''.join(chars)
    at=0
    while at<len(body):
        if body[at]!='`':
            at+=1
            continue
        begin=at
        while at<len(body) and body[at]=='`':
            at+=1
        width=at-begin
        closer=re.search(r'(?<!`)`{'+str(width)+r'}(?!`)',body[at:])
        if closer:
            end=at+closer.end()
            hide(begin,end)
            at=end
    return ''.join(chars)


class CitationOracle:
    marker=re.compile(r'(?<!\[)\[([1-9][0-9]*)\](?!\])')

    def finditer(self,text):
        prose=prose_only(text)
        for match in self.marker.finditer(prose):
            start=match.start()
            slashes=0
            while start-slashes>0 and prose[start-slashes-1]=='\\':
                slashes+=1
            if slashes%2:
                continue
            previous=prose[start-1] if start else ''
            unit_suffix = prose[:start].endswith(('°C','°F'))
            if not unit_suffix and previous and previous.isascii() and (previous.isalnum() or previous in '_.$'):
                continue
            # Chained path indexes differ from adjacent citations [1][2].
            if previous==']' and re.search(r'[A-Za-z_$][A-Za-z0-9_.$]*(?:\[[0-9]+\])+$',prose[:start]):
                continue
            yield match

    def findall(self,text):
        return [m.group(1) for m in self.finditer(text)]


CITATION=CitationOracle()
