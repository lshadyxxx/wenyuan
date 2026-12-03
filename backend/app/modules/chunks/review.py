"""Deterministic, revision-bound review checks; no model calls or index writes."""
from __future__ import annotations

import hashlib
import json

RULES_VERSION = "chunk-review-v2"
MILVUS_MAX_TEXT_BYTES = 65_535


def digest(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def canonical_hash(value: object) -> str:
    return digest(json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode())


def body_hash(content: str) -> str:
    return digest(content.encode("utf-8"))


def normalize_duplicate(content: str) -> str:
    return content.replace("\r\n", "\n").replace("\r", "\n").strip()


def check_report(*, content: str, source_locations: list[dict],
                 source_warnings: list[str], source_available: bool, source_file_id: str,
                 target_codepoints: int, review_version: int, sibling_bodies: list[tuple[str, int, str]],
                 settings) -> dict:
    """Build a stable report. The embedding bound is only asserted when explicitly configured."""
    content_hash = body_hash(content)
    max_input_bytes = settings.embedding_model_max_input_bytes
    config = {
        "rules_version": RULES_VERSION,
        "milvus_text_max_bytes": MILVUS_MAX_TEXT_BYTES,
        "embedding_model": settings.embedding_model_name,
        "embedding_endpoint_fingerprint": digest(settings.embedding_model_base_url.encode()),
        "embedding_model_max_input_bytes": max_input_bytes,
        "target_codepoints": target_codepoints,
    }
    if settings.indexing_enabled:
        from app.modules.indexing.policy import fingerprint
        config['index_config_fingerprint'] = fingerprint(settings)
    config_fingerprint = canonical_hash(config)
    evidence_fingerprint = canonical_hash({
        "draft_review_version": review_version,
        "source_file_id": source_file_id,
        "source_available": source_available,
        "source_locations": source_locations,
        "source_warnings": source_warnings,
        "siblings": [(chunk_id, seq, body_hash(body)) for chunk_id, seq, body in sibling_bodies],
    })
    checks: list[dict] = []

    def add(code: str, severity: str, message: str, related: list[str] | None = None):
        item = {"code": code, "severity": severity, "message": message}
        if related:
            item["related_chunk_ids"] = related
        checks.append(item)

    if not content.strip():
        add("empty_content", "blocker", "正文为空，修正正文后才能确认。")
    if not source_available:
        add("source_unavailable", "blocker", "找不到关联原文，不能确认此分块。")
    size_bytes = len(content.encode("utf-8"))
    if size_bytes > MILVUS_MAX_TEXT_BYTES:
        add("milvus_text_too_large", "blocker", f"正文 UTF-8 大小为 {size_bytes:,} 字节，超过索引字段上限 {MILVUS_MAX_TEXT_BYTES:,} 字节。")
    if max_input_bytes and size_bytes > max_input_bytes:
        add("embedding_input_too_large", "blocker", f"正文 UTF-8 大小为 {size_bytes:,} 字节，超过当前配置的 Embedding 输入安全上限 {max_input_bytes:,} 字节。")
    elif not max_input_bytes and not settings.indexing_enabled:
        add("embedding_limit_unconfigured", "blocker", "尚未配置经部署验证的 Embedding 输入安全上限；可保存草稿，核定上限后重新检查并确认。")
    if settings.indexing_enabled and content.strip():
        from app.modules.indexing.policy import input_tokens, IndexFailure, ERRORS
        try:
            count = input_tokens(content, settings)
            add('embedding_token_count', 'info', f'最终输入为当前正文，含特殊 token 共 {count:,} token，上限 {settings.embedding_model_max_tokens:,}；不会自动截断。')
        except IndexFailure as error:
            add(error.code, 'blocker', ERRORS[error.code])
    if content.strip() and len(content) < 20:
        add("short_content", "warning", "正文少于 20 个 Unicode 码点，请确认片段是否完整。")
    if target_codepoints > 0 and len(content) > target_codepoints:
        add("target_size_exceeded", "warning", f"正文长于当前分块目标 {target_codepoints:,} 码点，请确认结构保留是否合理。")
    if not source_locations or "source_page_not_reliably_mapped" in source_warnings:
        add("source_page_not_reliably_mapped", "warning", "无法可靠定位到 PDF 页码；可接受后打开整份原文核对。")

    normalized = normalize_duplicate(content)
    if normalized:
        matches = sorted(chunk_id for chunk_id, _seq, body in sibling_bodies
                         if normalize_duplicate(body) == normalized)
        if matches:
            add("duplicate_content", "warning", "本次分块结果中存在正文完全重复的分块；系统不会自动删除或合并。", matches)

    blockers = sum(item["severity"] == "blocker" for item in checks)
    warnings = sum(item["severity"] == "warning" for item in checks)
    status = "blocked" if blockers else "warnings" if warnings else "passed"
    fingerprint = canonical_hash({
        "body_hash": content_hash,
        "rules_version": RULES_VERSION,
        "config_fingerprint": config_fingerprint,
        "evidence_fingerprint": evidence_fingerprint,
        "checks": checks,
        **({'index_config_fingerprint': config['index_config_fingerprint']} if settings.indexing_enabled else {}),
    })
    return {
        "body_hash": content_hash,
        "rules_version": RULES_VERSION,
        "config_fingerprint": config_fingerprint,
        "evidence_fingerprint": evidence_fingerprint,
        "fingerprint": fingerprint,
        "status": status,
        "blocker_count": blockers,
        "warning_count": warnings,
        "info_count": sum(item["severity"] == "info" for item in checks),
        "checks": checks,
        **({'index_config_fingerprint': config['index_config_fingerprint']} if settings.indexing_enabled else {}),
    }
