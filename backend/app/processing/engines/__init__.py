"""Engine-owned parsing capabilities; application state stays in ParserRunner.

Local handlers take (ParserInput, settings) and return ParsedOutput. Each package
owns FORMAT_HANDLERS; adding formats never requires editing the engine registry.
"""
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import ClassVar, Literal

from app.core.parsing_errors import ParserError
from app.processing.normalization.output import ParsedOutput


@dataclass(frozen=True)
class ParserInput:
    content: bytes
    filename: str
    format: str
    page_count: int | None
    options: dict = field(default_factory=dict)
    config_snapshot: dict = field(default_factory=dict)


class ParserEngine(ABC):
    name: ClassVar[str]
    kind: ClassVar[Literal['local', 'remote']]

    def __init__(self, settings):
        self.settings = settings

    @abstractmethod
    def supports(self, format: str) -> bool: ...

    @abstractmethod
    def check_available(self) -> str | None:
        """Return an actionable reason, or None when ready."""


class LocalParserEngine(ParserEngine):
    kind = 'local'
    handlers: ClassVar[dict] = {}

    def supports(self, format):
        return format in self.handlers

    def check_available(self):
        return None if self.handlers else '该解析引擎尚未接入已验证格式'

    def parse(self, source: ParserInput) -> ParsedOutput:
        handler = self.handlers.get(source.format)
        if handler is None:
            raise ParserError('unsupported_parser_format', '所选引擎不支持该格式')
        return handler(source, self.settings)


class RemoteParserEngine(ParserEngine):
    kind = 'remote'

    @abstractmethod
    def create(self, attempt_id, filename, mode): ...

    @abstractmethod
    def upload(self, url, content): ...

    @abstractmethod
    def poll(self, batch_id, attempt_id, filename): ...

    @abstractmethod
    def download(self, url): ...

    @abstractmethod
    def to_output(self, data: bytes, source: ParserInput) -> ParsedOutput:
        """Convert remote evidence using persisted original context, including on replay."""
        ...

    @abstractmethod
    def valid_upload_link(self, url) -> bool: ...
