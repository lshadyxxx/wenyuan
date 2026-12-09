"""A0 versioned wire and internal data contracts; no lifecycle side effects."""
from datetime import datetime
from typing import Any, Literal
from uuid import UUID
import hashlib
import json
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from app.processing.formats import Engine, Format
from app.processing.normalization.source import SourceLocator

ParseStatus = Literal['queued','parsing','ready','partially_ready','no_text_content','failed','expired','deleted']
ChatMode = Literal['plain','knowledge_base','attachment','combined']
SelectionStatus = Literal['selected','retrieved','included','skipped']


class Contract(BaseModel):
    model_config = ConfigDict(extra='forbid', from_attributes=True)


class AttachmentCoverage(Contract):
    complete: bool = False
    total_units: int = Field(default=0,ge=0)
    available_units: int = Field(default=0,ge=0)
    missing: list[dict[str, Any]] = Field(default_factory=list)
    limitations: list[str] = Field(default_factory=list)

    @model_validator(mode='after')
    def bounded(self):
        if self.available_units > self.total_units:
            raise ValueError('available units exceed total units')
        return self


class AttachmentError(Contract):
    code: str
    message: str


class AttachmentResponse(Contract):
    id: UUID
    session_id: UUID
    workspace_id: UUID
    batch_id: UUID
    client_id: UUID
    filename: str
    format: Format
    media_type: str
    size_bytes: int
    source_hash: str
    parser: Engine
    parse_status: ParseStatus
    attempt_id: UUID | None = None
    generation_id: UUID | None = None
    coverage: AttachmentCoverage = Field(default_factory=AttachmentCoverage)
    diagnostics: list[dict[str,Any]] = Field(default_factory=list)
    error: AttachmentError | None = None
    expires_at: datetime
    created_at: datetime


class AttachmentUploadManifest(Contract):
    request_id: UUID
    # One stable browser identity per multipart file, in exactly the same order.
    client_ids: list[UUID] = Field(min_length=1,max_length=100)
    parser_overrides: dict[Format, Engine] = Field(default_factory=dict)
    mineru_mode: Literal['vlm','pipeline'] | None = None
    pdf_force_scanned: bool = False
    xlsx_first_row_as_header: bool | None = None

    @field_validator('client_ids')
    @classmethod
    def unique_clients(cls, value):
        if len(value)!=len(set(value)):
            raise ValueError('client_ids must be unique within an upload')
        return value


class AttachmentUploadItem(Contract):
    client_id: UUID
    filename: str
    attachment: AttachmentResponse | None = None
    error: AttachmentError | None = None

    @model_validator(mode='after')
    def one_result(self):
        if (self.attachment is None)==(self.error is None):
            raise ValueError('exactly one attachment or upload error is required')
        return self


class AttachmentUploadResult(Contract):
    request_id: UUID
    batch_id: UUID
    items: list[AttachmentUploadItem]


class AttachmentList(Contract):
    items: list[AttachmentResponse]


class AttachmentRetry(Contract):
    request_id: UUID
    expected_attempt_id: UUID


class AttachmentSource(Contract):
    attachment_id: UUID
    session_id: UUID
    filename: str
    format: Format
    source_hash: str
    attempt_id: UUID
    generation_id: UUID
    units: list[dict[str, Any]]
    segments: list[dict[str, Any]]
    diagnostics: list[dict[str, Any]]
    resources: list[dict[str, Any]]
    manifest: dict[str, Any] | None = None


class AttachmentCandidate(Contract):
    source_kind: Literal['attachment'] = 'attachment'
    attachment_id: UUID
    session_id: UUID
    filename: str
    format: Format
    source_hash: str
    attempt_id: UUID
    generation_id: UUID
    text: str
    content_hash: str
    units: list[dict[str, Any]] = Field(default_factory=list)
    segments: list[dict[str, Any]] = Field(default_factory=list)
    source_locations: list[dict[str, Any]] = Field(default_factory=list)
    coverage: AttachmentCoverage = Field(default_factory=AttachmentCoverage)


class AttachmentSkipped(Contract):
    attachment_id: UUID
    filename: str
    reason: str
    message: str


class AttachmentCollection(Contract):
    candidates: list[AttachmentCandidate] = Field(default_factory=list)
    skipped: list[AttachmentSkipped] = Field(default_factory=list)
    waited_seconds: float = Field(default=0,ge=0)


class TurnContext(Contract):
    version: Literal[2] = 2
    skill_trace: dict[str, Any] | None = None
    run_id: UUID
    mode: ChatMode
    state: Literal['pending','frozen'] = 'pending'
    selected_knowledge_base_ids: list[UUID] = Field(default_factory=list)
    selected_attachment_ids: list[UUID] = Field(default_factory=list)
    retrieved: list[dict[str, Any]] = Field(default_factory=list)
    included: list[dict[str, Any]] = Field(default_factory=list)
    skipped: list[dict[str, Any]] = Field(default_factory=list)
    # Exact model messages, after budgeting, are persisted before invocation.
    prompt_messages: list[dict[str, str]] = Field(default_factory=list)
    cited_ref_nos: list[int] = Field(default_factory=list)
    coverage: dict[str, Any] = Field(default_factory=dict)
    frozen_at: datetime | None = None


class AttachmentParsingEvent(Contract):
    attachment_ids: list[UUID]
    ready_ids: list[UUID] = Field(default_factory=list)
    skipped: list[AttachmentSkipped] = Field(default_factory=list)
    waiting: bool
    timeout_seconds: float = Field(ge=0,le=60)


def canonical_ids(values):
    return sorted({UUID(str(value)) for value in values},key=str)


def chat_mode(knowledge_base_ids, attachment_ids):
    return ('combined' if attachment_ids else 'knowledge_base') if knowledge_base_ids else ('attachment' if attachment_ids else 'plain')


def question_payload(question, knowledge_base_ids=(), attachment_ids=()):
    return dict(question=question, knowledge_base_ids=[str(i) for i in canonical_ids(knowledge_base_ids)],
                attachment_ids=[str(i) for i in canonical_ids(attachment_ids)])


def question_digest(question, knowledge_base_ids=(), attachment_ids=(), *, continuation=None,
                    memory_topic_id=None, clear_memory_topic=False, skill_id=None, skill_turn=None,
                    skill_selection='explicit', skill_suggestion_of=None):
    # Preserve existing v1 idempotency hashes for submissions without files.
    body=question_payload(question,knowledge_base_ids,attachment_ids)
    if continuation:
        body['continuation'] = continuation
    if not body['attachment_ids']:
        body.pop('attachment_ids')
    if memory_topic_id is not None:
        body['memory_topic_id'] = str(memory_topic_id)
    if skill_id is not None:
        body['skill_id'] = str(skill_id)
    if skill_turn is not None:
        body['skill_turn'] = skill_turn
    if skill_selection != 'explicit':
        body['skill_selection'] = skill_selection
    if clear_memory_topic:
        body['clear_memory_topic'] = True
    if skill_suggestion_of is not None:
        body['skill_suggestion_of'] = skill_suggestion_of
    return hashlib.sha256(json.dumps(body,sort_keys=True,ensure_ascii=False).encode()).hexdigest()


def read_execution_context(value):
    """Read legacy knowledge-base v1 without rewriting its stored representation."""
    result=dict(value)
    version = result.get('version', 1)
    if type(version) is not int or version not in (1, 2, 3):
        raise ValueError('Unsupported execution context version')
    if version == 3 and (result.get('routing_policy_version') != 'foundation_v1'
            or not isinstance(result.get('base_config_hash'), str)
            or len(result['base_config_hash']) != 64
            or not isinstance(result.get('path_config_hashes'), dict)):
        raise ValueError('Incomplete foundation execution context')
    result.setdefault('attachment_ids',[])
    if 'memory_read_scope' in result:
        scope = result['memory_read_scope']
        if (not isinstance(scope, dict) or scope.get('version') != 1
                or not set(scope.get('history_topic_ids', [])) <= set(scope.get('allowed_topic_ids', []))
                or not set(scope.get('current_topic_ids', [])) <= set(scope.get('allowed_topic_ids', []))):
            raise ValueError('Invalid memory read scope')
    result.setdefault('knowledge_base_ids',[])
    result.setdefault('mode',chat_mode(result['knowledge_base_ids'],result['attachment_ids']))
    return result
