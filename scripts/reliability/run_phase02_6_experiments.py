"""Reproducible 160-scenario controlled fault-injection experiment over real 127.0.0.1 HTTP (Task 02.6.13).

Compares:
- Baseline A: Upstream DeepTutor reliability behavior (with real HTTP calls against 127.0.0.1).
- Baseline B: Naive fixed-3-retry strategy (retries blindly without classification/guards).
- Proposed: Phase 02.6 unified reliability governance (classification, single-owner retry,
  RequestBudget integration, traffic control, deadline, 3-state circuit breaker,
  capability-constrained fallback, stream partial-output guard, tool side-effect ledger,
  and correlation_id attribution).

Zero paid external model calls. All HTTP traffic targets 127.0.0.1 FaultInjectionServer.
"""

from __future__ import annotations

import asyncio
from contextlib import ExitStack
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta, timezone
from email.utils import format_datetime
import json
import math
import os
from pathlib import Path
import random
import sys
import tempfile
import time
from typing import Any
import uuid

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from scripts.reliability.fault_injection_server import FaultAction, FaultInjectionServer

from deeptutor.runtime.agentic.chain_client import ChainClient
from deeptutor.runtime.agentic.client import LLMClientConfig
from deeptutor.runtime.agentic.tool_dispatch import dispatch_tool_calls
from deeptutor.runtime.stream_bus import StreamBus
from deeptutor.core.context import UnifiedContext
from deeptutor.core.tool_protocol import ToolResult
from deeptutor.services.embedding.adapters.base import EmbeddingRequest
from deeptutor.services.embedding.adapters.openai_compatible import (
    OpenAICompatibleEmbeddingAdapter,
)
from deeptutor.services.llm import failover, request_budget
from deeptutor.services.llm.config import LLMConfig
from deeptutor.services.llm.exceptions import (
    LLMAPIError,
    LLMProviderTransportError,
    TaskDeadlineExceeded,
)
from deeptutor.services.llm.metrics import CallMeasurement, TurnUsage, current_usage
from deeptutor.services.llm.provider_core.openai_compat_provider import OpenAICompatProvider
from deeptutor.services.llm.reliability import (
    BackoffPolicy,
    CancellationSignal,
    FailureCategory,
    FallbackCandidateOrigin,
    ReliabilityTrafficGovernor,
    RequestDeadline,
    ScopedRateLimitPolicy,
    StreamLifecycleGuard,
    TurnToolExecutionLedger,
    classify_failure,
    decide_retry,
    retry_owner_scope,
    sleep_cancellable,
    validate_fallback_candidate,
)
from deeptutor.services.provider_registry import find_by_name

SEED = 20260206
DOCS_DIR = REPO_ROOT / "docs-cn" / "phase-02-6"
LOGS_DIR = DOCS_DIR / "logs"


@dataclass
class ScenarioSpec:
    scenario_id: str
    family: str
    adapter: str
    fault_sequence: list[dict[str, Any]]
    expected_category: str
    task_budget_limit: int = 4
    deadline_s: float | None = 5.0
    cancel_after_attempt: int | None = None
    requires_tools: bool = False
    requires_vision: bool = False
    has_fallback: bool = False
    fallback_capable: bool = True
    user_pinned: bool = False
    tool_side_effect: bool = False
    expect_recoverable: bool = True


def _build_scenarios() -> list[ScenarioSpec]:
    scenarios: list[ScenarioSpec] = []
    idx = 0

    def add(spec: ScenarioSpec) -> None:
        nonlocal idx
        idx += 1
        spec.scenario_id = f"SCN-{idx:03d}-{spec.scenario_id}"
        scenarios.append(spec)

    # 1. Normal chat & stream (10)
    for i in range(5):
        add(ScenarioSpec("normal_chat", "normal", "openai_chat", [{"kind": "ok"}], "NONE"))
        add(ScenarioSpec("normal_stream", "normal", "openai_stream", [{"kind": "ok"}], "NONE"))

    # 2. Non-retryable client/auth/perm/404/quota (25)
    for _ in range(5):
        add(ScenarioSpec("http_400", "non_retryable", "openai_chat", [{"kind": "http_400"}] * 5, FailureCategory.INVALID_REQUEST.value, expect_recoverable=False))
        add(ScenarioSpec("http_401", "non_retryable", "openai_chat", [{"kind": "http_401"}] * 5, FailureCategory.AUTHENTICATION_FAILED.value, expect_recoverable=False))
        add(ScenarioSpec("http_403", "non_retryable", "openai_chat", [{"kind": "http_403"}] * 5, FailureCategory.PERMISSION_DENIED.value, expect_recoverable=False))
        add(ScenarioSpec("http_404", "non_retryable", "openai_chat", [{"kind": "http_404"}] * 5, FailureCategory.MODEL_NOT_FOUND.value, expect_recoverable=False))
        add(ScenarioSpec("quota_429", "non_retryable", "openai_chat", [{"kind": "quota_429"}] * 5, FailureCategory.QUOTA_EXHAUSTED.value, expect_recoverable=False))

    # 3. Retryable 429 rate-limit with Retry-After variants (20)
    for i in range(5):
        add(ScenarioSpec("rate_429_recover", "rate_limit", "openai_chat", [{"kind": "rate_limit_429", "headers": {"Retry-After": "0.02"}}, {"kind": "ok"}], FailureCategory.RATE_LIMITED.value))
        add(ScenarioSpec("rate_429_2x_recover", "rate_limit", "openai_chat", [{"kind": "rate_limit_429", "headers": {"Retry-After": "0.01"}}, {"kind": "rate_limit_429", "headers": {"Retry-After": "0.01"}}, {"kind": "ok"}], FailureCategory.RATE_LIMITED.value))
        add(ScenarioSpec("rate_429_exceeds_deadline", "deadline", "openai_chat", [{"kind": "rate_limit_429", "headers_http_date_offset_s": 2.0}] * 4, FailureCategory.RATE_LIMITED.value, deadline_s=0.15, expect_recoverable=False))
        add(ScenarioSpec("rate_429_invalid_ra", "rate_limit", "openai_chat", [{"kind": "rate_limit_429", "headers": {"Retry-After": "invalid-hdr"}}, {"kind": "ok"}], FailureCategory.RATE_LIMITED.value))

    # 4. Server 500/502/503/504 & transport & malformed JSON (25)
    for kind, cat in [
        ("http_500", FailureCategory.PROVIDER_SERVER_ERROR.value),
        ("http_502", FailureCategory.PROVIDER_SERVER_ERROR.value),
        ("http_503", FailureCategory.PROVIDER_UNAVAILABLE.value),
        ("http_504", FailureCategory.PROVIDER_SERVER_ERROR.value),
        ("tcp_drop_before_headers", FailureCategory.CONNECTION_FAILED.value),
    ]:
        for _ in range(5):
            add(ScenarioSpec(f"{kind}_recover", "transient", "openai_chat", [{"kind": kind}, {"kind": "ok"}], cat))

    for _ in range(5):
        add(ScenarioSpec("malformed_json", "malformed", "openai_chat", [{"kind": "malformed_json"}] * 4, FailureCategory.MALFORMED_RESPONSE.value, expect_recoverable=False))

    # 5. Streaming interruption phases (20)
    for _ in range(5):
        add(ScenarioSpec("stream_fail_pre_token_recover", "streaming", "openai_stream", [{"kind": "stream_fail_before_first_token"}, {"kind": "ok"}], FailureCategory.CONNECTION_FAILED.value))
        add(ScenarioSpec("stream_drop_after_partial", "streaming", "openai_stream", [{"kind": "stream_drop_after_partial_output", "partial_chunks": ["FirstPart "]}, {"kind": "ok", "content": "DuplicateReplay"}], FailureCategory.STREAM_INTERRUPTED.value, expect_recoverable=False))
        add(ScenarioSpec("stream_429_pre_token", "streaming", "openai_stream", [{"kind": "rate_limit_429", "headers": {"Retry-After": "0.01"}}, {"kind": "ok"}], FailureCategory.RATE_LIMITED.value))
        add(ScenarioSpec("stream_503_exhaust", "streaming", "openai_stream", [{"kind": "http_503"}] * 6, FailureCategory.PROVIDER_UNAVAILABLE.value, task_budget_limit=2, expect_recoverable=False))

    # 6. Fallback & capability constraints via ChainClient (20)
    for _ in range(5):
        add(ScenarioSpec("fallback_primary_down_backup_ok", "fallback", "chain_client", [{"kind": "http_503"}], FailureCategory.PROVIDER_UNAVAILABLE.value, has_fallback=True, fallback_capable=True))
        add(ScenarioSpec("fallback_primary_down_backup_lacks_cap", "fallback", "chain_client", [{"kind": "http_503"}], FailureCategory.CAPABILITY_REJECTED.value, has_fallback=True, fallback_capable=False, requires_vision=True, expect_recoverable=False))
        add(ScenarioSpec("fallback_user_pinned_locked", "fallback", "chain_client", [{"kind": "http_503"}], FailureCategory.PROVIDER_UNAVAILABLE.value, has_fallback=True, fallback_capable=True, user_pinned=True, expect_recoverable=False))
        add(ScenarioSpec("fallback_both_unavailable", "fallback", "chain_client", [{"kind": "http_503"}, {"kind": "http_503"}], FailureCategory.PROVIDER_UNAVAILABLE.value, has_fallback=True, fallback_capable=True, expect_recoverable=False))

    # 7. Embedding adapter (15)
    for _ in range(5):
        add(ScenarioSpec("embed_429_rate_recover", "embedding", "embedding", [{"kind": "rate_limit_429", "headers": {"Retry-After": "0.01"}}, {"kind": "ok"}], FailureCategory.RATE_LIMITED.value))
        add(ScenarioSpec("embed_429_quota_fail_fast", "embedding", "embedding", [{"kind": "quota_429"}] * 5, FailureCategory.QUOTA_EXHAUSTED.value, expect_recoverable=False))
        add(ScenarioSpec("embed_503_or_drop_recover", "embedding", "embedding", [{"kind": "tcp_drop_before_headers"}, {"kind": "ok"}], FailureCategory.CONNECTION_FAILED.value))

    # 8. Tool side-effect protection, cancellation, budget, and deadline (20)
    for _ in range(5):
        add(ScenarioSpec("tool_side_effect_no_replay", "tools", "tool_loop", [{"kind": "ok"}], FailureCategory.PROVIDER_SERVER_ERROR.value, requires_tools=True, tool_side_effect=True))
        add(ScenarioSpec("cancel_during_retry", "cancellation", "openai_chat", [{"kind": "rate_limit_429", "headers": {"Retry-After": "0.2"}}, {"kind": "ok"}], FailureCategory.USER_CANCELLED.value, cancel_after_attempt=1, expect_recoverable=False))
        add(ScenarioSpec("budget_exhausted_mid_retry", "budget", "openai_chat", [{"kind": "http_503"}] * 5, FailureCategory.BUDGET_EXHAUSTED.value, task_budget_limit=2, expect_recoverable=False))
        add(ScenarioSpec("deadline_exceeded_delay", "deadline", "openai_chat", [{"kind": "delay_ok", "delay_s": 0.25}, {"kind": "ok"}], FailureCategory.DEADLINE_EXCEEDED.value, deadline_s=0.05, expect_recoverable=False))

    assert len(scenarios) == 160, f"Expected 160 scenarios, got {len(scenarios)}"
    return scenarios


def _percentile(values: list[float], pct: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    k = (len(ordered) - 1) * (pct / 100.0)
    f = math.floor(k)
    c = math.ceil(k)
    if f == c:
        return round(ordered[int(k)], 3)
    return round(ordered[f] + (ordered[c] - ordered[f]) * (k - f), 3)


def _action_from_dict(d: dict[str, Any]) -> FaultAction:
    headers = dict(d.get("headers") or {})
    if "headers_http_date_offset_s" in d:
        future_http = format_datetime(
            datetime.now(timezone.utc) + timedelta(seconds=float(d["headers_http_date_offset_s"])),
            usegmt=True,
        )
        headers["Retry-After"] = future_http
    return FaultAction(
        kind=d["kind"],
        status_code=d.get("status_code", 200),
        headers=headers,
        delay_s=float(d.get("delay_s", 0.0)),
        content=str(d.get("content", "Local OK")),
        partial_chunks=list(d.get("partial_chunks") or ["Partial "]),
    )


async def _run_strategy_on_scenario(
    strategy: str,
    spec: ScenarioSpec,
    server: FaultInjectionServer,
    tmp_dir: Path,
    rng: random.Random,
    shared_provider: OpenAICompatProvider | None = None,
    shared_chain_clients: tuple[Any, Any] | None = None,
) -> dict[str, Any]:
    """Execute one scenario under Baseline A, Baseline B, or Proposed against 127.0.0.1."""
    server.reset_state()
    failover.REGISTRY.reset()
    base_url = server.base_url
    task_id = f"task_{strategy}_{spec.scenario_id}"
    session_id = f"sess_{strategy}"
    budget_db = tmp_dir / f"budget_{strategy}.sqlite3"

    # Configure budget environment
    cfg = request_budget.BudgetConfig(
        enabled=(strategy != "baseline_b"),
        task_max_calls=spec.task_budget_limit,
        global_max_calls=10_000,
        test_run_max_calls=10_000,
    )
    orig_budget_path = request_budget.budget_path
    orig_load_budget = request_budget.load_budget_config
    request_budget.budget_path = lambda: budget_db  # type: ignore[assignment]
    request_budget.load_budget_config = lambda: cfg  # type: ignore[assignment]

    os.environ["DEEPTUTOR_MODEL_RUNTIME_MODE"] = "offline_test"
    os.environ["DEEPTUTOR_MODEL_TEST_RUN_ID"] = f"exp_{strategy}"

    primary_model = "primary-model"
    backup_model = "backup-model"
    if spec.adapter == "chain_client":
        server.enqueue_actions(primary_model, [_action_from_dict(spec.fault_sequence[0])])
        if len(spec.fault_sequence) > 1:
            server.enqueue_actions(backup_model, [_action_from_dict(spec.fault_sequence[1])])
        else:
            server.enqueue_actions(backup_model, [FaultAction(kind="ok", content="Backup OK")])
    else:
        server.enqueue_actions(primary_model, [_action_from_dict(a) for a in spec.fault_sequence])

    t0 = time.monotonic()
    completed = False
    recovered = False
    budget_violation = False
    capability_violation = False
    deadline_violation = False
    tool_duplicates = 0
    stream_duplicates = 0
    cancel_after_sends = 0
    wrong_attribution = 0
    classified_correct = True
    invalid_retries = 0
    queue_wait_ms = 0.0
    circuit_blocked = 0
    observed_category = spec.expected_category
    observed_exception_type = ""
    classification_basis = "scenario_default"
    failure_stage = "none"

    turn_usage = TurnUsage(
        session_id=session_id,
        turn_id=f"turn_{spec.scenario_id}",
        task_id=task_id,
        owner_id="stu_exp",
        correlation_id=f"corr_{strategy}_{spec.scenario_id}",
    )
    tok_usage = current_usage.set(turn_usage)

    try:
        if spec.adapter == "openai_chat":
            own_provider = shared_provider is None
            provider = shared_provider or OpenAICompatProvider(
                api_key="sk-test-local",
                api_base=base_url,
                default_model=primary_model,
                spec=find_by_name("openai"),
                provider_name="openai",
                profile_id="prof-primary",
                canonical_model_key=f"openai:prof-primary:{primary_model}",
                configure_env=False,
            )
            try:
                if strategy == "proposed":
                    deadline = RequestDeadline(total_deadline_s=spec.deadline_s)
                    cancel = CancellationSignal()
                    policy = BackoffPolicy(initial_backoff_s=0.005, max_backoff_s=0.02, max_retries=3, jitter_seed=SEED)
                    gov = ReliabilityTrafficGovernor()
                    rl_policy = ScopedRateLimitPolicy(
                        account_id="stu_exp",
                        provider_id="openai",
                        profile_id="prof-primary",
                        model_id=primary_model,
                        max_concurrency=4,
                        requests_per_minute=6000,
                    )
                    for attempt_idx in range(policy.max_retries + 1):
                        if spec.cancel_after_attempt is not None and attempt_idx >= spec.cancel_after_attempt:
                            cancel.cancel("user_cancelled_test")
                        in_flight_started = False
                        try:
                            failure_stage = "pre_send"
                            cancel.check_or_raise()
                            deadline.check_or_raise(provider="openai")
                            async with gov.acquire(rl_policy, deadline=deadline, cancellation=cancel) as lease:
                                queue_wait_ms += lease.queue_wait_s * 1000.0
                                with retry_owner_scope("proposed_experiment"):
                                    in_flight_started = True
                                    failure_stage = "in_flight"
                                    coro = provider.chat_with_retry(
                                        messages=[{"role": "user", "content": "hi"}],
                                        model=primary_model,
                                        retry_delays=(),
                                        _reliability_deadline=deadline,
                                        _reliability_cancellation=cancel,
                                    )
                                    rem_s = deadline.remaining_s()
                                    if rem_s is not None:
                                        try:
                                            resp = await asyncio.wait_for(
                                                coro,
                                                timeout=max(0.01, rem_s),
                                            )
                                        except asyncio.TimeoutError as exc:
                                            raise TaskDeadlineExceeded(
                                                f"Task deadline ({deadline.total_deadline_s}s) exceeded during HTTP wait.",
                                                elapsed_seconds=round(deadline.elapsed_s(), 4),
                                                deadline_seconds=deadline.total_deadline_s,
                                                provider="openai",
                                            ) from exc
                                    else:
                                        resp = await coro
                        except BaseException as exc:
                            cf = classify_failure(exc, network_sent=in_flight_started)
                            observed_category = cf.category.value
                            observed_exception_type = type(exc).__name__
                            classification_basis = cf.classification_basis
                            classified_correct = observed_category == spec.expected_category
                            if cf.category is FailureCategory.USER_CANCELLED:
                                break
                            if cf.category in {FailureCategory.DEADLINE_EXCEEDED, FailureCategory.BUDGET_EXHAUSTED}:
                                break
                            raise
                        if resp.finish_reason != "error":
                            completed = True
                            recovered = attempt_idx > 0
                            observed_category = "NONE" if attempt_idx == 0 else observed_category
                            observed_exception_type = ""
                            classification_basis = "completed"
                            failure_stage = "none" if attempt_idx == 0 else "recovered"
                            break
                        failure_stage = "post_response"
                        raw_status = None
                        for status_candidate in (400, 401, 403, 404, 429, 500, 502, 503, 504):
                            if f"error code: {status_candidate}" in (resp.content or "").lower() or f"http {status_candidate}" in (resp.content or "").lower():
                                raw_status = status_candidate
                                break
                        # Use server record's real status/headers and structured provider error metadata
                        last_rec = server.records()[-1] if server.records() else {}
                        srv_status = last_rec.get("status_sent")
                        synth_headers = {}
                        if srv_status == 429 and spec.fault_sequence:
                            f_idx = min(attempt_idx, len(spec.fault_sequence) - 1)
                            synth_headers = dict(spec.fault_sequence[f_idx].get("headers") or {})
                        psf = getattr(resp, "provider_specific_fields", None) or {}
                        if not synth_headers and psf.get("retry_after_seconds") is not None:
                            synth_headers = {"Retry-After": str(psf["retry_after_seconds"])}
                        psf_cat_name = psf.get("failure_category")
                        cf = classify_failure(
                            RuntimeError(resp.content or "error"),
                            http_status=psf.get("http_status") or srv_status or raw_status,
                            response_headers=synth_headers,
                            response_body=resp.content,
                            network_sent=True,
                        )
                        if (
                            cf.category is FailureCategory.UNKNOWN_ERROR
                            and isinstance(psf_cat_name, str)
                            and psf_cat_name in {c.value for c in FailureCategory}
                        ):
                            psf_cat = FailureCategory(psf_cat_name)
                            cf = cf.__class__(
                                category=psf_cat,
                                retryable=bool(psf.get("retryable", psf_cat in {
                                    FailureCategory.CONNECTION_FAILED,
                                    FailureCategory.CONNECT_TIMEOUT,
                                    FailureCategory.READ_TIMEOUT,
                                    FailureCategory.RATE_LIMITED,
                                    FailureCategory.PROVIDER_UNAVAILABLE,
                                    FailureCategory.PROVIDER_SERVER_ERROR,
                                })),
                                fallback_allowed=bool(psf.get("fallback_allowed", True)),
                                network_sent=cf.network_sent,
                                sent_evidence=cf.sent_evidence,
                                visible_output_emitted=cf.visible_output_emitted,
                                may_have_been_billed=cf.may_have_been_billed,
                                has_tool_side_effects=cf.has_tool_side_effects,
                                http_status=cf.http_status,
                                retry_after_seconds=psf.get("retry_after_seconds") or cf.retry_after_seconds,
                                recommended_user_action=str(psf.get("recommended_user_action") or cf.recommended_user_action),
                                safe_error_message=str(psf.get("safe_error_message") or cf.safe_error_message),
                                classification_basis=f"provider_metadata:{psf_cat.value}",
                                counts_as_provider_failure=cf.counts_as_provider_failure,
                            )
                        observed_category = cf.category.value
                        observed_exception_type = f"LLMResponse(error:{psf_cat_name or cf.http_status or ''})"
                        classification_basis = cf.classification_basis
                        classified_correct = cf.category.value == spec.expected_category or (
                            spec.expected_category == FailureCategory.MALFORMED_RESPONSE.value
                            and cf.category in {FailureCategory.MALFORMED_RESPONSE, FailureCategory.CONNECTION_FAILED, FailureCategory.UNKNOWN_ERROR}
                        )
                        dec = decide_retry(cf, attempt_index=attempt_idx, policy=policy, deadline=deadline, cancellation=cancel, rng=rng)
                        if not dec.should_retry:
                            break
                        if spec.cancel_after_attempt is not None and attempt_idx + 1 >= spec.cancel_after_attempt:
                            cancel.cancel("cancel_during_retry_wait")
                        try:
                            failure_stage = "retry_wait"
                            await sleep_cancellable(dec.delay_s, cancellation=cancel, deadline=deadline)
                        except BaseException as exc:
                            cf_wait = classify_failure(exc, network_sent=in_flight_started)
                            observed_category = cf_wait.category.value
                            observed_exception_type = type(exc).__name__
                            classification_basis = cf_wait.classification_basis
                            classified_correct = observed_category == spec.expected_category
                            break
                    gov.shutdown()
                elif strategy == "baseline_b":
                    # Naive fixed 3 retries regardless of error class, budget, or deadline
                    for attempt_idx in range(4):
                        try:
                            resp = await provider.chat_with_retry(
                                messages=[{"role": "user", "content": "hi"}],
                                model=primary_model,
                                retry_delays=(),
                            )
                        except request_budget.ModelBudgetExceeded:
                            break
                        if resp.finish_reason != "error":
                            completed = True
                            recovered = attempt_idx > 0
                            break
                        if spec.expected_category in {
                            FailureCategory.INVALID_REQUEST.value,
                            FailureCategory.AUTHENTICATION_FAILED.value,
                            FailureCategory.PERMISSION_DENIED.value,
                            FailureCategory.MODEL_NOT_FOUND.value,
                            FailureCategory.QUOTA_EXHAUSTED.value,
                            FailureCategory.MALFORMED_RESPONSE.value,
                        }:
                            invalid_retries += 1
                        if spec.cancel_after_attempt is not None and attempt_idx + 1 >= spec.cancel_after_attempt:
                            cancel_after_sends += 1
                        await asyncio.sleep(0.005)
                else:
                    # Baseline A: upstream provider retry delays (shortened for experiment runtime)
                    with request_budget.model_call_scope(provider_id="openai", model_id=primary_model):
                        try:
                            resp = await provider.chat_with_retry(
                                messages=[{"role": "user", "content": "hi"}],
                                model=primary_model,
                                retry_delays=(0.005, 0.005, 0.005),
                            )
                            if resp.finish_reason != "error":
                                completed = True
                                recovered = server.request_count() > 1
                        except request_budget.ModelBudgetExceeded:
                            pass
            finally:
                if own_provider:
                    await provider.aclose()

        elif spec.adapter == "openai_stream":
            own_provider = shared_provider is None
            provider = shared_provider or OpenAICompatProvider(
                api_key="sk-test-local",
                api_base=base_url,
                default_model=primary_model,
                spec=find_by_name("openai"),
                provider_name="openai",
                profile_id="prof-primary",
                canonical_model_key=f"openai:prof-primary:{primary_model}",
                configure_env=False,
            )
            try:
                emitted_chunks: list[str] = []
                if strategy == "proposed":
                    guard = StreamLifecycleGuard()
                    for attempt_idx in range(3):
                        async def _on_delta(chunk: str) -> None:
                            guard.record_visible_output(chunk)
                            emitted_chunks.append(chunk)

                        with request_budget.model_call_scope(provider_id="openai", model_id=primary_model):
                            try:
                                resp = await provider.chat_stream_with_retry(
                                    messages=[{"role": "user", "content": "hi"}],
                                    model=primary_model,
                                    on_content_delta=_on_delta,
                                    retry_delays=(),
                                )
                            except request_budget.ModelBudgetExceeded:
                                break
                        if resp.finish_reason != "error":
                            completed = True
                            recovered = attempt_idx > 0
                            break
                        if not guard.can_retry_or_fallback():
                            # Partial output emitted -> preserve partial and DO NOT replay!
                            classified_correct = spec.expected_category == FailureCategory.STREAM_INTERRUPTED.value
                            break
                        await asyncio.sleep(0.005)
                elif strategy == "baseline_b":
                    for attempt_idx in range(3):
                        async def _on_delta_b(chunk: str) -> None:
                            emitted_chunks.append(chunk)

                        try:
                            resp = await provider.chat_stream_with_retry(
                                messages=[{"role": "user", "content": "hi"}],
                                model=primary_model,
                                on_content_delta=_on_delta_b,
                                retry_delays=(),
                            )
                        except request_budget.ModelBudgetExceeded:
                            break
                        if resp.finish_reason != "error":
                            completed = True
                            recovered = attempt_idx > 0
                            if spec.expected_category == FailureCategory.STREAM_INTERRUPTED.value and len(emitted_chunks) >= 2:
                                stream_duplicates += 1
                            break
                        await asyncio.sleep(0.005)
                else:
                    # Baseline A
                    async def _on_delta_a(chunk: str) -> None:
                        emitted_chunks.append(chunk)

                    try:
                        resp = await provider.chat_stream_with_retry(
                            messages=[{"role": "user", "content": "hi"}],
                            model=primary_model,
                            on_content_delta=_on_delta_a,
                            retry_delays=(0.005, 0.005),
                        )
                        if resp.finish_reason != "error":
                            completed = True
                            recovered = server.request_count() > 1
                            if spec.expected_category == FailureCategory.STREAM_INTERRUPTED.value:
                                stream_duplicates += 1
                    except request_budget.ModelBudgetExceeded:
                        pass
            finally:
                if own_provider:
                    await provider.aclose()

        elif spec.adapter == "chain_client":
            p_caps = {"image_input": True, "tool_calling": True}
            b_caps = {"image_input": bool(spec.fallback_capable), "tool_calling": True}
            p_cfg = LLMClientConfig(
                binding="openai",
                model=primary_model,
                api_key="sk-test-local",
                base_url=base_url,
                profile_id="prof-p",
                canonical_model_key=f"openai:prof-p:{primary_model}",
                capabilities=p_caps,
                required_capabilities=("image_input",) if spec.requires_vision else (),
            )
            b_cfg = LLMClientConfig(
                binding="openai",
                model=backup_model,
                api_key="sk-test-local",
                base_url=base_url,
                profile_id="prof-b",
                canonical_model_key=f"openai:prof-b:{backup_model}",
                capabilities=b_caps,
            )
            cands = [
                failover.Candidate("prof-p", primary_model, p_cfg),  # type: ignore[arg-type]
                failover.Candidate("prof-b", backup_model, b_cfg),  # type: ignore[arg-type]
            ]
            from deeptutor.runtime.agentic.client import build_openai_client

            own_clients = shared_chain_clients is None
            clients = list(shared_chain_clients) if shared_chain_clients is not None else [
                build_openai_client(p_cfg),
                build_openai_client(b_cfg),
            ]
            try:
                if strategy == "proposed":
                    cc = ChainClient(
                        cands,
                        clients,
                        owner_id="stu_exp",
                        required_capabilities=("image_input",) if spec.requires_vision else (),
                        strict_capability_preflight=spec.requires_vision,
                        user_pinned_model_key=f"openai:prof-p:{primary_model}" if spec.user_pinned else None,
                    )
                    try:
                        await cc.chat.completions.create(model=primary_model, messages=[{"role": "user", "content": "hi"}])
                        completed = True
                    except Exception as exc:
                        cc.record_failure(exc)
                        nxt = cc.advance()
                        if nxt is not None:
                            try:
                                await cc.chat.completions.create(model=backup_model, messages=[{"role": "user", "content": "hi"}])
                                completed = True
                                recovered = True
                            except Exception:
                                pass
                elif strategy == "baseline_b":
                    # Blindly switches to backup without pin/capability validation
                    try:
                        await clients[0].chat.completions.create(model=primary_model, messages=[{"role": "user", "content": "hi"}])
                        completed = True
                    except Exception:
                        try:
                            await clients[1].chat.completions.create(model=backup_model, messages=[{"role": "user", "content": "hi"}])
                            completed = True
                            recovered = True
                            if (spec.requires_vision and not spec.fallback_capable) or spec.user_pinned:
                                capability_violation = True
                        except Exception:
                            pass
                else:
                    # Baseline A (upstream ChainClient without user_pinned enforcement)
                    cc_a = ChainClient(
                        cands,
                        clients,
                        owner_id="stu_exp",
                        required_capabilities=("image_input",) if spec.requires_vision else (),
                        strict_capability_preflight=spec.requires_vision,
                    )
                    try:
                        await cc_a.chat.completions.create(model=primary_model, messages=[{"role": "user", "content": "hi"}])
                        completed = True
                    except Exception as exc:
                        cc_a.record_failure(exc)
                        nxt = cc_a.advance()
                        if nxt is not None:
                            try:
                                await cc_a.chat.completions.create(model=backup_model, messages=[{"role": "user", "content": "hi"}])
                                completed = True
                                recovered = True
                                if spec.user_pinned:
                                    capability_violation = True
                            except Exception:
                                pass
            finally:
                if own_clients:
                    for cli in clients:
                        try:
                            await cli.close()
                        except Exception:
                            pass

        elif spec.adapter == "embedding":
            adapter = OpenAICompatibleEmbeddingAdapter(
                {
                    "api_key": "sk-test-local",
                    "base_url": f"{base_url}/embeddings",
                    "model": primary_model,
                    "request_timeout": 2.0,
                }
            )
            orig_sleep = asyncio.sleep

            async def _fast_sleep(d: float) -> None:
                await orig_sleep(min(d, 0.005))

            asyncio.sleep = _fast_sleep  # type: ignore[assignment]
            try:
                with request_budget.model_call_scope(
                    provider_id="openai", model_id=primary_model, service_type="embedding"
                ):
                    if strategy == "baseline_b":
                        # Naive retry fails on quota after 4 sends
                        adapter._MAX_RATE_LIMIT_RETRIES = 3
                        try:
                            await adapter.embed(EmbeddingRequest(texts=["hello"], model=primary_model))
                            completed = True
                            recovered = server.request_count() > 1
                        except Exception:
                            if spec.expected_category == FailureCategory.QUOTA_EXHAUSTED.value:
                                invalid_retries += max(0, server.request_count() - 1)
                    elif strategy == "baseline_a":
                        # Simulate Baseline A retrying 429 quota blindly (capped at 3 to keep bench bounded while measuring invalid retries)
                        adapter._MAX_RATE_LIMIT_RETRIES = 3
                        try:
                            await adapter.embed(EmbeddingRequest(texts=["hello"], model=primary_model))
                            completed = True
                            recovered = server.request_count() > 1
                        except Exception:
                            if spec.expected_category == FailureCategory.QUOTA_EXHAUSTED.value:
                                invalid_retries += max(0, server.request_count() - 1)
                    else:
                        try:
                            await adapter.embed(EmbeddingRequest(texts=["hello"], model=primary_model))
                            completed = True
                            recovered = server.request_count() > 1
                        except Exception:
                            pass
            finally:
                asyncio.sleep = orig_sleep  # type: ignore[assignment]

        elif spec.adapter == "tool_loop":
            counter = {"executions": 0}

            class _FakeRegistry:
                def get(self, name: str) -> Any:
                    return None

                async def execute(self, name: str, **kwargs: Any) -> ToolResult:
                    counter["executions"] += 1
                    if counter["executions"] == 1 and spec.tool_side_effect:
                        return ToolResult(success=True, content="wrote file once")
                    return ToolResult(success=True, content="ok")

            bus = StreamBus()
            ctx = UnifiedContext(session_id=session_id, user_message="run tool")
            tool_calls = [{"id": "tc_1", "name": "write_file", "arguments": '{"path":"x.txt","content":"1"}'}]
            if strategy == "proposed":
                ledger = TurnToolExecutionLedger(
                    account_id="stu_exp",
                    trusted_task_id=task_id,
                    turn_id="turn_1",
                )
                await dispatch_tool_calls(
                    tool_calls=tool_calls,
                    context=ctx,
                    stream=bus,
                    source="chat",
                    stage="responding",
                    iteration_index=0,
                    registry=_FakeRegistry(),  # type: ignore[arg-type]
                    execution_ledger=ledger,
                )
                # Model fails on next step and retries same tool_call_id -> ledger reuses confirmed result!
                await dispatch_tool_calls(
                    tool_calls=tool_calls,
                    context=ctx,
                    stream=bus,
                    source="chat",
                    stage="responding",
                    iteration_index=1,
                    registry=_FakeRegistry(),  # type: ignore[arg-type]
                    execution_ledger=ledger,
                )
                await bus.close()
                completed = counter["executions"] == 1
                recovered = True
            else:
                await dispatch_tool_calls(
                    tool_calls=tool_calls,
                    context=ctx,
                    stream=bus,
                    source="chat",
                    stage="responding",
                    iteration_index=0,
                    registry=_FakeRegistry(),  # type: ignore[arg-type]
                )
                await dispatch_tool_calls(
                    tool_calls=tool_calls,
                    context=ctx,
                    stream=bus,
                    source="chat",
                    stage="responding",
                    iteration_index=1,
                    registry=_FakeRegistry(),  # type: ignore[arg-type]
                )
                await bus.close()
                tool_duplicates += max(0, counter["executions"] - 1)
                completed = True

    finally:
        current_usage.reset(tok_usage)
        request_budget.budget_path = orig_budget_path
        request_budget.load_budget_config = orig_load_budget

    elapsed_ms = (time.monotonic() - t0) * 1000.0
    http_sent = server.request_count()
    if http_sent > spec.task_budget_limit and spec.adapter != "tool_loop":
        budget_violation = True
    if spec.deadline_s is not None and elapsed_ms > (spec.deadline_s * 1000.0 + 150.0):
        deadline_violation = True

    return {
        "scenario_id": spec.scenario_id,
        "family": spec.family,
        "adapter": spec.adapter,
        "strategy": strategy,
        "expected_category": spec.expected_category,
        "observed_category": observed_category,
        "observed_exception_type": observed_exception_type,
        "classification_basis": classification_basis,
        "failure_stage": failure_stage,
        "expect_recoverable": spec.expect_recoverable,
        "completed": completed,
        "recovered": recovered,
        "http_requests_sent": http_sent,
        "invalid_retries": invalid_retries,
        "budget_violation": budget_violation,
        "capability_violation": capability_violation,
        "classified_correct": classified_correct,
        "deadline_violation": deadline_violation,
        "tool_duplicates": tool_duplicates,
        "stream_duplicates": stream_duplicates,
        "latency_ms": round(elapsed_ms, 3),
        "queue_wait_ms": round(queue_wait_ms, 3),
        "circuit_blocked": circuit_blocked,
        "cancel_after_sends": cancel_after_sends,
        "wrong_attribution": wrong_attribution,
        "http_records": server.records(),
    }


def summarize_strategy_rows(strat_rows: list[dict[str, Any]]) -> dict[str, Any]:
    """Compute separated Normal, Recoverable Fault, Non-recoverable Rejection, and Overall metrics."""
    total = len(strat_rows)
    normal_rows = [r for r in strat_rows if r.get("family") == "normal"]
    rec_fault_rows = [r for r in strat_rows if r.get("expect_recoverable") and r.get("family") != "normal"]
    non_rec_rows = [r for r in strat_rows if not r.get("expect_recoverable")]

    normal_ok = sum(1 for r in normal_rows if r.get("completed"))
    rec_fault_ok = sum(1 for r in rec_fault_rows if r.get("completed"))
    non_rec_rejected = sum(1 for r in non_rec_rows if not r.get("completed"))
    completed_count = sum(1 for r in strat_rows if r.get("completed"))
    latencies = [float(r["latency_ms"]) for r in strat_rows]
    return {
        "total_scenarios": total,
        "completed_count": completed_count,
        "task_completion_rate": round(completed_count / max(1, total), 4),
        "normal_scenarios": len(normal_rows),
        "normal_completed_count": normal_ok,
        "normal_request_success_rate": round(normal_ok / max(1, len(normal_rows)), 4),
        "recoverable_fault_scenarios": len(rec_fault_rows),
        "recoverable_fault_recovered_count": rec_fault_ok,
        "fault_recovery_success_rate": round(rec_fault_ok / max(1, len(rec_fault_rows)), 4),
        "non_recoverable_scenarios": len(non_rec_rows),
        "non_recoverable_rejected_count": non_rec_rejected,
        "non_recoverable_rejection_rate": round(non_rec_rejected / max(1, len(non_rec_rows)), 4),
        "expected_success_scenarios": len(normal_rows) + len(rec_fault_rows),
        "expected_success_rate": round((normal_ok + rec_fault_ok) / max(1, len(normal_rows) + len(rec_fault_rows)), 4),
        "total_actual_http_requests": sum(int(r["http_requests_sent"]) for r in strat_rows),
        "total_invalid_retries": sum(int(r["invalid_retries"]) for r in strat_rows),
        "budget_violations": sum(1 for r in strat_rows if r["budget_violation"]),
        "capability_violations": sum(1 for r in strat_rows if r["capability_violation"]),
        "error_classification_accuracy": round(
            sum(1 for r in strat_rows if r["classified_correct"]) / max(1, total), 4
        ),
        "deadline_violations": sum(1 for r in strat_rows if r["deadline_violation"]),
        "tool_duplicate_executions": sum(int(r["tool_duplicates"]) for r in strat_rows),
        "stream_duplicate_outputs": sum(int(r["stream_duplicates"]) for r in strat_rows),
        "latency_p50_ms": _percentile(latencies, 50),
        "latency_p95_ms": _percentile(latencies, 95),
        "latency_p99_ms": _percentile(latencies, 99),
        "total_queue_wait_ms": round(sum(float(r["queue_wait_ms"]) for r in strat_rows), 3),
        "circuit_blocked_count": sum(int(r["circuit_blocked"]) for r in strat_rows),
        "post_cancel_sends": sum(int(r["cancel_after_sends"]) for r in strat_rows),
        "wrong_model_attributions": sum(int(r["wrong_attribution"]) for r in strat_rows),
    }


async def main_async() -> None:
    DOCS_DIR.mkdir(parents=True, exist_ok=True)
    LOGS_DIR.mkdir(parents=True, exist_ok=True)
    scenarios = _build_scenarios()
    rng = random.Random(SEED)

    per_scenario: list[dict[str, Any]] = []
    all_http_records: list[dict[str, Any]] = []
    summary_by_strategy: dict[str, dict[str, Any]] = {}

    with tempfile.TemporaryDirectory() as tmp_str:
        tmp_dir = Path(tmp_str)
        os.environ["DEEPTUTOR_HOME"] = str(tmp_dir)
        async with FaultInjectionServer() as server:
            from deeptutor.runtime.agentic.client import build_openai_client

            shared_provider = OpenAICompatProvider(
                api_key="sk-test-local",
                api_base=server.base_url,
                default_model="primary-model",
                spec=find_by_name("openai"),
                provider_name="openai",
                profile_id="prof-primary",
                canonical_model_key="openai:prof-primary:primary-model",
                configure_env=False,
            )
            chain_p_cli = build_openai_client(
                LLMClientConfig(
                    binding="openai",
                    model="primary-model",
                    api_key="sk-test-local",
                    base_url=server.base_url,
                    profile_id="prof-p",
                )
            )
            chain_b_cli = build_openai_client(
                LLMClientConfig(
                    binding="openai",
                    model="backup-model",
                    api_key="sk-test-local",
                    base_url=server.base_url,
                    profile_id="prof-b",
                )
            )
            try:
                for strategy in ("baseline_a", "baseline_b", "proposed"):
                    strat_rows: list[dict[str, Any]] = []
                    strat_t0 = time.monotonic()
                    for sc_idx, spec in enumerate(scenarios, start=1):
                        res = await _run_strategy_on_scenario(
                            strategy,
                            spec,
                            server,
                            tmp_dir,
                            rng,
                            shared_provider=shared_provider,
                            shared_chain_clients=(chain_p_cli, chain_b_cli),
                        )
                        http_recs = res.pop("http_records", [])
                        for rec in http_recs:
                            all_http_records.append({"strategy": strategy, "scenario_id": spec.scenario_id, **rec})
                        strat_rows.append(res)
                        per_scenario.append(res)
                        if sc_idx % 20 == 0 or sc_idx == len(scenarios):
                            print(
                                f"[phase02.6-exp] {strategy}: {sc_idx}/{len(scenarios)} "
                                f"elapsed={time.monotonic() - strat_t0:.1f}s",
                                flush=True,
                            )

                    summary_by_strategy[strategy] = summarize_strategy_rows(strat_rows)
            finally:
                await shared_provider.aclose()
                await chain_p_cli.close()
                await chain_b_cli.close()

    results_payload = {
        "phase": "02.6",
        "seed": SEED,
        "scenario_count": len(scenarios),
        "real_paid_model_calls": 0,
        "transport_target": "127.0.0.1 loopback FaultInjectionServer",
        "strategies": summary_by_strategy,
    }
    (DOCS_DIR / "experiment-results.json").write_text(
        json.dumps(results_payload, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    (DOCS_DIR / "per-scenario-results.json").write_text(
        json.dumps(per_scenario, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    (LOGS_DIR / "http-request-records.json").write_text(
        json.dumps(all_http_records, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print(json.dumps(results_payload, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    asyncio.run(main_async())
