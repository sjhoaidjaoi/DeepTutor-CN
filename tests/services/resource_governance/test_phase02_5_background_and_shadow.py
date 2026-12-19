"""Phase 02.5 Task 02.5.2 & 02.5.4 tests: Real worker thread limits, timeouts, cancels & shutdown."""

from __future__ import annotations

import asyncio
import contextvars
import threading
import time

import pytest

from deeptutor.api import main as api_main
from deeptutor.core.context import UnifiedContext
from deeptutor.services.amor import service as amor_service
from deeptutor.services.amor.service import (
    ShadowExecutionManager,
    reset_shadow_manager_for_tests,
    schedule_shadow_evaluation,
)
from deeptutor.services.resource_governance.background import (
    BackgroundTaskClass,
    BoundedBackgroundGovernor,
    TaskCancellationToken,
    TaskExecutionState,
    reinitialize_background_governor,
)


def test_repro_timeout_does_not_exceed_real_worker_concurrency_and_discards_late_result() -> None:
    """Exact Task 02.5.2 repro: max_concurrent=1, max_pending=1, timeout=0.05s, work=0.25s, 3 submits."""
    gov = BoundedBackgroundGovernor(max_concurrent=1, max_pending=1)
    live_lock = threading.Lock()
    live_now = 0
    live_peak = 0
    published: list[str] = []

    def _work(tag: str, cancel_token: TaskCancellationToken) -> str:
        nonlocal live_now, live_peak
        with live_lock:
            live_now += 1
            live_peak = max(live_peak, live_now)
        try:
            # Deliberately ignore cancel_token once inside work to simulate uninterruptible step
            time.sleep(0.25)
            return f"result:{tag}"
        finally:
            with live_lock:
                live_now -= 1

    h1 = gov.submit(
        _work,
        "t1",
        task_class=BackgroundTaskClass.DISCARDABLE_RESEARCH,
        on_result=lambda _h, val: published.append(val),
    )
    gov.wait_sync(h1, timeout=0.05)

    # Immediately while h1 is STILL running after 0.05s timeout:
    m_after_timeout = gov.snapshot_metrics()
    assert m_after_timeout["active_running_workers"] == 1
    assert m_after_timeout["timed_out_running_workers"] == 1
    assert h1.state is TaskExecutionState.TIMED_OUT_RUNNING

    # Second queues cleanly; third saturates and rejects instead of spawning extra thread
    h2 = gov.submit(_work, "t2", task_class=BackgroundTaskClass.DISCARDABLE_RESEARCH)
    h3 = gov.submit(_work, "t3", task_class=BackgroundTaskClass.DISCARDABLE_RESEARCH)
    assert h2.state is TaskExecutionState.QUEUED
    assert h3.state is TaskExecutionState.REJECTED_SATURATED

    shut = gov.shutdown(timeout=1.5)
    assert live_peak == 1
    assert shut["remaining_active_workers"] == 0
    assert h1.state is TaskExecutionState.TIMED_OUT_FINISHED
    # Late timeout result MUST NOT be published!
    assert published == []
    assert shut["metrics"]["rejected_saturated"] == 1


def test_shadow_execution_manager_concurrency_cap_across_consecutive_timeouts() -> None:
    mgr = ShadowExecutionManager(max_concurrent=1, max_pending=1, default_timeout_seconds=0.05)
    live_lock = threading.Lock()
    live_now = 0
    live_peak = 0

    def _slow_shadow(context, *, actual_model_key=None, enabled=False):
        nonlocal live_now, live_peak
        with live_lock:
            live_now += 1
            live_peak = max(live_peak, live_now)
        try:
            time.sleep(0.25)
            return None
        finally:
            with live_lock:
                live_now -= 1

    orig = amor_service.run_shadow_evaluation
    amor_service.run_shadow_evaluation = _slow_shadow  # type: ignore[assignment]
    try:
        async def _run() -> None:
            ctx = UnifiedContext(session_id="s-cap", user_message="连续超时影子并发压测")
            t1 = mgr.schedule(ctx, actual_model_key="dashscope:p1:m1", timeout_seconds=0.05)
            assert t1 is not None
            await asyncio.sleep(0.08)  # t1 watcher timed out, underlying thread still busy!
            assert mgr.active_running_workers() == 1
            assert mgr.shadow_runtime_metrics()["timed_out_running_workers"] == 1

            # Submit two more while worker 1 thread is still executing
            t2 = mgr.schedule(ctx, actual_model_key="dashscope:p1:m1", timeout_seconds=0.05)
            t3 = mgr.schedule(ctx, actual_model_key="dashscope:p1:m1", timeout_seconds=0.05)
            assert t2 is not None
            assert t3 is None  # Saturated queue rejects cleanly
            await mgr.shutdown(timeout=1.5)

        asyncio.run(_run())
        assert live_peak == 1
        assert mgr.active_running_workers() == 0
    finally:
        amor_service.run_shadow_evaluation = orig  # type: ignore[assignment]


def test_queued_and_running_cancellation_and_post_shutdown_rejection() -> None:
    gov = BoundedBackgroundGovernor(max_concurrent=1, max_pending=4)
    started = threading.Event()
    entered_queued = False

    def _blocking(cancel_token: TaskCancellationToken) -> str:
        started.set()
        cancel_token.wait(0.5)
        return "done"

    def _queued_fn() -> str:
        nonlocal entered_queued
        entered_queued = True
        return "q"

    h_run = gov.submit(_blocking, task_class=BackgroundTaskClass.DEFERRABLE_BACKGROUND)
    assert started.wait(timeout=1.0)
    h_q = gov.submit(_queued_fn, task_class=BackgroundTaskClass.DEFERRABLE_BACKGROUND)
    assert h_q.state is TaskExecutionState.QUEUED

    # Queued cancel prevents execution completely
    assert gov.cancel(h_q.job_id) is TaskExecutionState.CANCELLED_QUEUED
    # Running cancel signals token and reflects CANCELLED_RUNNING until worker finishes
    assert gov.cancel(h_run.job_id) in {TaskExecutionState.CANCELLED_RUNNING, TaskExecutionState.CANCELLED_FINISHED}
    gov.wait_sync(h_run, timeout=1.0)
    assert entered_queued is False
    assert h_run.state is TaskExecutionState.CANCELLED_FINISHED

    gov.shutdown(timeout=1.0)
    h_after = gov.submit(lambda: "nope")
    assert h_after.state is TaskExecutionState.REJECTED_CLOSED


def test_contextvar_account_isolation_and_exception_recovery() -> None:
    acct_var: contextvars.ContextVar[str] = contextvars.ContextVar("acct", default="unset")
    gov = BoundedBackgroundGovernor(max_concurrent=2, max_pending=8)

    def _read_acct() -> str:
        return acct_var.get()

    def _boom() -> str:
        raise ValueError("worker-exception-isolated")

    h_err = gov.submit(_boom)
    gov.wait_sync(h_err, timeout=1.0)
    assert h_err.state is TaskExecutionState.FAILED
    assert h_err.error_type == "ValueError"

    tok_a = acct_var.set("alice")
    try:
        h_a = gov.submit(_read_acct, account_id="alice")
    finally:
        acct_var.reset(tok_a)

    tok_b = acct_var.set("bob")
    try:
        h_b = gov.submit(_read_acct, account_id="bob")
    finally:
        acct_var.reset(tok_b)

    gov.wait_sync(h_a, timeout=1.0)
    gov.wait_sync(h_b, timeout=1.0)
    assert h_a.result == "alice"
    assert h_b.result == "bob"
    gov.shutdown(timeout=1.0)


def test_real_service_close_runtime_clients_shuts_down_shadow_and_governor(monkeypatch: pytest.MonkeyPatch) -> None:
    reset_shadow_manager_for_tests()
    monkeypatch.setattr("deeptutor.services.mcp.get_mcp_manager", lambda: (_ for _ in ()).throw(RuntimeError("skip")))

    async def _run() -> None:
        await api_main._close_runtime_clients()
        # After shutdown, scheduling new shadow work must be rejected (returns None)
        ctx = UnifiedContext(session_id="after-close", user_message="hello")
        assert schedule_shadow_evaluation(ctx) is None

    try:
        asyncio.run(_run())
    finally:
        reset_shadow_manager_for_tests()
        reinitialize_background_governor()
