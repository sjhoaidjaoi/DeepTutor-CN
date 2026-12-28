from enum import Enum
from typing import Any, Literal
from uuid import uuid4

from pydantic import BaseModel, Field

from .versioning import AMOR_ALGORITHM_VERSION


class DecisionMode(str, Enum):
    READ_ONLY_RECOMMEND = "read_only_recommend"
    SHADOW_MODE = "shadow_mode"


class UserPreference(str, Enum):
    BALANCED = "balanced"
    QUALITY_FIRST = "quality_first"
    COST_SAVING = "cost_saving"
    LATENCY_FIRST = "latency_first"


class DecisionStatus(str, Enum):
    RECOMMEND = "RECOMMEND"
    BUDGET_UNAVAILABLE = "BUDGET_UNAVAILABLE"
    BUDGET_STATUS_UNKNOWN = "BUDGET_STATUS_UNKNOWN"
    NEEDS_CLARIFICATION = "NEEDS_CLARIFICATION"
    NO_ELIGIBLE_MODEL = "NO_ELIGIBLE_MODEL"
    INSUFFICIENT_EVIDENCE = "INSUFFICIENT_EVIDENCE"


class BudgetAvailabilityStatus(str, Enum):
    AVAILABLE = "AVAILABLE"
    EXHAUSTED = "EXHAUSTED"
    UNKNOWN = "UNKNOWN"


class SufficiencyStatus(str, Enum):
    READY = "READY"
    INSUFFICIENT = "INSUFFICIENT"


class AMORConfig(BaseModel):
    preference: UserPreference = UserPreference.BALANCED
    algorithm: Literal["base", "enhanced"] = "enhanced"
    use_draft: bool = False
    user_pinned_model_key: str | None = None
    forbidden_model_keys: list[str] = Field(default_factory=list)
    min_quality_floor: float | None = Field(default=None, ge=0, le=1)
    max_estimated_cost: float | None = Field(default=None, ge=0)
    max_estimated_cost_currency: str | None = None
    required_eval_protocol: str | None = None


class RoutingRequest(AMORConfig, extra="forbid"):
    task_id: str | None = None
    decision_mode: DecisionMode = DecisionMode.READ_ONLY_RECOMMEND


class BudgetSnapshot(BaseModel):
    is_available: bool
    availability_status: BudgetAvailabilityStatus = BudgetAvailabilityStatus.AVAILABLE
    unknown_scopes: list[str] = Field(default_factory=list)
    exhausted_scopes: list[str] = Field(default_factory=list)


class SufficiencyReport(BaseModel):
    status: SufficiencyStatus
    eligible_count: int = 0
    unknown_count: int = 0


class RoutingDecision(BaseModel):
    decision_id: str = Field(default_factory=lambda: "decision-" + uuid4().hex)
    recommendation_id: str = Field(default_factory=lambda: "rec-" + uuid4().hex)
    task_id: str = ""
    algorithm_version: str = AMOR_ALGORITHM_VERSION
    atce_algorithm_version: str
    decision_mode: DecisionMode
    decision_status: DecisionStatus
    recommended_model_key: str | None = None
    fallback_model_keys: list[str] = Field(default_factory=list)
    budget_scope_mode: str = "hypothetical_standalone"
    budget_scope_id: str | None = None
    trusted_task_id: str | None = None
    budget_constraints: BudgetSnapshot
    sufficiency_report: SufficiencyReport
    task_assessment_summary: dict[str, Any]
    objective_weights_used: dict[str, float] = Field(default_factory=dict)
    quality_floor_used: float | None = None
    pareto_frontier_keys: list[str] = Field(default_factory=list)
    decision_reasons: list[str] = Field(default_factory=list)
    clarification_requirements: list[str] = Field(default_factory=list)
    uncertainty: float
    production_auto_routing_allowed: Literal[False] = False


class ActualModelAttribution(BaseModel):
    configured_model_key: str = "UNKNOWN"
    recommended_model_key: str | None = None
    actual_sent_model_key: str = "UNKNOWN"
    sent_call_count: int = 0
    sent_model_keys: list[str] = Field(default_factory=list)
    fallback_used: bool = False
    task_kind: str = ""
    attribution_source: str = "unknown"


class ShadowEvaluationResult(BaseModel):
    research_only: Literal[True] = True
    decision_id: str
    task_hash: str
    decision_status: str
    recommended_model_key: str | None
    actual_model_key: str
    actual_model_unchanged: Literal[True] = True
    sufficiency_status: str
    complexity_level: str
    scenario: str
    conservative_fallback: bool = False
    uncertainty: float
    error: str | None = None
