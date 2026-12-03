"""Streaming OOXML checks; never extract uploaded archive entries to disk."""
import posixpath
from urllib.parse import unquote, urlsplit
from xml.parsers import expat
from zipfile import ZipFile

from ._checks import ProbeRejected

CFB_MAGIC = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"
CONTENT_TYPES_NS = "http://schemas.openxmlformats.org/package/2006/content-types"
RELS_NS = "http://schemas.openxmlformats.org/package/2006/relationships"
OFFICE_RELS = {"http://schemas.openxmlformats.org/officeDocument/2006/relationships",
               "http://purl.oclc.org/ooxml/officeDocument/relationships"}
PARTS = {
    "docx": ("word/document.xml", "wordprocessingml.document", "document", "wordprocessingml"),
    "xlsx": ("xl/workbook.xml", "spreadsheetml.sheet", "workbook", "spreadsheetml"),
    "pptx": ("ppt/presentation.xml", "presentationml.presentation", "presentation", "presentationml"),
}


def _cfb_encrypted(source):
    marker = "EncryptedPackage".encode("utf-16-le")
    tail = b""
    while chunk := source.read(65536):
        data = tail + chunk
        if marker in data:
            return True
        tail = data[-len(marker):]
    return False


def _reject_dtd(*args):
    # Expat otherwise expands internal entities. No DTD is needed for OOXML.
    raise ProbeRejected()


def _xml_reader(wanted):
    result = {"root": None, "items": []}
    parser = expat.ParserCreate(namespace_separator="}")
    parser.StartDoctypeDeclHandler = _reject_dtd
    parser.EntityDeclHandler = _reject_dtd
    def start(tag, attrs):
        if result["root"] is None:
            result["root"] = tag
        if tag in wanted:
            result["items"].append((tag, attrs))
    parser.StartElementHandler = start
    return parser, result


def _target(base, target):
    parts = urlsplit(target)
    if parts.scheme or parts.netloc or parts.query or parts.fragment or not parts.path or chr(92) in target:
        raise ProbeRejected()
    decoded = unquote(parts.path)
    name = posixpath.normpath(decoded.lstrip("/") if decoded.startswith("/") else posixpath.join(base, decoded))
    if name.startswith("../") or name in {"..", "."} or chr(92) in name:
        raise ProbeRejected()
    return name


def inspect_office(path, limits, format):
    with open(path, "rb") as source:
        magic = source.read(8)
        if magic == CFB_MAGIC:
            if _cfb_encrypted(source):
                raise ProbeRejected("encrypted_file")
            raise ProbeRejected("file_type_mismatch")
        if not magic.startswith(b"PK\x03\x04"):
            raise ProbeRejected("file_type_mismatch")
    main, content_kind, root_name, schema = PARTS[format]
    namespaces = {f"http://schemas.openxmlformats.org/{schema}/2006/main",
                  f"http://purl.oclc.org/ooxml/{schema}/main"}
    content_type = f"application/vnd.openxmlformats-officedocument.{content_kind}.main+xml"
    rel_part = posixpath.join(posixpath.dirname(main), "_rels", posixpath.basename(main) + ".rels")
    relationship_tag = RELS_NS + "}Relationship"
    watched = {"[Content_Types].xml": {CONTENT_TYPES_NS + "}Override", CONTENT_TYPES_NS + "}Default"},
               "_rels/.rels": {relationship_tag}, rel_part: {relationship_tag},
               main: {ns + "}" + tag for ns in namespaces for tag in ("sheet", "sldId", "body")}}
    metadata, roots, actual = {}, {}, 0
    with ZipFile(path) as archive:
        entries = archive.infolist()
        if len(entries) > limits["max_archive_entries"] or sum(item.file_size for item in entries) > limits["max_expanded_bytes"]:
            raise ProbeRejected("archive_limits_exceeded")
        names = {item.filename for item in entries}
        if len(names) != len(entries):
            raise ProbeRejected()
        for item in entries:
            name = item.filename
            if name.rsplit("/", 1)[-1] == "EncryptedPackage" or item.flag_bits & 1:
                raise ProbeRejected("encrypted_file")
            if name.startswith("/") or chr(92) in name or ".." in name.split("/"):
                raise ProbeRejected()
        required = {"[Content_Types].xml", "_rels/.rels", main}
        if not required <= names:
            if any(part in names for part, *_ in PARTS.values() if part != main):
                raise ProbeRejected("file_type_mismatch")
            raise ProbeRejected()
        for item in entries:
            parser, info = _xml_reader(watched.get(item.filename, set())) if item.filename.endswith((".xml", ".rels")) else (None, None)
            with archive.open(item) as member:
                while chunk := member.read(65536):
                    actual += len(chunk)
                    if actual > limits["max_expanded_bytes"]:
                        raise ProbeRejected("archive_limits_exceeded")
                    if parser is not None:
                        parser.Parse(chunk, False)
                if parser is not None:
                    parser.Parse(b"", True)
                    roots[item.filename] = info["root"]
                    if item.filename in watched:
                        metadata[item.filename] = info
        types = metadata["[Content_Types].xml"]
        if types["root"] != CONTENT_TYPES_NS + "}Types":
            raise ProbeRejected()
        overrides = {attrs.get("PartName"): attrs.get("ContentType") for tag, attrs in types["items"] if tag.endswith("}Override")}
        defaults = {attrs.get("Extension"): attrs.get("ContentType") for tag, attrs in types["items"] if tag.endswith("}Default")}
        if overrides.get("/" + main, defaults.get("xml")) != content_type:
            raise ProbeRejected("file_type_mismatch")
        package_rels = metadata["_rels/.rels"]
        if package_rels["root"] != RELS_NS + "}Relationships":
            raise ProbeRejected()
        office_roots = [attrs for _, attrs in package_rels["items"] if attrs.get("Type") in {ns + "/officeDocument" for ns in OFFICE_RELS}]
        if len(office_roots) != 1 or office_roots[0].get("TargetMode", "Internal") != "Internal" or _target("", office_roots[0].get("Target", "")) != main:
            raise ProbeRejected()
        document = metadata[main]
        if document["root"] not in {ns + "}" + root_name for ns in namespaces}:
            raise ProbeRejected("file_type_mismatch")
        if format == "docx":
            if not any(tag.endswith("}body") for tag, _ in document["items"]):
                raise ProbeRejected()
            return
        # Index entries must resolve to existing, namespace-correct XML parts.
        rels = metadata.get(rel_part)
        if not rels or rels["root"] != RELS_NS + "}Relationships" or not document["items"]:
            raise ProbeRejected()
        by_id = {attrs.get("Id"): attrs for _, attrs in rels["items"]}
        kind = "worksheet" if format == "xlsx" else "slide"
        element = "worksheet" if format == "xlsx" else "sld"
        for _, attrs in document["items"]:
            id = next((attrs.get(ns + "}id") for ns in OFFICE_RELS if attrs.get(ns + "}id")), None)
            relation = by_id.get(id)
            if not relation or relation.get("TargetMode", "Internal") != "Internal" or relation.get("Type") not in {ns + "/" + kind for ns in OFFICE_RELS}:
                raise ProbeRejected()
            target = _target(posixpath.dirname(main), relation.get("Target", ""))
            if roots.get(target) not in {ns + "}" + element for ns in namespaces}:
                raise ProbeRejected()
