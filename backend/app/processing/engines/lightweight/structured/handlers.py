"""XML/YAML/LOG as literal source text with original physical line locators."""
from html import escape

from app.core.parsing_errors import ParserError
from app.processing.engines import ParserInput
from ..decoding import decode
from ..handlers import lines, output
from app.processing.formats.probes._text import BINARY_SIGNATURES
from app.processing.normalization.output import ParsedOutput, ParseSegment, SourceUnit
from .safety import Bounds, InvalidStructure, StructureLimit, check_structure


def literal(line):
    # These are source data, never Markdown/HTML resources or executable markup.
    # Escape the ampersand first so literal entity spellings remain literal too.
    punctuation = set(r'\`*_[]!#~|')
    return ''.join(f'&#{ord(char)};' if char in punctuation else
                   escape(char, quote=False) for char in line)


def parse(source: ParserInput, settings) -> ParsedOutput:
    if source.content.startswith(BINARY_SIGNATURES):
        raise ParserError('invalid_layout', '文件实际内容不是结构文本')
    text, diagnostics = decode(source.content, settings)
    bounds = Bounds(expanded_chars=settings.parser_max_text_codepoints)
    try:
        check_structure(text, source.format, bounds)
    except StructureLimit:
        raise ParserError('archive_budget_exceeded', '结构文本超过节点、深度或展开预算') from None
    except InvalidStructure:
        raise ParserError('invalid_layout', '结构文本损坏或包含不安全结构') from None
    units, segments, rendered = [], [], []
    for number, line in enumerate(lines(text), 1):
        locator = {'kind': 'line', 'line_start': number, 'line_end': number}
        # A real line label disambiguates repeated/short lines and prevents the
        # shared text matcher joining numeric suffixes to the next timestamp.
        evidence = f"L{number}: {line}" if line.strip() else line
        rendered.append(literal(evidence))
        if line.strip():
            units.append(SourceUnit(text=evidence, locator=locator))
        segments.append(ParseSegment(locator=locator, status='ok' if line.strip() else 'empty'))
    return output(source, settings, '\n'.join(rendered), units, segments, diagnostics)
