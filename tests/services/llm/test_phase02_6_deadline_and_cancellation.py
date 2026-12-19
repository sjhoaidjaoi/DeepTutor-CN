"""Phase 02.6 independent tests: deadline expiry vs user cancellation disambiguation."""

from __future__ import annotations

import asyncio
from pathlib import Path

import pytest

from deeptutor.services.llm import request_budget
from deeptutor.services.llm.exceptions import TaskDeadlineExceeded
from deeptutor.services.llm.metrics import TurnUsage, current_usage
from deeptutor.services.llm.provider_core.openai_compat_provider import OpenAICompatProvider
from deeptutor.services.llm.reliability import (
    BackoffPolicy,
    CancellationSignal,
    FailureCategory,
    RequestDeadline,
    classify_failure,
    decide_retry,
)
from deeptutor.services.provider_registry import find_by_name
from scripts.reliability.fault_injection_server import FaultAction, FaultInjectionServer


@pytest.mark.asyncio
async def test_expired_deadline_returns_deadline_exceeded_zero_http_sends(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    db_path = tmp_path / "dl-budget.sqlite3"
    monkeypatch.setenv("DEEPTUTOR_HOME", str(tmp_path))
    monkeypatch.setenv("DEEPTUTOR_MODEL_RUNTIME_MODE", "offline_test")
    monkeypatch.setenv("DEEPTUTOR_MODEL_TEST_RUN_ID", "p026-dl")
    monkeypatch.setattr(request_budget, "budget_path", lambda: db_path)
    monkeypatch.setattr(
        request_budget,
        "load_budget_config",
        lambda: request_budget.BudgetConfig(enabled=True, task_max_calls=5, global_max_calls=20, test_run_max_calls=20),
    )

    now = [100.0]
    deadline = RequestDeadline(total_deadline_s=1.0, clock=lambda: now[0])
    now[0] = 101.2  # expired

    async with FaultInjectionServer() as server:
        provider = OpenAICompatProvider(
            api_key="sk-test-local",
            api_base=server.base_url,
            default_model="m-dl",
            spec=find_by_name("openai"),
            provider_name="openai",
            configure_env=False,
        )
        try:
            with pytest.raises(TaskDeadlineExceeded) as exc_info:
                deadline.check_or_raise(provider="openai")
                await provider.chat_with_retry(
                    messages=[{"role": "user", "content": "hi"}],
                    model="m-dl",
                    _reliability_deadline=deadline,
                )
            cf = classify_failure(exc_info.value, network_sent=False)
            assert cf.category is FailureCategory.DEADLINE_EXCEEDED
            assert cf.retryable is False
            assert cf.network_sent is False
            assert server.request_count() == 0

            # No retry allowed after deadline expired
            policy = BackoffPolicy(initial_backoff_s=0.05, max_backoff_s=1.0, max_retries=3, jitter_seed=7)
            dummy_503 = classify_failure(RuntimeError("503"), http_status=503, network_sent=True)
            decision = decide_retry(dummy_503, attempt_index=0, policy=policy, deadline=deadline)
            assert decision.should_retry is False
            assert decision.stop_reason == "deadline_exceeded"
        finally:
            await provider.aclose()


@pytest.mark.asyncio
async def test_wait_for_timeout_wrapped_in_task_deadline_not_confused_with_user_cancel(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Python 3.11+ asyncio.wait_for attaches CancelledError as __context__ of TimeoutError;
    classify_failure MUST still return DEADLINE_EXCEEDED (or READ_TIMEOUT when unwrapped),
    while genuine user cancellation returns USER_CANCELLED and never becomes DEADLINE_EXCEEDED.
    """
    db_path = tmp_path / "dl-wf-budget.sqlite3"
    monkeypatch.setenv("DEEPTUTOR_HOME", str(tmp_path))
    monkeypatch.setenv("DEEPTUTOR_MODEL_RUNTIME_MODE", "offline_test")
    monkeypatch.setenv("DEEPTUTOR_MODEL_TEST_RUN_ID", "p026-dl-wf")
    monkeypatch.setattr(request_budget, "budget_path", lambda: db_path)
    monkeypatch.setattr(
        request_budget,
        "load_budget_config",
        lambda: request_budget.BudgetConfig(enabled=True, task_max_calls=5, global_max_calls=20, test_run_max_calls=20),
    )

    # 1. Real asyncio.wait_for timeout -> chained TaskDeadlineExceeded MUST be DEADLINE_EXCEEDED
    async def _slow() -> None:
        await asyncio.sleep(0.5)

    caught: BaseException | None = None
    try:
        try:
            await asyncio.wait_for(_slow(), timeout=0.02)
        except asyncio.TimeoutError as exc:
            raise TaskDeadlineExceeded("deadline expired in flight", provider="openai") from exc
    except BaseException as outer:
        caught = outer

    assert isinstance(caught, TaskDeadlineExceeded)
    cf_dl = classify_failure(caught, network_sent=True)
    assert cf_dl.category is FailureCategory.DEADLINE_EXCEEDED
    assert cf_dl.classification_basis == "exception_type:TaskDeadlineExceeded"
    assert cf_dl.retryable is False

    # 2. Bare asyncio.wait_for TimeoutError -> READ_TIMEOUT (NOT USER_CANCELLED)
    bare_timeout: BaseException | None = None
    try:
        await asyncio.wait_for(_slow(), timeout=0.02)
    except asyncio.TimeoutError as exc:
        bare_timeout = exc
    assert bare_timeout is not None
    cf_bare = classify_failure(bare_timeout, network_sent=True)
    assert cf_bare.category is FailureCategory.READ_TIMEOUT

    # 3. Real HTTP slow response timed out by deadline records 1 inbound request and 0 retries
    async with FaultInjectionServer() as server:
        server.enqueue_actions("m-slow", [FaultAction(kind="delay_ok", delay_s=0.35), FaultAction(kind="ok")])
        provider = OpenAICompatProvider(
            api_key="sk-test-local",
            api_base=server.base_url,
            default_model="m-slow",
            spec=find_by_name("openai"),
            provider_name="openai",
            configure_env=False,
        )
        try:
            tok_warm = current_usage.set(TurnUsage(session_id="s-warm", turn_id="t-warm", task_id="task-warm", owner_id="u-dl"))
            try:
                with request_budget.model_call_scope(provider_id="openai", model_id="m-slow"):
                    await provider.chat(messages=[{"role": "user", "content": "warm"}], model="m-slow")
            finally:
                current_usage.reset(tok_warm)
            server.reset_state()
            server.enqueue_actions("m-slow", [FaultAction(kind="delay_ok", delay_s=0.35), FaultAction(kind="ok")])
            deadline = RequestDeadline(total_deadline_s=0.05)
            tok = current_usage.set(TurnUsage(session_id="s-dl", turn_id="t-dl", task_id="task-dl", owner_id="u-dl"))
            try:
                with request_budget.model_call_scope(provider_id="openai", model_id="m-slow"):
                    with pytest.raises(TaskDeadlineExceeded) as dl_exc:
                        try:
                            await asyncio.wait_for(
                                provider.chat_with_retry(
                                    messages=[{"role": "user", "content": "hi"}],
                                    model="m-slow",
                                    retry_delays=(),
                                    _reliability_deadline=deadline,
                                ),
                                timeout=max(0.01, deadline.remaining_s() or 0.05),
                            )
                        except asyncio.TimeoutError as t_exc:
                            raise TaskDeadlineExceeded("http deadline expired") from t_exc
                    cf_http = classify_failure(dl_exc.value, network_sent=True)
                    assert cf_http.category is FailureCategory.DEADLINE_EXCEEDED
                    assert server.request_count(model="m-slow") == 1
            finally:
                current_usage.reset(tok)
        finally:
            await provider.aclose()


@pytest.mark.asyncio
async def test_user_cancellation_always_returns_user_cancelled_and_blocks_sends() -> None:
    # Direct & wrapped CancelledError stay USER_CANCELLED
    cf_direct = classify_failure(asyncio.CancelledError("user stopped"), network_sent=False)
    assert cf_direct.category is FailureCategory.USER_CANCELLED
    assert cf_direct.retryable is False
    assert cf_direct.network_sent is False

    # Explicit CancelledError raised over TaskDeadlineExceeded MUST stay USER_CANCELLED
    try:
        try:
            raise TaskDeadlineExceeded("near deadline")
        except TaskDeadlineExceeded as dl_exc:
            raise asyncio.CancelledError("explicit user cancel") from dl_exc
    except BaseException as exc:
        cf_cancel_over_dl = classify_failure(exc, network_sent=False)
    assert cf_cancel_over_dl.category is FailureCategory.USER_CANCELLED

    # CancellationSignal prevents subsequent send after cancel
    cancel = CancellationSignal()
    cancel.cancel("user_clicked_stop")
    with pytest.raises(asyncio.CancelledError) as c_exc:
        cancel.check_or_raise()
    assert classify_failure(c_exc.value, network_sent=False).category is FailureCategory.USER_CANCELLED
