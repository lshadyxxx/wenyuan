"""Answer citation syntax shared with frontend/components/chat/citations.ts.

A bare positive ASCII integer in brackets is a citation, including unknown
numbers. Code, escaped brackets, and attached path/array subscripts are text.
Offsets are half-open Python string offsets; no model text is rewritten.
"""
import re


_FENCE = re.compile(r'^ {0,3}(`{3,}|~{3,})([^\r\n]*)(?:\r?\n|$)', re.MULTILINE)
_TICKS = re.compile(r'`+')
_TOKEN = re.compile(r'\\[\s\S]|`+|\[([0-9]+)\]')
_INDEX = re.compile(r'\[[0-9]+\]')
_IDENTIFIER = re.compile(r'[A-Za-z0-9_$]')


def _prose_ranges(text: str):
    start, fence = 0, None
    for match in _FENCE.finditer(text):
        marker, info = match.group(1, 2)
        if fence is None:
            if marker[0] == '`' and '`' in info:
                continue
            yield start, match.start()
            fence = marker
        elif marker[0] == fence[0] and len(marker) >= len(fence) and not info.strip():
            start, fence = match.end(), None
    if fence is None:
        yield start, len(text)


def citation_spans(text: str) -> list[tuple[int, int, int]]:
    """Return only citation positions, independently of the known source numbers.

    ASCII identifiers, $, and numeric bracket chains attached to them denote
    subscripts (items[1][2]); a following .identifier also denotes a path.
    Chinese prose may directly precede citations. Adjacent [1][2] remain two
    citations when they do not belong to a path. Backtick spans use equal-length
    delimiters; fenced code uses Markdown's up-to-three-space indentation.
    """
    result = []
    for start, end in _prose_ranges(text):
        ticks = list(_TICKS.finditer(text, start, end))
        next_tick, seen = {}, {}
        for tick in reversed(ticks):
            length = tick.end() - tick.start()
            if length in seen:
                next_tick[tick.start()] = seen[length]
            seen[length] = tick.end()
        skip_until = start
        path_end = citation_end = -1
        for token in _TOKEN.finditer(text, start, end):
            left, right = token.span()
            if left < skip_until:
                continue
            if token.group().startswith('`'):
                skip_until = next_tick.get(left, right)
                continue
            if token.group(1) is None:
                continue
            previous = text[left - 1] if left > start else ''
            degree_unit = left >= start + 2 and text[left - 2:left] in ('°C', '°F')
            is_path = (left == path_end or previous == ']' and left != citation_end
                       or bool(_IDENTIFIER.fullmatch(previous)) and not degree_unit)
            # Look through a numeric chain so [1][2].id is wholly a path.
            tail = right
            while index := _INDEX.match(text, tail, end):
                tail = index.end()
            if tail + 1 < end and text[tail] == '.' and _IDENTIFIER.fullmatch(text[tail + 1]):
                is_path = True
            if is_path:
                path_end = right
                continue
            if token.group(1)[0] != '0':
                result.append((left, right, int(token.group(1))))
                citation_end = right
    return result


def citation_numbers(text: str) -> set[int]:
    return {number for _, _, number in citation_spans(text)}
