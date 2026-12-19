"""Phase 02.6 tests: process-local traffic governor & 3-state circuit breaker (Tasks 02.6.4 & 02.6.6)."""

from __future__ import annotations

import asyncio

import pytest

from deeptutor.services.llm.config import LLMConfig
from deeptutor.services.llm.exceptions import (
    LLMAuthenticationError,
    LLMConfigError,
    LLMProviderTransportError,
    RateLimitQueueFullError,
    TaskDeadlineExceeded,
)
from deeptutor.services.llm.failover import Candidate, ProviderHealthRegistry
from deeptutor.services.llm.reliability.circuit_breaker import (
    CircuitState,
    config_isolation_fingerprint,
)
from deeptutor.services.llm.reliability.rate_limiter import (
    CAP_SOURCE_LOCAL,
    LIMIT_SCOPE,
    ReliabilityTrafficGovernor,
    ScopedRateLimitPolicy,
    VENDOR_QUOTA_UNKNOWN,
)
from deeptutor.services.llm.reliability.retry_policy import CancellationSignal, RequestDeadline


@pytest.mark.asyncio
async def test_governor_scopes_priority_bounded_queue_and_cancel_in_queue() -> None:
    assert LIMIT_SCOPE == "process_local"
    assert CAP_SOURCE_LOCAL == "local_protection_cap"
    assert VENDOR_QUOTA_UNKNOWN == "UNKNOWN"

    gov = ReliabilityTrafficGovernor()
    policy = ScopedRateLimitPolicy(
        account_id="stu_1",
        provider_id="dashscope",
        profile_id="prof_main",
        model_id="qwen-plus",
        max_concurrency=2,
        requests_per_minute=600.0,
        max_queue_size=2,
        acquisition_timeout_s=2.0,
        foreground_reserve=1,
    )
    assert policy.vendor_rpm_quota == "UNKNOWN"
    assert policy.vendor_tpm_quota == "UNKNOWN"

    order: list[str] = []
    # Background holds 1 slot (leaving 1 slot reserved for foreground); foreground takes 2nd slot.
    async with gov.acquire(policy, priority="background"):
        async with gov.acquire(policy, priority="foreground"):
            # Now 2 queued: 1 bg + 1 fg -> queue is at capacity (2)
            bg_waiter = asyncio.create_task(
                _grab(gov, policy, "background", order, "bg_wait")
            )
            fg_waiter = asyncio.create_task(
                _grab(gov, policy, "foreground", order, "fg_wait")
            )
            await asyncio.sleep(0.03)

            # Queue size is 2 (full) -> 3rd waiter must be immediately rejected!
            with pytest.raises(RateLimitQueueFullError):
                async with gov.acquire(policy, priority="background"):
                    pass

            # Cancel while queued -> must NEVER execute after slot frees
            cancel_sig = CancellationSignal()
            policy_bigger_q = ScopedRateLimitPolicy(
                account_id="stu_cancel",
                provider_id="dashscope",
                profile_id="prof_main",
                model_id="qwen-plus",
                max_concurrency=1,
                max_queue_size=4,
            )
            entered_after_cancel = False
            async with gov.acquire(policy_bigger_q, priority="foreground"):
                t_cancel = asyncio.create_task(
                    _grab_with_cancel(gov, policy_bigger_q, cancel_sig)
                )
                await asyncio.sleep(0.02)
                cancel_sig.cancel("user_cancelled")
                entered_after_cancel = await t_cancel
            assert entered_after_cancel is False

        # After foreground releases its slot, both queued waiters complete (fg first)
    await asyncio.wait_for(asyncio.gather(fg_waiter, bg_waiter), timeout=2.0)

    assert order[0] == "fg_wait"
    # Multi-account / multi-profile isolation: same model on stu_2 is unaffected
    other_policy = ScopedRateLimitPolicy(
        account_id="stu_2",
        provider_id="dashscope",
        profile_id="prof_main",
        model_id="qwen-plus",
        max_concurrency=1,
    )
    async with gov.acquire(other_policy, priority="foreground") as lease:
        assert lease.limit_scope == "process_local"
        assert lease.cap_source == "local_protection_cap"

    gov.shutdown()


async def _grab(
    gov: ReliabilityTrafficGovernor,
    policy: ScopedRateLimitPolicy,
    priority: str,
    order: list[str],
    tag: str,
) -> None:
    async with gov.acquire(policy, priority=priority):  # type: ignore[arg-type]
        order.append(tag)
        await asyncio.sleep(0.01)


async def _grab_with_cancel(
    gov: ReliabilityTrafficGovernor,
    policy: ScopedRateLimitPolicy,
    cancel: CancellationSignal,
) -> bool:
    try:
        async with gov.acquire(policy, cancellation=cancel):
            return True
    except asyncio.CancelledError:
        return False


def test_circuit_breaker_three_states_probe_gate_config_isolation_and_lru() -> None:
    now = [1000.0]
    reg = ProviderHealthRegistry(
        clock=lambda: now[0],
        failure_threshold=2,
        max_entries=16,
    )
    cand_a = Candidate(
        "prof-a",
        "shared-model",
        LLMConfig(model="shared-model", api_key="sk-test-a", base_url="http://127.0.0.1:9001/v1"),
    )
    cand_b = Candidate(
        "prof-b",
        "shared-model",
        LLMConfig(model="shared-model", api_key="sk-test-b", base_url="http://127.0.0.1:9001/v1"),
    )

    assert reg.circuit_state_for("u1", cand_a) is CircuitState.CLOSED
    # User cancel / deadline MUST NOT count as provider failure!
    assert reg.record_failure("u1", cand_a, asyncio.CancelledError()) == "other"
    assert reg.record_failure("u1", cand_a, TaskDeadlineExceeded("expired")) == "other"
    assert reg.circuit_state_for("u1", cand_a) is CircuitState.CLOSED

    # 2 transient errors open circuit for cand_a, leaving cand_b CLOSED
    assert reg.record_failure("u1", cand_a, LLMProviderTransportError("503 down")) == "transport"
    assert reg.record_failure("u1", cand_a, LLMProviderTransportError("503 down")) == "transport"
    assert reg.circuit_state_for("u1", cand_a) is CircuitState.OPEN
    assert reg.is_available("u1", cand_a) is False
    assert reg.is_available("u1", cand_b) is True

    # Cooldown elapses -> transitions to HALF_OPEN with single-probe concurrency gate
    now[0] += 600.0
    assert reg.circuit_state_for("u1", cand_a) is CircuitState.HALF_OPEN
    lease1 = reg.try_acquire_probe("u1", cand_a)
    lease2 = reg.try_acquire_probe("u1", cand_a)
    assert lease1 is not None and lease1.is_half_open_probe is True
    assert lease2 is None  # Second concurrent caller blocked while probe in flight

    # Probe fails -> re-opens circuit
    reg.release_probe(lease1, cand_a, success=False, exc=LLMProviderTransportError("503 again"))
    assert reg.circuit_state_for("u1", cand_a) is CircuitState.OPEN

    # Second cooldown elapses (escalated tier is up to 900s) -> probe succeeds -> CLOSED
    now[0] += 1000.0
    lease3 = reg.try_acquire_probe("u1", cand_a)
    assert lease3 is not None
    reg.release_probe(lease3, cand_a, success=True)
    assert reg.circuit_state_for("u1", cand_a) is CircuitState.CLOSED

    # Permanent 401/403 disables immediately, distinct from transient blip
    assert reg.record_failure("u1", cand_a, LLMAuthenticationError("401 bad key")) == "auth"
    assert reg.circuit_state_for("u1", cand_a) is CircuitState.DISABLED

    # Rotating API key or URL produces a fresh fingerprint -> isolated CLOSED state
    cand_a_rotated = Candidate(
        "prof-a",
        "shared-model",
        LLMConfig(model="shared-model", api_key="sk-test-rotated", base_url="http://127.0.0.1:9001/v1"),
    )
    assert config_isolation_fingerprint(cand_a.config) != config_isolation_fingerprint(cand_a_rotated.config)
    assert reg.circuit_state_for("u1", cand_a_rotated) is CircuitState.CLOSED

    # Bounded LRU eviction (max_entries=16)
    for idx in range(20):
        c_extra = Candidate(f"prof-ex-{idx}", f"m-ex-{idx}", LLMConfig(model=f"m-ex-{idx}", api_key=f"sk-test-{idx}"))
        reg.record_failure("u1", c_extra, LLMConfigError("bad cfg"))
    assert len(reg._health) <= 16
