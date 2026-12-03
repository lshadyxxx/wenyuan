"""Pure Python chunking shared by sample preview and persisted ingestion.

Source slices use Unicode offsets into LF-normalized text; generated context is
kept separate. This module performs no I/O or model calls.
"""
from bisect import bisect_right
from collections import Counter
from dataclasses import asdict, dataclass, replace
from html.parser import HTMLParser
import re

from app.processing.chunking.config import ChunkConfig
from app.processing.chunking.headers import HeaderTracker, column_row, mismatch

CORE_VERSION = "python-chunker-v4"
PROTECTED_LIMIT = 7500
HEADING = re.compile(r'^(#{1,6})\s+(.+?)\s*#*\s*$',re.M|re.ASCII)
CHAPTERS = {
    'de':re.compile(r'^[ \t]*(?:Kapitel|Abschnitt|Teil)\s+(?:[0-9]+|[IVX]{1,5})[.: ].{0,200}$',re.M|re.ASCII),
    'en':re.compile(r'^[ \t]*(?:Chapter|Section|Part)\s+(?:[0-9]+|[IVX]{1,5})[.: ].{0,200}$',re.M|re.ASCII),
    'zh':re.compile(r'^[ \t]*第[ \t]*[一二三四五六七八九十百千零〇0-9]+[ \t]*(?:章|节|節|部分|篇)[ \t]?.{0,200}$',re.M|re.ASCII),
}
NUMBERED = re.compile(r'^[ \t]*(?:\d+(?:\.\d+){1,3}\.?|(?:\d+|[IVX]{1,5})\.)[ \t]+\S.{0,200}$',re.M|re.ASCII)
CAPS = re.compile(r'^[ \t]*([A-ZÄÖÜ][A-ZÄÖÜ \-]{3,80}):?\s*$',re.M|re.ASCII)
DIVIDER = re.compile(r'^[ \t]*(?:-{3,}|={3,}|\*{3,}|_{3,})[ \t]*$',re.M)
FOOTER = re.compile(r'^[ \t]*(?:Seite|Page|页码?)\s+\d+(?:\s*(?:von|of|/)\s*\d+)?[ \t]*$',re.M|re.I|re.ASCII)
MARKERS = [NUMBERED,CAPS,DIVIDER]

SEMANTIC = [re.compile(r"\n\n"), re.compile(r"\n"), re.compile(r"[。？！]|[.!?] ")]


@dataclass(frozen=True)
class Span:
    start: int
    end: int


@dataclass(frozen=True)
class Chunk:
    seq: int
    start: int
    end: int
    content: str
    context_header: str = ""
    parent_index: int | None = None


def normalize_text(text: str) -> str:
    return text.replace("\r\n", "\n").replace("\r", "\n")


# Exact source patterns use Go/RE2 ASCII classes. Offsets remain Python codepoints.
PROTECTED_PATTERNS = [re.compile(p,re.ASCII) for p in [
    r'(?s)\$\$.*?\$\$',
    r'!\[[^\]\n]{0,200}\]\([^)\n]{1,500}\)',
    r'\[[^\]\n]{1,200}\]\([^)\n]{1,500}\)',
    r'(?m)[ ]*(?:\|[^|\n]*)+\|[\r\n]+\s*(?:\|\s*:?-{3,}:?\s*)+\|[\r\n]+',
    r'(?m)[ ]*(?:\|[^|\n]*)+\|[\r\n]+',
    r'(?s)```(?:\w+)?[\r\n].*?```',
    r'`[^`\r\n]+`',
]]


class _TableSpans(HTMLParser):
    def __init__(self, text):
        super().__init__(convert_charrefs=False)
        self.text = text
        self.lines = [0] + [m.end() for m in re.finditer('\n', text)]
        self.depth = 0
        self.start = 0
        self.spans = []

    def source_position(self):
        line, column = self.getpos()
        return self.lines[line - 1] + column

    def handle_starttag(self, tag, attrs):
        if tag == 'table':
            if not self.depth:
                self.start = self.source_position()
            self.depth += 1

    def handle_endtag(self, tag):
        if tag == 'table' and self.depth:
            self.depth -= 1
            if not self.depth:
                self.spans.append(Span(self.start, self.text.index('>', self.source_position()) + 1))

    def handle_startendtag(self, tag, attrs):
        pass


def html_table_spans(text: str) -> list[Span]:
    if not re.search(r'<table\b', text, re.I):
        return []
    parser = _TableSpans(text)
    try:
        parser.feed(text)
        parser.close()
    except AssertionError:
        # Malformed declarations must not make arbitrary Markdown unchunkable.
        pass
    return parser.spans


def protected_spans(text: str) -> list[Span]:
    matches=sorted([Span(m.start(),m.end()) for p in PROTECTED_PATTERNS for m in p.finditer(text)]
        + html_table_spans(text), key=lambda s:(s.start,-s.end))
    result=[];end=0
    for span in matches:
        if span.start>=end:
            result.append(span);end=span.end
    return result


class Protected:
    def __init__(self, spans: list[Span]):
        self.spans = spans
        self.starts = [s.start for s in spans]

    def inside(self, position: int) -> bool:
        index = bisect_right(self.starts, position) - 1
        return index >= 0 and self.spans[index].start < position < self.spans[index].end


def _parts(text: str, start: int, end: int, separators: list[str], target: int) -> list[Span]:
    if end - start <= target or not separators:
        return [Span(start, end)] if end > start else []
    for i, separator in enumerate(separators):
        first = text.find(separator, start, end)
        if first < 0:
            continue
        spans, cursor = [], start
        while first >= 0:
            if first > cursor:
                spans.extend(_parts(text, cursor, first, separators[i+1:], target))
            spans.append(Span(first, first + len(separator)))
            cursor = first + len(separator)
            first = text.find(separator, cursor, end)
        if cursor < end:
            spans.extend(_parts(text, cursor, end, separators[i+1:], target))
        return spans
    return [Span(start, end)]


def _hard_parts(text: str, span: Span) -> list[Span]:
    result, start = [], span.start
    while span.end - start > PROTECTED_LIMIT:
        end = start + PROTECTED_LIMIT
        boundary = max(text.rfind("\n", end - 200, end), text.rfind(" ", end - 200, end))
        if boundary > end - 200:
            end = boundary + 1
        result.append(Span(start, end))
        start = end
    if start < span.end:
        result.append(Span(start, span.end))
    return result


def legacy(text: str, target: int, overlap: int, separators: list[str]) -> list[Chunk]:
    protection = Protected(protected_spans(text))
    units, cursor = [], 0
    for span in protection.spans:
        units.extend(_parts(text, cursor, span.start, separators, target))
        units.extend(_hard_parts(text, span))
        cursor = span.end
    units.extend(_parts(text, cursor, len(text), separators, target))
    units = [Chunk(0,s.start,s.end,text[s.start:s.end]) for s in units]
    chunks,current=[],[]
    tracker=HeaderTracker()
    def emit():
        if current and any(unit.content.strip() for unit in current):
            chunks.append(Chunk(len(chunks),current[0].start,current[-1].end,''.join(c.content for c in current)))
    for unit in units:
        length=len(unit.content)
        if length>PROTECTED_LIMIT:
            emit();current=[];tracker.update(unit.content)
            for part in _hard_parts(text,Span(unit.start,unit.end)):
                chunks.append(Chunk(len(chunks),part.start,part.end,text[part.start:part.end]))
            continue
        tracker.update(unit.content)
        if tracker.boundary and current:emit();current=[]
        header=tracker.header if len(tracker.header)<=target else ''
        if sum(len(u.content) for u in current)+length+len(header)>target and current:
            emit()
            current=_overlap_units(current,min(overlap,target-length))
            if header and len(header)+length<=target:
                while current and sum(len(u.content) for u in current)+length+len(header)>target:current.pop(0)
                tail=''.join(c.content for c in current)
                label=column_row(header)
                present=header in tail or header in unit.content or bool(label and (label in tail or label in unit.content))
                if not present and not mismatch(header,unit.content):
                    at=current[0].start if current else unit.start
                    current.insert(0,Chunk(0,at,at,header))
        if sum(len(u.content) for u in current)+length>PROTECTED_LIMIT:emit();current=[]
        current.append(unit)
    emit()
    return chunks


def _overlap_units(current, maximum):
    if maximum<=0:return []
    window=[];remaining=maximum+4
    for unit in reversed(current):
        if remaining<=0:break
        length=len(unit.content)
        if not length:continue
        if unit.end-unit.start!=length:break
        keep=min(length,remaining)
        for span in html_table_spans(unit.content):
            if span.start < length-keep < span.end:
                keep=length-span.end
                break
        if not keep:break
        window.insert(0,replace(unit,start=unit.end-keep,content=unit.content[-keep:]))
        if keep<min(length,remaining):break
        remaining-=keep
    value=''.join(u.content for u in window)
    minimum=max(0,len(value)-maximum)
    prot=protected_spans(value)
    for pattern in SEMANTIC:
        for match in pattern.finditer(value):
            cut=match.end()
            if cut<minimum or not value[cut:].strip() or any(s.start<=match.start()<s.end for s in prot):continue
            result=[];skip=cut
            for u in window:
                if skip>=len(u.content):skip-=len(u.content);continue
                result.append(replace(u,start=u.start+skip,content=u.content[skip:]));skip=0
            return result
    return []


def headings(text: str) -> list[tuple[int, int, str]]:
    tables=Protected(html_table_spans(text))
    return [(pos,len(m.group(1)),m.group(1)+' '+m.group(2).strip())
        for pos,line in _outside_fences(text) if not tables.inside(pos) and (m:=HEADING.search(line))]


def _outside_fences(text):
    marker='';length=0;pos=0
    for line in text.split('\n'):
        match=re.match(r'^ {0,3}(`{3,}|~{3,})(.*)$',line)
        inside=bool(length)
        if match:
            run,rest=match.groups()
            if inside and run[0]==marker and len(run)>=length and not rest.strip(' \t'):
                marker='';length=0
            elif not inside and not (run[0]=='`' and '`' in rest):
                marker=run[0];length=len(run);inside=True
        if not inside:yield pos,line
        pos+=len(line)+1


def _chapter_patterns(languages: list[str]):
    return [pattern for lang, pattern in CHAPTERS.items() if not languages or "mixed" in languages or lang in languages]


def _boundaries(text: str, languages: list[str]) -> list[int]:
    protection=Protected(protected_spans(text))
    positions=[m.start() for m in re.finditer(r'\f',text)]
    position=0;fenced=False
    patterns=_chapter_patterns(languages)+MARKERS+[FOOTER]
    for line in text.split('\n'):
        if line.strip().startswith('```'):fenced=not fenced
        elif not fenced and any(p.search(line) for p in patterns):positions.append(position)
        position+=len(line)+1
    positions.extend(m.end() for m in re.finditer(r'\n{3,}',text))
    return sorted({p for p in positions if not protection.inside(p)})


def _heuristic(text,target,overlap,separators,languages):
    bounds=_boundaries(text,languages)
    tables=html_table_spans(text)
    if len(text)<=target or not bounds:return legacy(text,target,overlap,separators)
    bounds=sorted(set([0,len(text)]+bounds))
    chunks=[];start=end=0
    def emit(a,b):
        if b>a and text[a:b].strip():chunks.append(Chunk(len(chunks),a,b,text[a:b]))
    for next_end in bounds[1:]:
        if next_end-end>target:
            emit(start,end)
            for child in legacy(text[end:next_end],target,overlap,separators):
                chunks.append(replace(child,seq=len(chunks),start=end+child.start,end=end+child.end))
            start=end=next_end
            continue
        if next_end-start>target and end-start>=max(50,target//4):
            emit(start,end)
            # Source snaps within twice the overlap. The project caps it at
            # the accepted upper bound instead of silently doubling overlap.
            if overlap:
                lower=max(0,end-overlap)
                candidates=[v for v in bounds if lower<=v<end]
                if candidates:start=max(candidates)
                else:start=lower
                for table in tables:
                    if table.start<start<table.end:
                        start=table.end
                        break
            else:start=end
        end=next_end
    emit(start,end)
    return chunks


def _structural(text: str, target: int, overlap: int, separators: list[str], strategy: str, languages: list[str]) -> list[Chunk]:
    if strategy == 'heuristic':return _heuristic(text,target,overlap,separators,languages)
    found = headings(text)
    if not found:
        return legacy(text, target, overlap, separators)
    counts = Counter(level for _, level, _ in found)
    dominant = min((level for level, count in counts.items() if count >= 3), default=max(counts))
    boundaries = sorted({0, len(text), *(position for position, level, _ in found if level <= dominant)})
    if len(boundaries) <= 2:
        return legacy(text, target, overlap, separators)
    groups = [Span(start, end) for start, end in zip(boundaries, boundaries[1:])]
    result = []
    for span in groups:
        leading = []
        for heading_pos, level, label in found:
            if heading_pos > span.start:
                break
            while leading and leading[-1][0] >= level:
                leading.pop()
            leading.append((level, label))
        breadcrumb = '\n'.join(label for _, label in leading)
        section = text[span.start:span.end]
        parts = ([Chunk(0, 0, len(section), section)]
            if len(breadcrumb) + 2 + len(section) <= target
            else legacy(section, target, overlap, separators))
        for part in parts:
            position = span.start + part.start
            stack = []
            for heading_pos, level, label in found:
                if heading_pos > position:
                    break
                while stack and stack[-1][0] >= level:
                    stack.pop()
                stack.append((level, label))
            result.append(replace(part, seq=len(result), start=position, end=span.start+part.end, context_header="\n".join(label for _, label in stack)))
    coalesced = []
    for chunk in result:
        previous = coalesced[-1] if coalesced else None
        shared = []
        if previous:
            for left, right in zip(previous.context_header.splitlines(), chunk.context_header.splitlines()):
                if left != right:
                    break
                shared.append(left)
        if previous and shared and previous.end == chunk.start and len(previous.content) < max(200, target // 2) and len(previous.content) + len(chunk.content) <= target:
            coalesced[-1] = replace(previous, end=chunk.end, content=previous.content+chunk.content, context_header=chr(10).join(shared))
        else:
            coalesced.append(replace(chunk, seq=len(coalesced)))
    return coalesced


def _rejection(chunks: list[Chunk], total: int, target: int) -> str | None:
    if not chunks:
        return "no_chunks"
    if len(chunks) == 1 and total > 2 * target:
        return "single_chunk_for_large_document"
    sizes = [len(chunk.content) for chunk in chunks]
    tiny = sum(size < 50 for size in sizes[:-1])
    if tiny > len(chunks) // 4 and tiny > 2:
        return "too_many_tiny_chunks"
    if max(sizes) < target / 4 and total > target:
        return "all_chunks_far_below_target"
    if max(sizes) > 2 * target:
        return "chunk_exceeds_twice_target"
    return None


def split(text: str, config: ChunkConfig, target: int, overlap: int) -> tuple[list[Chunk], dict]:
    overlap = min(overlap, target // 2)
    found = headings(text)
    if config.strategy == "auto":
        chain = []
        if len(found) >= 3 and len(found) / len(text.split('\n')) > .005:
            chain.append("heading")
        # Auto profiling counts chapter markers in all languages, independent
        # of explicit hints; blanks/footer boundaries do not select the tier.
        profile_lines=[line for _,line in _outside_fences(text) if not HEADING.search(line)]
        marker_total=sum(bool(p.search(line)) for line in profile_lines for p in MARKERS+list(CHAPTERS.values()))+text.count('\f')
        if marker_total >= 5 or "\f" in text or any(p.search(line) for line in profile_lines for p in CHAPTERS.values()):
            chain.append("heuristic")
        chain.append("legacy")
    else:
        chain = [config.strategy] + ([] if config.strategy == "legacy" else ["legacy"])
    rejected = []
    for tier in chain:
        chunks = legacy(text, target, overlap, config.separators) if tier == "legacy" else _structural(text, target, overlap, config.separators, tier, config.languages)
        reason = _rejection(chunks, len(text), target)
        if reason:
            rejected.append({"strategy": tier, "reason": reason})
        if reason is None or tier == "legacy":
            return chunks, {"selected_strategy": tier, "tier_chain": chain, "rejected": rejected}
    raise AssertionError("legacy is always the final strategy")


def _merge_context(parent: str, child: str) -> str:
    first, second = parent.splitlines(), child.splitlines()
    for count in range(min(len(first), len(second)), 0, -1):
        if first[-count:] == second[:count]:
            return "\n".join(first + second[count:])
    return "\n".join(first + second)


def chunk_document(source: str, config: ChunkConfig) -> dict:
    """Canonical entry point; sample preview does not use a simplified splitter."""
    text = normalize_text(source)
    parents, children, child_diagnostics = [], [], []
    warnings = ["model_token_limits_not_checked"]
    ratio = {"zh": 1.7, "de": 4.5, "en": 4.0, "mixed": 3.0}.get(
        config.languages[0] if config.languages else "mixed", 3.0)
    target = config.child_size if config.parent_child_enabled else config.chunk_size
    if config.token_limit:
        target = max(1, min(target, int(config.token_limit * ratio * .9)))
        warnings.append("user_token_budget_is_estimate")
    if config.parent_child_enabled:
        grouped, diagnostics = split(text, config, config.parent_size, config.chunk_overlap)
        for parent in grouped:
            subs, child_diag = split(parent.content, config, target, min(config.child_size // 5, target // 2))
            child_diagnostics.append(child_diag)
            parent_index = None
            if len(subs) > 1 or (subs and subs[0].content != parent.content):
                parent_index = len(parents)
                parents.append(replace(parent, seq=parent_index))
            for child in subs:
                offset=parent.end-len(parent.content)
                start,end=max(parent.start,offset+child.start),offset+child.end
                if end<=start:continue
                children.append(replace(child, seq=len(children), start=start, end=end, context_header=_merge_context(parent.context_header, child.context_header), parent_index=parent_index))
    else:
        children, diagnostics = split(text, config, target, config.chunk_overlap)
    oversized = [chunk.seq for chunk in children if len(chunk.content) > target]
    if oversized:
        warnings.append("target_exceeded_to_preserve_structure")
    if any(span.end-span.start > PROTECTED_LIMIT for span in protected_spans(text)):
        warnings.append("protected_region_split_at_safety_limit")
    return {
        "core_version": CORE_VERSION, "normalized_codepoints": len(text),
        "parents": [asdict(_source_body(text,chunk)) for chunk in parents],
        "chunks": [asdict(_source_body(text,chunk)) for chunk in children],
        "diagnostics": {**diagnostics, "child_runs": child_diagnostics, "warnings": warnings, "oversized_chunk_seqs": oversized, "model_limits_checked": False},
    }


def _source_body(text,chunk):
    body=text[chunk.start:chunk.end]
    if chunk.content==body:return chunk
    extra=len(chunk.content)-len(body)
    if extra<=0 or chunk.content[extra:]!=body:
        raise ValueError('Chunk content is not a source slice with a table header prefix')
    context='\n'.join(v for v in [chunk.context_header,chunk.content[:extra].rstrip()] if v)
    return replace(chunk,content=body,context_header=context)
