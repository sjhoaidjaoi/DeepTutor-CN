"""Unified bounded retry, exponential full-jitter backoff, deadline & ownership governance (Tasks 02.6.3 & 02.6.5)."""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
import math
import random
import time
from typing import Any

from deeptutor.services.llm.exceptions import TaskDeadlineExceeded

from .error_classifier import ClassifiedFailure

_current_retry_owner: ContextVar[str | None] = ContextVar(
    "deeptutor_retry_owner", default=None
)


def current_retry_owner() -> str | None:
    """Return the active single-layer retry owner, or ``None`` if unassigned."""
    return _current_retry_owner.get()


@contextmanager
def retry_owner_scope(owner: str) -> Iterator[str]:
    """Claim single-layer retry ownership for a call stack.

    If an outer layer already owns retries, inner layers preserve the outer
    owner name and MUST NOT multiply retries on top of it.
    """
    existing = _current_retry_owner.get()
    if existing is not None:
        yield existing
        return
    token = _current_retry_owner.set(owner)
    try:
        yield owner
    finally:
        _current_retry_owner.reset(token)


@dataclass(frozen=True, slots=True)
class BackoffPolicy:
    """Bounded exponential backoff with full jitter and Retry-After respect."""

    initial_backoff_s: float = 0.5
    max_backoff_s: float = 30.0
    max_retries: int = 3
    jitter_seed: int | None = None

    def make_rng(self) -> random.Random:
        return random.Random(self.jitter_seed) if self.jitter_seed is not None else random.Random()

    def delay_cap(self, attempt_index: int) -> float:
        """Compute ``min(max_backoff, initial_backoff * 2^k)``."""
        k = max(0, int(attempt_index))
        base = max(0.0, float(self.initial_backoff_s))
        cap = max(base, float(self.max_backoff_s))
        return min(cap, base * (2**k))

    def compute_delay(
        self,
        attempt_index: int,
        *,
        retry_after_s: float | None = None,
        rng: random.Random | None = None,
    ) -> tuple[float, str]:
        """Return ``(delay_seconds, source)`` where ``source`` is ``'retry_after'`` or ``'full_jitter'``."""
        if (
            retry_after_s is not None
            and not isinstance(retry_after_s, bool)
            and math.isfinite(float(retry_after_s))
            and float(retry_after_s) >= 0.0
        ):
            # Never send earlier than the provider-requested Retry-After window.
            return float(retry_after_s), "retry_after"
        generator = rng or self.make_rng()
        cap = self.delay_cap(attempt_index)
        if cap <= 0.0:
            return 0.0, "full_jitter"
        return float(generator.uniform(0.0, cap)), "full_jitter"


@dataclass
class RequestDeadline:
    """Monotonic-clock task & transport deadline tracker."""

    total_deadline_s: float | None = None
    connect_timeout_s: float = 10.0
    read_timeout_s: float = 90.0
    first_token_timeout_s: float = 90.0
    clock: Callable[[], float] = time.monotonic
    started_at: float = field(default=0.0)

    def __post_init__(self) -> None:
        if self.started_at <= 0.0:
            self.started_at = self.clock()

    def elapsed_s(self) -> float:
        return max(0.0, self.clock() - self.started_at)

    def remaining_s(self) -> float | None:
        if self.total_deadline_s is None:
            return None
        return float(self.total_deadline_s) - self.elapsed_s()

    def is_expired(self) -> bool:
        rem = self.remaining_s()
        return rem is not None and rem <= 0.0

    def can_wait(self, delay_s: float, *, min_send_margin_s: float = 0.01) -> bool:
        """Whether waiting ``delay_s`` still leaves time for at least one send."""
        rem = self.remaining_s()
        if rem is None:
            return True
        if rem <= 0.0:
            return False
        return (delay_s + min_send_margin_s) < rem

    def check_or_raise(self, *, provider: str | None = None) -> None:
        if self.is_expired():
            raise TaskDeadlineExceeded(
                f"Task deadline ({self.total_deadline_s}s) exceeded after {self.elapsed_s():.2f}s.",
                elapsed_seconds=round(self.elapsed_s(), 4),
                deadline_seconds=self.total_deadline_s,
                provider=provider,
            )

    def effective_connect_timeout(self) -> float:
        rem = self.remaining_s()
        if rem is None:
            return max(0.01, float(self.connect_timeout_s))
        return max(0.01, min(float(self.connect_timeout_s), rem))

    def effective_read_timeout(self) -> float:
        rem = self.remaining_s()
        if rem is None:
            return max(0.01, float(self.read_timeout_s))
        return max(0.01, min(float(self.read_timeout_s), rem))

    def effective_first_token_timeout(self) -> float:
        rem = self.remaining_s()
        if rem is None:
            return max(0.01, float(self.first_token_timeout_s))
        return max(0.01, min(float(self.first_token_timeout_s), rem))


class CancellationSignal:
    """Thread- and async-safe cooperative cancellation token."""

    def __init__(self, *, external_check: Callable[[], bool] | None = None) -> None:
        self._cancelled = False
        self._reason: str = ""
        self._event: asyncio.Event | None = None
        self._loop: asyncio.AbstractEventLoop | None = None
        self._external_check = external_check

    @property
    def is_cancelled(self) -> bool:
        if self._cancelled:
            return True
        if self._external_check is not None:
            try:
                if self._external_check():
                    self._cancelled = True
                    return True
            except Exception:
                pass
        return False

    @property
    def reason(self) -> str:
        return self._reason or "user_cancelled"

    def cancel(self, reason: str = "user_cancelled") -> None:
        self._cancelled = True
        self._reason = reason
        ev = self._event
        loop = self._loop
        if ev is not None:
            if loop is not None and loop.is_running():
                try:
                    running = asyncio.get_running_loop()
                except RuntimeError:
                    running = None
                if running is loop:
                    ev.set()
                else:
                    loop.call_soon_threadsafe(ev.set)
            else:
                ev.set()

    def check_or_raise(self) -> None:
        if self.is_cancelled:
            raise asyncio.CancelledError(self.reason)

    async def sleep(
        self,
        delay_s: float,
        *,
        deadline: RequestDeadline | None = None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        """Wait ``delay_s`` non-blockingly, aborting immediately on cancel or deadline."""
        self.check_or_raise()
        if deadline is not None:
            deadline.check_or_raise()
        if delay_s <= 0.0:
            return

        loop = asyncio.get_running_loop()
        if self._event is None or self._loop is not loop:
            self._loop = loop
            self._event = asyncio.Event()
            if self.is_cancelled:
                self._event.set()

        wait_s = float(delay_s)
        if deadline is not None:
            rem = deadline.remaining_s()
            if rem is not None:
                if wait_s >= rem:
                    raise TaskDeadlineExceeded(
                        "Retry wait exceeds remaining task deadline.",
                        elapsed_seconds=round(deadline.elapsed_s(), 4),
                        deadline_seconds=deadline.total_deadline_s,
                    )
                wait_s = min(wait_s, rem)

        if self._external_check is not None:
            # Poll cooperative external cancellation token in small slices without blocking loop
            target = clock() + wait_s
            while True:
                self.check_or_raise()
                if deadline is not None:
                    deadline.check_or_raise()
                left = target - clock()
                if left <= 0.0:
                    return
                step = min(left, 0.05)
                try:
                    await asyncio.wait_for(self._event.wait(), timeout=step)
                    raise asyncio.CancelledError(self.reason)
                except asyncio.TimeoutError:
                    continue
        else:
            try:
                await asyncio.wait_for(self._event.wait(), timeout=wait_s)
                raise asyncio.CancelledError(self.reason)
            except asyncio.TimeoutError:
                self.check_or_raise()
                if deadline is not None:
                    deadline.check_or_raise()


async def sleep_cancellable(
    delay_s: float,
    *,
    cancellation: CancellationSignal | None = None,
    deadline: RequestDeadline | None = None,
    clock: Callable[[], float] = time.monotonic,
) -> None:
    """Sleep for ``delay_s`` while respecting cancellation and task deadline."""
    if cancellation is not None:
        await cancellation.sleep(delay_s, deadline=deadline, clock=clock)
        return
    if deadline is not None:
        deadline.check_or_raise()
        if not deadline.can_wait(delay_s):
            raise TaskDeadlineExceeded(
                "Retry wait exceeds remaining task deadline.",
                elapsed_seconds=round(deadline.elapsed_s(), 4),
                deadline_seconds=deadline.total_deadline_s,
            )
    if delay_s > 0.0:
        await asyncio.sleep(delay_s)


@dataclass(frozen=True, slots=True)
class RetryDecision:
    should_retry: bool
    delay_s: float
    delay_source: str
    stop_reason: str = ""


def decide_retry(
    classified: ClassifiedFailure,
    *,
    attempt_index: int,
    policy: BackoffPolicy,
    deadline: RequestDeadline | None = None,
    cancellation: CancellationSignal | None = None,
    rng: random.Random | None = None,
) -> RetryDecision:
    """Centralized retry decision honoring classification, max retries, cancel, and deadline."""
    if cancellation is not None and cancellation.is_cancelled:
        return RetryDecision(False, 0.0, "none", "user_cancelled")
    if deadline is not None and deadline.is_expired():
        return RetryDecision(False, 0.0, "none", "deadline_exceeded")
    if not classified.retryable:
        return RetryDecision(False, 0.0, "none", f"non_retryable:{classified.category.value}")
    if attempt_index >= max(0, int(policy.max_retries)):
        return RetryDecision(False, 0.0, "none", "max_retries_exhausted")

    delay_s, source = policy.compute_delay(
        attempt_index,
        retry_after_s=classified.retry_after_seconds,
        rng=rng,
    )
    if deadline is not None and not deadline.can_wait(delay_s):
        return RetryDecision(
            False,
            delay_s,
            source,
            "retry_wait_exceeds_deadline" if source == "retry_after" else "deadline_exceeded",
        )
    return RetryDecision(True, delay_s, source, "")


__all__ = [
    "BackoffPolicy",
    "CancellationSignal",
    "RequestDeadline",
    "RetryDecision",
    "current_retry_owner",
    "decide_retry",
    "retry_owner_scope",
    "sleep_cancellable",
]
