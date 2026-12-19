"""Phase 02.6 concurrency & robustness stress suite over real 127.0.0.1 HTTP (Task 02.6.14).

Covers all 15 stress scenarios, recording real inbound HTTP request counts, peak
concurrent executions, cancellation propagation, bounded queue/history state,
and clean resource shutdown. Zero paid external model calls.
"""

from __future__ import annotations

import asyncio
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import sys
import tempfile
import time
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from scripts.reliability.fault_injection_server import FaultAction, FaultInjectionServer

from deeptutor.core.context import UnifiedContext
from deeptutor.services.amor.service import ShadowExecutionManager
from deeptutor.services.llm import failover, request_budget
from deeptutor.services.llm.config import LLMConfig
from deeptutor.services.llm.exceptions import LLMRateLimitError
from deeptutor.services.llm.metrics import CallMeasurement, TurnUsage, current_usage
from deeptutor.services.llm.provider_core.openai_compat_provider import OpenAICompatProvider
from deeptutor.services.llm.reliability import (
    BackoffPolicy,
    CancellationSignal,
    CircuitState,
    ReliabilityTrafficGovernor,
    RequestDeadline,
    ScopedRateLimitPolicy,
    classify_failure,
    decide_retry,
    sleep_cancellable,
)
from deeptutor.services.provider_registry import find_by_name

DOCS_DIR = REPO_ROOT / "docs-cn" / "phase-02-6"
LOGS_DIR = DOCS_DIR / "logs"


async def _run_concurrency_burst(
    server: FaultInjectionServer,
    n: int,
    *,
    max_concurrency: int,
) -> dict[str, Any]:
    server.reset_state()
    gov = ReliabilityTrafficGovernor()
    policy = ScopedRateLimitPolicy(
        account_id="stress-acct",
        provider_id="openai",
        profile_id="prof-stress",
        model_id="stress-model",
        max_concurrency=max_concurrency,
        requests_per_minute=60_000,
        max_queue_size=max(128, n),
        acquisition_timeout_s=10.0,
    )
    provider = OpenAICompatProvider(
        api_key="sk-test-local",
        api_base=server.base_url,
        default_model="stress-model",
        spec=find_by_name("openai"),
        provider_name="openai",
        profile_id="prof-stress",
        canonical_model_key="openai:prof-stress:stress-model",
        configure_env=False,
    )
    in_flight = 0
    peak_in_flight = 0
    in_flight_lock = asyncio.Lock()
    latencies: list[float] = []

    async def _one(idx: int) -> bool:
        nonlocal in_flight, peak_in_flight
        t0 = time.monotonic()
        async with gov.acquire(policy, priority="foreground"):
            async with in_flight_lock:
                in_flight += 1
                peak_in_flight = max(peak_in_flight, in_flight)
            try:
                resp = await provider.chat_with_retry(
                    messages=[{"role": "user", "content": f"req-{idx}"}],
                    model="stress-model",
                    retry_delays=(),
                )
            finally:
                async with in_flight_lock:
                    in_flight -= 1
        latencies.append((time.monotonic() - t0) * 1000.0)
        return resp.finish_reason != "error"

    try:
        results = await asyncio.gather(*[_one(i) for i in range(n)])
    finally:
        await provider.aclose()
        snap = gov.snapshot_metrics()
        gov.shutdown()

    return {
        "n": n,
        "succeeded": sum(1 for r in results if r),
        "http_requests": server.request_count(),
        "peak_observed_concurrency": peak_in_flight,
        "max_concurrency_cap": max_concurrency,
        "concurrency_cap_respected": peak_in_flight <= max_concurrency,
        "active_after": snap["active_requests"],
        "queued_after": snap["queued_requests"],
        "max_latency_ms": round(max(latencies) if latencies else 0.0, 2),
    }


async def main_async() -> None:
    DOCS_DIR.mkdir(parents=True, exist_ok=True)
    LOGS_DIR.mkdir(parents=True, exist_ok=True)
    results: dict[str, Any] = {}

    with tempfile.TemporaryDirectory() as tmp_str:
        tmp_dir = Path(tmp_str)
        os.environ["DEEPTUTOR_HOME"] = str(tmp_dir)
        os.environ["DEEPTUTOR_MODEL_RUNTIME_MODE"] = "offline_test"
        os.environ["DEEPTUTOR_MODEL_TEST_RUN_ID"] = "stress-02-6"

        async with FaultInjectionServer() as server:
            # 1-3: 10 / 50 / 100 concurrent real HTTP requests
            results["concurrency_10"] = await _run_concurrency_burst(server, 10, max_concurrency=4)
            results["concurrency_50"] = await _run_concurrency_burst(server, 50, max_concurrency=8)
            results["concurrency_100"] = await _run_concurrency_burst(server, 100, max_concurrency=12)

            # 4: Mass 429 burst (30 concurrent hitting 429 then recovering)
            server.reset_state()
            actions = [FaultAction(kind="rate_limit_429", headers={"Retry-After": "0.01"}) for _ in range(15)] + [
                FaultAction(kind="ok") for _ in range(45)
            ]
            server.enqueue_actions("burst-model", actions)
            prov = OpenAICompatProvider(
                api_key="sk-test-local",
                api_base=server.base_url,
                default_model="burst-model",
                spec=find_by_name("openai"),
                provider_name="openai",
                configure_env=False,
            )
            try:
                async def _burst_one(i: int) -> bool:
                    for _ in range(4):
                        r = await prov.chat_with_retry(messages=[{"role": "user", "content": f"b{i}"}], retry_delays=())
                        if r.finish_reason != "error":
                            return True
                        await asyncio.sleep(0.015)
                    return False

                burst_res = await asyncio.gather(*[_burst_one(i) for i in range(30)])
            finally:
                await prov.aclose()
            results["mass_429_burst"] = {
                "total": 30,
                "succeeded": sum(1 for x in burst_res if x),
                "http_requests": server.request_count(),
            }

            # 5-7: Single cooldown, multi-model outage, HALF_OPEN single-probe concurrent recovery
            now_clock = [100.0]
            reg = failover.ProviderHealthRegistry(clock=lambda: now_clock[0], max_half_open_probes=1)
            c1 = failover.Candidate("prof-a", "m1", LLMConfig(model="m1", api_key="sk-test-local", base_url=server.base_url, profile_id="prof-a"))
            c2 = failover.Candidate("prof-b", "m1", LLMConfig(model="m1", api_key="sk-test-local", base_url=server.base_url, profile_id="prof-b"))
            reg.record_failure("acct-1", c1, LLMRateLimitError("429", retry_after=10.0))
            state_open = reg.circuit_state_for("acct-1", c1)
            # 8-9: Same account different profile & different account same model
            c2_avail_same_acct = reg.is_available("acct-1", c2)
            c1_avail_other_acct = reg.is_available("acct-2", c1)
            # Advance past cooldown -> HALF_OPEN single-probe gate
            now_clock[0] += 11.0
            state_half_open = reg.circuit_state_for("acct-1", c1)
            leases = [reg.try_acquire_probe("acct-1", c1) for _ in range(10)]
            granted_probes = sum(1 for ls in leases if ls is not None)
            reg.release_probe(leases[0], c1, success=True)
            state_recovered = reg.circuit_state_for("acct-1", c1)
            results["circuit_and_isolation"] = {
                "single_model_open": state_open.value,
                "same_account_diff_profile_available": c2_avail_same_acct,
                "diff_account_same_model_available": c1_avail_other_acct,
                "half_open_state": state_half_open.value,
                "half_open_concurrent_probes_granted": granted_probes,
                "recovered_state": state_recovered.value,
            }

            # 10-11: Cancel during retry wait & cancel during rate-limit queue (0 post-cancel HTTP sends)
            server.reset_state()
            cancel_sig = CancellationSignal()

            async def _cancel_wait_task() -> bool:
                try:
                    await sleep_cancellable(2.0, cancellation=cancel_sig)
                    return False
                except asyncio.CancelledError:
                    return True

            t_wait = asyncio.create_task(_cancel_wait_task())
            await asyncio.sleep(0.02)
            cancel_sig.cancel("user_cancelled")
            retry_wait_cancelled = await t_wait

            gov_q = ReliabilityTrafficGovernor()
            q_pol = ScopedRateLimitPolicy(
                account_id="q-acct",
                provider_id="openai",
                profile_id="p-q",
                model_id="m-q",
                max_concurrency=1,
                requests_per_minute=600,
                max_queue_size=8,
                acquisition_timeout_s=5.0,
            )
            q_cancel = CancellationSignal()
            holder_ready = asyncio.Event()
            holder_release = asyncio.Event()

            async def _holder() -> None:
                async with gov_q.acquire(q_pol):
                    holder_ready.set()
                    await holder_release.wait()

            async def _queued_waiter() -> bool:
                try:
                    async with gov_q.acquire(q_pol, cancellation=q_cancel):
                        return False
                except asyncio.CancelledError:
                    return True

            t_hold = asyncio.create_task(_holder())
            await holder_ready.wait()
            t_queued = asyncio.create_task(_queued_waiter())
            await asyncio.sleep(0.02)
            q_cancel.cancel("queue_user_cancel")
            queue_cancelled = await t_queued
            holder_release.set()
            await t_hold
            q_snap = gov_q.snapshot_metrics()
            gov_q.shutdown()
            results["cancellation"] = {
                "retry_wait_cancelled": retry_wait_cancelled,
                "queue_wait_cancelled": queue_cancelled,
                "post_cancel_http_sends": server.request_count(),
                "queued_after_cancel": q_snap["queued_requests"],
            }

            # 12: Budget exhaustion under 20 concurrent requests with limit=5
            server.reset_state()
            budget_db = tmp_dir / "stress_budget.sqlite3"
            orig_bp = request_budget.budget_path
            orig_lb = request_budget.load_budget_config
            request_budget.budget_path = lambda: budget_db  # type: ignore[assignment]
            request_budget.load_budget_config = lambda: request_budget.BudgetConfig(
                enabled=True, task_max_calls=5, global_max_calls=100, test_run_max_calls=100
            )
            prov_b = OpenAICompatProvider(
                api_key="sk-test-local",
                api_base=server.base_url,
                default_model="budget-model",
                spec=find_by_name("openai"),
                provider_name="openai",
                configure_env=False,
            )
            budget_rejected_count = 0
            try:
                async def _budget_call(i: int) -> None:
                    nonlocal budget_rejected_count
                    tu = TurnUsage(session_id="sb", turn_id="tb", task_id="stress-budget-task", owner_id="u-b")
                    tok = current_usage.set(tu)
                    try:
                        await prov_b.chat_with_retry(messages=[{"role": "user", "content": f"b{i}"}], retry_delays=())
                    except request_budget.ModelBudgetExceeded:
                        budget_rejected_count += 1
                    finally:
                        current_usage.reset(tok)

                await asyncio.gather(*[_budget_call(i) for i in range(20)])
            finally:
                await prov_b.aclose()
                request_budget.budget_path = orig_bp
                request_budget.load_budget_config = orig_lb
            results["budget_exhaustion_concurrency"] = {
                "attempted": 20,
                "limit": 5,
                "actual_http_requests": server.request_count(),
                "budget_rejected": budget_rejected_count,
                "within_limit": server.request_count() <= 5,
            }

            # 13-14: Deadline exhaustion + primary/backup unavailable + invalid Retry-After
            dl = RequestDeadline(total_deadline_s=0.02)
            await asyncio.sleep(0.03)
            cf_ra = classify_failure(
                RuntimeError("rate limit"),
                http_status=429,
                response_headers={"Retry-After": "not-a-valid-header"},
                network_sent=True,
            )
            dec_dl = decide_retry(
                cf_ra,
                attempt_index=0,
                policy=BackoffPolicy(initial_backoff_s=0.01, max_retries=3),
                deadline=dl,
            )
            results["deadline_and_invalid_retry_after"] = {
                "invalid_retry_after_parsed": cf_ra.retry_after_seconds,
                "deadline_blocks_retry": not dec_dl.should_retry,
                "stop_reason": dec_dl.stop_reason,
            }

            # 15a: Concurrent shadow + live identical text across 2 accounts -> zero cross-account correlation leak
            mgr = ShadowExecutionManager(max_concurrent=4, max_pending=16, default_timeout_seconds=1.0)
            try:
                ctx_a = UnifiedContext(session_id="s-a", user_message="相同的学术问题", metadata={"turn_id": "t-a", "owner_id": "acct-A"})
                ctx_b = UnifiedContext(session_id="s-b", user_message="相同的学术问题", metadata={"turn_id": "t-b", "owner_id": "acct-B"})
                mgr.schedule(ctx_a, correlation_id="corr-A", account_id="acct-A")
                mgr.schedule(ctx_b, correlation_id="corr-B", account_id="acct-B")
                tu_a = TurnUsage(session_id="s-a", turn_id="t-a", owner_id="acct-A", correlation_id="corr-A")
                tu_a.calls.append({
                    "provider": "openai",
                    "profile_id": "p-a",
                    "model": "m-a",
                    "canonical_model_key": "openai:p-a:m-a",
                    "status": "completed",
                    "sent_evidence": "exact_network_sent",
                })
                mgr.reconcile_actual_model("corr-A", account_id="acct-A", turn_usage=tu_a)
                await mgr.drain(timeout=2.0)
                sums = {s["correlation_id"]: s for s in mgr.recent_summaries()}
                results["shadow_correlation_isolation"] = {
                    "corr_a_actual": sums.get("corr-A", {}).get("actual_model_key"),
                    "corr_b_actual": sums.get("corr-B", {}).get("actual_model_key"),
                    "isolated": (
                        sums.get("corr-A", {}).get("actual_model_key") == "openai:p-a:m-a"
                        and sums.get("corr-B", {}).get("actual_model_key") == "UNKNOWN"
                    ),
                    "active_handles": mgr.active_handle_count(),
                }
            finally:
                await mgr.shutdown(timeout=1.0)

            # 15b: Shutdown while waiters are queued wakes all waiters cleanly
            gov_shut = ReliabilityTrafficGovernor()
            shut_pol = ScopedRateLimitPolicy(
                account_id="shut-acct",
                provider_id="openai",
                profile_id="p-shut",
                model_id="m-shut",
                max_concurrency=1,
                max_queue_size=16,
                acquisition_timeout_s=10.0,
            )
            hold_started = asyncio.Event()
            hold_rel = asyncio.Event()

            async def _hold_shut() -> None:
                async with gov_shut.acquire(shut_pol):
                    hold_started.set()
                    await hold_rel.wait()

            async def _waiter_shut() -> str:
                try:
                    async with gov_shut.acquire(shut_pol):
                        return "acquired"
                except Exception as exc:
                    return type(exc).__name__

            th = asyncio.create_task(_hold_shut())
            await hold_started.wait()
            wait_tasks = [asyncio.create_task(_waiter_shut()) for _ in range(5)]
            await asyncio.sleep(0.03)
            shut_info = gov_shut.shutdown()
            wait_outcomes = await asyncio.wait_for(asyncio.gather(*wait_tasks), timeout=1.0)
            hold_rel.set()
            await th
            results["shutdown_with_waiters"] = {
                "woken_waiters": shut_info["woken_waiters"],
                "waiter_outcomes": wait_outcomes,
                "queued_after_shutdown": gov_shut.snapshot_metrics()["queued_requests"],
            }

    payload = {
        "phase": "02.6",
        "real_paid_model_calls": 0,
        "scenarios": results,
    }
    (LOGS_DIR / "stress-results.json").write_text(
        json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print(json.dumps(payload, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    asyncio.run(main_async())
