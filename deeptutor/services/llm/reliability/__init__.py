"""Unified Phase 02.6 reliability primitives for DeepTutor-CN."""

from __future__ import annotations

from .circuit_breaker import CircuitState, ProbeLease, config_isolation_fingerprint
from .error_classifier import (
    ClassifiedFailure,
    FailureCategory,
    classify_failure,
    redact_sensitive_text,
)
from .fallback_guard import (
    FallbackCandidateOrigin,
    FallbackDecision,
    validate_embedding_fallback,
    validate_fallback_candidate,
)
from .rate_limiter import (
    CAP_SOURCE_LOCAL,
    LIMIT_SCOPE,
    RateLimitLease,
    ReliabilityTrafficGovernor,
    ScopedRateLimitPolicy,
    TaskPriority,
    VENDOR_QUOTA_UNKNOWN,
    get_traffic_governor,
    reinitialize_traffic_governor,
    shutdown_traffic_governor,
)
from .retry_policy import (
    BackoffPolicy,
    CancellationSignal,
    RequestDeadline,
    RetryDecision,
    current_retry_owner,
    decide_retry,
    retry_owner_scope,
    sleep_cancellable,
)
from .stream_guard import StreamLifecycleGuard, StreamPhase
from .tool_guard import (
    ToolExecutionRecord,
    ToolExecutionState,
    ToolSideEffectClass,
    TurnToolExecutionLedger,
    classify_tool_side_effect,
    is_cacheable_in_global_cache,
    is_tool_retry_safe,
)

__all__ = [
    "BackoffPolicy",
    "CAP_SOURCE_LOCAL",
    "CancellationSignal",
    "CircuitState",
    "ClassifiedFailure",
    "FailureCategory",
    "FallbackCandidateOrigin",
    "FallbackDecision",
    "LIMIT_SCOPE",
    "ProbeLease",
    "RateLimitLease",
    "ReliabilityTrafficGovernor",
    "RequestDeadline",
    "RetryDecision",
    "ScopedRateLimitPolicy",
    "StreamLifecycleGuard",
    "StreamPhase",
    "TaskPriority",
    "ToolExecutionRecord",
    "ToolExecutionState",
    "ToolSideEffectClass",
    "TurnToolExecutionLedger",
    "VENDOR_QUOTA_UNKNOWN",
    "classify_failure",
    "classify_tool_side_effect",
    "config_isolation_fingerprint",
    "current_retry_owner",
    "decide_retry",
    "get_traffic_governor",
    "is_cacheable_in_global_cache",
    "is_tool_retry_safe",
    "redact_sensitive_text",
    "reinitialize_traffic_governor",
    "retry_owner_scope",
    "shutdown_traffic_governor",
    "sleep_cancellable",
    "validate_embedding_fallback",
    "validate_fallback_candidate",
]
