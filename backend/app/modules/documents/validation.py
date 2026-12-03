"""Upload metadata limits, independent of HTTP multipart transport."""
from app.core.errors import ApiError
from app.processing.formats import BY_FORMAT, combination
from app.processing.formats.probes import PROBES, upload_format

def check_limits(files, settings):
    if not 1 <= len(files) <= settings.upload_max_files:
        raise ApiError(422, "file_count_exceeded", "所选文件数量超出服务端限制", {"max_files": settings.upload_max_files})
    if any(f.size_bytes > settings.upload_max_file_bytes for f in files):
        raise ApiError(413, "file_too_large", "单个文件超过服务端大小限制", {"max_bytes": settings.upload_max_file_bytes})
    if sum(f.size_bytes for f in files) > settings.upload_max_batch_bytes:
        raise ApiError(413, "batch_too_large", "本批文件总大小超过服务端限制", {"max_bytes": settings.upload_max_batch_bytes})
    for file in files:
        definition = upload_format(file.filename)
        if definition.format not in PROBES:
            raise ApiError(422, "format_not_open", "该文件格式暂未开放", {"format": definition.format})


def require_combination(format, engine, settings):
    state = combination(format, engine, settings)
    if not state.available:
        raise ApiError(422, "parser_unavailable", state.reason,
                       {"format": format, "engine": engine, "reason": state.reason})


def resolve_parsers(formats, manifest, kb_defaults, settings):
    # The KB processing defaults currently expose chunking only. This key is the
    # shared storage seam for format defaults; adding its settings UI is separate.
    inherited = kb_defaults.get("parser_overrides", {})
    for format, engine in manifest.parser_overrides.items():
        require_combination(format, engine, settings)
    result = {}
    for format in sorted(set(formats)):
        if format in manifest.parser_overrides:
            engine, source = manifest.parser_overrides[format], "upload_override"
        elif format in inherited:
            engine, source = inherited[format], "knowledge_base_default"
        else:
            engine, source = BY_FORMAT[format].default_engine, "system_default"
        require_combination(format, engine, settings)
        options, sources = {}, {"engine": source}
        if format == "xlsx" and engine == "builtin":
            explicit = manifest.xlsx_first_row_as_header
            if explicit is not None:
                header, origin = explicit, "upload_override"
            elif "xlsx_first_row_as_header" in kb_defaults:
                header, origin = kb_defaults["xlsx_first_row_as_header"], "knowledge_base_default"
            else:
                header, origin = False, "system_default"
            if type(header) is not bool:
                raise ApiError(422, "invalid_parser_options", "xlsx_first_row_as_header 必须为布尔值")
            options["xlsx_first_row_as_header"] = header
            sources["xlsx_first_row_as_header"] = origin
        if engine == "mineru_cloud":
            if manifest.mineru_mode is None:
                raise ApiError(422, "mineru_mode_required", "本批包含 MinerU 路由文件，必须指定 mineru_mode", {"format": format})
            options["mineru_mode"] = manifest.mineru_mode
            sources["mineru_mode"] = "upload_override"
        if format == "pdf" and engine == "builtin":
            options["pdf_force_scanned"] = manifest.pdf_force_scanned
            sources["pdf_force_scanned"] = ("upload_override" if "pdf_force_scanned" in manifest.model_fields_set else "system_default")
        result[format] = {"format": format, "engine": engine, "options": options, "sources": sources}
    if "pdf_force_scanned" in manifest.model_fields_set and not (
            "pdf" in result and result["pdf"]["engine"] == "builtin"):
        raise ApiError(422, "invalid_parser_option", "pdf_force_scanned 仅适用于本批内置 PDF 路线")
    return result
