// Generated from contracts/openapi.json. Do not edit by hand.
// schema-sha256: 8437498f6d9b3f9c44a5584baa24654040b873f155d835b036d0e2ee6e8d3998
export interface ApiSchemas {
  "AccountPage": { "items": Array<ApiSchemas["AccountView"]> }
  "AccountUsage": { "account_id": string; "username": string; "tokens": number; "missing_usage": number }
  "AccountView": { "id": string; "username": string; "role": "admin" | "member"; "enabled": boolean; "must_change_password": boolean; "created_at": string }
  "AlertSummary": { "unread": number }
  "ArtifactResponse": { "id": string; "name": string; "kind": string; "media_type": string; "size_bytes": number; "sha256": string }
  "AttachmentCoverage": { "complete"?: boolean; "total_units"?: number; "available_units"?: number; "missing"?: Array<{ [key: string]: unknown }>; "limitations"?: Array<string> }
  "AttachmentError": { "code": string; "message": string }
  "AttachmentList": { "items": Array<ApiSchemas["AttachmentResponse"]> }
  "AttachmentResponse": { "id": string; "session_id": string; "workspace_id": string; "batch_id": string; "client_id": string; "filename": string; "format": "pdf" | "docx" | "xlsx" | "pptx" | "txt" | "csv" | "json" | "markdown" | "html" | "png" | "jpg" | "xml" | "yaml" | "log" | "gif" | "bmp" | "tiff" | "webp" | "doc" | "xls" | "ppt" | "docm" | "xlsm" | "pptm" | "odt" | "ods" | "odp" | "rtf" | "epub" | "mhtml" | "xmind"; "media_type": string; "size_bytes": number; "source_hash": string; "parser": "lightweight" | "builtin" | "markitdown" | "mineru_cloud"; "parse_status": "queued" | "parsing" | "ready" | "partially_ready" | "no_text_content" | "failed" | "expired" | "deleted"; "attempt_id"?: string | null; "generation_id"?: string | null; "coverage"?: ApiSchemas["AttachmentCoverage"]; "diagnostics"?: Array<{ [key: string]: unknown }>; "error"?: ApiSchemas["AttachmentError"] | null; "expires_at": string; "created_at": string }
  "AttachmentRetry": { "request_id": string; "expected_attempt_id": string }
  "AttachmentSource": { "attachment_id": string; "session_id": string; "filename": string; "format": "pdf" | "docx" | "xlsx" | "pptx" | "txt" | "csv" | "json" | "markdown" | "html" | "png" | "jpg" | "xml" | "yaml" | "log" | "gif" | "bmp" | "tiff" | "webp" | "doc" | "xls" | "ppt" | "docm" | "xlsm" | "pptm" | "odt" | "ods" | "odp" | "rtf" | "epub" | "mhtml" | "xmind"; "source_hash": string; "attempt_id": string; "generation_id": string; "units": Array<{ [key: string]: unknown }>; "segments": Array<{ [key: string]: unknown }>; "diagnostics": Array<{ [key: string]: unknown }>; "resources": Array<{ [key: string]: unknown }>; "manifest"?: { [key: string]: unknown } | null }
  "AttachmentUploadItem": { "client_id": string; "filename": string; "attachment"?: ApiSchemas["AttachmentResponse"] | null; "error"?: ApiSchemas["AttachmentError"] | null }
  "AttachmentUploadResult": { "request_id": string; "batch_id": string; "items": Array<ApiSchemas["AttachmentUploadItem"]> }
  "AuthView": { "account": ApiSchemas["AccountView"]; "expires_at": string; "csrf_token": string }
  "BatchConfirmItem": { "revision_id": string; "expected_edit_version": number; "check_id": string; "accepted_warning_codes"?: Array<string>; "accept_missing_content"?: boolean; "chunk_id": string }
  "BatchConfirmRequest": { "draft_set_id": string; "items": Array<ApiSchemas["BatchConfirmItem"]> }
  "BatchConfirmResponse": { "document_id": string; "draft_set_id": string; "results": Array<ApiSchemas["BatchConfirmResult"]> }
  "BatchConfirmResult": { "chunk_id": string; "revision_id": string; "status": "confirmed" | "rejected"; "code"?: string | null; "message": string; "confirmation"?: ApiSchemas["ConfirmResponse"] | null }
  "BindingUpdate": { "knowledge_base_ids": Array<string> }
  "BlockLocator": { "kind": "block"; "block_index": number; "block_kind": "paragraph" | "table" }
  "Body_upload_api_v1_sessions__sid__attachments_post": { "files": Array<string>; "manifest": string }
  "ChangePassword": { "password": string; "current_password": string }
  "CheckFile": { "filename": string; "size_bytes": number }
  "CheckIssue": { "code": string; "severity": "blocker" | "warning" | "info"; "message": string; "related_chunk_ids"?: Array<string> }
  "CheckResponse": { "id": string; "revision_id": string; "body_hash": string; "rules_version": string; "config_fingerprint": string; "fingerprint": string; "status": "blocked" | "warnings" | "passed"; "blocker_count": number; "warning_count": number; "checks": Array<ApiSchemas["CheckIssue"]>; "created_at": string }
  "ChunkConfig": { "strategy": "auto" | "heading" | "heuristic" | "legacy"; "parent_child_enabled": boolean; "parent_size": number; "child_size": number; "chunk_size": number; "chunk_overlap": number; "token_limit": number; "languages": Array<"zh" | "en" | "de" | "mixed">; "separators": Array<string> }
  "ChunkOverrides": { "strategy"?: "auto" | "heading" | "heuristic" | "legacy"; "parent_child_enabled"?: boolean; "parent_size"?: number; "child_size"?: number; "chunk_size"?: number; "chunk_overlap"?: number; "token_limit"?: number; "languages"?: Array<"zh" | "en" | "de" | "mixed">; "separators"?: Array<string> }
  "ConfigCapabilities": { "system_defaults": ApiSchemas["ChunkConfig"]; "preview_max_codepoints": number; "preview_timeout_seconds": number }
  "ConfirmRequest": { "revision_id": string; "expected_edit_version": number; "check_id": string; "accepted_warning_codes"?: Array<string>; "accept_missing_content"?: boolean }
  "ConfirmResponse": { "chunk": ApiSchemas["DraftChunkResponse"]; "confirmation_id": string; "confirmation_version": number; "state"?: "confirmed_pending_index"; "indexed"?: false }
  "CreateAccount": { "username": string }
  "CredentialView": { "account": ApiSchemas["AccountView"]; "temporary_password": string }
  "DefaultsResponse": { "overrides": ApiSchemas["ProcessingDefaults"]; "effective": ApiSchemas["ChunkConfig"]; "system_defaults": ApiSchemas["ChunkConfig"]; "config_version": number; "preview_max_codepoints": number; "preview_timeout_seconds": number }
  "DefaultsUpdate": { "expected_config_version": number; "overrides": ApiSchemas["ProcessingDefaults"] }
  "DeletionPreview": { "knowledge_base_id": string; "name": string; "document_count": number; "preview_token": string }
  "DocumentIndexStatus": { "document_id": string; "total": number; "confirmed": number; "pending_review": number; "ready": number; "searchable": number; "failed": number; "pending": number; "status": string }
  "DocumentPage": { "items": Array<ApiSchemas["DocumentResponse"]>; "total": number; "limit": number; "offset": number }
  "DocumentParserResponse": { "engine": "lightweight" | "builtin" | "markitdown" | "mineru_cloud"; "options": { [key: string]: unknown }; "sources": { [key: string]: string } }
  "DocumentResponse": { "id": string; "knowledge_base_id": string; "batch_id": string; "filename": string; "size_bytes": number; "sha256": string; "format": "pdf" | "docx" | "xlsx" | "pptx" | "txt" | "csv" | "json" | "markdown" | "html" | "png" | "jpg" | "xml" | "yaml" | "log" | "gif" | "bmp" | "tiff" | "webp" | "doc" | "xls" | "ppt" | "docm" | "xlsm" | "pptm" | "odt" | "ods" | "odp" | "rtf" | "epub" | "mhtml" | "xmind"; "media_type": string; "parser": ApiSchemas["DocumentParserResponse"] | null; "page_count": number | null; "source_file_id": string; "current_draft_set_id": string | null; "created_at": string; "task": ApiSchemas["TaskResponse"] }
  "DraftChunkResponse": { "id": string; "parent_id": string | null; "kind": "parent" | "child"; "seq": number; "revision_id": string; "revision": number; "content": string; "context_header": string; "source_start": number; "source_end": number; "source_locations": Array<ApiSchemas["SourceLocation"]>; "warnings": Array<string>; "enabled"?: boolean; "edit_version"?: number; "toggle_version"?: number; "confirmation_version"?: number; "confirmed_revision_id"?: string | null; "active_revision_id"?: string | null; "body_hash"?: string; "precise_location"?: boolean; "searchable"?: boolean; "index_status"?: string; "missing_segments"?: Array<ApiSchemas["ParseSegment"]> }
  "DraftPage": { "document_id": string; "filename": string; "source_file_id": string; "draft_set_id": string | null; "generation_id": string | null; "is_current": boolean; "core_version": string | null; "warnings": Array<string>; "items": Array<ApiSchemas["DraftChunkResponse"]>; "parents": Array<ApiSchemas["DraftChunkResponse"]>; "total": number; "limit": number; "offset": number }
  "DuplicateMatch": { "file_index": number; "filename": string; "reasons": Array<string> }
  "EnabledInput": { "enabled": boolean }
  "EnabledRequest": { "enabled": boolean; "expected_toggle_version": number }
  "EnabledUpdate": { "enabled": boolean }
  "EngineCapability": { "engine": "lightweight" | "builtin" | "markitdown" | "mineru_cloud"; "available": boolean; "reason": string | null; "options"?: { [key: string]: ApiSchemas["EngineOption"] } }
  "EngineOption": { "values": Array<string>; "default": string }
  "ErrorResponse": { "code": string; "message": string; "request_id": string; "details": { [key: string]: unknown } }
  "ExecutionResponse": { "id": string; "parent_id": string | null; "retry_of_id": string | null; "name": string; "status": "pending" | "running" | "waiting" | "completed" | "failed" | "paused" | "cancelled" | "interrupted"; "reason_code": string | null; "error_code": string | null; "error_message": string | null; "counts": { [key: string]: number }; "started_at": string | null; "finished_at": string | null; "duration_ms": number | null; "step_id": string; "kind": "accept_source" | "parse_document" | "reprocess_saved" | "index_chunk"; "lease_epoch": number; "lease_expired": boolean; "attempt_id": string | null; "generation_id": string | null; "children": Array<ApiSchemas["StageResponse"]> }
  "FormatCapability": { "format": "pdf" | "docx" | "xlsx" | "pptx" | "txt" | "csv" | "json" | "markdown" | "html" | "png" | "jpg" | "xml" | "yaml" | "log" | "gif" | "bmp" | "tiff" | "webp" | "doc" | "xls" | "ppt" | "docm" | "xlsm" | "pptm" | "odt" | "ods" | "odp" | "rtf" | "epub" | "mhtml" | "xmind"; "extensions": Array<string>; "default_engine": "lightweight" | "builtin" | "markitdown" | "mineru_cloud"; "engines": Array<ApiSchemas["EngineCapability"]> }
  "GenerationResourceResponse": { "state": "stored" | "filtered_icon" | "unreadable" | "missing" | "unsafe_path" | "external_not_imported" | "unsupported_image_type"; "reference"?: string | null; "url": string | null; "media_type": string | null; "width": number | null; "height": number | null; "start": number; "end"?: number | null; "source_locations"?: Array<ApiSchemas["SourceLocation"]> }
  "GenerationResponse": { "id": string; "document_id": string; "attempt_id": string; "step_id": string | null; "status": string; "pipeline_version": string; "input_sha256": string; "config_fingerprint": string; "chunking": { [key: string]: unknown }; "draft_set_id": string | null; "is_current": boolean; "error_code": string | null; "warnings": Array<string>; "resources": Array<ApiSchemas["GenerationResourceResponse"]>; "diagnostics": { [key: string]: unknown }; "created_at": string; "completed_at": string | null }
  "GrantUpdate": { "account_ids": Array<string> }
  "ImageLocator": { "bbox"?: Array<number> | null; "kind": "image"; "resource": string }
  "IndexStatus": { "chunk_id": string; "index_id"?: string | null; "revision_id"?: string | null; "active_revision_id"?: string | null; "status": string; "phase"?: string | null; "retry_count"?: number; "token_count"?: number | null; "error_code"?: string | null; "error_message"?: string | null; "enabled": boolean; "searchable"?: boolean; "can_retry"?: boolean; "updated_at"?: string | null }
  "InteractionReply": { "request_id": string; "expected_version": number; "interaction_id": string; "action": "confirm" | "submit" | "select" | "multi_select" | "text" | "skip" | "cancel"; "values"?: { [key: string]: unknown }; "option_id"?: string | null; "option_ids"?: Array<string>; "source_session_id"?: string | null; "text"?: string }
  "InteractionView": { "id": string; "kind": "inputs" | "confirm" | "select" | "multi_select" | "text"; "payload": { [key: string]: unknown }; "expires_at": string; "task_version": number }
  "JsonPathLocator": { "kind": "json_path"; "path": string }
  "KnowledgeBaseCreate": { "processing_defaults"?: ApiSchemas["ProcessingDefaults"]; "name": string; "description"?: string }
  "KnowledgeBaseDelete": { "preview_token": string }
  "KnowledgeBaseResponse": { "id": string; "name": string; "description": string; "type": "document"; "processing_defaults": { [key: string]: unknown }; "config_version": number; "edit_version": number; "created_at": string; "updated_at": string }
  "KnowledgeBaseUpdate": { "name": string; "description": string; "expected_edit_version": number }
  "KnowledgeOverview": { "document_count": number; "searchable_chunk_count": number; "pending_review_count": number }
  "LineLocator": { "kind": "line"; "line_start": number; "line_end": number }
  "LoginInput": { "username": string; "password": string }
  "MemoryConflictResolve": { "revision_id": string; "expected_version": number }
  "MemoryItemToggle": { "enabled": boolean; "expected_version": number }
  "MemoryOverview": { "total_items": number; "active_items": number; "disabled_items": number; "total_topics": number; "active_topics": number; "pending_conflicts": number }
  "MemoryReceiptView": { "id": string; "message_id": string; "status": string; "error_code"?: string | null; "message": string; "created_at": string; "updated_at": string }
  "MemoryRunDetail": { "run_id": string; "status": string; "notice"?: string | null; "provided"?: Array<{ [key: string]: unknown }>; "not_provided_count"?: number; "candidate_count"?: number; "supplement_actions"?: Array<{ [key: string]: unknown }>; "budget"?: { [key: string]: unknown }; "manifests"?: Array<{ [key: string]: unknown }> }
  "MemorySettings": { "enabled": boolean; "consent_generation": number; "revocation_epoch": number; "updated_at"?: string | null }
  "MemorySettingsPatch": { "enabled": boolean; "expected_generation": number }
  "MemoryTopic": { "id": string; "name": string; "aliases"?: Array<string>; "status": string; "version": number; "item_count"?: number; "summary"?: string | null; "created_at"?: string | null; "updated_at"?: string | null; "archived_at"?: string | null }
  "MemoryTopicCreate": { "name": string; "aliases"?: Array<string> }
  "MemoryTopicPatch": { "name"?: string | null; "status"?: "active" | "archived" | null; "expected_version": number }
  "MessagePage": { "items": Array<ApiSchemas["MessageResponse"]>; "related_items"?: Array<ApiSchemas["MessageResponse"]>; "next_cursor": string | null }
  "MessageResponse": { "id": string; "session_id": string; "request_id": string; "role": "user" | "assistant"; "user_message_id": string | null; "retry_of_message_id": string | null; "attempt_no": number; "content": string; "run_state": "queued" | "running" | "stopping" | "succeeded" | "failed" | "cancelled" | "interrupted" | null; "stage": string | null; "execution_context": { [key: string]: unknown }; "attachments"?: Array<{ [key: string]: unknown }>; "source_references"?: Array<{ [key: string]: unknown }>; "turn_context"?: { [key: string]: unknown }; "result_context"?: { [key: string]: unknown }; "knowledge_references": Array<{ [key: string]: unknown }>; "diagnostics": { [key: string]: unknown }; "error": { [key: string]: unknown }; "memory_receipt"?: { [key: string]: unknown } | null; "last_seq": number; "created_at": string; "updated_at": string }
  "PageLocator": { "bbox"?: Array<number> | null; "kind": "page"; "page": number }
  "ParseSegment": { "locator": ApiSchemas["PageLocator"] | ApiSchemas["SheetRowLocator"] | ApiSchemas["SlideLocator"] | ApiSchemas["BlockLocator"] | ApiSchemas["LineLocator"] | ApiSchemas["JsonPathLocator"] | ApiSchemas["ImageLocator"]; "status": "ok" | "failed" | "empty"; "error_code"?: string | null; "provider_status"?: "reported" | "unverified" | null }
  "ParsingReadiness": { "status": "ready" | "unavailable" | "not_configured" | "not_implemented"; "message": string; "engines": { [key: string]: ApiSchemas["ServiceComponent"] } }
  "ParsingResponse": { "id": string; "document_id": string; "sequence": number; "previous_attempt_id": string | null; "step_id": string | null; "is_current": boolean; "format": "pdf" | "docx" | "xlsx" | "pptx" | "txt" | "csv" | "json" | "markdown" | "html" | "png" | "jpg" | "xml" | "yaml" | "log" | "gif" | "bmp" | "tiff" | "webp" | "doc" | "xls" | "ppt" | "docm" | "xlsm" | "pptm" | "odt" | "ods" | "odp" | "rtf" | "epub" | "mhtml" | "xmind"; "options": { [key: string]: unknown }; "parser": string; "phase": string; "config_fingerprint": string; "mineru_mode": "vlm" | "pipeline" | null; "remote_batch_id": string | null; "remote_state": string | null; "retry_count": number; "wait_started_at": string | null; "wait_deadline": string | null; "wait_windows": Array<{ [key: string]: string }>; "warnings": Array<string>; "page_states": Array<{ [key: string]: number | string }>; "created_at": string; "updated_at": string; "artifacts": Array<ApiSchemas["ArtifactResponse"]> }
  "PreviewChunk": { "seq": number; "start": number; "end": number; "content": string; "context_header": string; "parent_index": number | null }
  "PreviewDiagnostics": { "selected_strategy": string; "tier_chain": Array<string>; "rejected": Array<ApiSchemas["TierRejection"]>; "child_runs": Array<ApiSchemas["StrategyDiagnostic"]>; "warnings": Array<string>; "oversized_chunk_seqs": Array<number>; "model_limits_checked": false }
  "PreviewRequest": { "text": string; "overrides"?: ApiSchemas["ChunkOverrides"] }
  "PreviewResponse": { "core_version": string; "normalized_codepoints": number; "parents": Array<ApiSchemas["PreviewChunk"]>; "chunks": Array<ApiSchemas["PreviewChunk"]>; "diagnostics": ApiSchemas["PreviewDiagnostics"]; "effective": ApiSchemas["ChunkConfig"]; "config_fingerprint": string; "elapsed_ms": number }
  "ProcessingDefaults": { "strategy"?: "auto" | "heading" | "heuristic" | "legacy"; "parent_child_enabled"?: boolean; "parent_size"?: number; "child_size"?: number; "chunk_size"?: number; "chunk_overlap"?: number; "token_limit"?: number; "languages"?: Array<"zh" | "en" | "de" | "mixed">; "separators"?: Array<string>; "parser_overrides"?: { [key: string]: "lightweight" | "builtin" | "markitdown" | "mineru_cloud" }; "xlsx_first_row_as_header"?: boolean }
  "ProcessingPreview": { "document_id": string; "attempt_id": string; "input_artifact_id": string; "input_sha256": string; "pipeline_version": string; "config_fingerprint": string; "chunking": ApiSchemas["ChunkConfig"]; "current_draft_set_id": string | null; "current_children": number; "edited_children": number; "confirmed_children": number; "active_children": number; "disabled_children": number; "provider_call_required"?: false; "preview_token": string; "warnings": Array<string> }
  "ProcessingPreviewRequest": { "chunking"?: ApiSchemas["ChunkOverrides"] }
  "QuestionCreate": { "request_id": string; "question": string; "knowledge_base_ids"?: Array<string>; "attachment_ids"?: Array<string>; "skill_id"?: string | null; "skill_selection"?: "explicit" | "default"; "skill_turn"?: ApiSchemas["SkillTurn"] | null; "clarification_of"?: string | null; "suggestion_of"?: ApiSchemas["SuggestionOrigin"] | null; "skill_suggestion_of"?: ApiSchemas["SkillSuggestionOrigin"] | null; "memory_topic_id"?: string | null; "clear_memory_topic"?: boolean }
  "QuestionResponse": { "user_message": ApiSchemas["MessageResponse"]; "assistant_message": ApiSchemas["MessageResponse"]; "memory_receipt"?: ApiSchemas["MemoryReceiptView"] | null }
  "QuotaUpdate": { "workspace_day"?: number | null; "workspace_month"?: number | null; "account_day"?: number | null; "account_month"?: number | null; "warn_ratio"?: number }
  "QuotaView": { "workspace_day": number | null; "workspace_month": number | null; "account_day": number | null; "account_month": number | null; "warn_ratio": number; "updated_by": string | null; "updated_at": string | null }
  "RebuildRequest": { "chunking"?: ApiSchemas["ChunkOverrides"]; "preview_token": string }
  "ReprocessConfig": { "attempt_id": string; "format": "pdf" | "docx" | "xlsx" | "pptx" | "txt" | "csv" | "json" | "markdown" | "html" | "png" | "jpg" | "xml" | "yaml" | "log" | "gif" | "bmp" | "tiff" | "webp" | "doc" | "xls" | "ppt" | "docm" | "xlsm" | "pptm" | "odt" | "ods" | "odp" | "rtf" | "epub" | "mhtml" | "xmind"; "engine": "lightweight" | "builtin" | "markitdown" | "mineru_cloud"; "options": { [key: string]: unknown }; "chunking": ApiSchemas["ChunkConfig"]; "config_fingerprint": string; "can_rebuild": boolean; "busy": boolean }
  "ReprocessParser": { "engine": "lightweight" | "builtin" | "markitdown" | "mineru_cloud"; "expected_attempt_id": string; "options"?: ApiSchemas["ReselectOptions"]; "expected_config_fingerprint": string; "chunking"?: ApiSchemas["ChunkOverrides"] }
  "ReselectOptions": { "mineru_mode"?: "vlm" | "pipeline" | null; "pdf_force_scanned"?: boolean; "xlsx_first_row_as_header"?: boolean }
  "ReselectParser": { "engine": "lightweight" | "builtin" | "markitdown" | "mineru_cloud"; "expected_attempt_id": string; "options"?: ApiSchemas["ReselectOptions"] }
  "RetryCreate": { "request_id": string }
  "RetryInput": { "index_id": string }
  "ReviewPage": { "document_id": string; "draft_set_id": string; "total": number; "offset": number; "limit": number; "items": Array<ApiSchemas["ReviewResponse"]> }
  "ReviewPreviewRequest": { "draft_set_id": string; "chunk_ids"?: Array<string> | null }
  "ReviewResponse": { "chunk": ApiSchemas["DraftChunkResponse"]; "check": ApiSchemas["CheckResponse"] }
  "RevisionCheck": { "revision_id": string; "expected_edit_version": number }
  "RevisionCreate": { "expected_edit_version": number; "expected_revision_id": string; "content": string }
  "ServiceComponent": { "status": "ready" | "unavailable" | "not_configured" | "not_implemented"; "message": string }
  "ServiceComponents": { "database": ApiSchemas["ServiceComponent"]; "broker": ApiSchemas["ServiceComponent"]; "worker": ApiSchemas["ServiceComponent"]; "storage": ApiSchemas["ServiceComponent"]; "parsing": ApiSchemas["ParsingReadiness"]; "indexing": ApiSchemas["ServiceComponent"]; "qa": ApiSchemas["ServiceComponent"] }
  "ServiceLiveness": { "status": "alive" }
  "ServiceReadiness": { "status": "ready" | "degraded"; "components": ApiSchemas["ServiceComponents"] }
  "SessionCreate": { "title"?: string }
  "SessionPage": { "items": Array<ApiSchemas["SessionResponse"]>; "next_cursor": string | null }
  "SessionResponse": { "id": string; "title": string; "channel": string; "last_request_state": { [key: string]: unknown }; "memory_topic_id"?: string | null; "created_at": string; "updated_at": string }
  "SheetRowLocator": { "kind": "sheet_row"; "sheet": string; "row": number; "hidden"?: boolean | null }
  "SkillSuggestionOrigin": { "run_id": string; "task_id": string; "choice": "skill" | "plain" }
  "SkillTaskPage": { "items": Array<ApiSchemas["SkillTaskView"]>; "active_task": ApiSchemas["SkillTaskView"] | null; "selection_revision"?: number; "capacity"?: number; "server_time"?: string | null }
  "SkillTaskView": { "id": string; "session_id": string; "skill_id": string; "name": string; "display_name": string; "status": "running" | "waiting" | "ready" | "paused" | "pausing" | "blocked" | "ended" | "closed" | "expired"; "version": number; "parameters": { [key: string]: unknown }; "field_sources": { [key: string]: unknown }; "scope": Array<string>; "input_schema": { [key: string]: unknown }; "result_run_id": string | null; "last_run_id": string | null; "expires_at": string; "interaction": ApiSchemas["InteractionView"] | null; "ended_at"?: string | null; "outcome"?: string; "permitted_actions"?: Array<string>; "transferred_to"?: string | null }
  "SkillTurn": { "task_id": string; "expected_version": number; "action"?: "auto" | "continue" | "explain" | "exit" | "respond"; "result_run_id"?: string | null; "interaction_id"?: string | null; "response"?: { [key: string]: unknown } }
  "SlideLocator": { "kind": "slide"; "slide": number; "part": "visible" | "notes" }
  "SourceLocation": { "start": number; "end": number; "page"?: number | null; "locator": ApiSchemas["PageLocator"] | ApiSchemas["SheetRowLocator"] | ApiSchemas["SlideLocator"] | ApiSchemas["BlockLocator"] | ApiSchemas["LineLocator"] | ApiSchemas["JsonPathLocator"] | ApiSchemas["ImageLocator"]; "mapping": string; "source_id"?: string | null; "partial"?: boolean; "bbox"?: Array<number> | null }
  "SourceView": { "source_file_id": string; "source_version": string; "document_id": string; "attempt_id": string; "generation_id": string | null; "format": "pdf" | "docx" | "xlsx" | "pptx" | "txt" | "csv" | "json" | "markdown" | "html" | "png" | "jpg" | "xml" | "yaml" | "log" | "gif" | "bmp" | "tiff" | "webp" | "doc" | "xls" | "ppt" | "docm" | "xlsm" | "pptm" | "odt" | "ods" | "odp" | "rtf" | "epub" | "mhtml" | "xmind"; "current": boolean; "units": Array<ApiSchemas["SourceViewUnit"]>; "segments": Array<{ [key: string]: unknown }>; "diagnostics": Array<{ [key: string]: unknown }>; "warnings": Array<string>; "manifest": { [key: string]: unknown } | null; "resources": Array<ApiSchemas["SourceViewResource"]> }
  "SourceViewResource": { "reference": string; "url": string; "media_type": string; "sha256": string }
  "SourceViewUnit": { "text": string; "locator": { [key: string]: unknown } }
  "StageResponse": { "id": string; "parent_id": string | null; "retry_of_id": string | null; "name": string; "status": "pending" | "running" | "waiting" | "completed" | "failed" | "paused" | "cancelled" | "interrupted"; "reason_code": string | null; "error_code": string | null; "error_message": string | null; "counts": { [key: string]: number }; "started_at": string | null; "finished_at": string | null; "duration_ms": number | null }
  "StrategyDiagnostic": { "selected_strategy": string; "tier_chain": Array<string>; "rejected": Array<ApiSchemas["TierRejection"]> }
  "SuggestionOrigin": { "run_id": string; "suggestion_id": string }
  "TaskCommandCreate": { "command_id": string; "source_session_id": string; "expected_version": number; "expected_selection_revision": number; "action": "pause" | "resume" | "close" | "transfer_to_new_session" }
  "TaskCommandView": { "command_id": string; "status": string; "task"?: ApiSchemas["SkillTaskView"] | null; "target_session_id"?: string | null; "resume_request_id"?: string | null; "resume_status"?: string | null; "resume_run_id"?: string | null; "error_code"?: string | null }
  "TaskPage": { "items": Array<ApiSchemas["TaskResponse"]>; "total": number; "limit": number; "offset": number }
  "TaskResponse": { "id": string; "document_id": string; "knowledge_base_id": string; "filename": string; "format": "pdf" | "docx" | "xlsx" | "pptx" | "txt" | "csv" | "json" | "markdown" | "html" | "png" | "jpg" | "xml" | "yaml" | "log" | "gif" | "bmp" | "tiff" | "webp" | "doc" | "xls" | "ppt" | "docm" | "xlsm" | "pptm" | "odt" | "ods" | "odp" | "rtf" | "epub" | "mhtml" | "xmind"; "status": "queued" | "running" | "awaiting_parser" | "waiting_parser" | "waiting_timeout" | "needs_attention" | "awaiting_review" | "failed"; "stage": string; "received_files": number; "parsed_pages": number | null; "source_page_count": number | null; "error_code": string | null; "error_message": string | null; "created_at": string; "updated_at": string; "started_at": string | null; "config_fingerprint": string | null; "mineru_mode": "vlm" | "pipeline" | null; "dispatch_attempts": number; "dispatch_error_code": string | null }
  "TaskTimeline": { "task": ApiSchemas["TaskResponse"]; "current_draft_set_id": string | null; "active_generation_id": string | null; "executions": Array<ApiSchemas["ExecutionResponse"]>; "total": number; "limit": number; "offset": number; "history_incomplete": boolean; "observed_at": string }
  "TierRejection": { "strategy": string; "reason": string }
  "ToolTest": { "args"?: { [key: string]: unknown } }
  "TraceRun": { "id": string; "account_id": string | null; "username": string | null; "started_at": string; "kind": "qa" | "skill"; "skill_name": string | null; "model_calls": number; "tool_calls": number; "input_tokens": number | null; "output_tokens": number | null; "cost_micro": number | null; "currency": string | null; "duration_ms": number | null; "status": "running" | "succeeded" | "failed" | "cancelled" | "interrupted"; "error_code": string | null; "error_message": string | null; "missing_usage": number }
  "TraceRunPage": { "items": Array<ApiSchemas["TraceRun"]>; "next_cursor": string | null }
  "TraceRunSpans": { "run_id": string; "items": Array<ApiSchemas["TraceSpanView"]> }
  "TraceSpanView": { "id": string; "kind": "chat" | "tool"; "operation": string; "purpose": string; "method": string | null; "request_model": string | null; "response_model": string | null; "tool_name": string | null; "input_tokens": number | null; "output_tokens": number | null; "cost_micro": number | null; "currency": string | null; "started_at": string; "duration_ms": number; "first_token_ms": number | null; "status": "ok" | "error" | "cancelled"; "error_code": string | null; "finish_reason": string | null; "background": boolean }
  "TurnContext": { "version"?: 2; "skill_trace"?: { [key: string]: unknown } | null; "run_id": string; "mode": "plain" | "knowledge_base" | "attachment" | "combined"; "state"?: "pending" | "frozen"; "selected_knowledge_base_ids"?: Array<string>; "selected_attachment_ids"?: Array<string>; "retrieved"?: Array<{ [key: string]: unknown }>; "included"?: Array<{ [key: string]: unknown }>; "skipped"?: Array<{ [key: string]: unknown }>; "prompt_messages"?: Array<{ [key: string]: string }>; "cited_ref_nos"?: Array<number>; "coverage"?: { [key: string]: unknown }; "frozen_at"?: string | null }
  "UploadCapabilities": { "formats": Array<ApiSchemas["FormatCapability"]>; "max_file_bytes": number; "max_batch_bytes": number; "max_files": number; "max_pdf_pages": number; "parsing_available": boolean; "message": string }
  "UploadCheck": { "files": Array<ApiSchemas["CheckFile"]> }
  "UploadCheckResult": { "duplicates": Array<ApiSchemas["DuplicateMatch"]> }
  "UploadResult": { "batch_id": string; "documents": Array<ApiSchemas["DocumentResponse"]> }
  "UsageAlertView": { "id": string; "scope": "workspace" | "account"; "account_id": string | null; "username": string | null; "period": "day" | "month"; "period_start": string; "level": "warn" | "alert"; "limit_tokens": number; "warn_ratio": number; "used_tokens": number; "triggered_at": string; "acknowledged_by": string | null; "acknowledged_at": string | null }
  "UsageAlerts": { "open": Array<ApiSchemas["UsageAlertView"]>; "acknowledged": Array<ApiSchemas["UsageAlertView"]> }
  "UsagePeriod": { "start": string; "end": string; "workspace_tokens": number | null; "workspace_missing_usage": number | null; "accounts": Array<ApiSchemas["AccountUsage"]> }
  "UsageSummary": { "date": string; "day": ApiSchemas["UsagePeriod"]; "month": ApiSchemas["UsagePeriod"] }
}

export interface ApiPaths {
  "/api/v1/accounts": {
    "get": {
      responses: {
        "200": ApiSchemas["AccountPage"]
        "404": ApiSchemas["ErrorResponse"]
        "422": ApiSchemas["ErrorResponse"]
        "500": ApiSchemas["ErrorResponse"]
      }
    }
    "post": {
      body: ApiSchemas["CreateAccount"]
      responses: {
        "201": ApiSchemas["CredentialView"]
        "404": ApiSchemas["ErrorResponse"]
        "422": ApiSchemas["ErrorResponse"]
        "500": ApiSchemas["ErrorResponse"]
      }
    }
  }
  "/api/v1/accounts/{account_id}": {
    "patch": {
      body: ApiSchemas["EnabledInput"]
      responses: {
        "200": ApiSchemas["AccountView"]
        "404": ApiSchemas["ErrorResponse"]
        "422": ApiSchemas["ErrorResponse"]
        "500": ApiSchemas["ErrorResponse"]
      }
    }
  }
  "/api/v1/accounts/{account_id}/reset-password": {
    "post": {
      responses: {
        "200": ApiSchemas["CredentialView"]
        "404": ApiSchemas["ErrorResponse"]
        "422": ApiSchemas["ErrorResponse"]
        "500": ApiSchemas["ErrorResponse"]
      }
    }
  }
  "/api/v1/auth/login": {
    "post": {
      body: ApiSchemas["LoginInput"]
      responses: {
        "200": ApiSchemas["AuthView"]
        "404": ApiSchemas["ErrorResponse"]
        "422": ApiSchemas["ErrorResponse"]
        "500": ApiSchemas["ErrorResponse"]
      }
    }
  }
  "/api/v1/auth/logout": {
    "post": {
      responses: {
        "204": unknown
        "404": ApiSchemas["ErrorResponse"]
        "422": ApiSchemas["ErrorResponse"]
        "500": ApiSchemas["ErrorResponse"]
      }
    }
  }
  "/api/v1/auth/me": {
    "get": {
      responses: {
        "200": ApiSchemas["AuthView"]
        "404": ApiSchemas["ErrorResponse"]
        "422": ApiSchemas["ErrorResponse"]
        "500": ApiSchemas["ErrorResponse"]
      }
    }
  }
  "/api/v1/auth/password": {
    "post": {
      body: ApiSchemas["ChangePassword"]
      responses: {
        "200": ApiSchemas["AuthView"]
        "404": ApiSchemas["ErrorResponse"]
        "422": ApiSchemas["ErrorResponse"]
        "500": ApiSchemas["ErrorResponse"]
      }
    }
  }
  "/api/v1/capabilities": {
    "get": {
      responses: {
        "200": unknown
        "404": ApiSchemas["ErrorResponse"]
        "422": ApiSchemas["ErrorResponse"]
        "500": ApiSchemas["ErrorResponse"]
      }
    }
  }
  "/api/v1/capabilities/scan": {
    "post": {
      responses: {
        "200": unknown
        "404": ApiSchemas["ErrorResponse"]
        "422": ApiSchemas["ErrorResponse"]
        "500": ApiSchemas["ErrorResponse"]
      }
    }
  }
  "/api/v1/capabilities/{entry_id}": {
    "get": {
      responses: {
        "200": unknown
        "404": ApiSchemas["ErrorResponse"]
        "422": ApiSchemas["ErrorResponse"]
        "500": ApiSchemas["ErrorResponse"]
      }
    }
  }
  "/api/v1/capabilities/{entry_id}/enabled": {
    "put": {
      body: ApiSchemas["EnabledUpdate"]
      responses: {
        "200": ApiSchemas["EnabledUpdate"]
        "404": ApiSchemas["ErrorResponse"]
        "422": ApiSchemas["ErrorResponse"]
        "500": ApiSchemas["ErrorResponse"]
      }
    }
  }
  "/api/v1/capabilities/{entry_id}/grants": {
    "get": {
      responses: {
        "200": unknown
        "404": ApiSchemas["ErrorResponse"]
        "422": ApiSchemas["ErrorResponse"]
        "500": ApiSchemas["ErrorResponse"]
      }
    }
    "put": {
      body: ApiSchemas["GrantUpdate"]
      responses: {
        "200": unknown
        "404": ApiSchemas["ErrorResponse"]
        "422": ApiSchemas["ErrorResponse"]
        "500": ApiSchemas["ErrorResponse"]
      }
    }
  }
  "/api/v1/capabilities/{entry_id}/knowledge-bases": {
    "get": {
      responses: {
        "200": unknown
        "404": ApiSchemas["ErrorResponse"]
        "422": ApiSchemas["ErrorResponse"]
        "500": ApiSchemas["ErrorResponse"]
      }
    }
    "put": {
      body: ApiSchemas["BindingUpdate"]
      responses: {
        "200": unknown
        "404": ApiSchemas["ErrorResponse"]
        "422": ApiSchemas["ErrorResponse"]
        "500": ApiSchemas["ErrorResponse"]
      }
    }
  }
  "/api/v1/capabilities/{entry_id}/test": {
    "post": {
      body: ApiSchemas["ToolTest"]
      responses: {
        "200": unknown
        "404": ApiSchemas["ErrorResponse"]
        "422": ApiSchemas["ErrorResponse"]
        "500": ApiSchemas["ErrorResponse"]
      }
    }
  }
  "/api/v1/chunking/defaults": {
    "get": {
      responses: {
        "200": ApiSchemas["ConfigCapabilities"]
        "404": ApiSchemas["ErrorResponse"]
        "422": ApiSchemas["ErrorResponse"]
        "500": ApiSchemas["ErrorResponse"]
      }
    }
  }
  "/api/v1/chunking/preview": {
    "post": {
      body: ApiSchemas["PreviewRequest"]
      responses: {
        "200": ApiSchemas["PreviewResponse"]
        "404": ApiSchemas["ErrorResponse"]
        "422": ApiSchemas["ErrorResponse"]
        "500": ApiSchemas["ErrorResponse"]
        "503": ApiSchemas["ErrorResponse"]
      }
    }
  }
  "/api/v1/chunks/{chunk_id}": {
    "get": {
      responses: {
        "200": ApiSchemas["DraftChunkResponse"]
        "404": ApiSchemas["ErrorResponse"]
        "409": ApiSchemas["ErrorResponse"]
        "422": ApiSchemas["ErrorResponse"]
        "500": ApiSchemas["ErrorResponse"]
      }
    }
  }
  "/api/v1/chunks/{chunk_id}/check": {
    "post": {
      body: ApiSchemas["RevisionCheck"]
      responses: {
        "200": ApiSchemas["ReviewResponse"]
        "404": ApiSchemas["ErrorResponse"]
        "409": ApiSchemas["ErrorResponse"]
        "422": ApiSchemas["ErrorResponse"]
        "500": ApiSchemas["ErrorResponse"]
      }
    }
  }
  "/api/v1/chunks/{chunk_id}/confirm": {
    "post": {
      body: ApiSchemas["ConfirmRequest"]
      responses: {
        "200": ApiSchemas["ConfirmResponse"]
        "404": ApiSchemas["ErrorResponse"]
        "409": ApiSchemas["ErrorResponse"]
        "422": ApiSchemas["ErrorResponse"]
        "500": ApiSchemas["ErrorResponse"]
      }
    }
  }
  "/api/v1/chunks/{chunk_id}/enabled": {
    "patch": {
      body: ApiSchemas["EnabledRequest"]
      responses: {
        "200": ApiSchemas["DraftChunkResponse"]
        "404": ApiSchemas["ErrorResponse"]
        "409": ApiSchemas["ErrorResponse"]
        "422": ApiSchemas["ErrorResponse"]
        "500": ApiSchemas["ErrorResponse"]
      }
    }
  }
  "/api/v1/chunks/{chunk_id}/indexing": {
    "get": {
      responses: {
        "200": ApiSchemas["IndexStatus"]
        "404": ApiSchemas["ErrorResponse"]
        "422": ApiSchemas["ErrorResponse"]
        "500": ApiSchemas["ErrorResponse"]
      }
    }
  }
  "/api/v1/chunks/{chunk_id}/indexing/retry": {
    "post": {
      body: ApiSchemas["RetryInput"]
      responses: {
        "200": ApiSchemas["IndexStatus"]
        "404": ApiSchemas["ErrorResponse"]
        "422": ApiSchemas["ErrorResponse"]
        "500": ApiSchemas["ErrorResponse"]
      }
    }
  }
  "/api/v1/chunks/{chunk_id}/revisions": {
    "post": {
      body: ApiSchemas["RevisionCreate"]
      responses: {
        "200": ApiSchemas["ReviewResponse"]
        "404": ApiSchemas["ErrorResponse"]
        "409": ApiSchemas["ErrorResponse"]
        "422": ApiSchemas["ErrorResponse"]
        "500": ApiSchemas["ErrorResponse"]
      }
    }
  }
  "/api/v1/documents/{document_id}": {
    "delete": {
      responses: {
        "204": unknown
        "404": ApiSchemas["ErrorResponse"]
        "422": ApiSchemas["ErrorResponse"]
        "500": ApiSchemas["ErrorResponse"]
      }
    }
    "get": {
      responses: {
        "200": ApiSchemas["DocumentResponse"]
        "404": ApiSchemas["ErrorResponse"]
        "422": ApiSchemas["ErrorResponse"]
        "500": ApiSchemas["ErrorResponse"]
      }
    }
  }
  "/api/v1/documents/{document_id}/artifacts/{artifact_id}": {
    "get": {
      responses: {
        "200": unknown
        "404": ApiSchemas["ErrorResponse"]
        "422": ApiSchemas["ErrorResponse"]
        "500": ApiSchemas["ErrorResponse"]
      }
    }
  }
  "/api/v1/documents/{document_id}/chunks": {
    "get": {
      responses: {
        "200": ApiSchemas["DraftPage"]
        "404": ApiSchemas["ErrorResponse"]
        "422": ApiSchemas["ErrorResponse"]
        "500": ApiSchemas["ErrorResponse"]
      }
    }
  }
  "/api/v1/documents/{document_id}/confirm": {
    "post": {
      body: ApiSchemas["BatchConfirmRequest"]
      responses: {
        "200": ApiSchemas["BatchConfirmResponse"]
        "404": ApiSchemas["ErrorResponse"]
        "409": ApiSchemas["ErrorResponse"]
        "422": ApiSchemas["ErrorResponse"]
        "500": ApiSchemas["ErrorResponse"]
      }
    }
  }
  "/api/v1/documents/{document_id}/generations": {
    "get": {
      responses: {
        "200": Array<ApiSchemas["GenerationResponse"]>
        "404": ApiSchemas["ErrorResponse"]
        "422": ApiSchemas["ErrorResponse"]
        "500": ApiSchemas["ErrorResponse"]
      }
    }
  }
  "/api/v1/documents/{document_id}/generations/{generation_id}/resources/{resource_id}": {
    "get": {
      responses: {
        "200": unknown
        "404": ApiSchemas["ErrorResponse"]
        "422": ApiSchemas["ErrorResponse"]
        "500": ApiSchemas["ErrorResponse"]
      }
    }
  }
  "/api/v1/documents/{document_id}/indexing": {
    "get": {
      responses: {
        "200": ApiSchemas["DocumentIndexStatus"]
        "404": ApiSchemas["ErrorResponse"]
        "422": ApiSchemas["ErrorResponse"]
        "500": ApiSchemas["ErrorResponse"]
      }
    }
  }
  "/api/v1/documents/{document_id}/parsing": {
    "get": {
      responses: {
        "200": ApiSchemas["ParsingResponse"]
        "404": ApiSchemas["ErrorResponse"]
        "422": ApiSchemas["ErrorResponse"]
        "500": ApiSchemas["ErrorResponse"]
      }
    }
  }
  "/api/v1/documents/{document_id}/parsing/attempts": {
    "get": {
      responses: {
        "200": Array<ApiSchemas["ParsingResponse"]>
        "404": ApiSchemas["ErrorResponse"]
        "422": ApiSchemas["ErrorResponse"]
        "500": ApiSchemas["ErrorResponse"]
      }
    }
  }
  "/api/v1/documents/{document_id}/parsing/config": {
    "get": {
      responses: {
        "200": ApiSchemas["ReprocessConfig"]
        "404": ApiSchemas["ErrorResponse"]
        "422": ApiSchemas["ErrorResponse"]
        "500": ApiSchemas["ErrorResponse"]
      }
    }
  }
  "/api/v1/documents/{document_id}/parsing/continue": {
    "post": {
      responses: {
        "200": ApiSchemas["TaskResponse"]
        "404": ApiSchemas["ErrorResponse"]
        "422": ApiSchemas["ErrorResponse"]
        "500": ApiSchemas["ErrorResponse"]
      }
    }
  }
  "/api/v1/documents/{document_id}/parsing/recover-upload": {
    "post": {
      responses: {
        "200": ApiSchemas["TaskResponse"]
        "404": ApiSchemas["ErrorResponse"]
        "422": ApiSchemas["ErrorResponse"]
        "500": ApiSchemas["ErrorResponse"]
      }
    }
  }
  "/api/v1/documents/{document_id}/parsing/reprocess": {
    "post": {
      body: ApiSchemas["ReprocessParser"]
      responses: {
        "200": ApiSchemas["TaskResponse"]
        "404": ApiSchemas["ErrorResponse"]
        "422": ApiSchemas["ErrorResponse"]
        "500": ApiSchemas["ErrorResponse"]
      }
    }
  }
  "/api/v1/documents/{document_id}/parsing/reselect": {
    "post": {
      body: ApiSchemas["ReselectParser"]
      responses: {
        "200": ApiSchemas["TaskResponse"]
        "404": ApiSchemas["ErrorResponse"]
        "422": ApiSchemas["ErrorResponse"]
        "500": ApiSchemas["ErrorResponse"]
      }
    }
  }
  "/api/v1/documents/{document_id}/parsing/retry": {
    "post": {
      responses: {
        "200": ApiSchemas["TaskResponse"]
        "404": ApiSchemas["ErrorResponse"]
        "422": ApiSchemas["ErrorResponse"]
        "500": ApiSchemas["ErrorResponse"]
      }
    }
  }
  "/api/v1/documents/{document_id}/parsing/retry-failed-pages": {
    "post": {
      responses: {
        "200": ApiSchemas["TaskResponse"]
        "404": ApiSchemas["ErrorResponse"]
        "422": ApiSchemas["ErrorResponse"]
        "500": ApiSchemas["ErrorResponse"]
      }
    }
  }
  "/api/v1/documents/{document_id}/processing/preview": {
    "post": {
      body: ApiSchemas["ProcessingPreviewRequest"]
      responses: {
        "200": ApiSchemas["ProcessingPreview"]
        "404": ApiSchemas["ErrorResponse"]
        "422": ApiSchemas["ErrorResponse"]
        "500": ApiSchemas["ErrorResponse"]
      }
    }
  }
  "/api/v1/documents/{document_id}/processing/rebuild": {
    "post": {
      body: ApiSchemas["RebuildRequest"]
      responses: {
        "202": ApiSchemas["GenerationResponse"]
        "404": ApiSchemas["ErrorResponse"]
        "422": ApiSchemas["ErrorResponse"]
        "500": ApiSchemas["ErrorResponse"]
      }
    }
  }
  "/api/v1/documents/{document_id}/review": {
    "post": {
      body: ApiSchemas["ReviewPreviewRequest"]
      responses: {
        "200": ApiSchemas["ReviewPage"]
        "404": ApiSchemas["ErrorResponse"]
        "409": ApiSchemas["ErrorResponse"]
        "422": ApiSchemas["ErrorResponse"]
        "500": ApiSchemas["ErrorResponse"]
      }
    }
  }
  "/api/v1/files/{file_id}": {
    "get": {
      responses: {
        "200": Blob
        "206": unknown
        "304": unknown
        "404": ApiSchemas["ErrorResponse"]
        "416": unknown
        "422": ApiSchemas["ErrorResponse"]
        "500": ApiSchemas["ErrorResponse"]
      }
    }
    "head": {
      responses: {
        "200": unknown
        "404": ApiSchemas["ErrorResponse"]
        "422": ApiSchemas["ErrorResponse"]
        "500": ApiSchemas["ErrorResponse"]
      }
    }
  }
  "/api/v1/files/{file_id}/view": {
    "get": {
      responses: {
        "200": ApiSchemas["SourceView"]
        "404": ApiSchemas["ErrorResponse"]
        "422": ApiSchemas["ErrorResponse"]
        "500": ApiSchemas["ErrorResponse"]
      }
    }
  }
  "/api/v1/health/live": {
    "get": {
      responses: {
        "200": ApiSchemas["ServiceLiveness"]
        "404": ApiSchemas["ErrorResponse"]
        "422": ApiSchemas["ErrorResponse"]
        "500": ApiSchemas["ErrorResponse"]
      }
    }
  }
  "/api/v1/health/ready": {
    "get": {
      responses: {
        "200": ApiSchemas["ServiceReadiness"]
        "404": ApiSchemas["ErrorResponse"]
        "422": ApiSchemas["ErrorResponse"]
        "500": ApiSchemas["ErrorResponse"]
      }
    }
  }
  "/api/v1/knowledge-bases": {
    "get": {
      responses: {
        "200": Array<ApiSchemas["KnowledgeBaseResponse"]>
        "404": ApiSchemas["ErrorResponse"]
        "422": ApiSchemas["ErrorResponse"]
        "500": ApiSchemas["ErrorResponse"]
      }
    }
    "post": {
      body: ApiSchemas["KnowledgeBaseCreate"]
      responses: {
        "201": ApiSchemas["KnowledgeBaseResponse"]
        "404": ApiSchemas["ErrorResponse"]
        "409": ApiSchemas["ErrorResponse"]
        "422": ApiSchemas["ErrorResponse"]
        "500": ApiSchemas["ErrorResponse"]
      }
    }
  }
  "/api/v1/knowledge-bases/overview": {
    "get": {
      responses: {
        "200": ApiSchemas["KnowledgeOverview"]
        "404": ApiSchemas["ErrorResponse"]
        "422": ApiSchemas["ErrorResponse"]
        "500": ApiSchemas["ErrorResponse"]
      }
    }
  }
  "/api/v1/knowledge-bases/{knowledge_base_id}": {
    "delete": {
      body: ApiSchemas["KnowledgeBaseDelete"]
      responses: {
        "204": unknown
        "404": ApiSchemas["ErrorResponse"]
        "409": ApiSchemas["ErrorResponse"]
        "422": ApiSchemas["ErrorResponse"]
        "500": ApiSchemas["ErrorResponse"]
      }
    }
    "get": {
      responses: {
        "200": ApiSchemas["KnowledgeBaseResponse"]
        "404": ApiSchemas["ErrorResponse"]
        "422": ApiSchemas["ErrorResponse"]
        "500": ApiSchemas["ErrorResponse"]
      }
    }
    "patch": {
      body: ApiSchemas["KnowledgeBaseUpdate"]
      responses: {
        "200": ApiSchemas["KnowledgeBaseResponse"]
        "404": ApiSchemas["ErrorResponse"]
        "409": ApiSchemas["ErrorResponse"]
        "422": ApiSchemas["ErrorResponse"]
        "500": ApiSchemas["ErrorResponse"]
      }
    }
  }
  "/api/v1/knowledge-bases/{knowledge_base_id}/deletion-preview": {
    "get": {
      responses: {
        "200": ApiSchemas["DeletionPreview"]
        "404": ApiSchemas["ErrorResponse"]
        "422": ApiSchemas["ErrorResponse"]
        "500": ApiSchemas["ErrorResponse"]
      }
    }
  }
  "/api/v1/knowledge-bases/{knowledge_base_id}/documents": {
    "get": {
      responses: {
        "200": ApiSchemas["DocumentPage"]
        "404": ApiSchemas["ErrorResponse"]
        "422": ApiSchemas["ErrorResponse"]
        "500": ApiSchemas["ErrorResponse"]
      }
    }
  }
  "/api/v1/knowledge-bases/{knowledge_base_id}/processing-defaults": {
    "get": {
      responses: {
        "200": ApiSchemas["DefaultsResponse"]
        "404": ApiSchemas["ErrorResponse"]
        "422": ApiSchemas["ErrorResponse"]
        "500": ApiSchemas["ErrorResponse"]
      }
    }
    "patch": {
      body: ApiSchemas["DefaultsUpdate"]
      responses: {
        "200": ApiSchemas["DefaultsResponse"]
        "404": ApiSchemas["ErrorResponse"]
        "409": ApiSchemas["ErrorResponse"]
        "422": ApiSchemas["ErrorResponse"]
        "500": ApiSchemas["ErrorResponse"]
      }
    }
  }
  "/api/v1/knowledge-bases/{knowledge_base_id}/uploads": {
    "post": {
      body: { "manifest": string; "files": Array<Blob> }
      responses: {
        "201": ApiSchemas["UploadResult"]
        "404": ApiSchemas["ErrorResponse"]
        "409": ApiSchemas["ErrorResponse"]
        "413": ApiSchemas["ErrorResponse"]
        "422": ApiSchemas["ErrorResponse"]
        "500": ApiSchemas["ErrorResponse"]
        "503": ApiSchemas["ErrorResponse"]
      }
    }
  }
  "/api/v1/knowledge-bases/{knowledge_base_id}/uploads/check": {
    "post": {
      body: ApiSchemas["UploadCheck"]
      responses: {
        "200": ApiSchemas["UploadCheckResult"]
        "404": ApiSchemas["ErrorResponse"]
        "422": ApiSchemas["ErrorResponse"]
        "500": ApiSchemas["ErrorResponse"]
      }
    }
  }
  "/api/v1/memory/conflicts": {
    "get": {
      responses: {
        "200": unknown
        "404": ApiSchemas["ErrorResponse"]
        "422": ApiSchemas["ErrorResponse"]
        "500": ApiSchemas["ErrorResponse"]
      }
    }
  }
  "/api/v1/memory/conflicts/{conflict_id}/resolve": {
    "post": {
      body: ApiSchemas["MemoryConflictResolve"]
      responses: {
        "200": unknown
        "404": ApiSchemas["ErrorResponse"]
        "422": ApiSchemas["ErrorResponse"]
        "500": ApiSchemas["ErrorResponse"]
      }
    }
  }
  "/api/v1/memory/deletions/{deletion_id}": {
    "get": {
      responses: {
        "200": unknown
        "404": ApiSchemas["ErrorResponse"]
        "422": ApiSchemas["ErrorResponse"]
        "500": ApiSchemas["ErrorResponse"]
      }
    }
  }
  "/api/v1/memory/items": {
    "get": {
      responses: {
        "200": unknown
        "404": ApiSchemas["ErrorResponse"]
        "422": ApiSchemas["ErrorResponse"]
        "500": ApiSchemas["ErrorResponse"]
      }
    }
  }
  "/api/v1/memory/items/{item_id}": {
    "delete": {
      responses: {
        "200": unknown
        "404": ApiSchemas["ErrorResponse"]
        "422": ApiSchemas["ErrorResponse"]
        "500": ApiSchemas["ErrorResponse"]
      }
    }
    "get": {
      responses: {
        "200": unknown
        "404": ApiSchemas["ErrorResponse"]
        "422": ApiSchemas["ErrorResponse"]
        "500": ApiSchemas["ErrorResponse"]
      }
    }
    "patch": {
      body: ApiSchemas["MemoryItemToggle"]
      responses: {
        "200": unknown
        "404": ApiSchemas["ErrorResponse"]
        "422": ApiSchemas["ErrorResponse"]
        "500": ApiSchemas["ErrorResponse"]
      }
    }
  }
  "/api/v1/memory/overview": {
    "get": {
      responses: {
        "200": ApiSchemas["MemoryOverview"]
        "404": ApiSchemas["ErrorResponse"]
        "422": ApiSchemas["ErrorResponse"]
        "500": ApiSchemas["ErrorResponse"]
      }
    }
  }
  "/api/v1/memory/receipts/{receipt_id}": {
    "get": {
      responses: {
        "200": unknown
        "404": ApiSchemas["ErrorResponse"]
        "422": ApiSchemas["ErrorResponse"]
        "500": ApiSchemas["ErrorResponse"]
      }
    }
  }
  "/api/v1/memory/settings": {
    "get": {
      responses: {
        "200": ApiSchemas["MemorySettings"]
        "404": ApiSchemas["ErrorResponse"]
        "422": ApiSchemas["ErrorResponse"]
        "500": ApiSchemas["ErrorResponse"]
      }
    }
    "patch": {
      body: ApiSchemas["MemorySettingsPatch"]
      responses: {
        "200": ApiSchemas["MemorySettings"]
        "404": ApiSchemas["ErrorResponse"]
        "422": ApiSchemas["ErrorResponse"]
        "500": ApiSchemas["ErrorResponse"]
      }
    }
  }
  "/api/v1/memory/topics": {
    "get": {
      responses: {
        "200": Array<ApiSchemas["MemoryTopic"]>
        "404": ApiSchemas["ErrorResponse"]
        "422": ApiSchemas["ErrorResponse"]
        "500": ApiSchemas["ErrorResponse"]
      }
    }
    "post": {
      body: ApiSchemas["MemoryTopicCreate"]
      responses: {
        "201": ApiSchemas["MemoryTopic"]
        "404": ApiSchemas["ErrorResponse"]
        "422": ApiSchemas["ErrorResponse"]
        "500": ApiSchemas["ErrorResponse"]
      }
    }
  }
  "/api/v1/memory/topics/{topic_id}": {
    "delete": {
      responses: {
        "200": unknown
        "404": ApiSchemas["ErrorResponse"]
        "422": ApiSchemas["ErrorResponse"]
        "500": ApiSchemas["ErrorResponse"]
      }
    }
    "patch": {
      body: ApiSchemas["MemoryTopicPatch"]
      responses: {
        "200": ApiSchemas["MemoryTopic"]
        "404": ApiSchemas["ErrorResponse"]
        "422": ApiSchemas["ErrorResponse"]
        "500": ApiSchemas["ErrorResponse"]
      }
    }
  }
  "/api/v1/runs/{rid}": {
    "get": {
      responses: {
        "200": ApiSchemas["MessageResponse"]
        "404": ApiSchemas["ErrorResponse"]
        "422": ApiSchemas["ErrorResponse"]
        "500": ApiSchemas["ErrorResponse"]
      }
    }
  }
  "/api/v1/runs/{rid}/context": {
    "get": {
      responses: {
        "200": ApiSchemas["TurnContext"]
        "404": ApiSchemas["ErrorResponse"]
        "422": ApiSchemas["ErrorResponse"]
        "500": ApiSchemas["ErrorResponse"]
      }
    }
  }
  "/api/v1/runs/{rid}/events": {
    "get": {
      responses: {
        "200": unknown
        "404": ApiSchemas["ErrorResponse"]
        "422": ApiSchemas["ErrorResponse"]
        "500": ApiSchemas["ErrorResponse"]
      }
    }
  }
  "/api/v1/runs/{rid}/retry": {
    "post": {
      body: ApiSchemas["RetryCreate"]
      responses: {
        "202": ApiSchemas["QuestionResponse"]
        "404": ApiSchemas["ErrorResponse"]
        "422": ApiSchemas["ErrorResponse"]
        "500": ApiSchemas["ErrorResponse"]
      }
    }
  }
  "/api/v1/runs/{rid}/stop": {
    "post": {
      responses: {
        "200": ApiSchemas["MessageResponse"]
        "404": ApiSchemas["ErrorResponse"]
        "422": ApiSchemas["ErrorResponse"]
        "500": ApiSchemas["ErrorResponse"]
      }
    }
  }
  "/api/v1/runs/{run_id}/memory": {
    "get": {
      responses: {
        "200": ApiSchemas["MemoryRunDetail"]
        "404": ApiSchemas["ErrorResponse"]
        "422": ApiSchemas["ErrorResponse"]
        "500": ApiSchemas["ErrorResponse"]
      }
    }
  }
  "/api/v1/sessions": {
    "get": {
      responses: {
        "200": ApiSchemas["SessionPage"]
        "404": ApiSchemas["ErrorResponse"]
        "422": ApiSchemas["ErrorResponse"]
        "500": ApiSchemas["ErrorResponse"]
      }
    }
    "post": {
      body: ApiSchemas["SessionCreate"]
      responses: {
        "201": ApiSchemas["SessionResponse"]
        "404": ApiSchemas["ErrorResponse"]
        "422": ApiSchemas["ErrorResponse"]
        "500": ApiSchemas["ErrorResponse"]
      }
    }
  }
  "/api/v1/sessions/{sid}": {
    "delete": {
      responses: {
        "204": unknown
        "404": ApiSchemas["ErrorResponse"]
        "422": ApiSchemas["ErrorResponse"]
        "500": ApiSchemas["ErrorResponse"]
      }
    }
    "get": {
      responses: {
        "200": ApiSchemas["SessionResponse"]
        "404": ApiSchemas["ErrorResponse"]
        "422": ApiSchemas["ErrorResponse"]
        "500": ApiSchemas["ErrorResponse"]
      }
    }
  }
  "/api/v1/sessions/{sid}/attachments": {
    "get": {
      responses: {
        "200": ApiSchemas["AttachmentList"]
        "404": ApiSchemas["ErrorResponse"]
        "422": ApiSchemas["ErrorResponse"]
        "500": ApiSchemas["ErrorResponse"]
      }
    }
    "post": {
      body: ApiSchemas["Body_upload_api_v1_sessions__sid__attachments_post"]
      responses: {
        "202": ApiSchemas["AttachmentUploadResult"]
        "404": ApiSchemas["ErrorResponse"]
        "422": ApiSchemas["ErrorResponse"]
        "500": ApiSchemas["ErrorResponse"]
      }
    }
  }
  "/api/v1/sessions/{sid}/attachments/{aid}": {
    "get": {
      responses: {
        "200": ApiSchemas["AttachmentResponse"]
        "404": ApiSchemas["ErrorResponse"]
        "422": ApiSchemas["ErrorResponse"]
        "500": ApiSchemas["ErrorResponse"]
      }
    }
  }
  "/api/v1/sessions/{sid}/attachments/{aid}/original": {
    "get": {
      responses: {
        "200": unknown
        "404": ApiSchemas["ErrorResponse"]
        "422": ApiSchemas["ErrorResponse"]
        "500": ApiSchemas["ErrorResponse"]
      }
    }
    "head": {
      responses: {
        "200": unknown
        "404": ApiSchemas["ErrorResponse"]
        "422": ApiSchemas["ErrorResponse"]
        "500": ApiSchemas["ErrorResponse"]
      }
    }
  }
  "/api/v1/sessions/{sid}/attachments/{aid}/resources/{name}": {
    "get": {
      responses: {
        "200": unknown
        "404": ApiSchemas["ErrorResponse"]
        "422": ApiSchemas["ErrorResponse"]
        "500": ApiSchemas["ErrorResponse"]
      }
    }
  }
  "/api/v1/sessions/{sid}/attachments/{aid}/retry": {
    "post": {
      body: ApiSchemas["AttachmentRetry"]
      responses: {
        "202": ApiSchemas["AttachmentResponse"]
        "404": ApiSchemas["ErrorResponse"]
        "422": ApiSchemas["ErrorResponse"]
        "500": ApiSchemas["ErrorResponse"]
      }
    }
  }
  "/api/v1/sessions/{sid}/attachments/{aid}/source": {
    "get": {
      responses: {
        "200": ApiSchemas["AttachmentSource"]
        "404": ApiSchemas["ErrorResponse"]
        "422": ApiSchemas["ErrorResponse"]
        "500": ApiSchemas["ErrorResponse"]
      }
    }
  }
  "/api/v1/sessions/{sid}/messages": {
    "get": {
      responses: {
        "200": ApiSchemas["MessagePage"]
        "404": ApiSchemas["ErrorResponse"]
        "422": ApiSchemas["ErrorResponse"]
        "500": ApiSchemas["ErrorResponse"]
      }
    }
  }
  "/api/v1/sessions/{sid}/questions": {
    "post": {
      body: ApiSchemas["QuestionCreate"]
      responses: {
        "202": ApiSchemas["QuestionResponse"]
        "404": ApiSchemas["ErrorResponse"]
        "422": ApiSchemas["ErrorResponse"]
        "500": ApiSchemas["ErrorResponse"]
      }
    }
  }
  "/api/v1/sessions/{sid}/skill-tasks": {
    "get": {
      responses: {
        "200": ApiSchemas["SkillTaskPage"]
        "404": ApiSchemas["ErrorResponse"]
        "422": ApiSchemas["ErrorResponse"]
        "500": ApiSchemas["ErrorResponse"]
      }
    }
  }
  "/api/v1/skill-task-commands/{command_id}": {
    "get": {
      responses: {
        "200": ApiSchemas["TaskCommandView"]
        "404": ApiSchemas["ErrorResponse"]
        "422": ApiSchemas["ErrorResponse"]
        "500": ApiSchemas["ErrorResponse"]
      }
    }
  }
  "/api/v1/skill-tasks/{task_id}": {
    "get": {
      responses: {
        "200": ApiSchemas["SkillTaskView"]
        "404": ApiSchemas["ErrorResponse"]
        "422": ApiSchemas["ErrorResponse"]
        "500": ApiSchemas["ErrorResponse"]
      }
    }
  }
  "/api/v1/skill-tasks/{task_id}/commands": {
    "post": {
      body: ApiSchemas["TaskCommandCreate"]
      responses: {
        "202": ApiSchemas["TaskCommandView"]
        "404": ApiSchemas["ErrorResponse"]
        "422": ApiSchemas["ErrorResponse"]
        "500": ApiSchemas["ErrorResponse"]
      }
    }
  }
  "/api/v1/skill-tasks/{task_id}/respond": {
    "post": {
      body: ApiSchemas["InteractionReply"]
      responses: {
        "202": ApiSchemas["QuestionResponse"]
        "404": ApiSchemas["ErrorResponse"]
        "422": ApiSchemas["ErrorResponse"]
        "500": ApiSchemas["ErrorResponse"]
      }
    }
  }
  "/api/v1/skills": {
    "get": {
      responses: {
        "200": unknown
        "404": ApiSchemas["ErrorResponse"]
        "422": ApiSchemas["ErrorResponse"]
        "500": ApiSchemas["ErrorResponse"]
      }
    }
  }
  "/api/v1/tasks": {
    "get": {
      responses: {
        "200": ApiSchemas["TaskPage"]
        "404": ApiSchemas["ErrorResponse"]
        "422": ApiSchemas["ErrorResponse"]
        "500": ApiSchemas["ErrorResponse"]
      }
    }
  }
  "/api/v1/tasks/{task_id}": {
    "get": {
      responses: {
        "200": ApiSchemas["TaskResponse"]
        "404": ApiSchemas["ErrorResponse"]
        "422": ApiSchemas["ErrorResponse"]
        "500": ApiSchemas["ErrorResponse"]
      }
    }
  }
  "/api/v1/tasks/{task_id}/timeline": {
    "get": {
      responses: {
        "200": ApiSchemas["TaskTimeline"]
        "404": ApiSchemas["ErrorResponse"]
        "422": ApiSchemas["ErrorResponse"]
        "500": ApiSchemas["ErrorResponse"]
      }
    }
  }
  "/api/v1/telemetry/alerts": {
    "get": {
      responses: {
        "200": ApiSchemas["UsageAlerts"]
        "404": ApiSchemas["ErrorResponse"]
        "422": ApiSchemas["ErrorResponse"]
        "500": ApiSchemas["ErrorResponse"]
      }
    }
  }
  "/api/v1/telemetry/alerts/ack-all": {
    "post": {
      responses: {
        "200": ApiSchemas["UsageAlerts"]
        "404": ApiSchemas["ErrorResponse"]
        "422": ApiSchemas["ErrorResponse"]
        "500": ApiSchemas["ErrorResponse"]
      }
    }
  }
  "/api/v1/telemetry/alerts/summary": {
    "get": {
      responses: {
        "200": ApiSchemas["AlertSummary"]
        "404": ApiSchemas["ErrorResponse"]
        "422": ApiSchemas["ErrorResponse"]
        "500": ApiSchemas["ErrorResponse"]
      }
    }
  }
  "/api/v1/telemetry/alerts/{alert_id}/ack": {
    "post": {
      responses: {
        "200": ApiSchemas["UsageAlerts"]
        "404": ApiSchemas["ErrorResponse"]
        "422": ApiSchemas["ErrorResponse"]
        "500": ApiSchemas["ErrorResponse"]
      }
    }
  }
  "/api/v1/telemetry/quota": {
    "get": {
      responses: {
        "200": ApiSchemas["QuotaView"]
        "404": ApiSchemas["ErrorResponse"]
        "422": ApiSchemas["ErrorResponse"]
        "500": ApiSchemas["ErrorResponse"]
      }
    }
    "put": {
      body: ApiSchemas["QuotaUpdate"]
      responses: {
        "200": ApiSchemas["QuotaView"]
        "404": ApiSchemas["ErrorResponse"]
        "422": ApiSchemas["ErrorResponse"]
        "500": ApiSchemas["ErrorResponse"]
      }
    }
  }
  "/api/v1/telemetry/runs": {
    "get": {
      responses: {
        "200": ApiSchemas["TraceRunPage"]
        "404": ApiSchemas["ErrorResponse"]
        "422": ApiSchemas["ErrorResponse"]
        "500": ApiSchemas["ErrorResponse"]
      }
    }
  }
  "/api/v1/telemetry/runs/{run_id}/spans": {
    "get": {
      responses: {
        "200": ApiSchemas["TraceRunSpans"]
        "404": ApiSchemas["ErrorResponse"]
        "422": ApiSchemas["ErrorResponse"]
        "500": ApiSchemas["ErrorResponse"]
      }
    }
  }
  "/api/v1/telemetry/usage": {
    "get": {
      responses: {
        "200": ApiSchemas["UsageSummary"]
        "404": ApiSchemas["ErrorResponse"]
        "422": ApiSchemas["ErrorResponse"]
        "500": ApiSchemas["ErrorResponse"]
      }
    }
  }
  "/api/v1/upload-capabilities": {
    "get": {
      responses: {
        "200": ApiSchemas["UploadCapabilities"]
        "404": ApiSchemas["ErrorResponse"]
        "422": ApiSchemas["ErrorResponse"]
        "500": ApiSchemas["ErrorResponse"]
      }
    }
  }
}
