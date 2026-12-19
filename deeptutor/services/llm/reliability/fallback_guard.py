"""Constrained fallback & embedding compatibility guard (Task 02.6.7).

Enforces strict boundaries between:
1. Upstream-declared, pre-configured fault-tolerance fallbacks.
2. User-pinned models (never silently overridden).
3. AMOR read-only / shadow / Base / CONSERVATIVE_RECOMMEND candidates (blocked
   from automatic live execution).
4. Confirmation-required downgraded candidates.
5. Ineligible candidates (missing capability, exhausted budget, opaque path
   under exact_network, open circuit, or incompatible embedding space).
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from enum import Enum
from typing import Any

from deeptutor.services.llm.capability_registry import (
    CapabilitySupport,
    get_capability_registry,
)
from deeptutor.services.llm.parameter_adapter import (
    UnsupportedModelCapabilityError,
    validate_required_capabilities,
)
from deeptutor.services.llm.request_budget import (
    budget_status_readonly,
    strict_network_budget_required,
)


class FallbackCandidateOrigin(str, Enum):
    """Provenance classification for a fallback candidate."""

    UPSTREAM_DECLARED_FALLBACK = "UPSTREAM_DECLARED_FALLBACK"
    USER_PINNED_MODEL = "USER_PINNED_MODEL"
    AMOR_READ_ONLY_CANDIDATE = "AMOR_READ_ONLY_CANDIDATE"
    USER_CONFIRMATION_DEGRADED = "USER_CONFIRMATION_DEGRADED"
    INELIGIBLE_CANDIDATE = "INELIGIBLE_CANDIDATE"


@dataclass(frozen=True, slots=True)
class FallbackDecision:
    """Structured audit result for candidate fallback validation."""

    allowed: bool
    origin: FallbackCandidateOrigin
    canonical_model_key: str
    rejection_reasons: list[str] = field(default_factory=list)
    requires_user_confirmation: bool = False
    quality_equivalence_claimed: bool = False
    recommended_user_action: str = ""


def _candidate_identity(candidate: Any) -> tuple[str, str, str, str, str, dict[str, bool] | None, bool, str]:
    """Extract normalized identity and capability metadata from Candidate or dict/profile."""
    cfg = getattr(candidate, "config", candidate)
    provider_id = str(
        getattr(cfg, "provider_name", None)
        or getattr(cfg, "binding", None)
        or getattr(candidate, "provider_id", None)
        or getattr(candidate, "profile_id", None)
        or ""
    ).strip().lower()
    profile_id = str(
        getattr(cfg, "profile_id", None)
        or getattr(candidate, "profile_id", None)
        or ""
    ).strip()
    model_id = str(
        getattr(cfg, "model", None)
        or getattr(candidate, "model_id", None)
        or ""
    ).strip()
    canon = str(
        getattr(cfg, "canonical_model_key", None)
        or getattr(candidate, "canonical_model_key", None)
        or (f"{provider_id}:{profile_id}:{model_id}" if provider_id and profile_id and model_id else "")
    ).strip()
    service_type = str(
        getattr(cfg, "service_type", None) or getattr(candidate, "service_type", "llm") or "llm"
    ).strip().lower()
    raw_caps = getattr(cfg, "capabilities", None)
    caps = dict(raw_caps) if isinstance(raw_caps, Mapping) else None
    is_opaque = bool(getattr(cfg, "_is_opaque_budget_transport", False) or getattr(candidate, "_is_opaque_budget_transport", False))
    base_url = str(
        getattr(cfg, "effective_url", None)
        or getattr(cfg, "base_url", None)
        or getattr(candidate, "base_url", None)
        or ""
    ).strip()
    return provider_id, profile_id, model_id, canon, service_type, caps, is_opaque, base_url


def validate_fallback_candidate(
    candidate: Any,
    *,
    origin: FallbackCandidateOrigin = FallbackCandidateOrigin.UPSTREAM_DECLARED_FALLBACK,
    expected_service_type: str = "llm",
    required_capabilities: Sequence[str] = (),
    require_verified_capabilities: bool = False,
    strict_capability_preflight: bool = False,
    messages: Sequence[Mapping[str, Any]] | None = None,
    tools: Sequence[Mapping[str, Any]] | None = None,
    tool_choice: Any = None,
    response_format: Any = None,
    streaming: bool = False,
    estimated_request_tokens: int | None = None,
    user_pinned_model_key: str | None = None,
    allow_fallback_from_pinned: bool = False,
    forbidden_model_keys: Sequence[str] = (),
    health_registry: Any = None,
    owner_id: str = "anonymous",
    check_budget: bool = True,
) -> FallbackDecision:
    """Validate whether ``candidate`` may legally serve as an automatic fallback."""
    provider_id, profile_id, model_id, canon, service_type, caps, is_opaque, base_url = (
        _candidate_identity(candidate)
    )
    reasons: list[str] = []
    requires_confirm = False

    # 1. Provenance & AMOR read-only separation
    if origin is FallbackCandidateOrigin.AMOR_READ_ONLY_CANDIDATE:
        reasons.append("amor_auto_routing_forbidden")
    elif origin is FallbackCandidateOrigin.USER_CONFIRMATION_DEGRADED:
        reasons.append("degraded_candidate_requires_user_confirmation")
        requires_confirm = True
    elif origin is FallbackCandidateOrigin.INELIGIBLE_CANDIDATE:
        reasons.append("ineligible_candidate")

    # 2. User-pinned & forbidden model constraints
    pinned = str(user_pinned_model_key or "").strip()
    if pinned and not allow_fallback_from_pinned:
        if canon != pinned and model_id != pinned:
            reasons.append("user_pinned_model_locked")

    forbidden = {str(k).strip() for k in forbidden_model_keys if str(k).strip()}
    if canon and canon in forbidden or model_id in forbidden:
        reasons.append("candidate_model_forbidden")

    # 3. Identity & service type
    if not model_id:
        reasons.append("missing_model_identity")
    if service_type != str(expected_service_type or "llm").strip().lower():
        reasons.append(f"service_type_mismatch:{service_type}!={expected_service_type}")

    # 4. Budget precision & remaining budget
    if is_opaque and strict_network_budget_required():
        reasons.append("opaque_transport_blocked_under_exact_network")
    if check_budget:
        try:
            snap = budget_status_readonly()
            if snap.get("enabled"):
                scopes = snap.get("scopes") or {}
                for sname in ("global", "task", "session", expected_service_type, "live", "test_run"):
                    sinfo = scopes.get(sname)
                    if isinstance(sinfo, dict) and sinfo.get("exhausted"):
                        reasons.append(f"budget_exhausted:{sname}")
                        break
        except Exception:
            reasons.append("budget_status_unreadable")

    # 5. Circuit breaker / health check
    if health_registry is not None and not health_registry.is_available(owner_id, candidate):
        reasons.append("candidate_circuit_open_or_disabled")

    # 6. Capability & context-window re-validation (never silently drop required capabilities)
    eff_required = [str(c).strip() for c in required_capabilities if str(c or "").strip()]
    if eff_required or strict_capability_preflight or require_verified_capabilities or messages or tools or response_format is not None:
        raw_model = None
        if profile_id or caps is not None:
            raw_model = {
                "id": model_id,
                "model": model_id,
                **({"capabilities": dict(caps)} if caps is not None else {}),
            }
        try:
            validate_required_capabilities(
                provider_id=provider_id or "openai",
                model_id=model_id,
                messages=messages,
                tools=tools,
                tool_choice=tool_choice,
                response_format=response_format,
                streaming=streaming,
                required_capabilities=eff_required,
                require_verified=require_verified_capabilities,
                enforce_implicit_modalities=bool(eff_required or strict_capability_preflight),
                profile_id=profile_id,
                base_url=base_url,
                raw_model=raw_model,
            )
        except UnsupportedModelCapabilityError as cap_err:
            reasons.extend(cap_err.reasons or ["required_capability_unmet"])

    if estimated_request_tokens is not None and estimated_request_tokens > 0:
        cfg = getattr(candidate, "config", candidate)
        ctx_window = getattr(cfg, "context_window", None)
        if ctx_window is None:
            try:
                prof = get_capability_registry().resolve(
                    provider_id=provider_id or "openai",
                    model_id=model_id,
                    profile_id=profile_id,
                    service_type=service_type,
                    base_url=base_url,
                )
                ctx_window = prof.context_window
            except Exception:
                ctx_window = None
        if isinstance(ctx_window, int) and ctx_window > 0 and estimated_request_tokens > ctx_window:
            reasons.append(f"context_window_insufficient:{estimated_request_tokens}>{ctx_window}")

    allowed = len(reasons) == 0
    action = (
        ""
        if allowed
        else "无合法可用的备用模型；请检查主备模型配置、能力要求、预算或手动切换。"
    )
    return FallbackDecision(
        allowed=allowed,
        origin=origin,
        canonical_model_key=canon or model_id or "UNKNOWN",
        rejection_reasons=reasons,
        requires_user_confirmation=requires_confirm,
        quality_equivalence_claimed=False,
        recommended_user_action=action,
    )


def validate_embedding_fallback(
    primary: Any,
    candidate: Any,
    *,
    existing_index_model_key: str | None = None,
    existing_index_dimensions: int | None = None,
    existing_index_vector_space: str | None = None,
) -> FallbackDecision:
    """Validate embedding fallback compatibility.

    Identical vector dimension alone is NEVER sufficient: a different embedding
    model or version produces an incompatible vector space unless explicitly
    verified identical.
    """
    p_prov, p_prof, p_model, p_canon, p_svc, _, _, _ = _candidate_identity(primary)
    c_prov, c_prof, c_model, c_canon, c_svc, _, _, _ = _candidate_identity(candidate)

    p_cfg = getattr(primary, "config", primary)
    c_cfg = getattr(candidate, "config", candidate)
    p_dim = getattr(p_cfg, "dim", None) or getattr(p_cfg, "dimensions", None) or existing_index_dimensions
    c_dim = getattr(c_cfg, "dim", None) or getattr(c_cfg, "dimensions", None)

    reasons: list[str] = []
    if c_svc != "embedding" or p_svc != "embedding":
        reasons.append("service_type_not_embedding")
    if p_dim and c_dim and int(p_dim) != int(c_dim):
        reasons.append(f"embedding_dimension_mismatch:{c_dim}!={p_dim}")

    p_space = str(
        getattr(p_cfg, "vector_space_id", None)
        or existing_index_vector_space
        or existing_index_model_key
        or p_model
    ).strip().lower()
    c_space = str(
        getattr(c_cfg, "vector_space_id", None)
        or c_model
    ).strip().lower()

    # Different model name/version -> incompatible vector space even when dimensions match!
    if not p_space or not c_space or p_space != c_space:
        reasons.append("embedding_vector_space_incompatible")

    allowed = len(reasons) == 0
    return FallbackDecision(
        allowed=allowed,
        origin=(
            FallbackCandidateOrigin.UPSTREAM_DECLARED_FALLBACK
            if allowed
            else FallbackCandidateOrigin.INELIGIBLE_CANDIDATE
        ),
        canonical_model_key=c_canon or c_model or "UNKNOWN",
        rejection_reasons=reasons,
        requires_user_confirmation=not allowed,
        quality_equivalence_claimed=False,
        recommended_user_action=(
            ""
            if allowed
            else "禁止自动切换不同 Embedding 模型（即使维度相同向量空间也不兼容）；请等待主模型恢复或重建知识库索引。"
        ),
    )


__all__ = [
    "FallbackCandidateOrigin",
    "FallbackDecision",
    "validate_embedding_fallback",
    "validate_fallback_candidate",
]
