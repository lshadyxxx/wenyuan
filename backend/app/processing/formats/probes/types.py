from dataclasses import dataclass


@dataclass(frozen=True)
class ValidatedFile:
    filename: str
    size: int
    sha256: str
    pages: int | None
    format: str
    media_type: str
