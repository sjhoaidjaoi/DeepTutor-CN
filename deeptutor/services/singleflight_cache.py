"""Small in-process TTL cache with one async producer per key."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
import time
from typing import Generic, TypeVar

K = TypeVar("K")
V = TypeVar("V")


class AsyncSingleFlightTTLCache(Generic[K, V]):
    """Bounded insertion-ordered cache plus concurrent request coalescing."""

    def __init__(
        self,
        *,
        limit: int,
        ttl_seconds: float,
        value_timestamp: Callable[[V], float],
        now: Callable[[], float] = time.time,
    ) -> None:
        if limit < 1:
            raise ValueError("limit must be positive")
        if ttl_seconds <= 0:
            raise ValueError("ttl_seconds must be positive")
        self.limit = limit
        self.ttl_seconds = ttl_seconds
        self.value_timestamp = value_timestamp
        self.now = now
        self.values: dict[K, V] = {}
        self.inflight: dict[K, asyncio.Task[V]] = {}

    def recall(self, key: K) -> V | None:
        value = self.values.get(key)
        if value is None:
            return None
        if self.now() - self.value_timestamp(value) > self.ttl_seconds:
            self.values.pop(key, None)
            return None
        return value

    def remember(self, key: K, value: V) -> None:
        self.values[key] = value
        overflow = len(self.values) - self.limit
        if overflow > 0:
            for stale in list(self.values)[:overflow]:
                self.values.pop(stale, None)

    async def get_or_create(
        self,
        key: K,
        factory: Callable[[], Awaitable[V]],
        *,
        cache_when: Callable[[V], bool] = lambda _value: True,
    ) -> V:
        from deeptutor.multi_user.campus import active_user, campus

        owner = active_user() if campus() else None

        def recheck():
            if owner and active_user() != owner:
                raise PermissionError("Hint owner changed")

        cached = self.recall(key)
        if cached is not None:
            return cached

        pending = self.inflight.get(key)
        if pending is None:

            async def produce() -> V:
                recheck()
                value = await factory()
                recheck()
                if cache_when(value):
                    from deeptutor.multi_user.execution import sensitive_io

                    with sensitive_io(owner):
                        self.remember(key, value)
                return value

            pending = asyncio.create_task(produce())
            self.inflight[key] = pending

            def producer_done(completed: asyncio.Future[V]) -> None:
                # The producer, rather than a cancelled consumer, owns removal.
                if self.inflight.get(key) is completed:
                    self.inflight.pop(key, None)
                # All consumers may have gone away before a producer fails.
                # Retrieve its exception without changing what awaiters receive.
                if not completed.cancelled():
                    completed.exception()

            pending.add_done_callback(producer_done)
        result = await _wait_for_producer(pending)
        recheck()
        return result


async def _wait_for_producer(pending: asyncio.Task[V]) -> V:
    """Wait for a shared producer without letting caller cancellation reach it.

    ``asyncio.shield`` creates another Future behind the scenes. On Python
    3.14, cancelling the caller after a shielded producer later fails can leave
    that internal Future with an exception nobody retrieves. A callback-owned
    Future gives the same cancellation isolation while remaining silent when
    every waiter has gone away.
    """
    loop = asyncio.get_running_loop()
    waiter: asyncio.Future[V] = loop.create_future()

    def relay(completed: asyncio.Future[V]) -> None:
        if waiter.done():
            return
        if completed.cancelled():
            waiter.cancel()
            return
        error = completed.exception()
        if error is not None:
            waiter.set_exception(error)
        else:
            waiter.set_result(completed.result())

    pending.add_done_callback(relay)
    try:
        return await waiter
    finally:
        if not waiter.done():
            waiter.cancel()
        pending.remove_done_callback(relay)


__all__ = ["AsyncSingleFlightTTLCache"]
