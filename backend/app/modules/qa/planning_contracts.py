"""Application-owned planning contracts; resource references never grant permission."""
from datetime import datetime
from typing import Annotated, Any, Literal
from uuid import UUID
from pydantic import BaseModel, ConfigDict, Field, model_validator

RefId = Annotated[str, Field(min_length=1, max_length=32, pattern=r'^[a-z][a-z0-9_]*$')]
TaskId = Annotated[str, Field(min_length=1, max_length=16, pattern=r'^t[1-9][0-9]*$')]
Action = Literal['converse','explain','lookup','extract','transform','summarize','compare',
    'calculate','diagnose','recommend','memory_manage','external_action']
Capability = Literal['text_generation','kb_retrieval','attachment_read','full_document_read',
    'dimension_compare','verified_calculation','evidence_reasoning','long_document_aggregation',
    'exhaustive_read','official_web','business_connector','memory_write','external_write']
Route = Literal['direct_response','input_processing','evidence_qa','dimension_compare',
    'verified_calculation','evidence_reasoning','memory_operation','external_action','skill_execution',
    'skill_suggestion']
Outcome = Literal['ready','needs_clarification','needs_source','capability_gap','source_conflict',
    'coverage_gap','unsupported','technical_error','needs_skill_selection']


class Contract(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True, allow_inf_nan=False)

    @model_validator(mode='before')
    @classmethod
    def strict_version(cls, value):
        if isinstance(value, dict) and 'version' in value and type(value['version']) is not int:
            raise ValueError('version must be an integer')
        return value


class SourceRef(Contract):
    ref_id: RefId
    quote: str = Field(min_length=1, max_length=1000)


class Constraint(Contract):
    kind: Literal['entity','identifier','number','negation','time','source_scope','target']
    text: str = Field(min_length=1, max_length=500)
    source_refs: list[SourceRef] = Field(min_length=1, max_length=4)


class Condition(Contract):
    name: Annotated[str, Field(min_length=1, max_length=64, pattern=r'^[a-z][a-z0-9_]*$')]
    value: Annotated[str, Field(max_length=500)] | int | float | bool | None
    raw_text: str = Field(max_length=1000)
    status: Literal['explicit','inherited','candidate','unknown','conflicting']
    source_refs: list[SourceRef] = Field(max_length=8)
    applies_to: list[TaskId] = Field(min_length=1, max_length=6)


class EvidenceRequirement(Contract):
    basis: Literal['none','input_bound','required']
    allowed_source_refs: list[RefId] = Field(max_length=120)
    coverage: Literal['focused','named_sections','full_document','comparison_dimensions','exhaustive_set']
    freshness: Literal['unspecified','source_as_of','at_date','latest_in_scope','current_verified','live']
    sections: list[Annotated[str, Field(min_length=1, max_length=200)]] = Field(max_length=20)
    dimensions: list[Annotated[str, Field(min_length=1, max_length=200)]] = Field(max_length=20)


class Output(Contract):
    format: Literal['prose','bullets','table','json']
    language: str = Field(max_length=64)
    concise: bool


class Task(Contract):
    task_id: TaskId
    action: Action
    domains: list[Literal['platform_rules','internal_sop','product_listing','advertising',
        'procurement_supply','warehouse_logistics','after_sales','compliance','business_data',
        'language_content','other','unknown']] = Field(min_length=1, max_length=4)
    target: str = Field(min_length=1, max_length=500)
    standalone_question: str = Field(min_length=1, max_length=4000)
    constraints: list[Constraint] = Field(max_length=32)
    input_refs: list[RefId] = Field(max_length=120)
    depends_on: list[TaskId] = Field(max_length=5)
    conditions: list[Condition] = Field(max_length=24)
    evidence: EvidenceRequirement
    required_capabilities: list[Capability] = Field(max_length=8)
    output: Output
    skill_refs: list[RefId] = Field(default_factory=list, max_length=3)


class ProposedPlan(Contract):
    version: Literal[1]
    tasks: list[Task] = Field(min_length=1, max_length=6)


class Source(Contract):
    kind: Literal['current_message','history_user','history_assistant','selected_knowledge_base','selected_attachment']
    resource_id: UUID | None = None
    text: str = Field(default='', max_length=32768)
    label: str = Field(default='', max_length=255)
    metadata: dict[str, Any] = Field(default_factory=dict)


class SkillExamples(Contract):
    use: list[Annotated[str, Field(min_length=1, max_length=60)]] = Field(min_length=1, max_length=3)
    skip: list[Annotated[str, Field(min_length=1, max_length=60)]] = Field(min_length=1, max_length=3)


class SkillOption(Contract):
    """An executable Skill the principal may choose; application fact, never evidence."""
    entry_id: UUID
    name: str = Field(min_length=1, max_length=64)
    description: str = Field(min_length=1, max_length=300)
    domain: str = Field(max_length=32)
    examples: SkillExamples


class CapabilityState(Contract):
    status: Literal['available','not_delivered','not_configured','unavailable']
    reason: str = ''


class PlanningLimits(Contract):
    max_tasks: int = Field(default=6, ge=1, le=6)
    max_depth: int = Field(default=3, ge=1, le=3)
    timeout_seconds: float = Field(default=25, gt=0, le=60)
    max_response_bytes: int = Field(default=65536, ge=1024, le=65536)
    max_input_bytes: int = Field(default=65536, ge=1024, le=262144)


class HistorySummary(Contract):
    """Derived long-session summary; never a citable evidence source."""
    text: str = Field(min_length=1, max_length=8000)
    summary_id: UUID
    summary_sha256: str = Field(min_length=64, max_length=64, pattern=r'^[0-9a-f]{64}$')
    covered_rounds: int = Field(ge=1)
    covered_through: UUID | None = None
    generation: int = Field(ge=1)


class RequestFacts(Contract):
    version: Literal[1] = 1
    run_id: UUID
    session_id: UUID
    principal_id: UUID | None
    original_question: str = Field(min_length=1, max_length=4000)
    request_clock: datetime
    resource_mode: Literal['plain','knowledge_base','attachment','combined']
    source_catalog: dict[RefId, Source] = Field(max_length=256)
    history: list[dict[str, Any]] = Field(default_factory=list, max_length=12)
    history_summary: HistorySummary | None = None
    continuation: dict[str, Any] | None = None
    capabilities: dict[Capability, CapabilityState] = Field(default_factory=dict)
    skill_catalog: dict[RefId, SkillOption] = Field(default_factory=dict, max_length=20)
    limits: PlanningLimits = Field(default_factory=PlanningLimits)
    policy_version: Literal['foundation_v1'] = 'foundation_v1'
    config_fingerprints: dict[str, str] = Field(default_factory=dict)

    @model_validator(mode='after')
    def actual_request(self):
        if self.request_clock.tzinfo is None:
            raise ValueError('request_clock must include timezone')
        current = [s for s in self.source_catalog.values() if s.kind == 'current_message']
        if len(current) != 1 or current[0].text != self.original_question:
            raise ValueError('catalog must preserve the complete current question')
        return self


class ConditionRequirement(Contract):
    template_version: Literal['foundation_v1'] = 'foundation_v1'
    name: str
    required_before: Literal['evidence','answer']
    reason: str
    status: Literal['satisfied','pending','conflicting']
    source_refs: list[SourceRef] = Field(default_factory=list)


class Blocker(Contract):
    code: str
    message: str
    capability: Capability | None = None


class ValidatedTask(Task):
    route: Route
    next_step: Literal['execute','clarify','request_source','report_capability_gap',
        'report_source_conflict','report_coverage_gap','fail','suggest_skill']
    bound_inputs: list[RefId]
    condition_requirements: list[ConditionRequirement] = Field(default_factory=list)
    blockers: list[Blocker] = Field(default_factory=list)
    rewrite_status: Literal['proposed','fallback_original'] = 'proposed'
    skill_options: list[dict[str, str]] = Field(default_factory=list, max_length=3)


class PlanningCall(Contract):
    purpose: Literal['plan','repair']
    input_messages: list[dict[str, str]]
    input_hash: str
    config_fingerprints: dict[str, str]
    output: dict[str, Any] | None
    error: str | None
    elapsed_ms: float
    usage: dict[str, Any] | None = None
    count_method: Literal['utf8_bytes_conservative_not_exact', 'utf8_bytes_guard_not_exact',
        'provider_exact', 'deepseek_v41_local_tokenizer'] = 'utf8_bytes_conservative_not_exact'
    budget: dict[str, Any] | None = None


class ValidatedPlan(Contract):
    version: Literal[1] = 1
    revision: int = Field(default=1, ge=1)
    policy_version: Literal['foundation_v1'] = 'foundation_v1'
    original_question: str
    tasks: list[ValidatedTask]
    calls: list[PlanningCall] = Field(default_factory=list)


class TaskResult(Contract):
    task_id: TaskId
    outcome: Outcome
    actual_route: Route
    evidence_keys: list[str] = Field(default_factory=list)
    coverage: dict[str, Any] = Field(default_factory=dict)
    condition_changes: list[Condition] = Field(default_factory=list)
    limitations: list[str] = Field(default_factory=list)
    error: dict[str, str] | None = None
    skill_options: list[dict[str, str]] = Field(default_factory=list, max_length=3)
    suggested_question: str | None = Field(default=None, max_length=4000)


class ResultContext(Contract):
    version: Literal[1] = 1
    task_transfer: dict[str, str] | None = None
    task_results: list[TaskResult] = Field(default_factory=list, max_length=6)
    clarification: dict[str, Any] | None = None
    related_questions: list[dict[str, Any]] = Field(default_factory=list, max_length=3)
    related_questions_status: Literal['not_applicable','unavailable','ready'] = 'not_applicable'
    historical_reference_links: list[dict[str, Any]] = Field(default_factory=list)
    skill: dict[str, Any] | None = None
    skill_task: dict[str, Any] | None = None
    interaction: dict[str, Any] | None = None
    agent_steps: list[dict[str, Any]] = Field(default_factory=list)
    external_sources: list[dict[str, Any]] = Field(default_factory=list)
