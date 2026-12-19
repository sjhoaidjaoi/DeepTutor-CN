"""Account-isolated, permission-scoped, non-side-effectful coalescing cache (Phase 02.5 Task 02.5.9)."""

from __future__ import annotations

import asyncio
from collections import OrderedDict
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
import hashlib
import json
import threading
import time
from typing import Any, Generic, TypeVar

from deeptutor.services.singleflight_cache import _wait_for_producer

T = TypeVar("T")


class UnsafeCacheOperationError(ValueError):
    """Raised or recorded when a caller tries to cache arbitrary LLM chats or side-effecting tools."""


@dataclass(frozen=True, slots=True)
class SafeCacheKey:
    """Strongly typed cache key preventing cross-account, stale-config, or wrong-model reuse."""

    namespace: str
    account_id: str
    workspace_id: str = "default"
    kb_scope: str = ""
    doc_version_or_hash: str = ""
    model_identity: str = ""
    algorithm_version: str = ""
    params_hash: str = ""
    config_revision: str = ""
    permission_epoch: str = "0"

    def __post_init__(self) -> None:
        if not (self.namespace or "").strip():
            raise ValueError("SafeCacheKey.namespace must be non-empty")
        if not (self.account_id or "").strip():
            raise ValueError("SafeCacheKey.account_id must be non-empty to enforce multi-user isolation")

    @classmethod
    def from_params(
        cls,
        *,
        namespace: str,
        account_id: str,
        params: Any,
        workspace_id: str = "default",
        kb_scope: str = "",
        doc_version_or_hash: str = "",
        model_identity: str = "",
        algorithm_version: str = "",
        config_revision: str = "",
        permission_epoch: str = "0",
    ) -> "SafeCacheKey":
        encoded = json.dumps(params, ensure_ascii=False, sort_keys=True, default=str)
        params_digest = hashlib.sha256(encoded.encode("utf-8", errors="replace")).hexdigest()[:24]
        return cls(
            namespace=namespace.strip(),
            account_id=account_id.strip(),
            workspace_id=(workspace_id or "default").strip(),
            kb_scope=(kb_scope or "").strip(),
            doc_version_or_hash=(doc_version_or_hash or "").strip(),
            model_identity=(model_identity or "").strip(),
            algorithm_version=(algorithm_version or "").strip(),
            params_hash=params_digest,
            config_revision=(config_revision or "").strip(),
            permission_epoch=str(permission_epoch or "0").strip(),
        )

    def to_canonical_str(self) -> str:
        payload = {
            "namespace": self.namespace,
            "account_id": self.account_id,
            "workspace_id": self.workspace_id,
            "kb_scope": self.kb_scope,
            "doc_version_or_hash": self.doc_version_or_hash,
            "model_identity": self.model_identity,
            "algorithm_version": self.algorithm_version,
            "params_hash": self.params_hash,
            "config_revision": self.config_revision,
            "permission_epoch": self.permission_epoch,
        }
        digest = hashlib.sha256(
            json.dumps(payload, ensure_ascii=False, sort_keys=True).encode("utf-8")
        ).hexdigest()
        return f"{self.namespace}:{self.account_id}:{self.workspace_id}:{digest[:32]}"


@dataclass
class _CacheEntry(Generic[T]):
    key: SafeCacheKey
    canonical: str
    value: T
    created_at: float
    expires_at: float


@dataclass
class _SyncInflight(Generic[T]):
    event: threading.Event
    value: T | None = None
    error: BaseException | None = None
    has_value: bool = False


class SafeCoalescingCache:
    """Bounded TTL cache with both async singleflight & sync coalescing + multi-tenant invalidation."""

    def __init__(
        self,
        *,
        max_entries: int = 512,
        default_ttl_seconds: float = 300.0,
        now: Callable[[], float] = time.monotonic,
    ) -> None:
        if max_entries < 1:
            raise ValueError("max_entries must be >= 1")
        if default_ttl_seconds <= 0:
            raise ValueError("default_ttl_seconds must be > 0")
        self.max_entries = int(max_entries)
        self.default_ttl_seconds = float(default_ttl_seconds)
        self._now = now
        self._lock = threading.Lock()
        self._entries: OrderedDict[str, _CacheEntry[Any]] = OrderedDict()
        self._sync_inflight: dict[str, _SyncInflight[Any]] = {}
        self._async_inflight: dict[str, asyncio.Task[Any]] = {}

        # Metrics
        self.hits = 0
        self.misses = 0
        self.coalesced = 0
        self.evictions = 0
        self.invalidations = 0
        self.bypassed_unsafe = 0

    def _validate_policy(self, *, has_side_effects: bool, is_arbitrary_llm_response: bool) -> None:
        if has_side_effects:
            with self._lock:
                self.bypassed_unsafe += 1
            raise UnsafeCacheOperationError(
                "Refusing to cache or coalesce a side-effectful operation."
            )
        if is_arbitrary_llm_response:
            with self._lock:
                self.bypassed_unsafe += 1
            raise UnsafeCacheOperationError(
                "Refusing to cross-request cache arbitrary ungrounded LLM conversation responses."
            )

    def _lookup_locked(self, canon: str, now_ts: float) -> tuple[bool, Any]:
        entry = self._entries.get(canon)
        if entry is None:
            return False, None
        if now_ts >= entry.expires_at:
            self._entries.pop(canon, None)
            self.invalidations += 1
            return False, None
        self._entries.move_to_end(canon)
        return True, entry.value

    def _store_locked(self, key: SafeCacheKey, canon: str, value: Any, ttl: float, now_ts: float) -> None:
        self._entries[canon] = _CacheEntry(
            key=key,
            canonical=canon,
            value=value,
            created_at=now_ts,
            expires_at=now_ts + max(0.001, float(ttl)),
        )
        self._entries.move_to_end(canon)
        while len(self._entries) > self.max_entries:
            self._entries.popitem(last=False)
            self.evictions += 1

    def get_or_compute_sync(
        self,
        key: SafeCacheKey,
        factory: Callable[[], T],
        *,
        ttl_seconds: float | None = None,
        has_side_effects: bool = False,
        is_arbitrary_llm_response: bool = False,
        cache_when: Callable[[T], bool] = lambda _v: True,
    ) -> T:
        """Coalesce concurrent synchronous calls on ``key`` without leaking exceptions or holding locks."""
        self._validate_policy(
            has_side_effects=has_side_effects,
            is_arbitrary_llm_response=is_arbitrary_llm_response,
        )
        canon = key.to_canonical_str()
        ttl = ttl_seconds if ttl_seconds is not None else self.default_ttl_seconds

        leader: _SyncInflight[T] | None = None
        waiter: _SyncInflight[T] | None = None
        with self._lock:
            hit, val = self._lookup_locked(canon, self._now())
            if hit:
                self.hits += 1
                return val  # type: ignore[return-value]
            existing = self._sync_inflight.get(canon)
            if existing is not None:
                waiter = existing
                self.coalesced += 1
            else:
                self.misses += 1
                leader = _SyncInflight(event=threading.Event())
                self._sync_inflight[canon] = leader

        if waiter is not None:
            waiter.event.wait()
            if waiter.error is not None:
                raise waiter.error
            return waiter.value  # type: ignore[return-value]

        assert leader is not None
        try:
            computed = factory()
            with self._lock:
                if cache_when(computed):
                    self._store_locked(key, canon, computed, ttl, self._now())
                leader.value = computed
                leader.has_value = True
                if self._sync_inflight.get(canon) is leader:
                    self._sync_inflight.pop(canon, None)
                leader.event.set()
            return computed
        except BaseException as exc:
            with self._lock:
                leader.error = exc
                if self._sync_inflight.get(canon) is leader:
                    self._sync_inflight.pop(canon, None)
                leader.event.set()
            raise

    async def get_or_create_async(
        self,
        key: SafeCacheKey,
        factory: Callable[[], Awaitable[T]],
        *,
        ttl_seconds: float | None = None,
        has_side_effects: bool = False,
        is_arbitrary_llm_response: bool = False,
        cache_when: Callable[[T], bool] = lambda _v: True,
    ) -> T:
        """Async singleflight coalescing preserving producer when a single waiter cancels."""
        self._validate_policy(
            has_side_effects=has_side_effects,
            is_arbitrary_llm_response=is_arbitrary_llm_response,
        )
        canon = key.to_canonical_str()
        ttl = ttl_seconds if ttl_seconds is not None else self.default_ttl_seconds

        with self._lock:
            hit, val = self._lookup_locked(canon, self._now())
            if hit:
                self.hits += 1
                return val  # type: ignore[return-value]
            pending = self._async_inflight.get(canon)
            if pending is not None:
                self.coalesced += 1
            else:
                self.misses += 1

                async def _produce() -> T:
                    value = await factory()
                    with self._lock:
                        if cache_when(value):
                            self._store_locked(key, canon, value, ttl, self._now())
                    return value

                pending = asyncio.create_task(_produce())
                self._async_inflight[canon] = pending

                def _done(completed: asyncio.Future[T]) -> None:
                    with self._lock:
                        if self._async_inflight.get(canon) is completed:
                            self._async_inflight.pop(canon, None)
                    if not completed.cancelled():
                        # Retrieve potential exception so unawaited waiters don't warn
                        completed.exception()

                pending.add_done_callback(_done)

        return await _wait_for_producer(pending)

    def invalidate(self, key: SafeCacheKey) -> bool:
        canon = key.to_canonical_str()
        with self._lock:
            removed = self._entries.pop(canon, None)
            if removed is not None:
                self.invalidations += 1
                return True
            return False

    def invalidate_scope(
        self,
        *,
        account_id: str | None = None,
        workspace_id: str | None = None,
        kb_scope: str | None = None,
        namespace: str | None = None,
    ) -> int:
        """Invalidate all cache entries matching the given account/workspace/KB/namespace filters."""
        count = 0
        with self._lock:
            for canon, entry in list(self._entries.items()):
                k = entry.key
                if account_id is not None and k.account_id != account_id:
                    continue
                if workspace_id is not None and k.workspace_id != workspace_id:
                    continue
                if kb_scope is not None and k.kb_scope != kb_scope:
                    continue
                if namespace is not None and k.namespace != namespace:
                    continue
                self._entries.pop(canon, None)
                count += 1
            self.invalidations += count
        return count

    def clear(self) -> None:
        with self._lock:
            self._entries.clear()

    def stats(self) -> dict[str, Any]:
        with self._lock:
            lookups = self.hits + self.misses + self.coalesced
            return {
                "size": len(self._entries),
                "max_entries": self.max_entries,
                "hits": self.hits,
                "misses": self.misses,
                "coalesced": self.coalesced,
                "evictions": self.evictions,
                "invalidations": self.invalidations,
                "bypassed_unsafe": self.bypassed_unsafe,
                "hit_or_coalesce_rate": round((self.hits + self.coalesced) / lookups, 4)
                if lookups
                else 0.0,
            }


_SHARED_CACHE_LOCK = threading.Lock()
_SHARED_SAFE_CACHE: SafeCoalescingCache | None = None


def get_shared_safe_cache() -> SafeCoalescingCache:
    global _SHARED_SAFE_CACHE
    with _SHARED_CACHE_LOCK:
        if _SHARED_SAFE_CACHE is None:
            _SHARED_SAFE_CACHE = SafeCoalescingCache(max_entries=512, default_ttl_seconds=300.0)
        return _SHARED_SAFE_CACHE


def cached_atce_evaluate(
    task_input: Any,
    *,
    account_id: str,
    workspace_id: str = "default",
    algorithm: str = "enhanced",
    cache: SafeCoalescingCache | None = None,
) -> Any:
    """Coalesce deterministic local ATCE evaluations across identical account-scoped requests."""
    from deeptutor.services.atce.service import evaluate_task
    from deeptutor.services.atce.versioning import ATCE_ALGORITHM_VERSION

    target_cache = cache or get_shared_safe_cache()
    payload = task_input.model_dump(mode="json") if hasattr(task_input, "model_dump") else task_input
    key = SafeCacheKey.from_params(
        namespace="atce_evaluate",
        account_id=account_id or "anonymous-local",
        workspace_id=workspace_id or "default",
        algorithm_version=f"{ATCE_ALGORITHM_VERSION}:{algorithm}",
        params=payload,
    )
    return target_cache.get_or_compute_sync(
        key,
        lambda: evaluate_task(task_input, algorithm=algorithm),
        has_side_effects=False,
        is_arbitrary_llm_response=False,
    )


__all__ = [
    "SafeCacheKey",
    "SafeCoalescingCache",
    "UnsafeCacheOperationError",
    "cached_atce_evaluate",
    "get_shared_safe_cache",
]
