from dataclasses import dataclass
from typing import Any, Literal
from pydantic import BaseModel, Field


class RetrievalRequest(BaseModel):
    question: str = Field(min_length=1, max_length=4000)
    standalone_question: str | None = None
    history: list = Field(default_factory=list)
    kb_ids: list[str] = Field(min_length=1, max_length=100)
    purpose: Literal['kb_qa', 'skill', 'mcp'] = 'kb_qa'
    run_id: str | None = None
    defer_refine: bool = False
    deadline: float


class EvidencePack(BaseModel):
    standalone_question: str
    subqueries: list[dict] = Field(default_factory=list)
    items: list[dict] = Field(default_factory=list)
    insufficient: list[str] = Field(default_factory=list)
    notices: list[str] = Field(default_factory=list)
    trace: list[dict] = Field(default_factory=list)
    records: list[dict] = Field(default_factory=list, exclude=True)


@dataclass
class RetrievalDeps:
    settings: Any
    models: Any
    session_factory: Any
    search: Any = None
