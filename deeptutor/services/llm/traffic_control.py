"""Traffic control primitives for LLM providers (process-local protection)."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
import logging
import time
from types import TracebackType

from deeptutor.services.llm.exceptions import RateLimitQueueFullError

logger = logging.getLogger(__name__)


class TrafficController:
    """
    Controls concurrency and rate limits for LLM providers within this process.

    Protects both the local system (resource exhaustion) and remote provider
    (rate limits) using bounded wait queues and iterative deadline-aware waits.
    """

    limit_scope: str = "process_local"

    def __init__(
        self,
        provider_name: str,
        max_concurrency: int = 20,
        requests_per_minute: int = 600,
        acquisition_timeout: float = 30.0,
        max_queue_size: int = 64,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.provider_name = provider_name
        self.max_concurrency = max(1, int(max_concurrency))
        if requests_per_minute <= 0:
            raise ValueError("requests_per_minute must be > 0")
        self.rpm = requests_per_minute
        self.acquisition_timeout = max(0.01, float(acquisition_timeout))
        self.max_queue_size = max(0, int(max_queue_size))
        self._clock = clock

        # Concurrency Gate
        self._semaphore = asyncio.Semaphore(self.max_concurrency)
        self._waiting_count = 0

        # Rate Limiting (Token Bucket)
        self._tokens = float(requests_per_minute)
        self._last_refill = self._clock()
        self._fill_rate = requests_per_minute / 60.0  # tokens per second
        self._lock = asyncio.Lock()

    async def _wait_for_token(self, deadline_at: float) -> None:
        """Consumes a rate limit token iteratively within ``deadline_at``."""
        while True:
            async with self._lock:
                now = self._clock()
                elapsed = max(0.0, now - self._last_refill)
                new_tokens = elapsed * self._fill_rate
                if new_tokens > 0:
                    self._tokens = min(float(self.rpm), self._tokens + new_tokens)
                    self._last_refill = now
                if self._tokens >= 1.0:
                    self._tokens -= 1.0
                    return
                wait_time = (1.0 - self._tokens) / self._fill_rate
            remaining = deadline_at - self._clock()
            if remaining <= 0.0 or wait_time > remaining:
                raise TimeoutError(
                    f"[{self.provider_name}] Rate-limit token acquisition exceeded "
                    f"{self.acquisition_timeout:.1f}s."
                )
            logger.debug("[%s] Rate limit active, waiting %.2fs", self.provider_name, wait_time)
            await asyncio.sleep(min(wait_time, remaining))

    async def __aenter__(self) -> TrafficController:
        """Acquire concurrency slot AND rate limit token within bounded queue/timeout."""
        start = self._clock()
        deadline_at = start + self.acquisition_timeout

        if self._semaphore.locked() and self._waiting_count >= self.max_queue_size:
            raise RateLimitQueueFullError(
                f"[{self.provider_name}] Local concurrency wait queue full ({self._waiting_count}/{self.max_queue_size}).",
                scope=self.provider_name,
                queue_size=self._waiting_count,
                provider=self.provider_name,
            )

        self._waiting_count += 1
        try:
            await asyncio.wait_for(self._semaphore.acquire(), timeout=self.acquisition_timeout)
        except TimeoutError:
            logger.error(
                "[%s] Local concurrency limit (%s) exceeded for >%.1fs.",
                self.provider_name,
                self.max_concurrency,
                self.acquisition_timeout,
            )
            raise
        finally:
            self._waiting_count = max(0, self._waiting_count - 1)

        try:
            await self._wait_for_token(deadline_at)
        except BaseException:
            self._semaphore.release()
            raise

        wait_duration = self._clock() - start
        if wait_duration > 1.0:
            logger.warning("[%s] Traffic control wait: %.2fs", self.provider_name, wait_duration)
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        """Release concurrency slot."""
        self._semaphore.release()
        return None


__all__ = ["TrafficController"]
