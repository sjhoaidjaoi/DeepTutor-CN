"""Deterministic task-suitability candidate filtering API (Phase 02.3/02.4 contract).

Performs constraint filtering ONLY against structured model capabilities,
resource limits, availability, and budget governance precision. Deliberately
does NOT compute subjective model quality scores or optimal scheduling heuristics.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any

from .capability_registry import CapabilityRecord, CapabilitySupport, ModelCapabilityProfile
from .request_budget import ModelBudgetPrecision


@dataclass(frozen=True)
class TaskCapabilityRequirements:
    """Constraint filter supplied by a task caller or future router."""

    service_type: str | None = None
    general_chat: bool = False
    reasoning_mode: bool = False
    tool_calling: bool = False
    parallel_tool_calling: bool = False
    image_input: bool = False
    audio_input: bool = False
    video_input: bool = False
    structured_json_output: bool = False
    streaming_output: bool = False
    system_message: bool = False
    multi_turn_context: bool = False
    require_embedding: bool = False
    required_embedding_dimension: int | None = None
    min_context_window: int | None = None
    require_exact_network_budget: bool = False
    require_configured_credentials: bool = True
    require_auto_routing_eligible: bool = False
    require_verified_unknown: bool = False
    allowed_providers: tuple[str, ...] = ()

    def required_capabilities(self) -> list[str]:
        flags = (
            ("general_chat", self.general_chat),
            ("reasoning_mode", self.reasoning_mode),
            ("tool_calling", self.tool_calling),
            ("parallel_tool_calling", self.parallel_tool_calling),
            ("image_input", self.image_input),
            ("audio_input", self.audio_input),
            ("video_input", self.video_input),
            ("structured_json_output", self.structured_json_output),
            ("streaming_output", self.streaming_output),
            ("system_message", self.system_message),
            ("multi_turn_context", self.multi_turn_context),
            ("embedding_output", self.require_embedding),
        )
        return [name for name, active in flags if active]


@dataclass(frozen=True)
class CandidateEvaluation:
    """Deterministic eligibility evaluation for a single model."""

    canonical_key: str
    provider_id: str
    profile_id: str
    vendor_model_id: str
    display_name: str
    bucket: str  # "eligible" | "ineligible" | "unknown"
    exclusion_reasons: tuple[str, ...] = ()
    unknown_reasons: tuple[str, ...] = ()
    matched_requirements: tuple[str, ...] = ()
    evidences: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "canonical_key": self.canonical_key,
            "provider_id": self.provider_id,
            "profile_id": self.profile_id,
            "vendor_model_id": self.vendor_model_id,
            "display_name": self.display_name,
            "bucket": self.bucket,
            "exclusion_reasons": list(self.exclusion_reasons),
            "unknown_reasons": list(self.unknown_reasons),
            "matched_requirements": list(self.matched_requirements),
            "evidences": dict(self.evidences),
        }


@dataclass(frozen=True)
class CandidateFilterResult:
    """Three-bucket deterministic filter output."""

    eligible: tuple[CandidateEvaluation, ...]
    ineligible: tuple[CandidateEvaluation, ...]
    unknown: tuple[CandidateEvaluation, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "eligible": [item.to_dict() for item in self.eligible],
            "ineligible": [item.to_dict() for item in self.ineligible],
            "unknown": [item.to_dict() for item in self.unknown],
            "counts": {
                "eligible": len(self.eligible),
                "ineligible": len(self.ineligible),
                "unknown": len(self.unknown),
            },
        }


def _record_evidence_list(record: CapabilityRecord | None) -> list[dict[str, Any]]:
    if record is None:
        return []
    return [ev.to_dict() for ev in record.evidences]


def evaluate_candidate(
    profile: ModelCapabilityProfile,
    requirements: TaskCapabilityRequirements,
) -> CandidateEvaluation:
    """Evaluate a single ``ModelCapabilityProfile`` against task constraints."""
    identity = profile.identity
    exclusions: list[str] = []
    unknowns: list[str] = []
    matched: list[str] = []
    evidences: dict[str, Any] = {}

    if requirements.allowed_providers:
        allowed = {p.strip().lower() for p in requirements.allowed_providers if p.strip()}
        if identity.provider_id.lower() not in allowed:
            exclusions.append(f"provider_not_allowed:{identity.provider_id}")

    if requirements.service_type and identity.service_type != requirements.service_type:
        exclusions.append(
            f"service_type_mismatch:expected={requirements.service_type},actual={identity.service_type}"
        )

    if profile.cost_availability.availability_status in {"deprecated", "unavailable"}:
        exclusions.append(f"model_status_{profile.cost_availability.availability_status}")

    if (
        profile.cost_availability.availability_status == "unconfigured"
        or profile.summary.get("configured") is False
    ):
        exclusions.append("model_not_configured")

    if requirements.require_configured_credentials and not profile.cost_availability.credentials_configured:
        exclusions.append("missing_credentials")

    if requirements.require_auto_routing_eligible and not profile.cost_availability.auto_routing_eligible:
        exclusions.append("auto_routing_disabled")

    if requirements.require_exact_network_budget:
        if profile.limits.budget_precision != ModelBudgetPrecision.EXACT_NETWORK.value:
            exclusions.append(
                f"budget_precision_insufficient:{profile.limits.budget_precision}"
            )
        else:
            matched.append("exact_network_budget")

    if requirements.min_context_window is not None:
        ctx = profile.limits.context_window
        if ctx is None:
            if requirements.require_verified_unknown:
                exclusions.append("context_window_unknown")
            else:
                unknowns.append("context_window_unknown")
        elif ctx < requirements.min_context_window:
            exclusions.append(
                f"context_window_too_small:required={requirements.min_context_window},actual={ctx}"
            )
        else:
            matched.append(f"context_window>={requirements.min_context_window}")

    if requirements.required_embedding_dimension is not None:
        dims = profile.limits.supported_embedding_dimensions
        if dims is None:
            if requirements.require_verified_unknown:
                exclusions.append("embedding_dimensions_unknown")
            else:
                unknowns.append("embedding_dimensions_unknown")
        elif requirements.required_embedding_dimension not in dims:
            exclusions.append(
                f"embedding_dimension_unsupported:{requirements.required_embedding_dimension}"
            )
        else:
            matched.append(f"embedding_dim={requirements.required_embedding_dimension}")

    for cap in requirements.required_capabilities():
        rec = profile.capabilities.get(cap)
        evidences[cap] = _record_evidence_list(rec)
        state = rec.state if rec is not None else CapabilitySupport.UNKNOWN
        if state is CapabilitySupport.SUPPORTED:
            matched.append(cap)
        elif state is CapabilitySupport.UNSUPPORTED:
            exclusions.append(f"unsupported_capability:{cap}")
        else:
            if requirements.require_verified_unknown:
                exclusions.append(f"unknown_capability:{cap}")
            else:
                reason = f"unknown_capability:{cap}"
                if rec is not None and rec.conflicted:
                    reason = f"conflicted_capability:{cap}"
                unknowns.append(reason)

    if exclusions:
        bucket = "ineligible"
    elif unknowns:
        bucket = "unknown"
    else:
        bucket = "eligible"

    return CandidateEvaluation(
        canonical_key=identity.canonical_key,
        provider_id=identity.provider_id,
        profile_id=identity.profile_id,
        vendor_model_id=identity.vendor_model_id,
        display_name=identity.display_name,
        bucket=bucket,
        exclusion_reasons=tuple(exclusions),
        unknown_reasons=tuple(unknowns),
        matched_requirements=tuple(matched),
        evidences=evidences,
    )


def filter_model_candidates(
    profiles: Sequence[ModelCapabilityProfile],
    requirements: TaskCapabilityRequirements,
) -> CandidateFilterResult:
    """Deterministically partition candidate models into eligible / ineligible / unknown."""
    eligible: list[CandidateEvaluation] = []
    ineligible: list[CandidateEvaluation] = []
    unknown: list[CandidateEvaluation] = []
    for profile in profiles:
        ev = evaluate_candidate(profile, requirements)
        if ev.bucket == "eligible":
            eligible.append(ev)
        elif ev.bucket == "ineligible":
            ineligible.append(ev)
        else:
            unknown.append(ev)
    return CandidateFilterResult(
        eligible=tuple(eligible),
        ineligible=tuple(ineligible),
        unknown=tuple(unknown),
    )


__all__ = [
    "CandidateEvaluation",
    "CandidateFilterResult",
    "TaskCapabilityRequirements",
    "evaluate_candidate",
    "filter_model_candidates",
]
