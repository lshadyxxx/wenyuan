"""Readability only: JSON/CSV/HTML grammar belongs to the parser."""
import codecs
import re
import unicodedata

from ._checks import ProbeRejected

BINARY_SIGNATURES = (b"%PDF-", b"PK\x03\x04", b"PK\x05\x06", b"\x89PNG\r\n\x1a\n",
                     b"\xff\xd8\xff", b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1", b"GIF87a", b"GIF89a",
                     b"\x1f\x8b", b"Rar!", b"7z\xbc\xaf\x27\x1c", b"\x7fELF", b"MZ")
BOMS = ((codecs.BOM_UTF32_LE, "utf-32"), (codecs.BOM_UTF32_BE, "utf-32"),
        (codecs.BOM_UTF8, "utf-8-sig"), (codecs.BOM_UTF16_LE, "utf-16"), (codecs.BOM_UTF16_BE, "utf-16"))


def _readable(path, encoding):
    decoder = codecs.getincrementaldecoder(encoding)(errors="strict")
    visible = False
    def check(text):
        nonlocal visible
        for char in text:
            if unicodedata.category(char) == "Cc" and char not in "\t\r\n\f":
                raise ProbeRejected()
            if not char.isspace() and char != "\ufeff":
                visible = True
    with open(path, "rb") as source:
        while chunk := source.read(65536):
            check(decoder.decode(chunk))
        check(decoder.decode(b"", final=True))
    if not visible:
        raise ProbeRejected()


def inspect_text(path, limits, *, html=False):
    with open(path, "rb") as source:
        head = source.read(4096)
    if head.startswith(BINARY_SIGNATURES):
        raise ProbeRejected("file_type_mismatch")
    encoding = next((encoding for bom, encoding in BOMS if head.startswith(bom)), None)
    if encoding is None and html:
        # Read an explicit HTML charset; no HTML is rendered or executed.
        for meta in re.findall(br"<meta\b[^>]*>", head, re.IGNORECASE):
            match = re.search(br"charset\s*=\s*[\"']?([a-zA-Z0-9._-]+)", meta, re.IGNORECASE)
            if match:
                encoding = match.group(1).decode("ascii")
                break
    for candidate in (encoding,) if encoding else ("utf-8-sig", "gb18030", "big5"):
        try:
            _readable(path, candidate)
            return
        except UnicodeError:
            continue
        except LookupError:
            break
    raise ProbeRejected()
