from decimal import Decimal
from pathlib import Path
from typing import Literal

from pydantic import Field, field_validator, model_validator

from pydantic_settings import BaseSettings, SettingsConfigDict


# 固定根目录配置路径，API、Worker 与迁移不受启动工作目录影响。
BACKEND_DIR = Path(__file__).resolve().parents[2]
# 本地目录为 <项目>/backend；镜像将后端代码放在 /app，配置由 Compose 注入。
PROJECT_ENV_FILE = (
    BACKEND_DIR.parent if BACKEND_DIR.name == "backend" else BACKEND_DIR
) / ".env"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=PROJECT_ENV_FILE, env_file_encoding="utf-8", extra="ignore"
    )
    database_url: str = (
        "postgresql+psycopg://wenyuan:wenyuan_dev_only@127.0.0.1:55434/wenyuan"
    )
    redis_url: str = "redis://:wenyuan_redis_dev_only@127.0.0.1:56381/0"
    auth_bootstrap_username: str = ""
    auth_bootstrap_password: str = ""
    auth_cookie_secure: bool = False
    preview_max_codepoints: int = Field(default=65536, ge=1, le=1048576)
    preview_timeout_seconds: float = Field(default=5.0, ge=0.01, le=30)
    preview_concurrency: int = Field(default=2, ge=1, le=8)
    mineru_base_url: str = ""
    mineru_api_key: str = ""
    milvus_uri: str = ""
    milvus_token: str = ""
    milvus_collection: str = "wenyuan_chunks_v1"
    indexing_enabled: bool = False
    index_request_timeout_seconds: float = Field(default=30, ge=1, le=120)
    embedding_tokenizer_path: str = "assets/tokenizers/bge-m3.json"
    embedding_tokenizer_sha256: str = ""
    embedding_tokenizer_model: str = "BAAI/bge-m3"
    embedding_model_max_tokens: int = Field(default=0, ge=0, le=1000000)
    embedding_model_base_url: str = ""
    embedding_model_name: str = ""
    embedding_model_api_key: str = ""
    # A deployment-verified safe input bound, not an estimated token count.
    # When exact token policy is enabled, zero disables only this additional byte bound.
    embedding_model_max_input_bytes: int = Field(default=0, ge=0, le=10000000)
    chat_model_base_url: str = ""
    chat_model_name: str = ""
    chat_model_api_key: str = ""
    attachment_enabled: bool = False
    attachment_ttl_hours: int = Field(default=24, ge=1, le=168)
    attachment_wait_timeout_seconds: float = Field(default=60, ge=0, le=60)
    skills_dir: str = str(BACKEND_DIR.parent / 'skills') if BACKEND_DIR.name == 'backend' else '/app/skills'
    skill_max_bytes: int = Field(default=65536, ge=1024, le=1048576)
    skill_max_steps: int = Field(default=8, ge=1, le=32)
    skill_max_model_calls: int = Field(default=48, ge=1, le=256)
    skill_consult_max_model_calls: int = Field(default=4, ge=1, le=16)
    skill_max_tool_calls: int = Field(default=16, ge=1, le=64)
    skill_total_timeout_seconds: float = Field(default=120, ge=1, le=600)
    skill_tool_result_max_bytes: int = Field(default=32768, ge=1024, le=262144)
    mcp_servers: list[dict] = Field(default_factory=list)
    demo_erp_token: str = ''
    demo_erp_base_date: str = ''
    retrieval_agent_enabled: bool = False
    retrieval_hyde_enabled: bool = True
    retrieval_max_subqueries: int = Field(default=3, ge=1, le=4)
    retrieval_refine_top_n: int = Field(default=8, ge=1, le=32)
    retrieval_refine_skip_score: float | None = None
    retrieval_max_supplement_rounds: int = Field(default=1, ge=0, le=1)
    retrieval_stage_timeout_seconds: float = Field(default=15, gt=0, le=60)
    wenyuan_mcp_enabled: bool = False
    wenyuan_mcp_token: str = ''
    wenyuan_mcp_account: str = ''
    wenyuan_mcp_max_concurrency: int = Field(default=2, ge=1, le=16)
    qa_routing_policy: Literal['legacy', 'foundation_v1'] = 'legacy'
    qa_planning_timeout_seconds: float = Field(default=25, ge=1, le=60)
    qa_planning_output_max_tokens: int = Field(default=4096, ge=64, le=8192)
    qa_review_output_max_tokens: int = Field(default=4096, ge=64, le=8192)
    qa_review_protocol: Literal['full', 'compact'] = 'full'
    qa_review_timeout_seconds: float = Field(default=30, gt=0, le=60)
    qa_verify_output_max_tokens: int = Field(default=1024, ge=64, le=4096)
    qa_verify_timeout_seconds: float = Field(default=20, gt=0, le=60)
    qa_rewrite_output_max_tokens: int = Field(default=1024, ge=64, le=8192)
    # Long-session compaction summarizes rounds older than the recent window.
    # It never replaces original messages and never becomes citation evidence.
    qa_compaction_enabled: bool = True
    qa_compaction_trigger_rounds: int = Field(default=4, ge=1, le=12)
    qa_compaction_scan_rounds: int = Field(default=64, ge=12, le=1000)
    qa_compaction_max_input_bytes: int = Field(default=24576, ge=4096, le=131072)
    qa_compaction_output_max_tokens: int = Field(default=768, ge=64, le=4096)
    qa_compaction_timeout_seconds: float = Field(default=20, ge=1, le=60)
    qa_compaction_max_calls_per_run: int = Field(default=2, ge=1, le=4)
    qa_compaction_max_generation: int = Field(default=8, ge=1, le=50)
    # Capacity trigger: history+question footprint over the model context window.
    qa_compaction_capacity_ratio: float = Field(default=0.8, ge=0.5, le=0.95)
    qa_compaction_target_ratio: float = Field(default=0.6, ge=0.3, le=0.8)
    qa_compaction_force_keep_rounds: int = Field(default=2, ge=0, le=6)
    qa_planning_max_tasks: int = Field(default=6, ge=1, le=6)
    qa_planning_max_depth: int = Field(default=3, ge=1, le=3)
    qa_planning_max_input_bytes: int = Field(default=65536, ge=16384, le=262144)
    # Personal long-term memory.  Application-level availability is separate
    # from each account's opt-in subject (disabled until explicitly enabled).
    memory_enabled: bool = True
    memory_send_lock_timeout_ms: int = Field(default=250, ge=1, le=1000)
    memory_send_start_timeout_ms: int = Field(default=1000, ge=10, le=3000)
    memory_journal_pool_size: int = Field(default=1, ge=1, le=4)
    memory_journal_pool_timeout_ms: int = Field(default=250, ge=1, le=1000)
    memory_max_items_per_run: int = Field(default=8, ge=1, le=20)
    # Conservative UTF-8 byte guard for the injected memory block.  This is not
    # presented as an exact provider token count.
    memory_max_input_bytes: int = Field(default=4800, ge=256, le=32768)
    memory_recall_timeout_seconds: float = Field(default=0.3, gt=0, le=5)
    memory_read_budget_seconds: float = Field(default=3.0, gt=0, le=15)
    memory_max_supplements: int = Field(default=2, ge=0, le=4)
    memory_max_source_excerpts: int = Field(default=3, ge=0, le=8)
    memory_extraction_timeout_seconds: float = Field(default=30, gt=0, le=120)
    memory_extraction_output_max_tokens: int = Field(default=1024, ge=128, le=4096)
    memory_job_lease_seconds: int = Field(default=60, ge=10, le=600)
    memory_job_poll_seconds: float = Field(default=1, ge=0.1, le=30)
    memory_job_max_attempts: int = Field(default=3, ge=1, le=10)
    memory_cleanup_deadline_hours: int = Field(default=24, ge=1, le=168)
    memory_cleanup_max_attempts: int = Field(default=5, ge=1, le=20)
    memory_cleanup_retry_seconds: float = Field(default=10, ge=1, le=300)
    memory_supplement_planner_enabled: bool = False
    memory_extraction_prompt_version: str = 'memory_extract_v1'
    memory_capture_max_segments: int = Field(default=4, ge=1, le=8)
    memory_capture_max_calls: int = Field(default=4, ge=1, le=8)
    memory_capture_max_input_codepoints: int = Field(default=12000, ge=500, le=48000)
    memory_capture_segment_codepoints: int = Field(default=3000, ge=500, le=12000)
    memory_capture_total_timeout_seconds: float = Field(default=45, ge=1, le=120)
    qa_executor_enabled: bool = False
    qa_concurrency: int = Field(default=4, ge=1, le=16)
    qa_poll_seconds: float = Field(default=1, ge=0.05, le=10)
    qa_lease_seconds: int = Field(default=60, ge=10, le=600)
    qa_heartbeat_seconds: float = Field(default=5, ge=0.1, le=30)
    qa_total_timeout_seconds: float = Field(default=180, ge=1, le=600)
    qa_first_token_timeout_seconds: float = Field(default=60, ge=1, le=180)
    qa_retrieval_timeout_seconds: float = Field(default=15, ge=1, le=60)
    qa_rewrite_timeout_seconds: float = Field(default=30, ge=1, le=60)
    qa_rerank_timeout_seconds: float = Field(default=20, ge=1, le=60)
    qa_output_max_tokens: int = Field(default=2048, ge=64, le=8192)
    qa_model_context_tokens: int = Field(default=32768, ge=4096, le=1048576)
    qa_evidence_max_tokens: int = Field(default=8192, ge=64, le=32768)
    qa_safety_tokens: int = Field(default=512, ge=0, le=4096)
    # exact: only a verified provider count may admit a foundation call.
    # bounded: admit when the UTF-8 byte upper bound plus reserves fits; this is
    # conservative, not an exact token count, and may reject usable input.
    qa_chat_budget_admission: Literal['exact', 'bounded', 'tokenizer'] = 'exact'
    qa_tokenizer_margin_ratio: float = Field(default=0.05, ge=0, le=0.5)
    qa_tokenizer_margin_tokens: int = Field(default=256, ge=0, le=8192)
    qa_tokenizer_drift_ratio: float = Field(default=0.03, ge=0.001, le=0.5)
    rerank_model_base_url: str = ""
    rerank_model_name: str = ""
    rerank_model_api_key: str = ""
    rerank_model_protocol: Literal['cohere-rerank', 'dashscope-rerank'] = 'cohere-rerank'
    vision_model_base_url: str = ""
    vision_model_name: str = ""
    vision_model_api_key: str = ""
    # Call-level tracing. Full content is off by default and never served by any API.
    trace_capture_content: bool = False
    trace_content_retention_days: int = Field(default=7, ge=1, le=365)
    trace_metadata_retention_days: int = Field(default=180, ge=1, le=3650)
    trace_content_bucket: str = "wenyuan-trace-content"
    trace_stream_usage: bool = True
    # CNY per million tokens; empty means unpriced and span cost stays empty.
    trace_price_input_cny_per_mtoken: Decimal | None = Field(default=None, ge=0)
    trace_price_output_cny_per_mtoken: Decimal | None = Field(default=None, ge=0)

    @field_validator('trace_price_input_cny_per_mtoken', 'trace_price_output_cny_per_mtoken', mode='before')
    @classmethod
    def empty_price(cls, value):
        return None if isinstance(value, str) and not value.strip() else value

    minio_endpoint: str = "127.0.0.1:19010"
    minio_access_key_id: str = "minioadmin"
    minio_secret_access_key: str = "minioadmin"
    minio_secure: bool = False
    minio_bucket: str = "wenyuan-documents"
    object_transfer_concurrency: int = Field(default=8, ge=1, le=64)
    object_connect_timeout_seconds: float = Field(default=5, gt=0, le=30)
    object_read_timeout_seconds: float = Field(default=60, gt=0, le=300)
    upload_max_file_bytes: int = Field(default=100 * 1024 * 1024, ge=1)
    upload_max_batch_bytes: int = Field(default=500 * 1024 * 1024, ge=1)
    upload_max_files: int = Field(default=20, ge=1, le=100)
    upload_validation_timeout_seconds: float = Field(default=10, ge=0.1, le=60)
    upload_probe_max_expanded_bytes: int = Field(default=268435456, ge=1, le=1073741824)
    upload_probe_max_archive_entries: int = Field(default=2000, ge=1, le=10000)
    upload_probe_max_image_pixels: int = Field(default=40000000, ge=1, le=100000000)
    mineru_default_mode: Literal["vlm", "pipeline"] = "vlm"
    mineru_poll_seconds: float = Field(default=5, ge=1, le=60)
    mineru_wait_seconds: float = Field(default=1800, ge=10, le=7200)
    mineru_connect_seconds: float = Field(default=5, gt=0, le=30)
    mineru_request_seconds: float = Field(default=30, gt=0, le=120)
    mineru_max_pages: int = Field(default=200, ge=1, le=200)
    parser_local_timeout_seconds: float = Field(default=120, ge=0.01, le=300)
    parser_retry_limit: int = Field(default=3, ge=0, le=10)
    parser_max_zip_bytes: int = Field(default=104857600, ge=1024, le=536870912)
    parser_max_expanded_bytes: int = Field(default=268435456, ge=1024, le=1073741824)
    parser_max_archive_files: int = Field(default=2000, ge=1, le=10000)
    parser_max_text_codepoints: int = Field(default=2000000, ge=1024, le=10000000)
    parser_allow_private_urls: bool = False
    office_soffice_path: str = "/usr/bin/soffice"
    office_uno_python_path: str = "/usr/bin/python3"
    office_conversion_timeout_seconds: float = Field(default=60, ge=1, le=120)
    outbox_dispatch_enabled: bool = True
    outbox_poll_seconds: float = Field(default=2, ge=0.1, le=60)
    task_heartbeat_seconds: float = Field(default=5, gt=0, le=30)
    task_lease_seconds: float = Field(default=60, ge=10, le=600)
    task_recovery_seconds: float = Field(default=30, ge=1, le=300)

    @model_validator(mode="after")
    def valid_task_lease(self):
        if self.wenyuan_mcp_enabled and (not self.wenyuan_mcp_token or not self.wenyuan_mcp_account):
            raise ValueError('WENYUAN_MCP_TOKEN and WENYUAN_MCP_ACCOUNT are required')
        import re
        from urllib.parse import urlsplit
        server_ids = set()
        for server in self.mcp_servers:
            sid = server.get('id', '')
            if not isinstance(sid, str) or not re.fullmatch(r'[a-z0-9-]{1,32}', sid) or sid in server_ids:
                raise ValueError('MCP server IDs must be unique lowercase identifiers')
            server_ids.add(sid)
            endpoint = urlsplit(server.get('url', ''))
            if endpoint.scheme not in ('http', 'https') or not endpoint.hostname or endpoint.username or endpoint.password:
                raise ValueError('MCP endpoints must use HTTP(S) without embedded credentials')
            if not 0 < float(server.get('timeout_seconds', 15)) <= 120:
                raise ValueError('MCP timeout must be within (0, 120]')
            auth_env = server.get('auth_env', '')
            if auth_env and not re.fullmatch(r'[A-Z][A-Z0-9_]*', auth_env):
                raise ValueError('MCP auth_env must be an environment variable name')
        if self.task_heartbeat_seconds >= self.task_lease_seconds:
            raise ValueError("TASK_HEARTBEAT_SECONDS must be less than TASK_LEASE_SECONDS")
        if self.qa_heartbeat_seconds >= self.qa_lease_seconds:
            raise ValueError('QA_HEARTBEAT_SECONDS must be less than QA_LEASE_SECONDS')
        if self.memory_capture_max_input_codepoints < self.memory_capture_segment_codepoints:
            raise ValueError('memory capture total input must cover one segment')
        if self.qa_evidence_max_tokens + self.qa_output_max_tokens + self.qa_safety_tokens >= self.qa_model_context_tokens:
            raise ValueError('QA context must reserve room for prompts and history')
        if self.qa_compaction_target_ratio >= self.qa_compaction_capacity_ratio:
            raise ValueError('QA_COMPACTION_TARGET_RATIO must be less than QA_COMPACTION_CAPACITY_RATIO')
        return self
