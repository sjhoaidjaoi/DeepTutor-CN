"""Bounded background task governance with real worker slot accounting (Phase 02.5 Tasks 02.5.2 & 02.5.4).

Key lifecycle guarantees:
- Concurrency limits apply to REAL executing worker threads, not merely outer asyncio wrappers.
- A caller waiting with a timeout stops waiting when the timeout expires and marks the
  cancellation token expired, while the worker slot remains occupied until the thread
  actually exits (``TIMED_OUT_RUNNING`` -> ``TIMED_OUT_FINISHED``).
- Late results from timed-out or cancelled jobs are discarded and never published.
- Saturated queues reject deterministically (``REJECTED_SATURATED``) instead of spawning
  unbounded threads or tasks.
- Shutdown closes admission (``REJECTED_CLOSED``), cancels queued work, signals cooperative
  cancellation to running workers, waits up to ``timeout``, and truthfully reports any
  still-running threads without pretending Python force-killed OS threads.
"""

from __future__ import annotations

import asyncio
from collections import OrderedDict, deque
from concurrent.futures import ThreadPoolExecutor
from contextvars import Context, copy_context
from dataclasses import dataclass, field
from enum import Enum
import inspect
import logging
import threading
import time
from typing import Any, Callable
import uuid

logger = logging.getLogger(__name__)


class BackgroundTaskClass(str, Enum):
    """Five-tier importance taxonomy for DeepTutor background/foreground tasks."""

    FOREGROUND_CRITICAL = "foreground_critical"
    REQUIRED_BACKGROUND = "required_background"
    DEFERRABLE_BACKGROUND = "deferrable_background"
    COALESCABLE_REPEAT = "coalescable_repeat"
    DISCARDABLE_RESEARCH = "discardable_research"


DEFAULT_CLASS_PRIORITY: dict[BackgroundTaskClass, int] = {
    BackgroundTaskClass.FOREGROUND_CRITICAL: 100,
    BackgroundTaskClass.REQUIRED_BACKGROUND: 80,
    BackgroundTaskClass.COALESCABLE_REPEAT: 60,
    BackgroundTaskClass.DEFERRABLE_BACKGROUND: 40,
    BackgroundTaskClass.DISCARDABLE_RESEARCH: 20,
}


class TaskExecutionState(str, Enum):
    """Explicit state machine distinguishing queue, live worker, timeout, and cancellation."""

    QUEUED = "QUEUED"
    RUNNING = "RUNNING"
    COMPLETED = "COMPLETED"
    TIMED_OUT_RUNNING = "TIMED_OUT_RUNNING"
    TIMED_OUT_FINISHED = "TIMED_OUT_FINISHED"
    CANCELLED_QUEUED = "CANCELLED_QUEUED"
    CANCELLED_RUNNING = "CANCELLED_RUNNING"
    CANCELLED_FINISHED = "CANCELLED_FINISHED"
    REJECTED_SATURATED = "REJECTED_SATURATED"
    REJECTED_CLOSED = "REJECTED_CLOSED"
    FAILED = "FAILED"


_TERMINAL_STATES = frozenset(
    {
        TaskExecutionState.COMPLETED,
        TaskExecutionState.TIMED_OUT_FINISHED,
        TaskExecutionState.CANCELLED_QUEUED,
        TaskExecutionState.CANCELLED_FINISHED,
        TaskExecutionState.REJECTED_SATURATED,
        TaskExecutionState.REJECTED_CLOSED,
        TaskExecutionState.FAILED,
    }
)


class TaskCancellationToken:
    """Cooperative cancellation & caller-timeout signal passed to worker callables."""

    def __init__(self) -> None:
        self._cancel_event = threading.Event()
        self._expired_event = threading.Event()

    def cancel(self) -> None:
        self._cancel_event.set()

    def mark_expired(self) -> None:
        self._expired_event.set()
        self._cancel_event.set()

    @property
    def is_cancelled(self) -> bool:
        return self._cancel_event.is_set()

    @property
    def is_expired(self) -> bool:
        return self._expired_event.is_set()

    def wait(self, seconds: float) -> bool:
        """Sleep cooperatively, waking immediately if cancelled or expired."""
        return self._cancel_event.wait(max(0.0, seconds))


@dataclass(eq=False)
class BoundedWorkerHandle:
    """Thread-safe handle tracking real worker execution, timeout, and result publication."""

    job_id: str
    task_class: BackgroundTaskClass
    account_id: str = ""
    workspace_id: str = ""
    name: str = ""
    state: TaskExecutionState = TaskExecutionState.QUEUED
    token: TaskCancellationToken = field(default_factory=TaskCancellationToken)
    submitted_at: float = field(default_factory=time.monotonic)
    started_at: float | None = None
    finished_at: float | None = None
    result: Any = None
    result_published: bool = False
    error_type: str | None = None
    _scoped_dedupe_key: tuple[str, str, str, str, str] | None = field(default=None, repr=False)
    _subscriber_count: int = field(default=1, repr=False)
    _done_event: threading.Event = field(default_factory=threading.Event, repr=False)
    _async_waiters: list[tuple[asyncio.AbstractEventLoop, asyncio.Future[Any]]] = field(
        default_factory=list, repr=False
    )

    @property
    def is_terminal(self) -> bool:
        return self.state in _TERMINAL_STATES

    @property
    def worker_actually_running(self) -> bool:
        return self.state in {
            TaskExecutionState.RUNNING,
            TaskExecutionState.TIMED_OUT_RUNNING,
            TaskExecutionState.CANCELLED_RUNNING,
        }


@dataclass
class _QueuedJob:
    handle: BoundedWorkerHandle
    fn: Callable[..., Any]
    args: tuple[Any, ...]
    kwargs: dict[str, Any]
    ctx: Context
    base_priority: int
    timeout_seconds: float | None
    on_result: Callable[[BoundedWorkerHandle, Any], None] | None
    on_terminal: Callable[[BoundedWorkerHandle], None] | None
    dedupe_key: str | None = None
    scoped_dedupe_key: tuple[str, str, str, str, str] | None = None
    has_side_effects: bool = False
    accepts_token: bool = False


def _build_scoped_dedupe_key(
    *,
    fn: Callable[..., Any],
    task_class: BackgroundTaskClass,
    account_id: str,
    workspace_id: str,
    name: str,
    dedupe_key: str | None,
    has_side_effects: bool,
) -> tuple[str, str, str, str, str] | None:
    """Build a tenant-, workspace-, and task-scoped dedupe key; return None when unsafe to coalesce."""
    raw_key = (dedupe_key or "").strip()
    acct = (account_id or "").strip()
    if not raw_key or not acct or has_side_effects:
        return None
    if task_class is not BackgroundTaskClass.COALESCABLE_REPEAT:
        return None
    ws = (workspace_id or "").strip()
    task_identity = (
        (name or "").strip()
        or f"{getattr(fn, '__module__', '')}.{getattr(fn, '__qualname__', getattr(fn, '__name__', 'job'))}"
    )
    return (acct, ws, task_class.value, task_identity, raw_key)


def _callable_accepts_token(fn: Callable[..., Any]) -> bool:
    try:
        sig = inspect.signature(fn)
    except (TypeError, ValueError):
        return False
    for param in sig.parameters.values():
        if param.kind is inspect.Parameter.VAR_KEYWORD or param.name == "cancel_token":
            return True
    return False


class BoundedBackgroundGovernor:
    """Bounded worker governor tracking live OS thread concurrency across timeouts & cancels."""

    def __init__(
        self,
        *,
        max_concurrent: int = 4,
        max_pending: int = 16,
        max_completed_history: int = 64,
        per_class_max_concurrent: dict[BackgroundTaskClass, int] | None = None,
        per_class_max_pending: dict[BackgroundTaskClass, int] | None = None,
        anti_starvation_aging_per_sec: float = 15.0,
        thread_name_prefix: str = "deeptutor-bg",
    ) -> None:
        if max_concurrent < 1:
            raise ValueError("max_concurrent must be >= 1")
        if max_pending < 0:
            raise ValueError("max_pending must be >= 0")
        if max_completed_history < 0:
            raise ValueError("max_completed_history must be >= 0")
        self.max_concurrent = int(max_concurrent)
        self.max_pending = int(max_pending)
        self.max_completed_history = int(max_completed_history)
        self._per_class_max_concurrent = dict(per_class_max_concurrent or {})
        self._per_class_max_pending = dict(per_class_max_pending or {})
        self._aging_per_sec = float(anti_starvation_aging_per_sec)

        self._lock = threading.Lock()
        self._closed = False
        self._executor = ThreadPoolExecutor(
            max_workers=self.max_concurrent,
            thread_name_prefix=thread_name_prefix,
        )
        self._queue: deque[_QueuedJob] = deque()
        self._running_handles: dict[str, BoundedWorkerHandle] = {}
        # Active handles ONLY (queued + executing). Completed handles are evicted immediately upon terminal.
        self._handles_by_id: dict[str, BoundedWorkerHandle] = {}
        self._on_terminal_by_id: dict[str, Callable[[BoundedWorkerHandle], None]] = {}
        self._completed_history: deque[dict[str, Any]] = deque(maxlen=self.max_completed_history)
        self._completed_states_by_id: OrderedDict[str, TaskExecutionState] = OrderedDict()
        self._inflight_dedupe: dict[tuple[str, str, str, str, str], BoundedWorkerHandle] = {}
        self._per_class_running: dict[BackgroundTaskClass, int] = {
            c: 0 for c in BackgroundTaskClass
        }

        # Counters & peaks
        self._active_running = 0
        self._peak_running = 0
        self._peak_queued = 0
        self._submitted = 0
        self._completed = 0
        self._timed_out = 0
        self._cancelled_queued = 0
        self._cancelled_running = 0
        self._rejected_saturated = 0
        self._rejected_closed = 0
        self._failed = 0
        self._coalesced_dedupe = 0
        self._discarded_late_results = 0
        self._evicted_history = 0

    def submit(
        self,
        fn: Callable[..., Any],
        *args: Any,
        task_class: BackgroundTaskClass = BackgroundTaskClass.DEFERRABLE_BACKGROUND,
        account_id: str = "",
        workspace_id: str = "",
        name: str = "",
        timeout_seconds: float | None = None,
        on_result: Callable[[BoundedWorkerHandle, Any], None] | None = None,
        on_terminal: Callable[[BoundedWorkerHandle], None] | None = None,
        dedupe_key: str | None = None,
        has_side_effects: bool = False,
        ctx: Context | None = None,
        **kwargs: Any,
    ) -> BoundedWorkerHandle:
        """Submit callable under strict worker-thread, queue, and tenant-scoped dedupe bounds."""
        captured_ctx = ctx or copy_context()
        accepts_token = _callable_accepts_token(fn)
        scoped_key = _build_scoped_dedupe_key(
            fn=fn,
            task_class=task_class,
            account_id=account_id,
            workspace_id=workspace_id,
            name=name,
            dedupe_key=dedupe_key,
            has_side_effects=has_side_effects,
        )

        with self._lock:
            self._submitted += 1
            if self._closed:
                self._rejected_closed += 1
                handle = BoundedWorkerHandle(
                    job_id=f"bg-{uuid.uuid4().hex[:12]}",
                    task_class=task_class,
                    account_id=account_id,
                    workspace_id=workspace_id,
                    name=name or getattr(fn, "__name__", "job"),
                    state=TaskExecutionState.REJECTED_CLOSED,
                    finished_at=time.monotonic(),
                )
                handle._done_event.set()
                return handle

            if scoped_key is not None:
                existing = self._inflight_dedupe.get(scoped_key)
                if existing is not None and not existing.is_terminal:
                    existing._subscriber_count += 1
                    self._coalesced_dedupe += 1
                    return existing

            handle = BoundedWorkerHandle(
                job_id=f"bg-{uuid.uuid4().hex[:12]}",
                task_class=task_class,
                account_id=account_id,
                workspace_id=workspace_id,
                name=name or getattr(fn, "__name__", "job"),
                state=TaskExecutionState.QUEUED,
                _scoped_dedupe_key=scoped_key,
            )
            job = _QueuedJob(
                handle=handle,
                fn=fn,
                args=args,
                kwargs=kwargs,
                ctx=captured_ctx,
                base_priority=DEFAULT_CLASS_PRIORITY[task_class],
                timeout_seconds=timeout_seconds,
                on_result=on_result,
                on_terminal=on_terminal,
                dedupe_key=dedupe_key,
                scoped_dedupe_key=scoped_key,
                has_side_effects=has_side_effects,
                accepts_token=accepts_token,
            )

            # Fast-path dispatch if real thread capacity & class limit allow immediately
            if self._can_dispatch_class_locked(task_class) and not self._queue:
                self._handles_by_id[handle.job_id] = handle
                if on_terminal is not None:
                    self._on_terminal_by_id[handle.job_id] = on_terminal
                if scoped_key is not None:
                    self._inflight_dedupe[scoped_key] = handle
                self._start_job_locked(job)
                return handle

            # Otherwise try bounded queue
            class_queued = sum(1 for item in self._queue if item.handle.task_class is task_class)
            class_pend_cap = self._per_class_max_pending.get(task_class, self.max_pending)
            if len(self._queue) >= self.max_pending or class_queued >= class_pend_cap:
                self._rejected_saturated += 1
                handle.state = TaskExecutionState.REJECTED_SATURATED
                handle.finished_at = time.monotonic()
                handle._done_event.set()
                return handle

            self._handles_by_id[handle.job_id] = handle
            if on_terminal is not None:
                self._on_terminal_by_id[handle.job_id] = on_terminal
            if scoped_key is not None:
                self._inflight_dedupe[scoped_key] = handle
            self._queue.append(job)
            if len(self._queue) > self._peak_queued:
                self._peak_queued = len(self._queue)
            # In case slot exists for this class even though other classes were queued
            self._dispatch_eligible_locked()
            return handle

    def _can_dispatch_class_locked(self, task_class: BackgroundTaskClass) -> bool:
        if self._active_running >= self.max_concurrent:
            return False
        cap = self._per_class_max_concurrent.get(task_class, self.max_concurrent)
        return self._per_class_running.get(task_class, 0) < cap

    def _select_next_job_locked(self) -> _QueuedJob | None:
        if not self._queue or self._closed:
            return None
        now = time.monotonic()
        best_idx: int | None = None
        best_score = float("-inf")
        for idx, job in enumerate(self._queue):
            if not self._can_dispatch_class_locked(job.handle.task_class):
                continue
            age = max(0.0, now - job.handle.submitted_at)
            eff_score = job.base_priority + self._aging_per_sec * age
            if eff_score > best_score:
                best_score = eff_score
                best_idx = idx
        if best_idx is None:
            return None
        selected = self._queue[best_idx]
        del self._queue[best_idx]
        return selected

    def _dispatch_eligible_locked(self) -> None:
        while self._active_running < self.max_concurrent and not self._closed:
            next_job = self._select_next_job_locked()
            if next_job is None:
                break
            self._start_job_locked(next_job)

    def _start_job_locked(self, job: _QueuedJob) -> None:
        handle = job.handle
        handle.state = TaskExecutionState.RUNNING
        handle.started_at = time.monotonic()
        self._active_running += 1
        self._per_class_running[handle.task_class] = (
            self._per_class_running.get(handle.task_class, 0) + 1
        )
        if self._active_running > self._peak_running:
            self._peak_running = self._active_running
        self._running_handles[handle.job_id] = handle
        self._executor.submit(self._run_worker, job)

    def _finalize_terminal_locked(
        self,
        handle: BoundedWorkerHandle,
    ) -> tuple[
        list[tuple[asyncio.AbstractEventLoop, asyncio.Future[Any]]],
        Callable[[BoundedWorkerHandle], None] | None,
    ]:
        """Evict active tracking for a terminal job, record bounded redacted history, and drain waiters."""
        self._handles_by_id.pop(handle.job_id, None)
        self._running_handles.pop(handle.job_id, None)
        on_term_cb = self._on_terminal_by_id.pop(handle.job_id, None)
        if handle._scoped_dedupe_key and self._inflight_dedupe.get(handle._scoped_dedupe_key) is handle:
            self._inflight_dedupe.pop(handle._scoped_dedupe_key, None)

        if self.max_completed_history > 0:
            if len(self._completed_history) >= self.max_completed_history:
                self._evicted_history += 1
            self._completed_history.append(
                {
                    "job_id": handle.job_id,
                    "task_class": handle.task_class.value,
                    "state": handle.state.value,
                    "submitted_at": handle.submitted_at,
                    "started_at": handle.started_at,
                    "finished_at": handle.finished_at,
                    "error_type": handle.error_type,
                    "result_published": handle.result_published,
                }
            )
            self._completed_states_by_id[handle.job_id] = handle.state
            while len(self._completed_states_by_id) > self.max_completed_history:
                self._completed_states_by_id.popitem(last=False)
        else:
            self._evicted_history += 1

        waiters = list(handle._async_waiters)
        handle._async_waiters.clear()
        handle._done_event.set()
        return waiters, on_term_cb

    @staticmethod
    def _notify_terminal(
        handle: BoundedWorkerHandle,
        waiters: list[tuple[asyncio.AbstractEventLoop, asyncio.Future[Any]]],
        on_term_cb: Callable[[BoundedWorkerHandle], None] | None,
    ) -> None:
        if on_term_cb is not None:
            try:
                on_term_cb(handle)
            except Exception:
                logger.debug("Background governor on_terminal callback failed", exc_info=True)
        for loop, fut in waiters:
            try:
                if not loop.is_closed():
                    loop.call_soon_threadsafe(BoundedBackgroundGovernor._resolve_future, fut, handle)
            except Exception:
                pass

    def _run_worker(self, job: _QueuedJob) -> None:
        handle = job.handle
        result: Any = None
        raised: BaseException | None = None
        try:
            call_kwargs = dict(job.kwargs)
            if job.accepts_token:
                call_kwargs.setdefault("cancel_token", handle.token)
            result = job.ctx.run(job.fn, *job.args, **call_kwargs)
        except BaseException as exc:  # noqa: BLE001
            raised = exc

        on_res_cb: Callable[[BoundedWorkerHandle, Any], None] | None = None

        with self._lock:
            handle.finished_at = time.monotonic()
            self._active_running = max(0, self._active_running - 1)
            self._per_class_running[handle.task_class] = max(
                0, self._per_class_running.get(handle.task_class, 0) - 1
            )

            if handle.state is TaskExecutionState.TIMED_OUT_RUNNING or handle.token.is_expired:
                handle.state = TaskExecutionState.TIMED_OUT_FINISHED
                handle.result = None
                self._discarded_late_results += 1
            elif handle.state is TaskExecutionState.CANCELLED_RUNNING or handle.token.is_cancelled:
                handle.state = TaskExecutionState.CANCELLED_FINISHED
                handle.result = None
                self._discarded_late_results += 1
            elif raised is not None:
                handle.state = TaskExecutionState.FAILED
                handle.error_type = type(raised).__name__
                self._failed += 1
            else:
                handle.state = TaskExecutionState.COMPLETED
                handle.result = result
                self._completed += 1
                if job.on_result is not None:
                    on_res_cb = job.on_result
                    handle.result_published = True

            waiters_to_notify, on_term_cb = self._finalize_terminal_locked(handle)
            self._dispatch_eligible_locked()

        if on_res_cb is not None and not handle.token.is_expired and not handle.token.is_cancelled:
            try:
                on_res_cb(handle, result)
            except Exception:
                logger.debug("Background governor on_result callback failed", exc_info=True)
        self._notify_terminal(handle, waiters_to_notify, on_term_cb)

    @staticmethod
    def _resolve_future(fut: asyncio.Future[Any], handle: BoundedWorkerHandle) -> None:
        if not fut.done():
            fut.set_result(handle)

    def mark_timed_out(self, handle: BoundedWorkerHandle) -> bool:
        """Mark waiting timed out; queued work is aborted cleanly, running work keeps its slot until exit."""
        waiters: list[tuple[asyncio.AbstractEventLoop, asyncio.Future[Any]]] = []
        on_term_cb: Callable[[BoundedWorkerHandle], None] | None = None
        should_notify = False
        with self._lock:
            if handle.is_terminal:
                return False
            handle.token.mark_expired()
            if handle.state is TaskExecutionState.QUEUED:
                for idx, job in enumerate(self._queue):
                    if job.handle is handle:
                        del self._queue[idx]
                        break
                handle.state = TaskExecutionState.CANCELLED_QUEUED
                handle.finished_at = time.monotonic()
                handle.result = None
                self._timed_out += 1
                self._cancelled_queued += 1
                waiters, on_term_cb = self._finalize_terminal_locked(handle)
                should_notify = True
            elif handle.state is TaskExecutionState.RUNNING:
                handle.state = TaskExecutionState.TIMED_OUT_RUNNING
                self._timed_out += 1
                return True
            else:
                return False
        if should_notify:
            self._notify_terminal(handle, waiters, on_term_cb)
        return True

    def cancel(self, job_id: str) -> TaskExecutionState | None:
        """Cancel a queued or running job safely without fabricating thread termination."""
        waiters: list[tuple[asyncio.AbstractEventLoop, asyncio.Future[Any]]] = []
        on_term_cb: Callable[[BoundedWorkerHandle], None] | None = None
        notify_handle: BoundedWorkerHandle | None = None
        with self._lock:
            handle = self._handles_by_id.get(job_id)
            if handle is None:
                return self._completed_states_by_id.get(job_id)
            if handle.is_terminal:
                return handle.state
            handle.token.cancel()
            if handle.state is TaskExecutionState.QUEUED:
                for idx, job in enumerate(self._queue):
                    if job.handle is handle:
                        del self._queue[idx]
                        break
                handle.state = TaskExecutionState.CANCELLED_QUEUED
                handle.finished_at = time.monotonic()
                handle.result = None
                self._cancelled_queued += 1
                waiters, on_term_cb = self._finalize_terminal_locked(handle)
                notify_handle = handle
            elif handle.state in {TaskExecutionState.RUNNING, TaskExecutionState.TIMED_OUT_RUNNING}:
                if handle.state is TaskExecutionState.RUNNING:
                    handle.state = TaskExecutionState.CANCELLED_RUNNING
                    self._cancelled_running += 1
                return handle.state
            else:
                return handle.state
        if notify_handle is not None:
            self._notify_terminal(notify_handle, waiters, on_term_cb)
            return notify_handle.state
        return None

    def wait_sync(self, handle: BoundedWorkerHandle, *, timeout: float | None = None) -> BoundedWorkerHandle:
        """Wait synchronously up to timeout; expires wait without freeing live worker thread."""
        if handle._done_event.wait(timeout=timeout):
            return handle
        if timeout is not None:
            with self._lock:
                if handle._subscriber_count > 1:
                    handle._subscriber_count -= 1
                    return handle
            self.mark_timed_out(handle)
        return handle

    async def wait_async(
        self, handle: BoundedWorkerHandle, *, timeout: float | None = None
    ) -> BoundedWorkerHandle:
        """Await job completion without blocking the asyncio loop; cleans waiter state and isolates shared subscribers."""
        if handle._done_event.is_set():
            return handle
        loop = asyncio.get_running_loop()
        fut: asyncio.Future[BoundedWorkerHandle] = loop.create_future()
        waiter_pair = (loop, fut)
        with self._lock:
            if handle._done_event.is_set():
                return handle
            handle._async_waiters.append(waiter_pair)
        try:
            await asyncio.wait_for(asyncio.shield(fut), timeout=timeout)
        except TimeoutError:
            with self._lock:
                if handle._subscriber_count > 1:
                    handle._subscriber_count -= 1
                    return handle
            self.mark_timed_out(handle)
        except asyncio.CancelledError:
            should_cancel = True
            with self._lock:
                if handle._subscriber_count > 1:
                    handle._subscriber_count -= 1
                    should_cancel = False
            if should_cancel:
                self.cancel(handle.job_id)
            raise
        finally:
            with self._lock:
                try:
                    handle._async_waiters.remove(waiter_pair)
                except ValueError:
                    pass
        return handle

    def shutdown(self, *, timeout: float = 1.5) -> dict[str, Any]:
        """Close admission, abort queued work with full waiter notification, cooperatively cancel running threads, and drain."""
        handles_to_wait: list[BoundedWorkerHandle] = []
        queued_notifications: list[
            tuple[
                BoundedWorkerHandle,
                list[tuple[asyncio.AbstractEventLoop, asyncio.Future[Any]]],
                Callable[[BoundedWorkerHandle], None] | None,
            ]
        ] = []
        with self._lock:
            self._closed = True
            while self._queue:
                qjob = self._queue.popleft()
                h = qjob.handle
                h.token.cancel()
                h.state = TaskExecutionState.CANCELLED_QUEUED
                h.finished_at = time.monotonic()
                h.result = None
                self._cancelled_queued += 1
                waiters, on_term_cb = self._finalize_terminal_locked(h)
                queued_notifications.append((h, waiters, on_term_cb))
            for h in self._running_handles.values():
                h.token.cancel()
                if h.state is TaskExecutionState.RUNNING:
                    h.state = TaskExecutionState.CANCELLED_RUNNING
                    self._cancelled_running += 1
                handles_to_wait.append(h)

        for h, waiters, on_term_cb in queued_notifications:
            self._notify_terminal(h, waiters, on_term_cb)

        deadline = time.monotonic() + max(0.0, float(timeout))
        for h in handles_to_wait:
            rem = max(0.0, deadline - time.monotonic())
            h._done_event.wait(timeout=rem)

        still_running = self.snapshot_metrics()["active_running_workers"]
        self._executor.shutdown(wait=(still_running == 0), cancel_futures=True)
        return {
            "closed": True,
            "remaining_active_workers": still_running,
            "metrics": self.snapshot_metrics(),
        }

    def snapshot_metrics(self) -> dict[str, Any]:
        """Return exact real worker lifecycle telemetry."""
        with self._lock:
            timed_out_running = sum(
                1
                for h in self._running_handles.values()
                if h.state is TaskExecutionState.TIMED_OUT_RUNNING
            )
            return {
                "max_concurrent": self.max_concurrent,
                "max_pending": self.max_pending,
                "active_running_workers": self._active_running,
                "timed_out_running_workers": timed_out_running,
                "queued_jobs": len(self._queue),
                "active_handles": len(self._handles_by_id),
                "completed_history_count": len(self._completed_history),
                "completed_history_capacity": self.max_completed_history,
                "evicted_history_count": self._evicted_history,
                "inflight_dedupe_count": len(self._inflight_dedupe),
                "peak_running_workers": self._peak_running,
                "peak_queue_depth": self._peak_queued,
                "submitted": self._submitted,
                "completed": self._completed,
                "timed_out": self._timed_out,
                "cancelled_queued": self._cancelled_queued,
                "cancelled_running": self._cancelled_running,
                "rejected_saturated": self._rejected_saturated,
                "rejected_closed": self._rejected_closed,
                "failed": self._failed,
                "coalesced_dedupe": self._coalesced_dedupe,
                "discarded_late_results": self._discarded_late_results,
                "closed": self._closed,
                "per_class_running": {k.value: v for k, v in self._per_class_running.items()},
            }


_GOV_LOCK = threading.Lock()
_DEFAULT_GOVERNOR: BoundedBackgroundGovernor | None = None
_GOVERNOR_SHUTDOWN: bool = False


def _new_default_governor() -> BoundedBackgroundGovernor:
    return BoundedBackgroundGovernor(
        max_concurrent=4,
        max_pending=32,
        per_class_max_concurrent={
            BackgroundTaskClass.DISCARDABLE_RESEARCH: 2,
            BackgroundTaskClass.COALESCABLE_REPEAT: 2,
        },
    )


def get_background_governor() -> BoundedBackgroundGovernor:
    """Return the shared governor; NEVER implicitly re-opens after shutdown (returns closed instance)."""
    global _DEFAULT_GOVERNOR
    with _GOV_LOCK:
        if _DEFAULT_GOVERNOR is None:
            gov = _new_default_governor()
            if _GOVERNOR_SHUTDOWN:
                gov.shutdown(timeout=0.0)
            _DEFAULT_GOVERNOR = gov
        return _DEFAULT_GOVERNOR


def reinitialize_background_governor() -> BoundedBackgroundGovernor:
    """Explicitly re-initialize the process background governor after shutdown (used by server startup/tests)."""
    global _DEFAULT_GOVERNOR, _GOVERNOR_SHUTDOWN
    with _GOV_LOCK:
        old = _DEFAULT_GOVERNOR
        _GOVERNOR_SHUTDOWN = False
        _DEFAULT_GOVERNOR = _new_default_governor()
        new_gov = _DEFAULT_GOVERNOR
    if old is not None and not old.snapshot_metrics()["closed"]:
        old.shutdown(timeout=1.0)
    return new_gov


def shutdown_background_governor(*, timeout: float = 1.5) -> dict[str, Any]:
    global _DEFAULT_GOVERNOR, _GOVERNOR_SHUTDOWN
    with _GOV_LOCK:
        _GOVERNOR_SHUTDOWN = True
        gov = _DEFAULT_GOVERNOR
    if gov is None:
        return {"closed": True, "remaining_active_workers": 0}
    return gov.shutdown(timeout=timeout)


__all__ = [
    "BackgroundTaskClass",
    "BoundedBackgroundGovernor",
    "BoundedWorkerHandle",
    "DEFAULT_CLASS_PRIORITY",
    "TaskCancellationToken",
    "TaskExecutionState",
    "get_background_governor",
    "reinitialize_background_governor",
    "shutdown_background_governor",
]
