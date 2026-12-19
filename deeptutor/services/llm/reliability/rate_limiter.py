"""Process-local multi-scope rate limiting and bounded concurrency governor (Task 02.6.4).

Explicit scope semantics:
* ``LIMIT_SCOPE = "process_local"`` — coordinates concurrency and request/token
  pacing within the current Python process only. Does NOT claim distributed
  cross-process or cluster-wide global rate limiting.
* Unknown upstream vendor quotas remain ``"UNKNOWN"``; configured limits are
  explicitly marked ``"local_protection_cap"``.
"""

from __future__ import annotations

import asyncio
from collections import OrderedDict, deque
from collections.abc import Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
import threading
import time
from typing import Any, AsyncIterator, Literal
import uuid

from deeptutor.services.llm.exceptions import RateLimitQueueFullError, TaskDeadlineExceeded

from .retry_policy import CancellationSignal, RequestDeadline

LIMIT_SCOPE = "process_local"
CAP_SOURCE_LOCAL = "local_protection_cap"
VENDOR_QUOTA_UNKNOWN = "UNKNOWN"

TaskPriority = Literal["foreground", "background"]


@dataclass(frozen=True, slots=True)
class ScopedRateLimitPolicy:
    """Process-local protection bounds for a provider/profile/model/account scope."""

    account_id: str = ""
    provider_id: str = ""
    profile_id: str = ""
    model_id: str = ""
    max_concurrency: int = 20
    requests_per_minute: float | None = 600.0
    tokens_per_minute: float | None = None
    tpm_evidence_verified: bool = False
    max_queue_size: int = 32
    acquisition_timeout_s: float = 10.0
    foreground_reserve: int = 1
    cap_source: str = CAP_SOURCE_LOCAL
    vendor_rpm_quota: int | str = VENDOR_QUOTA_UNKNOWN
    vendor_tpm_quota: int | str = VENDOR_QUOTA_UNKNOWN

    @property
    def scope_key(self) -> tuple[str, str, str, str]:
        return (
            self.account_id.strip(),
            self.provider_id.strip().lower(),
            self.profile_id.strip(),
            self.model_id.strip(),
        )


@dataclass
class _Waiter:
    waiter_id: str
    priority: TaskPriority
    estimated_tokens: int
    loop: asyncio.AbstractEventLoop
    future: asyncio.Future[bool]
    enqueued_at: float
    cancelled: bool = False


@dataclass
class _ScopeBucket:
    policy: ScopedRateLimitPolicy
    active: int = 0
    fg_active: int = 0
    bg_active: int = 0
    peak_concurrency: int = 0
    rpm_tokens: float = 0.0
    tpm_tokens: float = 0.0
    last_refill: float = 0.0
    fg_waiters: deque[_Waiter] = field(default_factory=deque)
    bg_waiters: deque[_Waiter] = field(default_factory=deque)
    last_used_at: float = 0.0

    def total_queued(self) -> int:
        return len(self.fg_waiters) + len(self.bg_waiters)


@dataclass(frozen=True, slots=True)
class RateLimitLease:
    scope_key: tuple[str, str, str, str]
    priority: TaskPriority
    queue_wait_s: float
    cap_source: str
    limit_scope: str = LIMIT_SCOPE


class ReliabilityTrafficGovernor:
    """Thread-safe, bounded process-local rate & concurrency governor.

    * Metering units: ``requests`` (token bucket refills at ``RPM / 60`` req/s,
      burst capped at ``RPM``) and optional ``tokens`` (only when
      ``tpm_evidence_verified=True`` and ``tokens_per_minute > 0``).
    * Concurrency atomicity: guarded by a single ``threading.Lock`` so cross-loop
      or multi-coroutine callers never observe torn state or deadlock.
    * Queue bounding: rejects immediately with :class:`RateLimitQueueFullError`
      when ``fg_waiters + bg_waiters >= max_queue_size``.
    * Priority: ``foreground`` reserves ``foreground_reserve`` slots from
      ``background`` tasks and wakes before ``background`` waiters.
    """

    def __init__(
        self,
        *,
        max_scopes: int = 512,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._max_scopes = max(16, int(max_scopes))
        self._clock = clock
        self._lock = threading.Lock()
        self._scopes: OrderedDict[tuple[str, str, str, str], _ScopeBucket] = OrderedDict()
        self._closed = False
        self._metrics: dict[str, int | float] = {
            "total_acquired": 0,
            "total_rejected_queue_full": 0,
            "total_rejected_timeout": 0,
            "total_cancelled_wait": 0,
            "total_rejected_closed": 0,
            "peak_concurrency_global": 0,
            "total_queue_wait_ms": 0.0,
        }

    def _refill_locked(self, bucket: _ScopeBucket, now: float) -> None:
        elapsed = max(0.0, now - bucket.last_refill)
        bucket.last_refill = now
        rpm = bucket.policy.requests_per_minute
        if rpm is not None and rpm > 0:
            fill_rate = float(rpm) / 60.0
            bucket.rpm_tokens = min(float(rpm), bucket.rpm_tokens + elapsed * fill_rate)
        tpm = bucket.policy.tokens_per_minute
        if bucket.policy.tpm_evidence_verified and tpm is not None and tpm > 0:
            t_fill = float(tpm) / 60.0
            bucket.tpm_tokens = min(float(tpm), bucket.tpm_tokens + elapsed * t_fill)

    def _get_or_create_bucket_locked(self, policy: ScopedRateLimitPolicy, now: float) -> _ScopeBucket:
        key = policy.scope_key
        bucket = self._scopes.get(key)
        if bucket is not None:
            self._scopes.move_to_end(key)
            bucket.policy = policy
            bucket.last_used_at = now
            return bucket

        # Evict oldest idle scope if over capacity (never evict scopes with active/queued work)
        while len(self._scopes) >= self._max_scopes:
            evict_key = None
            for k, b in self._scopes.items():
                if b.active == 0 and b.total_queued() == 0:
                    evict_key = k
                    break
            if evict_key is None:
                break
            self._scopes.pop(evict_key, None)

        bucket = _ScopeBucket(
            policy=policy,
            rpm_tokens=float(policy.requests_per_minute or 0.0),
            tpm_tokens=float(policy.tokens_per_minute or 0.0) if policy.tpm_evidence_verified else 0.0,
            last_refill=now,
            last_used_at=now,
        )
        self._scopes[key] = bucket
        return bucket

    def _can_admit_locked(
        self,
        bucket: _ScopeBucket,
        *,
        priority: TaskPriority,
        estimated_tokens: int,
        now: float,
    ) -> tuple[bool, float]:
        self._refill_locked(bucket, now)
        policy = bucket.policy
        max_conc = max(1, int(policy.max_concurrency))
        reserve = max(0, min(max_conc - 1, int(policy.foreground_reserve)))
        allowed_conc = max_conc if priority == "foreground" else max(1, max_conc - reserve)
        if bucket.active >= allowed_conc:
            return False, 0.05

        wait_hint = 0.0
        rpm = policy.requests_per_minute
        if rpm is not None and rpm > 0 and bucket.rpm_tokens < 1.0:
            wait_hint = max(wait_hint, (1.0 - bucket.rpm_tokens) / (float(rpm) / 60.0))

        tpm = policy.tokens_per_minute
        if policy.tpm_evidence_verified and tpm is not None and tpm > 0 and estimated_tokens > 0:
            need = min(float(estimated_tokens), float(tpm))
            if bucket.tpm_tokens < need:
                wait_hint = max(wait_hint, (need - bucket.tpm_tokens) / (float(tpm) / 60.0))

        if wait_hint > 0.0:
            return False, max(0.005, wait_hint)
        return True, 0.0

    def _consume_slot_locked(
        self,
        bucket: _ScopeBucket,
        *,
        priority: TaskPriority,
        estimated_tokens: int,
    ) -> None:
        policy = bucket.policy
        bucket.active += 1
        if priority == "foreground":
            bucket.fg_active += 1
        else:
            bucket.bg_active += 1
        bucket.peak_concurrency = max(bucket.peak_concurrency, bucket.active)
        global_active = sum(b.active for b in self._scopes.values())
        self._metrics["peak_concurrency_global"] = max(
            int(self._metrics["peak_concurrency_global"]),
            global_active,
        )
        if policy.requests_per_minute is not None and policy.requests_per_minute > 0:
            bucket.rpm_tokens = max(0.0, bucket.rpm_tokens - 1.0)
        if (
            policy.tpm_evidence_verified
            and policy.tokens_per_minute is not None
            and policy.tokens_per_minute > 0
            and estimated_tokens > 0
        ):
            need = min(float(estimated_tokens), float(policy.tokens_per_minute))
            bucket.tpm_tokens = max(0.0, bucket.tpm_tokens - need)
        self._metrics["total_acquired"] = int(self._metrics["total_acquired"]) + 1

    def _wake_next_waiters_locked(self, bucket: _ScopeBucket, now: float) -> None:
        # Wake foreground waiters first, then background waiters if capacity/tokens allow
        for queue in (bucket.fg_waiters, bucket.bg_waiters):
            while queue:
                waiter = queue[0]
                if waiter.cancelled or waiter.future.done():
                    queue.popleft()
                    continue
                ok, _ = self._can_admit_locked(
                    bucket,
                    priority=waiter.priority,
                    estimated_tokens=waiter.estimated_tokens,
                    now=now,
                )
                if not ok:
                    break
                queue.popleft()
                self._consume_slot_locked(
                    bucket,
                    priority=waiter.priority,
                    estimated_tokens=waiter.estimated_tokens,
                )
                self._resolve_waiter(waiter, True)

    @staticmethod
    def _resolve_waiter(waiter: _Waiter, value: bool) -> None:
        def _set() -> None:
            if not waiter.future.done():
                waiter.future.set_result(value)

        if waiter.loop.is_closed():
            return
        try:
            running = asyncio.get_running_loop()
        except RuntimeError:
            running = None
        if running is waiter.loop:
            _set()
        else:
            try:
                waiter.loop.call_soon_threadsafe(_set)
            except RuntimeError:
                pass

    def _remove_waiter_locked(self, bucket: _ScopeBucket, waiter: _Waiter) -> None:
        waiter.cancelled = True
        queue = bucket.fg_waiters if waiter.priority == "foreground" else bucket.bg_waiters
        try:
            queue.remove(waiter)
        except ValueError:
            pass

    @asynccontextmanager
    async def acquire(
        self,
        policy: ScopedRateLimitPolicy,
        *,
        priority: TaskPriority = "foreground",
        estimated_tokens: int = 0,
        deadline: RequestDeadline | None = None,
        cancellation: CancellationSignal | None = None,
    ) -> AsyncIterator[RateLimitLease]:
        """Acquire a process-local rate & concurrency slot, releasing on exit."""
        if cancellation is not None:
            cancellation.check_or_raise()
        if deadline is not None:
            deadline.check_or_raise(provider=policy.provider_id or None)

        loop = asyncio.get_running_loop()
        start = self._clock()
        timeout_s = max(0.01, float(policy.acquisition_timeout_s))
        if deadline is not None:
            rem = deadline.remaining_s()
            if rem is not None:
                if rem <= 0.0:
                    raise TaskDeadlineExceeded(
                        "Task deadline expired before rate-limit acquisition.",
                        provider=policy.provider_id or None,
                    )
                timeout_s = min(timeout_s, rem)

        acquired_fast = False
        waiter: _Waiter | None = None
        scope_key = policy.scope_key
        with self._lock:
            if self._closed:
                self._metrics["total_rejected_closed"] = int(self._metrics["total_rejected_closed"]) + 1
                raise RuntimeError("Traffic governor is closed.")
            bucket = self._get_or_create_bucket_locked(policy, start)
            ok, wait_hint = self._can_admit_locked(
                bucket,
                priority=priority,
                estimated_tokens=estimated_tokens,
                now=start,
            )
            if ok and (priority == "foreground" or not bucket.fg_waiters):
                self._consume_slot_locked(
                    bucket, priority=priority, estimated_tokens=estimated_tokens
                )
                acquired_fast = True
            else:
                if bucket.total_queued() >= max(0, int(policy.max_queue_size)):
                    self._metrics["total_rejected_queue_full"] = (
                        int(self._metrics["total_rejected_queue_full"]) + 1
                    )
                    raise RateLimitQueueFullError(
                        f"Local rate-limit queue is full ({bucket.total_queued()}/{policy.max_queue_size}) "
                        f"for scope {scope_key}.",
                        scope=":".join(scope_key),
                        queue_size=bucket.total_queued(),
                        provider=policy.provider_id or None,
                    )
                waiter = _Waiter(
                    waiter_id=uuid.uuid4().hex,
                    priority=priority,
                    estimated_tokens=estimated_tokens,
                    loop=loop,
                    future=loop.create_future(),
                    enqueued_at=start,
                )
                if priority == "foreground":
                    bucket.fg_waiters.append(waiter)
                else:
                    bucket.bg_waiters.append(waiter)

        if acquired_fast:
            try:
                yield RateLimitLease(
                    scope_key=scope_key,
                    priority=priority,
                    queue_wait_s=0.0,
                    cap_source=policy.cap_source,
                )
            finally:
                self._release(scope_key, priority=priority)
            return

        assert waiter is not None
        acquired = False
        try:
            deadline_at = start + timeout_s
            while not waiter.future.done():
                if cancellation is not None and cancellation.is_cancelled:
                    raise asyncio.CancelledError(cancellation.reason)
                if deadline is not None and deadline.is_expired():
                    raise TaskDeadlineExceeded(
                        "Task deadline expired while waiting in rate-limit queue.",
                        provider=policy.provider_id or None,
                    )
                now = self._clock()
                rem_wait = deadline_at - now
                if rem_wait <= 0.0:
                    raise TimeoutError(
                        f"Rate-limit acquisition timed out after {timeout_s:.2f}s for {scope_key}."
                    )
                # Poll token-bucket refill periodically in bounded steps so RPM/TPM waits wake on time
                with self._lock:
                    bucket = self._scopes.get(scope_key)
                    if bucket is not None and not waiter.cancelled and not waiter.future.done():
                        queue = bucket.fg_waiters if priority == "foreground" else bucket.bg_waiters
                        if queue and queue[0] is waiter:
                            ok, hint = self._can_admit_locked(
                                bucket,
                                priority=priority,
                                estimated_tokens=estimated_tokens,
                                now=now,
                            )
                            if ok:
                                queue.popleft()
                                self._consume_slot_locked(
                                    bucket,
                                    priority=priority,
                                    estimated_tokens=estimated_tokens,
                                )
                                if not waiter.future.done():
                                    waiter.future.set_result(True)
                                break
                            step = min(rem_wait, max(0.01, min(hint, 0.05)))
                        else:
                            step = min(rem_wait, 0.05)
                    else:
                        step = min(rem_wait, 0.05)

                done, _ = await asyncio.wait({waiter.future}, timeout=step)
                if done:
                    break

            if waiter.future.done() and waiter.future.result() is True:
                # Re-check cancellation/deadline right after wakeup BEFORE sending!
                if cancellation is not None and cancellation.is_cancelled:
                    self._release(scope_key, priority=priority)
                    raise asyncio.CancelledError(cancellation.reason)
                if deadline is not None and deadline.is_expired():
                    self._release(scope_key, priority=priority)
                    raise TaskDeadlineExceeded(
                        "Task deadline expired right after rate-limit slot grant.",
                        provider=policy.provider_id or None,
                    )
                acquired = True
            else:
                raise RuntimeError("Rate-limit waiter aborted during shutdown.")
        except asyncio.CancelledError:
            with self._lock:
                self._metrics["total_cancelled_wait"] = int(self._metrics["total_cancelled_wait"]) + 1
                bucket = self._scopes.get(scope_key)
                if bucket is not None:
                    self._remove_waiter_locked(bucket, waiter)
            raise
        except (TimeoutError, TaskDeadlineExceeded):
            with self._lock:
                self._metrics["total_rejected_timeout"] = int(self._metrics["total_rejected_timeout"]) + 1
                bucket = self._scopes.get(scope_key)
                if bucket is not None:
                    self._remove_waiter_locked(bucket, waiter)
            raise
        except Exception:
            with self._lock:
                bucket = self._scopes.get(scope_key)
                if bucket is not None:
                    self._remove_waiter_locked(bucket, waiter)
            raise

        queue_wait_s = max(0.0, self._clock() - start)
        with self._lock:
            self._metrics["total_queue_wait_ms"] = (
                float(self._metrics["total_queue_wait_ms"]) + queue_wait_s * 1000.0
            )
        try:
            yield RateLimitLease(
                scope_key=scope_key,
                priority=priority,
                queue_wait_s=queue_wait_s,
                cap_source=policy.cap_source,
            )
        finally:
            if acquired:
                self._release(scope_key, priority=priority)

    def _release(self, scope_key: tuple[str, str, str, str], *, priority: TaskPriority) -> None:
        now = self._clock()
        with self._lock:
            bucket = self._scopes.get(scope_key)
            if bucket is None:
                return
            if bucket.active > 0:
                bucket.active -= 1
            if priority == "foreground" and bucket.fg_active > 0:
                bucket.fg_active -= 1
            elif priority == "background" and bucket.bg_active > 0:
                bucket.bg_active -= 1
            bucket.last_used_at = now
            self._wake_next_waiters_locked(bucket, now)

    def shutdown(self) -> dict[str, int]:
        """Cancel and wake all queued waiters without waiting for stalled holders."""
        woken = 0
        with self._lock:
            self._closed = True
            for bucket in self._scopes.values():
                for queue in (bucket.fg_waiters, bucket.bg_waiters):
                    while queue:
                        waiter = queue.popleft()
                        waiter.cancelled = True
                        self._resolve_waiter(waiter, False)
                        woken += 1
        return {"woken_waiters": woken}

    def snapshot_metrics(self) -> dict[str, Any]:
        with self._lock:
            active_total = sum(b.active for b in self._scopes.values())
            queued_total = sum(b.total_queued() for b in self._scopes.values())
            return {
                "limit_scope": LIMIT_SCOPE,
                "closed": self._closed,
                "scope_count": len(self._scopes),
                "max_scopes": self._max_scopes,
                "active_requests": active_total,
                "queued_requests": queued_total,
                **self._metrics,
            }


_GOVERNOR_LOCK = threading.Lock()
_TRAFFIC_GOVERNOR: ReliabilityTrafficGovernor | None = None


def get_traffic_governor() -> ReliabilityTrafficGovernor:
    global _TRAFFIC_GOVERNOR
    with _GOVERNOR_LOCK:
        if _TRAFFIC_GOVERNOR is None:
            _TRAFFIC_GOVERNOR = ReliabilityTrafficGovernor()
        return _TRAFFIC_GOVERNOR


def shutdown_traffic_governor() -> dict[str, int]:
    with _GOVERNOR_LOCK:
        if _TRAFFIC_GOVERNOR is None:
            return {"woken_waiters": 0}
        return _TRAFFIC_GOVERNOR.shutdown()


def reinitialize_traffic_governor() -> ReliabilityTrafficGovernor:
    global _TRAFFIC_GOVERNOR
    with _GOVERNOR_LOCK:
        if _TRAFFIC_GOVERNOR is not None:
            _TRAFFIC_GOVERNOR.shutdown()
        _TRAFFIC_GOVERNOR = ReliabilityTrafficGovernor()
        return _TRAFFIC_GOVERNOR


__all__ = [
    "CAP_SOURCE_LOCAL",
    "LIMIT_SCOPE",
    "RateLimitLease",
    "ReliabilityTrafficGovernor",
    "ScopedRateLimitPolicy",
    "TaskPriority",
    "VENDOR_QUOTA_UNKNOWN",
    "get_traffic_governor",
    "reinitialize_traffic_governor",
    "shutdown_traffic_governor",
]
