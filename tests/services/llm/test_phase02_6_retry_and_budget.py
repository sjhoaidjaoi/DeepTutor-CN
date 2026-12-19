"""Phase 02.6 tests: unified retry ownership, RequestBudget integrity, backoff, Retry-After & deadlines (Tasks 02.6.3 & 02.6.5)."""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
from email.utils import format_datetime
import json
from pathlib import Path
import random

import pytest

from deeptutor.runtime.agentic.chain_client import build_chain_client
from deeptutor.runtime.agentic.client import LLMClientConfig
from deeptutor.services.llm import request_budget
from deeptutor.services.llm.config import LLMConfig
from deeptutor.services.llm.exceptions import (
    LLMRateLimitError,
    ProviderQuotaExceededError,
    TaskDeadlineExceeded,
)
from deeptutor.services.llm.failover import REGISTRY, Candidate
from deeptutor.services.llm.metrics import TurnUsage, current_usage
from deeptutor.services.llm.parameter_adapter import UnsupportedModelCapabilityError
from deeptutor.services.llm.provider_core.openai_compat_provider import OpenAICompatProvider
from deeptutor.services.llm.reliability.error_classifier import FailureCategory, classify_failure
from deeptutor.services.llm.reliability.retry_policy import (
    BackoffPolicy,
    CancellationSignal,
    RequestDeadline,
    current_retry_owner,
    decide_retry,
    retry_owner_scope,
    sleep_cancellable,
)
from deeptutor.services.llm.request_budget import (
    ModelBudgetCapabilityError,
    ModelBudgetExceeded,
    ModelBudgetPrecision,
    budget_status_readonly,
    model_call_scope,
)
from deeptutor.services.provider_registry import find_by_name
from scripts.reliability.fault_injection_server import FaultAction, FaultInjectionServer


def _setup_budget(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    *,
    task_max: int = 4,
    llm_max: int = 10,
    global_max: int = 20,
    test_run_max: int = 50,
    exact_network: bool = True,
) -> Path:
    db_path = tmp_path / "p026-budget.sqlite3"
    cfg = request_budget.BudgetConfig(
        enabled=True,
        task_max_calls=task_max,
        llm_max_calls=llm_max,
        global_max_calls=global_max,
        test_run_max_calls=test_run_max,
        precision="exact_network" if exact_network else "invocation",
    )
    monkeypatch.setenv("DEEPTUTOR_HOME", str(tmp_path))
    monkeypatch.setenv("DEEPTUTOR_MODEL_RUNTIME_MODE", "offline_test")
    monkeypatch.setenv("DEEPTUTOR_MODEL_TEST_RUN_ID", "p026-retry-budget")
    monkeypatch.setattr(request_budget, "budget_path", lambda: db_path)
    monkeypatch.setattr(request_budget, "load_budget_config", lambda: cfg)
    REGISTRY.reset()
    return db_path


def test_backoff_full_jitter_reproducibility_and_retry_after_parsing() -> None:
    policy = BackoffPolicy(initial_backoff_s=1.0, max_backoff_s=5.0, max_retries=4, jitter_seed=42)
    assert policy.delay_cap(0) == 1.0
    assert policy.delay_cap(1) == 2.0
    assert policy.delay_cap(2) == 4.0
    assert policy.delay_cap(3) == 5.0  # capped at max_backoff

    rng1 = policy.make_rng()
    rng2 = policy.make_rng()
    seq1 = [policy.compute_delay(k, rng=rng1) for k in range(4)]
    seq2 = [policy.compute_delay(k, rng=rng2) for k in range(4)]
    assert seq1 == seq2
    for k, (delay_s, source) in enumerate(seq1):
        assert source == "full_jitter"
        assert 0.0 <= delay_s <= policy.delay_cap(k)

    # Retry-After (seconds and HTTP-date) must never retry earlier than requested
    cf_sec = classify_failure(
        LLMRateLimitError("slow down"),
        http_status=429,
        response_headers={"Retry-After": "1.25"},
        network_sent=True,
    )
    assert cf_sec.retry_after_seconds == pytest.approx(1.25, abs=1e-6)

    future_hdr = format_datetime(datetime.now(timezone.utc) + timedelta(seconds=8), usegmt=True)
    cf_date = classify_failure(
        LLMRateLimitError("slow down"),
        http_status=429,
        response_headers={"Retry-After": future_hdr},
        network_sent=True,
    )
    assert cf_date.retry_after_seconds is not None and 5.0 <= cf_date.retry_after_seconds <= 10.0

    # Negative/garbage Retry-After safely ignored -> falls back to full jitter
    cf_bad = classify_failure(
        LLMRateLimitError("slow down"),
        http_status=429,
        response_headers={"Retry-After": "-999"},
        network_sent=True,
    )
    assert cf_bad.retry_after_seconds is None


def test_retry_after_exceeds_deadline_stops_and_never_sends_early() -> None:
    now = [100.0]
    deadline = RequestDeadline(total_deadline_s=2.0, clock=lambda: now[0])
    policy = BackoffPolicy(initial_backoff_s=0.1, max_backoff_s=5.0, max_retries=3, jitter_seed=1)

    cf_long = classify_failure(
        LLMRateLimitError("slow down"),
        http_status=429,
        response_headers={"Retry-After": "3.0"},
        network_sent=True,
    )
    dec = decide_retry(cf_long, attempt_index=0, policy=policy, deadline=deadline)
    assert dec.should_retry is False
    assert dec.stop_reason == "retry_wait_exceeds_deadline"

    # Retryable 429 within deadline proceeds
    now[0] = 100.5  # 1.5s remaining
    cf_short = classify_failure(
        LLMRateLimitError("slow down"),
        http_status=429,
        response_headers={"Retry-After": "0.5"},
        network_sent=True,
    )
    dec_ok = decide_retry(cf_short, attempt_index=0, policy=policy, deadline=deadline)
    assert dec_ok.should_retry is True
    assert dec_ok.delay_s == pytest.approx(0.5)
    assert dec_ok.delay_source == "retry_after"

    # Non-retryable quota 429 never retries
    cf_quota = classify_failure(
        ProviderQuotaExceededError("insufficient_quota"),
        http_status=429,
        response_body={"error": {"code": "insufficient_quota"}},
        network_sent=True,
    )
    dec_q = decide_retry(cf_quota, attempt_index=0, policy=policy, deadline=deadline)
    assert dec_q.should_retry is False


def test_retry_owner_scope_prevents_multi_layer_stacking() -> None:
    assert current_retry_owner() is None
    with retry_owner_scope("agent_loop") as outer:
        assert outer == "agent_loop"
        with retry_owner_scope("llm_provider") as inner:
            # Inner layer MUST yield the outer owner rather than taking double ownership
            assert inner == "agent_loop"
            assert current_retry_owner() == "agent_loop"
    assert current_retry_owner() is None


@pytest.mark.asyncio
async def test_single_key_sends_once_without_double_retry_and_cancellation_aborts_sleep(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _setup_budget(monkeypatch, tmp_path, task_max=5)
    async with FaultInjectionServer() as server:
        # 1 single key + 400 invalid request -> MUST send exactly 1 HTTP request, NOT 2!
        server.enqueue_actions("m-test", [FaultAction(kind="http_400"), FaultAction(kind="http_400")])
        provider = OpenAICompatProvider(
            api_key="sk-test-local",
            api_base=server.base_url,
            default_model="m-test",
            spec=find_by_name("openai"),
            provider_name="openai",
            configure_env=False,
        )
        try:
            tok = current_usage.set(TurnUsage(session_id="s1", turn_id="t1", task_id="t_single", owner_id="u1"))
            try:
                with model_call_scope(provider_id="openai", model_id="m-test"):
                    resp = await provider.chat(
                        messages=[{"role": "user", "content": "hi"}],
                        model="m-test",
                    )
            finally:
                current_usage.reset(tok)
            assert resp.finish_reason == "error"
            assert server.request_count() == 1
        finally:
            await provider.aclose()

    # Cancellation interrupts sleep_cancellable immediately
    cancel = CancellationSignal()
    async def _trigger_cancel() -> None:
        await asyncio.sleep(0.02)
        cancel.cancel("stop_now")

    task = asyncio.create_task(_trigger_cancel())
    with pytest.raises(asyncio.CancelledError):
        await sleep_cancellable(5.0, cancellation=cancel)
    await task


@pytest.mark.asyncio
async def test_budget_integrity_retry_fallback_irreversible_sent_and_preflight_zero(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _setup_budget(monkeypatch, tmp_path, task_max=2, llm_max=10, exact_network=True)
    async with FaultInjectionServer() as server:
        # Preflight capability rejection BEFORE send must consume 0 budget!
        cfg_bad = LLMClientConfig(
            binding="dashscope",
            model="qwen-plus",
            api_key="sk-test-local",
            base_url=server.base_url,
            required_capabilities=("image_input",),
            strict_capability_preflight=True,
        )
        c_bad = build_chain_client(cfg_bad, owner_id="stu_b")
        try:
            tok_p = current_usage.set(TurnUsage(session_id="s_pre", turn_id="t_pre", task_id="task_preflight", owner_id="stu_b"))
            try:
                with model_call_scope(provider_id="dashscope", model_id="qwen-plus"):
                    with pytest.raises(UnsupportedModelCapabilityError):
                        await c_bad.chat.completions.create(
                            model="qwen-plus",
                            messages=[{"role": "user", "content": "hi"}],
                        )
            finally:
                current_usage.reset(tok_p)
            assert server.request_count() == 0
            status_after_preflight = budget_status_readonly()
            assert int(status_after_preflight["scopes"]["global"]["used"]) == 0
        finally:
            await c_bad.close()

        # Retries consume budget atomically; failed sent requests are NEVER refunded;
        # fallback does NOT reset task budget (`task_max=2`).
        server.reset_state()
        server.enqueue_actions("p-mod", [FaultAction(kind="http_503"), FaultAction(kind="http_503")])
        server.enqueue_actions("b-mod", [FaultAction(kind="ok")])
        provider = OpenAICompatProvider(
            api_key="sk-test-local",
            api_base=server.base_url,
            default_model="p-mod",
            spec=find_by_name("openai"),
            provider_name="openai",
            configure_env=False,
        )
        try:
            tok_rb = current_usage.set(TurnUsage(session_id="s_rb", turn_id="t_rb", task_id="task_retry_budget", owner_id="stu_b"))
            try:
                with model_call_scope(provider_id="openai", model_id="p-mod"):
                    with pytest.raises(ModelBudgetExceeded):
                        await provider.chat_with_retry(
                            messages=[{"role": "user", "content": "hi"}],
                            model="p-mod",
                            retry_delays=(0.001, 0.001, 0.001),
                        )
            finally:
                current_usage.reset(tok_rb)
            # Only 2 HTTP requests made before 3rd attempt hit ModelBudgetExceeded pre-send!
            assert server.request_count() == 2
            status_after = budget_status_readonly()
            assert int(status_after["scopes"]["global"]["used"]) == 2
        finally:
            await provider.aclose()

        # Opaque fallback blocked under strict exact_network!
        opaque_cfg = LLMClientConfig(
            binding="openai",
            model="b-mod",
            api_key="sk-test-local",
            base_url=server.base_url,
            profile_id="prof-opaque",
        )
        p_cfg = LLMClientConfig(
            binding="openai",
            model="p-mod",
            api_key="sk-test-local",
            base_url=server.base_url,
            profile_id="prof-p",
        )
        from deeptutor.runtime.agentic.client import build_openai_client

        p_cli = build_openai_client(p_cfg)
        b_cli = build_openai_client(opaque_cfg)
        setattr(b_cli, "_is_opaque_budget_transport", True)
        cc = build_chain_client(
            p_cfg,
            owner_id="stu_b",
            candidates=[
                Candidate("prof-p", "p-mod", p_cfg),  # type: ignore[arg-type]
                Candidate("prof-opaque", "b-mod", opaque_cfg),  # type: ignore[arg-type]
            ],
        )
        cc._clients = [p_cli, b_cli]
        try:
            cc.advance()
            tok_op = current_usage.set(TurnUsage(session_id="s_op", turn_id="t_op", task_id="task_opaque_block", owner_id="stu_b"))
            try:
                with model_call_scope(provider_id="openai", model_id="b-mod"):
                    with pytest.raises(ModelBudgetCapabilityError):
                        await cc.chat.completions.create(
                            model="b-mod",
                            messages=[{"role": "user", "content": "hi"}],
                        )
            finally:
                current_usage.reset(tok_op)
        finally:
            await cc.close()
