"""Bound structured text before tree construction; no I/O or external resolution."""
from dataclasses import dataclass
from io import StringIO


class InvalidStructure(ValueError):
    pass


class StructureLimit(InvalidStructure):
    pass


@dataclass(frozen=True)
class Bounds:
    # Hard ceilings complement the existing child-process wall-clock/byte limits.
    nodes: int = 100_000
    depth: int = 64
    aliases: int = 100
    expanded_chars: int = 2_000_000


def check_xml(text, bounds):
    from defusedxml.ElementTree import iterparse
    from defusedxml.common import DefusedXmlException
    from xml.etree.ElementTree import ParseError

    depth = nodes = 0
    try:
        for event, element in iterparse(StringIO(text), events=('start', 'end'),
                forbid_dtd=True, forbid_entities=True, forbid_external=True):
            if event == 'start':
                depth += 1
                nodes += 1 + len(element.attrib)
                if depth > bounds.depth or nodes > bounds.nodes:
                    raise StructureLimit('XML depth/node budget exceeded')
            else:
                depth -= 1
                element.clear()
    except (ParseError, DefusedXmlException, UnicodeError, LookupError) as error:
        raise InvalidStructure('Invalid or unsafe XML') from error


def check_yaml(text, bounds):
    import yaml
    from yaml.events import (AliasEvent, DocumentStartEvent, DocumentEndEvent,
        MappingStartEvent, MappingEndEvent, SequenceStartEvent, SequenceEndEvent, ScalarEvent)

    # Count the *expanded* graph, not just tokens or allocated SafeLoader nodes.
    # An alias may multiply an already-aliased subtree even without any cycle.
    anchors, active, stack = {}, set(), []
    nodes = aliases = total_nodes = total_chars = documents = 0
    meaningful = False

    def add(cost):
        nonlocal total_nodes, total_chars
        if stack:
            frame = stack[-1]
            frame[1] += cost[0]
            frame[2] += cost[1]
            frame[3] = max(frame[3], cost[2] + 1)
            size, chars, height = frame[1:]
        else:
            total_nodes += cost[0]
            total_chars += cost[1]
            size, chars, height = total_nodes, total_chars, cost[2]
        if size > bounds.nodes or chars > bounds.expanded_chars or height > bounds.depth:
            raise StructureLimit('YAML expanded graph budget exceeded')
        if len(stack) + cost[2] > bounds.depth:
            raise StructureLimit('YAML expanded depth budget exceeded')

    try:
        for event in yaml.parse(text, Loader=yaml.SafeLoader):
            if isinstance(event, DocumentStartEvent):
                anchors, active = {}, set()
                documents += 1
                if documents > bounds.nodes:
                    raise StructureLimit('YAML document budget exceeded')
            elif isinstance(event, AliasEvent):
                aliases += 1
                if aliases > bounds.aliases:
                    raise StructureLimit('YAML alias budget exceeded')
                if event.anchor in active or event.anchor not in anchors:
                    raise InvalidStructure('Recursive or undefined YAML alias')
                add(anchors[event.anchor])
            elif isinstance(event, (ScalarEvent, MappingStartEvent, SequenceStartEvent)):
                nodes += 1
                if nodes > bounds.nodes or len(stack) + 1 > bounds.depth:
                    raise StructureLimit('YAML source node/depth budget exceeded')
                anchor = event.anchor
                if anchor is not None and (anchor in anchors or anchor in active):
                    raise InvalidStructure('Duplicate YAML anchor')
                if isinstance(event, ScalarEvent):
                    meaningful = meaningful or bool(event.value) or event.style is not None or event.tag is not None
                    cost = (1, len(event.value), 1)
                    if anchor is not None:
                        anchors[anchor] = cost
                    add(cost)
                else:
                    meaningful = True
                    if anchor is not None:
                        active.add(anchor)
                    stack.append([anchor, 1, 0, 1])
            elif isinstance(event, (MappingEndEvent, SequenceEndEvent)):
                anchor, size, chars, height = stack.pop()
                if anchor is not None:
                    active.remove(anchor)
                    anchors[anchor] = (size, chars, height)
                add((size, chars, height))
            elif isinstance(event, DocumentEndEvent) and stack:
                raise InvalidStructure('Unclosed YAML container')
        if not meaningful:
            raise InvalidStructure('YAML contains no content')
        # The guards above run before SafeLoader constructs any object or merges
        # a mapping. SafeLoader alone neither rejects cycles nor bounds aliases.
        for _ in yaml.safe_load_all(text):
            pass
    except (yaml.YAMLError, UnicodeError, RecursionError, ValueError, TypeError) as error:
        if isinstance(error, InvalidStructure):
            raise
        raise InvalidStructure('Invalid or unsafe YAML') from error


def check_structure(text, format, bounds):
    if format == 'xml':
        check_xml(text, bounds)
    elif format == 'yaml':
        check_yaml(text, bounds)
    elif format != 'log':
        raise InvalidStructure('Unknown structured text format')
