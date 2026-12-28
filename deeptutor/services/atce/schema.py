from typing import Any
from uuid import uuid4

from pydantic import BaseModel, Field


class AttachmentMetadata(BaseModel):
    filename: str = ""
    file_type: str = "unknown"
    mime_type: str = ""
    size_bytes: int | None = None
    page_count: int | None = None
    line_count: int | None = None
    parsed_status: str = "unknown"
    extracted_text_chars: int | None = None


class TaskConstraints(BaseModel):
    output_format: str | None = None
    require_citations: bool = False
    require_code_execution: bool = False
    require_structured_json: bool = False
    require_exact_network_budget: bool = False
    require_embedding: bool = False
    required_embedding_dimension: int | None = Field(default=None, ge=1)
    max_response_tokens: int | None = Field(default=None, ge=1)
    explicit_tools: list[str] = Field(default_factory=list)


class TaskEvaluationInput(BaseModel):
    task_text: str = ""
    conversation_history: list[dict[str, Any]] = Field(default_factory=list)
    attachments: list[AttachmentMetadata] = Field(default_factory=list)
    knowledge_bases: list[str] = Field(default_factory=list)
    available_tools: list[str] = Field(default_factory=list)
    active_capability: str | None = None
    constraints: TaskConstraints = Field(default_factory=TaskConstraints)
    language: str = "zh"


class TaskAssessment(BaseModel):
    assessment_id: str = Field(default_factory=lambda: "assessment-" + uuid4().hex)
    algorithm_version: str
    scenario: str
    complexity_level: str
    uncertainty: float
    estimated_input_tokens: int
    candidate_filter_requirements: dict[str, Any]
    reasons: list[str]
    clarification_requirements: list[str]
