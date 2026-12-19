"""Persistent request-count budgets for model transport calls.

The budget is deliberately enforced at network send boundaries, not at the
agent or capability layer. Reservations use SQLite ``BEGIN IMMEDIATE`` so a
concurrent request cannot observe the same free slot twice. The event table
lives beside the existing LLM usage ledger and stores identifiers and numeric
measurements only.
"""

from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager, contextmanager, suppress
from contextvars import ContextVar
from dataclasses import dataclass, field, replace
from enum import Enum
import os
from pathlib import Path
import sqlite3
import threading
import time
from typing import Any, Iterator
from urllib.parse import urljoin, urlsplit
import uuid

import httpx

from deeptutor.multi_user.campus import active_user, campus

from .exceptions import LLMConfigError, LLMError

_WORKER_INSTANCE_ID = f"w_{os.getpid()}_{uuid.uuid4().hex[:12]}"
_WORKER_PID = os.getpid()
_LEASE_TTL_SECONDS = 90.0
_HEARTBEAT_INTERVAL_SECONDS = 20.0
_LEGACY_ORPHAN_SECONDS = 600.0
_LIVE_INFLIGHT_REQUESTS: set[str] = set()
_LIVE_INFLIGHT_LOCK = threading.Lock()


def _track_live_request(request_id: str) -> None:
    if request_id:
        with _LIVE_INFLIGHT_LOCK:
            _LIVE_INFLIGHT_REQUESTS.add(request_id)


def _untrack_live_request(request_id: str) -> None:
    if request_id:
        with _LIVE_INFLIGHT_LOCK:
            _LIVE_INFLIGHT_REQUESTS.discard(request_id)


def _live_request_snapshot() -> set[str]:
    with _LIVE_INFLIGHT_LOCK:
        return set(_LIVE_INFLIGHT_REQUESTS)


def _pid_is_alive(pid: int | None) -> bool:
    if pid is None or pid <= 0:
        return False
    if os.name == "nt":
        import ctypes
        from ctypes import wintypes

        kernel32 = ctypes.windll.kernel32
        handle = kernel32.OpenProcess(0x1000, False, int(pid))
        if not handle:
            return False
        try:
            code = wintypes.DWORD()
            if not kernel32.GetExitCodeProcess(handle, ctypes.byref(code)):
                return False
            return int(code.value) == 259  # STILL_ACTIVE
        finally:
            kernel32.CloseHandle(handle)
    try:
        os.kill(int(pid), 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return False


class ModelRuntimeMode(str, Enum):
    NORMAL = "normal"
    OFFLINE_TEST = "offline_test"
    LIVE_TEST = "live_test"


class ModelBudgetPrecision(str, Enum):
    """How strongly a budget can observe outbound model network traffic.

    ``EXACT_NETWORK`` counts and bounds every actual HTTP request at the
    transport send boundary. ``INVOCATION_ONLY`` counts external SDK or CLI
    invocations whose internal network sends cannot be observed. ``UNKNOWN``
    indicates unverified or unrecognized providers/services whose HTTP transport
    governance has not been verified.
    """

    EXACT_NETWORK = "exact_network"
    INVOCATION_ONLY = "invocation_only"
    UNKNOWN = "unknown"


_TRUE_VALUES = frozenset({"1", "true", "yes", "on"})
_FALSE_VALUES = frozenset({"0", "false", "no", "off"})
_MODE_ALIASES = {
    "normal": ModelRuntimeMode.NORMAL,
    "prod": ModelRuntimeMode.NORMAL,
    "production": ModelRuntimeMode.NORMAL,
    "offline": ModelRuntimeMode.OFFLINE_TEST,
    "offline_test": ModelRuntimeMode.OFFLINE_TEST,
    "test": ModelRuntimeMode.OFFLINE_TEST,
    "live": ModelRuntimeMode.LIVE_TEST,
    "live_test": ModelRuntimeMode.LIVE_TEST,
}
_PRECISION_VALUES = {
    ModelBudgetPrecision.EXACT_NETWORK.value: ModelBudgetPrecision.EXACT_NETWORK,
    ModelBudgetPrecision.INVOCATION_ONLY.value: ModelBudgetPrecision.INVOCATION_ONLY,
}
_METADATA_GET_SUFFIXES = ("/models", "/api/tags")


def parse_budget_precision(value: Any) -> ModelBudgetPrecision:
    """Validate and normalize a configured budget precision."""
    if value is None:
        return ModelBudgetPrecision.EXACT_NETWORK
    if isinstance(value, ModelBudgetPrecision):
        return value
    if isinstance(value, bool) or not isinstance(value, str):
        raise ValueError("precision must be 'exact_network' or 'invocation_only'.")
    normalized = value.strip().lower()
    if not normalized:
        return ModelBudgetPrecision.EXACT_NETWORK
    resolved = _PRECISION_VALUES.get(normalized)
    if resolved is None:
        raise ValueError("precision must be 'exact_network' or 'invocation_only'.")
    return resolved


class ModelBudgetError(LLMError):
    """Base class for non-retryable model budget and runtime-mode rejections."""

    error_code = "model_budget_error"
    retryable = False


class ModelBudgetExceeded(ModelBudgetError):
    """A model request was rejected before it reached the network."""

    error_code = "model_budget_exhausted"
    retryable = False

    def __init__(
        self,
        message: str,
        *,
        reason: str,
        limit: int,
        used: int,
        service_type: str,
    ) -> None:
        super().__init__(message)
        self.reason = reason
        self.limit = limit
        self.used = used
        self.service_type = service_type


class ModelBudgetCapabilityError(ModelBudgetError):
    """An opaque SDK/CLI path cannot satisfy strict exact-network budgeting."""

    error_code = "model_budget_capability_unsupported"
    retryable = False

    def __init__(
        self,
        message: str,
        *,
        reason: str,
        provider_id: str,
        model_id: str = "",
        service_type: str = "llm",
        source: str = "",
        required_precision: str = ModelBudgetPrecision.EXACT_NETWORK.value,
        actual_precision: str = ModelBudgetPrecision.INVOCATION_ONLY.value,
    ) -> None:
        super().__init__(
            message,
            details={
                "reason": reason,
                "provider_id": provider_id,
                "model_id": model_id,
                "service_type": service_type,
                "source": source,
                "required_precision": required_precision,
                "actual_precision": actual_precision,
            },
            provider=provider_id or None,
        )
        self.reason = reason
        self.provider_id = provider_id
        self.model_id = model_id
        self.service_type = service_type
        self.source = source
        self.required_precision = required_precision
        self.actual_precision = actual_precision


class ModelRuntimeModeError(ModelBudgetError, LLMConfigError):
    """The trusted runtime mode environment variable holds an invalid value."""

    error_code = "model_runtime_mode_invalid"
    retryable = False

    def __init__(self, message: str, *, variable: str, raw_value: str) -> None:
        super().__init__(
            message,
            details={"variable": variable, "value": raw_value},
        )
        self.variable = variable
        self.raw_value = raw_value


class ModelBudgetReservationError(ModelBudgetError):
    """A reservation no longer authorizes a network send."""

    error_code = "model_budget_reservation_invalid"
    retryable = False

    def __init__(self, request_id: str, *, reason: str) -> None:
        super().__init__(
            f"Model request reservation {request_id or '(missing)'} cannot be "
            f"used for sending: {reason}.",
            details={"reason": reason, "request_id": request_id},
        )
        self.reason = reason
        self.request_id = request_id


class ModelBudgetContextMissing(ModelBudgetError):
    """A governed model send was attempted outside a server-owned call scope."""

    error_code = "model_budget_context_missing"
    retryable = False

    def __init__(self, message: str = "A governed model request has no call context.") -> None:
        super().__init__(message)


def _walk_exception_chain(exc: BaseException) -> Iterator[BaseException]:
    pending: list[BaseException] = [exc]
    seen: set[int] = set()
    while pending:
        current = pending.pop()
        if id(current) in seen:
            continue
        seen.add(id(current))
        yield current
        nested = getattr(current, "exceptions", ())
        if isinstance(nested, tuple):
            pending.extend(
                item for item in nested if isinstance(item, BaseException)
            )
        if current.__cause__ is not None:
            pending.append(current.__cause__)
        if current.__context__ is not None:
            pending.append(current.__context__)


def budget_error_from(exc: BaseException) -> ModelBudgetError | None:
    """Recover any budget/runtime-mode rejection wrapped by an SDK."""
    for current in _walk_exception_chain(exc):
        if isinstance(current, ModelBudgetError):
            return current
    return None


def budget_exceeded_from(exc: BaseException) -> ModelBudgetExceeded | None:
    """Recover a budget rejection even after an SDK wraps transport errors."""
    for current in _walk_exception_chain(exc):
        if isinstance(current, ModelBudgetExceeded):
            return current
    return None


@dataclass(frozen=True, slots=True)
class BudgetConfig:
    enabled: bool = False
    llm_max_calls: int | None = None
    embedding_max_calls: int | None = None
    task_max_calls: int | None = None
    session_max_calls: int | None = None
    global_max_calls: int | None = 10_000
    test_run_max_calls: int | None = None
    live_max_calls: int | None = 0
    live_enabled: bool = False
    test_mode: bool = False
    reservation_ttl_seconds: int = 300
    precision: str = ModelBudgetPrecision.EXACT_NETWORK.value


@dataclass(frozen=True, slots=True)
class ModelCallContext:
    request_id: str
    logical_request_id: str = ""
    owner_id: str = "admin"
    user_id: str = ""
    session_id: str = ""
    turn_id: str = ""
    task_id: str = ""
    parent_request_id: str = ""
    correlation_id: str = ""
    task_kind: str = ""
    attempt_index: int = 0
    provider_id: str = ""
    model_id: str = ""
    profile_id: str = ""
    catalog_entry_id: str = ""
    canonical_model_key: str = ""
    service_type: str = "llm"
    source: str = ""
    background: bool = False
    retry: bool = False
    fallback: bool = False
    test_mode: bool = False
    runtime_mode: str = ModelRuntimeMode.NORMAL.value
    test_run_id: str = ""
    budget_precision: str = ModelBudgetPrecision.EXACT_NETWORK.value


@dataclass(slots=True)
class RequestSpan:
    context: ModelCallContext
    attempt_ids: list[str] = field(default_factory=list)
    sent_request_ids: list[str] = field(default_factory=list)
    last_request_id: str = ""
    last_sent_evidence: str = "unknown"
    last_failure_category: str = ""
    last_http_status: int | None = None
    last_budget_rejection_reason: str = ""


@dataclass(frozen=True, slots=True)
class Reservation:
    request_id: str
    context: ModelCallContext
    reserved_at: float
    tracked: bool = True


@dataclass(frozen=True, slots=True)
class SendAuthorization:
    request_id: str
    authorized: bool
    tracked: bool
    reason: str = ""


_current_context: ContextVar[ModelCallContext | None] = ContextVar(
    "model_budget_context", default=None
)
_current_span: ContextVar[RequestSpan | None] = ContextVar(
    "model_budget_span", default=None
)
_current_measurement_meter: ContextVar[Any | None] = ContextVar(
    "model_measurement_meter", default=None
)


def bind_measurement_meter(meter: Any) -> Any:
    """Bind the active CallMeasurement to this task's context."""
    return _current_measurement_meter.set(meter)


def reset_measurement_meter(token: Any) -> None:
    _current_measurement_meter.reset(token)


def _note_measurement_request(request_id: str, *, sent: bool) -> None:
    """Record a request ID on the current task-local meter only.

    Shared budget spans may be used by concurrent child calls; index slicing
    cannot tell which reservation belongs to which measurement. The ContextVar
    binding makes attribution exact per async task.
    """
    meter = _current_measurement_meter.get()
    if meter is None or not request_id:
        return
    attr = "budget_sent_request_ids" if sent else "budget_request_ids"
    values = getattr(meter, attr, None)
    if isinstance(values, list) and request_id not in values:
        values.append(request_id)
_current_test_run_id: ContextVar[str] = ContextVar(
    "model_budget_test_run_id", default=""
)


def model_runtime_mode() -> ModelRuntimeMode:
    """Resolve the execution mode from trusted process configuration.

    Unset environment variables preserve the ``NORMAL`` default. Any explicit
    non-empty invalid value fails closed with :class:`ModelRuntimeModeError`
    so a misspelled test mode can never silently fall back to ``NORMAL``.
    """
    raw_env = os.getenv("DEEPTUTOR_MODEL_RUNTIME_MODE", "")
    raw = raw_env.strip().lower()
    legacy_env = os.getenv("DEEPTUTOR_MODEL_BUDGET_TEST_MODE", "")
    legacy = legacy_env.strip().lower()

    if legacy and legacy not in _TRUE_VALUES and legacy not in _FALSE_VALUES:
        raise ModelRuntimeModeError(
            f"Invalid DEEPTUTOR_MODEL_BUDGET_TEST_MODE value: {legacy_env!r}. "
            "Expected a boolean flag (1/true/yes/on or 0/false/no/off).",
            variable="DEEPTUTOR_MODEL_BUDGET_TEST_MODE",
            raw_value=legacy_env,
        )

    if not raw:
        if legacy in _TRUE_VALUES:
            # Compatibility for pre-R1 runners. The setting is never read from
            # the user profile or a request payload.
            return ModelRuntimeMode.OFFLINE_TEST
        return ModelRuntimeMode.NORMAL

    mode = _MODE_ALIASES.get(raw)
    if mode is None:
        raise ModelRuntimeModeError(
            f"Invalid DEEPTUTOR_MODEL_RUNTIME_MODE value: {raw_env!r}. "
            "Expected normal, offline_test, or live_test.",
            variable="DEEPTUTOR_MODEL_RUNTIME_MODE",
            raw_value=raw_env,
        )

    if mode is ModelRuntimeMode.NORMAL and legacy in _TRUE_VALUES:
        return ModelRuntimeMode.OFFLINE_TEST
    return mode


def _effective_runtime_mode(
    context: ModelCallContext | None = None,
) -> ModelRuntimeMode:
    """Resolve the authoritative runtime mode, validating process config first."""
    process_mode = model_runtime_mode()
    if context is None:
        return process_mode
    raw_ctx = str(context.runtime_mode or "").strip().lower()
    ctx_mode = _MODE_ALIASES.get(raw_ctx)
    if ctx_mode is None:
        raise ModelRuntimeModeError(
            f"Invalid ModelCallContext.runtime_mode value: {context.runtime_mode!r}.",
            variable="ModelCallContext.runtime_mode",
            raw_value=str(context.runtime_mode),
        )
    if process_mode is not ModelRuntimeMode.NORMAL:
        return process_mode
    return ctx_mode


def live_test_authorized() -> bool:
    return (
        model_runtime_mode() is ModelRuntimeMode.LIVE_TEST
        and os.getenv("DEEPTUTOR_MODEL_LIVE_TEST_AUTHORIZED", "").strip().lower()
        in _TRUE_VALUES
    )


def current_test_run_id() -> str:
    return (
        _current_test_run_id.get()
        or os.getenv("DEEPTUTOR_MODEL_TEST_RUN_ID", "").strip()
    )


@contextmanager
def model_test_run_scope(run_id: str) -> Iterator[str]:
    """Scope model-call accounting to one independent test batch."""
    token = _current_test_run_id.set(str(run_id or "").strip())
    try:
        yield _current_test_run_id.get()
    finally:
        _current_test_run_id.reset(token)


def is_local_model_target(url: str | httpx.URL) -> bool:
    """Whether a model URL is an isolated loopback test target."""
    parsed = urlsplit(str(url))
    host = (parsed.hostname or "").strip().lower().rstrip(".")
    if not host:
        return False
    if host == "localhost" or host.endswith(".localhost"):
        return True
    try:
        import ipaddress

        address = ipaddress.ip_address(host)
    except ValueError:
        return False
    return address.is_loopback


def _is_exempt_metadata_request(request: httpx.Request) -> bool:
    """Only model/metrics discovery GETs are exempt from call accounting."""
    method = request.method.upper()
    if method not in {"GET", "HEAD"}:
        return False
    path = request.url.path.rstrip("/").lower()
    return any(path.endswith(suffix) for suffix in _METADATA_GET_SUFFIXES)


def budget_path() -> Path:
    """The existing account usage database, extended with request events."""
    from .usage_ledger import ledger_path

    if campus():
        from deeptutor.multi_user import paths

        return paths.SYSTEM_ROOT / "model-budget.sqlite3"
    return ledger_path()


def load_budget_config() -> BudgetConfig:
    from deeptutor.services.config.runtime_settings import load_model_budget_settings

    raw = load_model_budget_settings()
    return BudgetConfig(
        enabled=bool(raw["enabled"]),
        llm_max_calls=raw.get("llm_max_calls"),
        embedding_max_calls=raw.get("embedding_max_calls"),
        task_max_calls=raw.get("task_max_calls"),
        session_max_calls=raw.get("session_max_calls"),
        global_max_calls=raw.get("global_max_calls"),
        test_run_max_calls=raw.get("test_run_max_calls"),
        live_max_calls=raw.get("live_max_calls"),
        live_enabled=bool(raw.get("live_enabled")),
        test_mode=bool(raw.get("test_mode")),
        reservation_ttl_seconds=int(raw.get("reservation_ttl_seconds") or 300),
        precision=parse_budget_precision(raw.get("precision")).value,
    )


def strict_network_budget_required(
    config: BudgetConfig | None = None,
    *,
    mode: ModelRuntimeMode | None = None,
) -> bool:
    """Whether the current mode/config enforces exact HTTP send-count limits."""
    resolved_mode = mode if mode is not None else model_runtime_mode()
    resolved_config = config if config is not None else load_budget_config()
    if resolved_mode in {ModelRuntimeMode.OFFLINE_TEST, ModelRuntimeMode.LIVE_TEST}:
        return True
    if not resolved_config.enabled:
        return False
    return (
        parse_budget_precision(resolved_config.precision)
        is ModelBudgetPrecision.EXACT_NETWORK
    )


def _current_owner() -> tuple[str, str]:
    try:
        from deeptutor.multi_user.context import get_current_user_or_none

        user = get_current_user_or_none()
        if user is not None:
            return str(user.id or "anonymous"), str(user.id or "")
    except Exception:
        pass
    return "admin", ""


def build_model_call_context(
    *,
    provider_id: str = "",
    model_id: str = "",
    profile_id: str = "",
    catalog_entry_id: str = "",
    canonical_model_key: str = "",
    service_type: str = "llm",
    source: str = "",
    retry: bool = False,
    fallback: bool = False,
    test_mode: bool | None = None,
    parent_request_id: str = "",
    budget_precision: str = ModelBudgetPrecision.EXACT_NETWORK.value,
) -> ModelCallContext:
    """Create a server-owned context from the current turn scope."""
    owner_id, user_id = _current_owner()
    session_id = turn_id = task_id = ""
    correlation_id = ""
    task_kind = ""
    background = True
    try:
        from .metrics import current_usage

        usage = current_usage.get()
        if usage is not None:
            session_id = str(usage.session_id or "")
            turn_id = str(usage.turn_id or "")
            task_id = str(getattr(usage, "task_id", "") or turn_id)
            correlation_id = str(getattr(usage, "correlation_id", "") or "")
            task_kind = str(getattr(usage, "task_kind", "") or "")
            source = source or str(usage.source or "")
            owner_id = str(getattr(usage, "owner_id", "") or owner_id)
            user_id = str(getattr(usage, "user_id", "") or user_id)
            background = bool(getattr(usage, "background", False))
    except Exception:
        pass
    if not task_kind:
        try:
            from deeptutor.services.model_selection.tasks import current_task_kind

            task_kind = str(current_task_kind() or "")
        except Exception:
            pass
    runtime_mode = model_runtime_mode()
    if test_mode is True and runtime_mode is ModelRuntimeMode.NORMAL:
        # Internal test helpers may opt into isolation, but the public settings
        # API and ordinary clients never reach this argument.
        runtime_mode = ModelRuntimeMode.OFFLINE_TEST
    logical_request_id = f"mreq_{uuid.uuid4().hex}"
    return ModelCallContext(
        request_id=logical_request_id,
        logical_request_id=logical_request_id,
        owner_id=owner_id or "anonymous",
        user_id=user_id,
        session_id=session_id,
        turn_id=turn_id,
        task_id=task_id or turn_id,
        parent_request_id=parent_request_id,
        correlation_id=correlation_id,
        task_kind=task_kind,
        attempt_index=0,
        provider_id=provider_id,
        model_id=model_id,
        profile_id=str(profile_id or ""),
        catalog_entry_id=str(catalog_entry_id or ""),
        canonical_model_key=str(canonical_model_key or ""),
        service_type=(service_type or "llm").strip().lower(),
        source=source,
        background=background,
        retry=retry,
        fallback=fallback,
        test_mode=runtime_mode is not ModelRuntimeMode.NORMAL,
        runtime_mode=runtime_mode.value,
        test_run_id=current_test_run_id(),
        budget_precision=parse_budget_precision(budget_precision).value,
    )


def current_model_call_context() -> ModelCallContext | None:
    return _current_context.get()


def current_request_span() -> RequestSpan | None:
    return _current_span.get()


@contextmanager
def model_call_scope(
    *,
    provider_id: str = "",
    model_id: str = "",
    profile_id: str = "",
    catalog_entry_id: str = "",
    canonical_model_key: str = "",
    service_type: str = "llm",
    source: str = "",
    retry: bool = False,
    fallback: bool = False,
    test_mode: bool | None = None,
    budget_precision: str = ModelBudgetPrecision.EXACT_NETWORK.value,
) -> Iterator[RequestSpan]:
    """Bind one logical model call, creating a child for a different service."""
    resolved_precision = parse_budget_precision(budget_precision).value
    existing = _current_span.get()
    if existing is not None:
        same_service = existing.context.service_type == (
            service_type or existing.context.service_type
        )
        provider_matches = (
            not provider_id or provider_id == existing.context.provider_id
        )
        model_matches = not model_id or model_id == existing.context.model_id
        profile_matches = (
            not profile_id
            or not existing.context.profile_id
            or profile_id == existing.context.profile_id
        )
        entry_matches = (
            not catalog_entry_id
            or not existing.context.catalog_entry_id
            or catalog_entry_id == existing.context.catalog_entry_id
        )
        canonical_matches = (
            not canonical_model_key
            or not existing.context.canonical_model_key
            or canonical_model_key == existing.context.canonical_model_key
        )
        precision_matches = existing.context.budget_precision == resolved_precision
        if (
            same_service
            and provider_matches
            and model_matches
            and profile_matches
            and entry_matches
            and canonical_matches
            and precision_matches
        ):
            updated = existing.context
            if profile_id and not updated.profile_id:
                updated = replace(updated, profile_id=profile_id)
            if catalog_entry_id and not updated.catalog_entry_id:
                updated = replace(updated, catalog_entry_id=catalog_entry_id)
            if canonical_model_key and not updated.canonical_model_key:
                updated = replace(updated, canonical_model_key=canonical_model_key)
            if fallback and not updated.fallback:
                updated = replace(updated, fallback=True)
            if retry and not updated.retry:
                updated = replace(updated, retry=True)
            if source and source != updated.source:
                updated = replace(updated, source=source)
            existing.context = updated
            yield existing
            return

    context = build_model_call_context(
        provider_id=provider_id,
        model_id=model_id,
        profile_id=profile_id,
        catalog_entry_id=catalog_entry_id,
        canonical_model_key=canonical_model_key,
        service_type=service_type,
        source=source,
        retry=retry,
        fallback=fallback,
        test_mode=test_mode,
        parent_request_id=(
            existing.context.logical_request_id
            or existing.context.request_id
            if existing is not None
            else ""
        ),
        budget_precision=resolved_precision,
    )
    span = RequestSpan(context=context)
    context_token = _current_context.set(context)
    span_token = _current_span.set(span)
    try:
        yield span
    finally:
        _current_span.reset(span_token)
        _current_context.reset(context_token)


def mark_span_retry(*, fallback: bool = False) -> None:
    span = _current_span.get()
    if span is None:
        return
    span.context = replace(
        span.context,
        retry=True,
        fallback=span.context.fallback or fallback,
    )
    _current_context.set(span.context)


def _ensure_db(conn: sqlite3.Connection) -> None:
    conn.execute(
        """CREATE TABLE IF NOT EXISTS model_request_events (
            request_id TEXT PRIMARY KEY,
            logical_request_id TEXT NOT NULL,
            parent_request_id TEXT NOT NULL,
            reserved_at REAL NOT NULL,
            sent_at REAL,
            finished_at REAL,
            owner_id TEXT NOT NULL,
            user_id TEXT NOT NULL,
            session_id TEXT NOT NULL,
            turn_id TEXT NOT NULL,
            task_id TEXT NOT NULL,
            provider_id TEXT NOT NULL,
            model_id TEXT NOT NULL,
            profile_id TEXT NOT NULL DEFAULT '',
            catalog_entry_id TEXT NOT NULL DEFAULT '',
            canonical_model_key TEXT NOT NULL DEFAULT '',
            service_type TEXT NOT NULL,
            source TEXT NOT NULL,
            background INTEGER NOT NULL,
            retry INTEGER NOT NULL,
            fallback INTEGER NOT NULL,
            test_mode INTEGER NOT NULL,
            runtime_mode TEXT NOT NULL DEFAULT 'normal',
            test_run_id TEXT NOT NULL DEFAULT '',
            budget_precision TEXT NOT NULL DEFAULT 'exact_network',
            status TEXT NOT NULL,
            http_status INTEGER,
            rejection_reason TEXT,
            error_code TEXT,
            prompt_tokens INTEGER,
            completion_tokens INTEGER,
            total_tokens INTEGER,
            cache_read_input_tokens INTEGER,
            cache_creation_input_tokens INTEGER,
            reasoning_tokens INTEGER,
            estimated_prompt_tokens INTEGER,
            estimated_completion_tokens INTEGER,
            estimated_total_tokens INTEGER,
            duration_seconds REAL,
            usage_source TEXT,
            estimated INTEGER,
            correlation_id TEXT NOT NULL DEFAULT '',
            task_kind TEXT NOT NULL DEFAULT '',
            attempt_index INTEGER NOT NULL DEFAULT 0,
            failure_category TEXT NOT NULL DEFAULT '',
            sent_evidence TEXT NOT NULL DEFAULT 'unknown',
            token_usage_source TEXT NOT NULL DEFAULT 'unknown',
            retry_delay REAL,
            response_status TEXT NOT NULL DEFAULT '',
            total_elapsed REAL,
            partial_response INTEGER NOT NULL DEFAULT 0,
            cancellation_status TEXT NOT NULL DEFAULT 'none',
            budget_rejection_reason TEXT NOT NULL DEFAULT '',
            worker_instance_id TEXT NOT NULL DEFAULT '',
            worker_pid INTEGER,
            lease_expires_at REAL,
            last_heartbeat_at REAL,
            reclaimed_at REAL
        )"""
    )
    existing = {
        str(row[1]) for row in conn.execute("PRAGMA table_info(model_request_events)")
    }
    for column, ddl in (
        ("logical_request_id", "TEXT"),
        ("profile_id", "TEXT NOT NULL DEFAULT ''"),
        ("catalog_entry_id", "TEXT NOT NULL DEFAULT ''"),
        ("canonical_model_key", "TEXT NOT NULL DEFAULT ''"),
        ("runtime_mode", "TEXT NOT NULL DEFAULT 'normal'"),
        ("test_run_id", "TEXT NOT NULL DEFAULT ''"),
        ("budget_precision", "TEXT NOT NULL DEFAULT 'exact_network'"),
        ("estimated_prompt_tokens", "INTEGER"),
        ("estimated_completion_tokens", "INTEGER"),
        ("estimated_total_tokens", "INTEGER"),
        ("correlation_id", "TEXT NOT NULL DEFAULT ''"),
        ("task_kind", "TEXT NOT NULL DEFAULT ''"),
        ("attempt_index", "INTEGER NOT NULL DEFAULT 0"),
        ("failure_category", "TEXT NOT NULL DEFAULT ''"),
        ("sent_evidence", "TEXT NOT NULL DEFAULT 'unknown'"),
        ("token_usage_source", "TEXT NOT NULL DEFAULT 'unknown'"),
        ("retry_delay", "REAL"),
        ("response_status", "TEXT NOT NULL DEFAULT ''"),
        ("total_elapsed", "REAL"),
        ("partial_response", "INTEGER NOT NULL DEFAULT 0"),
        ("cancellation_status", "TEXT NOT NULL DEFAULT 'none'"),
        ("budget_rejection_reason", "TEXT NOT NULL DEFAULT ''"),
        ("worker_instance_id", "TEXT NOT NULL DEFAULT ''"),
        ("worker_pid", "INTEGER"),
        ("lease_expires_at", "REAL"),
        ("last_heartbeat_at", "REAL"),
        ("reclaimed_at", "REAL"),
    ):
        if column not in existing:
            conn.execute(
                f"ALTER TABLE model_request_events ADD COLUMN {column} {ddl}"  # nosec B608
            )
    conn.execute(
        "UPDATE model_request_events "
        "SET logical_request_id = request_id "
        "WHERE logical_request_id IS NULL OR logical_request_id = ''"
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_model_requests_time "
        "ON model_request_events(reserved_at)"
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_model_requests_scope "
        "ON model_request_events(owner_id, session_id, task_id, service_type, status)"
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_model_requests_run "
        "ON model_request_events(test_run_id, sent_at, status)"
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_model_requests_inflight "
        "ON model_request_events(sent_at, finished_at)"
    )


def _connect(path: Path) -> sqlite3.Connection:
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path, timeout=30, isolation_level=None)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA busy_timeout=30000")
    # Concurrent first-use processes can briefly contend for the one-time WAL
    # conversion. The busy timeout protects normal transactions; WAL is an
    # optimization and must not turn a valid request into a hard failure.
    with suppress(sqlite3.OperationalError):
        conn.execute("PRAGMA journal_mode=WAL")
    return conn


def _count_sql(scope: str, context: ModelCallContext) -> tuple[str, tuple[Any, ...]]:
    # `sent_at` is immutable evidence that bytes may have crossed the wire.
    # Status is mutable business metadata and must never decide consumption.
    # An active reservation continues to hold capacity until it is sent,
    # cancelled, or reclaimed after expiry.
    base = (
        "SELECT COUNT(*) FROM model_request_events "
        "WHERE (sent_at IS NOT NULL OR status = 'reserved')"
    )
    args: list[Any] = []
    clauses: list[str] = []
    if campus():
        # Shanghai midnight. Pending reservations retain their slots across midnight.
        clauses.append("(sent_at >= ? OR status = 'reserved')")
        args.append(int((time.time() + 28800) // 86400) * 86400 - 28800)
    if scope != "global":
        clauses.append("owner_id = ?")
        args.append(context.owner_id)
    if scope == "service":
        clauses.append("service_type = ?")
        args.append(context.service_type)
    elif scope == "task":
        if not context.task_id:
            return base + " AND 0", ()
        clauses.append("task_id = ?")
        args.append(context.task_id)
    elif scope == "session":
        if not context.session_id:
            return base + " AND 0", ()
        clauses.append("session_id = ?")
        args.append(context.session_id)
    elif scope == "test_run":
        if not context.test_run_id:
            return base + " AND 0", ()
        clauses.append("test_run_id = ?")
        args.append(context.test_run_id)
    elif scope == "global":
        pass
    elif scope == "live":
        clauses.append("runtime_mode = ?")
        args.append(ModelRuntimeMode.LIVE_TEST.value)
    return base + (" AND " + " AND ".join(clauses) if clauses else ""), tuple(args)


def _count_requested_scope(
    conn: sqlite3.Connection,
    scope: str,
    context: ModelCallContext,
) -> int:
    sql, args = _count_sql(scope, context)
    return int(conn.execute(sql, args).fetchone()[0])


def _record_rejection(
    conn: sqlite3.Connection,
    context: ModelCallContext,
    *,
    reason: str,
    now: float,
    error_code: str = ModelBudgetExceeded.error_code,
) -> None:
    failure_cat = (
        "CAPABILITY_REJECTED"
        if error_code == ModelBudgetCapabilityError.error_code
        else "BUDGET_EXHAUSTED"
    )
    row = _event_values(context, now)
    row.update(
        {
            "status": "rejected",
            "rejection_reason": reason,
            "budget_rejection_reason": reason,
            "error_code": error_code,
            "failure_category": failure_cat,
            "sent_evidence": "not_sent",
            "token_usage_source": "not_sent",
            "response_status": "rejected",
        }
    )
    _insert_event(conn, row)
    active_span = _current_span.get()
    if active_span is not None:
        active_span.last_sent_evidence = "not_sent"
        active_span.last_failure_category = failure_cat
        active_span.last_budget_rejection_reason = reason


def _record_capability_rejection(
    context: ModelCallContext,
    *,
    reason: str,
    error_code: str = ModelBudgetCapabilityError.error_code,
) -> None:
    now = time.time()
    path = budget_path()
    conn = _connect(path)
    try:
        conn.execute("BEGIN IMMEDIATE")
        _ensure_db(conn)
        _record_rejection(
            conn,
            context,
            reason=reason,
            now=now,
            error_code=error_code,
        )
        conn.execute("COMMIT")
    except BaseException:
        with suppress(Exception):
            conn.execute("ROLLBACK")
        raise
    finally:
        conn.close()


def _event_values(context: ModelCallContext, now: float) -> dict[str, Any]:
    return {
        "request_id": context.request_id,
        "logical_request_id": context.logical_request_id or context.request_id,
        "parent_request_id": (
            context.parent_request_id
            or context.logical_request_id
            or context.request_id
        ),
        "reserved_at": now,
        "sent_at": None,
        "finished_at": None,
        "owner_id": context.owner_id,
        "user_id": context.user_id,
        "session_id": context.session_id,
        "turn_id": context.turn_id,
        "task_id": context.task_id,
        "provider_id": context.provider_id,
        "model_id": context.model_id,
        "profile_id": context.profile_id,
        "catalog_entry_id": context.catalog_entry_id,
        "canonical_model_key": context.canonical_model_key,
        "service_type": context.service_type,
        "source": context.source,
        "background": int(context.background),
        "retry": int(context.retry),
        "fallback": int(context.fallback),
        "test_mode": int(context.test_mode),
        "runtime_mode": context.runtime_mode,
        "test_run_id": context.test_run_id,
        "budget_precision": context.budget_precision,
        "status": "reserved",
        "http_status": None,
        "rejection_reason": None,
        "error_code": None,
        "prompt_tokens": None,
        "completion_tokens": None,
        "total_tokens": None,
        "cache_read_input_tokens": None,
        "cache_creation_input_tokens": None,
        "reasoning_tokens": None,
        "estimated_prompt_tokens": None,
        "estimated_completion_tokens": None,
        "estimated_total_tokens": None,
        "duration_seconds": None,
        "usage_source": None,
        "estimated": None,
        "correlation_id": context.correlation_id,
        "task_kind": context.task_kind,
        "attempt_index": int(context.attempt_index),
        "failure_category": "",
        "sent_evidence": "unknown",
        "token_usage_source": "unknown",
        "retry_delay": None,
        "response_status": "",
        "total_elapsed": None,
        "partial_response": 0,
        "cancellation_status": "none",
        "budget_rejection_reason": "",
        "worker_instance_id": _WORKER_INSTANCE_ID,
        "worker_pid": _WORKER_PID,
        "lease_expires_at": now + _LEASE_TTL_SECONDS,
        "last_heartbeat_at": now,
        "reclaimed_at": None,
    }


def _insert_event(conn: sqlite3.Connection, values: dict[str, Any]) -> None:
    columns = list(values)
    conn.execute(
        f"INSERT INTO model_request_events ({','.join(columns)}) "
        f"VALUES ({','.join('?' for _ in columns)})",
        tuple(values[column] for column in columns),
    )


def _enforce_live_test_policy(config: BudgetConfig) -> None:
    mode = model_runtime_mode()
    if mode is not ModelRuntimeMode.LIVE_TEST:
        return
    if not live_test_authorized():
        raise ModelBudgetExceeded(
            "LIVE_TEST model calls require explicit server-side authorization.",
            reason="live_test_not_authorized",
            limit=int(config.live_max_calls or 0),
            used=0,
            service_type="llm",
        )
    if config.live_max_calls is None:
        raise ModelBudgetExceeded(
            "LIVE_TEST requires a finite non-zero live_max_calls limit.",
            reason="live_test_budget_required",
            limit=0,
            used=0,
            service_type="llm",
        )


def heartbeat_request(
    request_id: str,
    *,
    lease_seconds: float | None = None,
    now: float | None = None,
) -> bool:
    """Refresh the lease on one live in-flight request so active long streams stay protected."""
    if not request_id:
        return False
    path = budget_path()
    if not path.exists():
        return False
    ts = float(now if now is not None else time.time())
    ttl = float(_LEASE_TTL_SECONDS if lease_seconds is None else lease_seconds)
    conn = _connect(path)
    try:
        conn.execute("BEGIN IMMEDIATE")
        _ensure_db(conn)
        cur = conn.execute(
            """UPDATE model_request_events
               SET last_heartbeat_at = ?, lease_expires_at = ?
               WHERE request_id = ? AND finished_at IS NULL""",
            (ts, ts + ttl, request_id),
        )
        conn.execute("COMMIT")
        return cur.rowcount == 1
    except BaseException:
        with suppress(Exception):
            conn.execute("ROLLBACK")
        raise
    finally:
        conn.close()


def _reclaim_orphaned_inflight_in_conn(
    conn: sqlite3.Connection,
    *,
    startup: bool = False,
    now: float | None = None,
    legacy_orphan_seconds: float | None = None,
) -> dict[str, int]:
    ts = float(now if now is not None else time.time())
    legacy_ttl = float(
        _LEGACY_ORPHAN_SECONDS if legacy_orphan_seconds is None else legacy_orphan_seconds
    )
    rows = conn.execute(
        """SELECT request_id, worker_instance_id, worker_pid,
                  sent_at, lease_expires_at, last_heartbeat_at
           FROM model_request_events
           WHERE sent_at IS NOT NULL AND finished_at IS NULL"""
    ).fetchall()
    live_ids = _live_request_snapshot()
    crashed_reclaimed = 0
    expired_reclaimed = 0
    for row in rows:
        req_id = str(row["request_id"])
        worker_inst = str(row["worker_instance_id"] or "")
        worker_pid = row["worker_pid"]
        sent_at = float(row["sent_at"])
        lease_exp = row["lease_expires_at"]
        is_current_worker = worker_inst == _WORKER_INSTANCE_ID
        if is_current_worker and req_id in live_ids:
            if lease_exp is None or float(lease_exp) >= ts:
                continue
        new_status = ""
        err_code = ""
        fail_cat = ""
        if worker_inst:
            pid_alive = _pid_is_alive(int(worker_pid)) if worker_pid is not None else False
            if worker_pid is not None and not pid_alive:
                new_status = "worker_crashed_after_send"
                err_code = "worker_crashed_after_send"
                fail_cat = "worker_crashed"
            elif startup and not is_current_worker and (worker_pid is None or int(worker_pid) == _WORKER_PID):
                new_status = "worker_crashed_after_send"
                err_code = "worker_crashed_after_send"
                fail_cat = "worker_crashed"
            elif lease_exp is not None and float(lease_exp) < ts:
                if not is_current_worker or req_id not in live_ids:
                    new_status = "inflight_lease_expired"
                    err_code = "inflight_lease_expired"
                    fail_cat = "unknown_external_state"
        else:
            if startup or sent_at < ts - legacy_ttl:
                new_status = "inflight_lease_expired"
                err_code = "legacy_inflight_reclaimed"
                fail_cat = "unknown_external_state"
        if not new_status:
            continue
        cur = conn.execute(
            """UPDATE model_request_events
               SET status = ?,
                   finished_at = ?,
                   reclaimed_at = ?,
                   error_code = COALESCE(NULLIF(error_code, ''), ?),
                   failure_category = CASE
                       WHEN COALESCE(failure_category, '') = '' THEN ?
                       ELSE failure_category
                   END
               WHERE request_id = ? AND finished_at IS NULL""",
            (new_status, ts, ts, err_code, fail_cat, req_id),
        )
        if cur.rowcount == 1:
            if new_status == "worker_crashed_after_send":
                crashed_reclaimed += 1
            else:
                expired_reclaimed += 1
    return {
        "worker_crashed_after_send": crashed_reclaimed,
        "inflight_lease_expired": expired_reclaimed,
        "total": crashed_reclaimed + expired_reclaimed,
    }


def reclaim_orphaned_inflight_requests(
    conn: sqlite3.Connection | None = None,
    *,
    startup: bool = False,
    now: float | None = None,
    legacy_orphan_seconds: float | None = None,
) -> dict[str, int]:
    """Release concurrency slots held by dead workers or expired in-flight leases.

    Never deletes rows or clears ``sent_at``, ``sent_evidence``, or token/cost
    fields; keeps active streaming requests with healthy heartbeats untouched.
    """
    if conn is not None:
        return _reclaim_orphaned_inflight_in_conn(
            conn,
            startup=startup,
            now=now,
            legacy_orphan_seconds=legacy_orphan_seconds,
        )
    path = budget_path()
    if not path.exists():
        return {"worker_crashed_after_send": 0, "inflight_lease_expired": 0, "total": 0}
    own = _connect(path)
    try:
        own.execute("BEGIN IMMEDIATE")
        _ensure_db(own)
        result = _reclaim_orphaned_inflight_in_conn(
            own,
            startup=startup,
            now=now,
            legacy_orphan_seconds=legacy_orphan_seconds,
        )
        own.execute("COMMIT")
        return result
    except BaseException:
        with suppress(Exception):
            own.execute("ROLLBACK")
        raise
    finally:
        own.close()


def _reclaim_expired(
    conn: sqlite3.Connection,
    *,
    now: float,
    ttl_seconds: int,
) -> None:
    conn.execute(
        """UPDATE model_request_events
           SET status = 'cancelled_before_send', finished_at = ?,
               error_code = 'reservation_expired'
           WHERE status = 'reserved'
             AND sent_at IS NULL
             AND reserved_at < ?""",
        (now, now - ttl_seconds),
    )
    _reclaim_orphaned_inflight_in_conn(conn, startup=False, now=now)


def _campus_guard(config, request_id):
    user = active_user()
    if (not config.enabled or config.precision != "exact_network"
            or not config.global_max_calls or os.getenv("CAMPUS_MODEL_STOP", "0") != "0"
            or budget_path().with_suffix(".stop").exists()):
        raise ModelBudgetReservationError(request_id, reason="campus_model_disabled")
    return user.id


def _campus_limits(conn, context):
    for scope, limit, owner, active in (
        ("user_daily", 100, True, False),
        ("user_parallel", 2, True, True),
        ("deployment_parallel", 8, False, True),
    ):
        if active:
            query = ("SELECT COUNT(*) FROM model_request_events WHERE "
                     "(status='reserved' OR (sent_at IS NOT NULL AND finished_at IS NULL))")
            args = ()
            if owner:
                query += " AND owner_id=?"
                args = (context.owner_id,)
            used = conn.execute(query, args).fetchone()[0]
        else:
            used = _count_requested_scope(conn, "user", context)
        if used >= limit:
            raise ModelBudgetExceeded("Campus model quota reached", reason=scope,
                                      limit=limit, used=used, service_type=context.service_type)


def reserve_request(
    *,
    context: ModelCallContext | None = None,
    span: RequestSpan | None = None,
    meter: Any = None,
    precision: str | ModelBudgetPrecision | None = None,
) -> Reservation:
    """Atomically reserve one network attempt before the transport sends it."""
    active_span = span or _current_span.get()
    base_context = (
        context
        or (active_span.context if active_span is not None else None)
        or _current_context.get()
        or build_model_call_context()
    )
    config = load_budget_config()
    if campus():
        uid = _campus_guard(config, base_context.request_id)
        base_context = replace(base_context, owner_id=uid, user_id=uid)
    mode = _effective_runtime_mode(base_context)
    resolved_precision = (
        parse_budget_precision(precision).value
        if precision is not None
        else parse_budget_precision(base_context.budget_precision).value
    )
    _enforce_live_test_policy(config)
    tracking_enabled = config.enabled or mode is ModelRuntimeMode.LIVE_TEST
    if not tracking_enabled:
        request_id = f"mreq_{uuid.uuid4().hex}"
        attempt_idx = len(active_span.attempt_ids) if active_span is not None else 0
        if active_span is not None:
            active_span.attempt_ids.append(request_id)
            active_span.last_request_id = request_id
        _note_measurement_request(request_id, sent=False)
        if meter is not None:
            values = getattr(meter, "budget_request_ids", None)
            if isinstance(values, list) and request_id not in values:
                values.append(request_id)
        return Reservation(
            request_id,
            replace(
                base_context,
                request_id=request_id,
                logical_request_id=base_context.logical_request_id
                or base_context.request_id,
                attempt_index=attempt_idx,
                budget_precision=resolved_precision,
            ),
            time.time(),
            tracked=False,
        )

    attempt_idx = len(active_span.attempt_ids) if active_span is not None else 0
    attempt_context = replace(
        base_context,
        request_id=f"mreq_{uuid.uuid4().hex}",
        logical_request_id=base_context.logical_request_id or base_context.request_id,
        parent_request_id=(
            base_context.parent_request_id
            or base_context.logical_request_id
            or base_context.request_id
        ),
        attempt_index=attempt_idx,
        retry=bool(base_context.retry or attempt_idx > 0),
        runtime_mode=mode.value,
        test_mode=mode is not ModelRuntimeMode.NORMAL,
        test_run_id=base_context.test_run_id or current_test_run_id(),
        budget_precision=resolved_precision,
    )
    now = time.time()
    path = budget_path()
    conn = _connect(path)
    try:
        conn.execute("BEGIN IMMEDIATE")
        _ensure_db(conn)
        _reclaim_expired(
            conn,
            now=now,
            ttl_seconds=config.reservation_ttl_seconds,
        )
        if campus():
            _campus_limits(conn, attempt_context)
        checks = [
            (
                "service",
                config.embedding_max_calls
                if base_context.service_type == "embedding"
                else config.llm_max_calls,
            ),
            ("task", config.task_max_calls),
            ("session", config.session_max_calls),
            ("global", config.global_max_calls),
            (
                "test_run",
                config.test_run_max_calls if attempt_context.test_run_id else None,
            ),
            (
                "live",
                config.live_max_calls
                if mode is ModelRuntimeMode.LIVE_TEST
                else None,
            ),
        ]
        for scope, limit in checks:
            if limit is None:
                continue
            used = _count_requested_scope(conn, scope, attempt_context)
            if used >= limit:
                reason = f"{scope}_budget_exhausted"
                _record_rejection(conn, attempt_context, reason=reason, now=now)
                conn.execute("COMMIT")
                raise ModelBudgetExceeded(
                    (
                        f"Model request budget exhausted ({scope}: {used}/{limit} "
                        f"{base_context.service_type} calls)."
                    ),
                    reason=reason,
                    limit=limit,
                    used=used,
                    service_type=base_context.service_type,
                )
        values = _event_values(attempt_context, now)
        values["status"] = "reserved"
        _insert_event(conn, values)
        conn.execute("COMMIT")
    except ModelBudgetExceeded:
        raise
    except BaseException:
        with suppress(Exception):
            conn.execute("ROLLBACK")
        raise
    finally:
        conn.close()

    if active_span is not None:
        active_span.attempt_ids.append(attempt_context.request_id)
        active_span.last_request_id = attempt_context.request_id
    _track_live_request(attempt_context.request_id)
    _note_measurement_request(attempt_context.request_id, sent=False)
    if meter is not None:
        values = getattr(meter, "budget_request_ids", None)
        if isinstance(values, list) and attempt_context.request_id not in values:
            values.append(attempt_context.request_id)
    return Reservation(attempt_context.request_id, attempt_context, now, tracked=True)


def update_request(
    request_id: str,
    *,
    status: str | None = None,
    http_status: int | None = None,
    error_code: str | None = None,
    failure_category: str | None = None,
    sent_evidence: str | None = None,
    response_status: str | None = None,
    cancellation_status: str | None = None,
    partial_response: bool | None = None,
    total_elapsed: float | None = None,
    retry_delay: float | None = None,
    finished: bool = False,
) -> None:
    if not request_id:
        return
    path = budget_path()
    if not path.exists():
        return
    now = time.time()
    updates = ["status = COALESCE(?, status)"]
    values: list[Any] = [status]
    if http_status is not None:
        updates.append("http_status = ?")
        values.append(http_status)
    if error_code is not None:
        updates.append("error_code = ?")
        values.append(error_code)
    if failure_category is not None:
        updates.append("failure_category = ?")
        values.append(failure_category)
    if sent_evidence is not None:
        updates.append("sent_evidence = ?")
        values.append(sent_evidence)
    if response_status is not None:
        updates.append("response_status = ?")
        values.append(response_status)
    if cancellation_status is not None:
        updates.append("cancellation_status = ?")
        values.append(cancellation_status)
    if partial_response is not None:
        updates.append("partial_response = ?")
        values.append(int(bool(partial_response)))
    if total_elapsed is not None:
        updates.append("total_elapsed = ?")
        values.append(float(total_elapsed))
    if retry_delay is not None:
        updates.append("retry_delay = ?")
        values.append(float(retry_delay))
    if finished:
        updates.append("finished_at = ?")
        values.append(now)
    values.append(request_id)
    conn = _connect(path)
    try:
        conn.execute("BEGIN IMMEDIATE")
        _ensure_db(conn)
        conn.execute(
            f"UPDATE model_request_events SET {', '.join(updates)} WHERE request_id = ?",
            tuple(values),
        )
        conn.execute("COMMIT")
    except BaseException:
        with suppress(Exception):
            conn.execute("ROLLBACK")
        raise
    finally:
        conn.close()
    if finished:
        _untrack_live_request(request_id)


def mark_request_sent(
    request_id: str,
    *,
    tracked: bool | None = None,
) -> SendAuthorization:
    """Atomically convert one live reservation into immutable send evidence.

    The update is conditional on the row still being ``reserved``, unsent and
    unexpired. A caller must not perform the network operation unless this
    function returns an authorized result.
    """
    if not request_id:
        raise ModelBudgetReservationError("", reason="missing_request_id")
    config = load_budget_config()
    mode = model_runtime_mode()
    _enforce_live_test_policy(config)
    tracking_enabled = (
        config.enabled or mode is ModelRuntimeMode.LIVE_TEST
        if tracked is None
        else tracked
    )
    if campus():
        uid = _campus_guard(config, request_id)
        if not tracking_enabled:
            raise ModelBudgetReservationError(request_id, reason="untracked")
    if not tracking_enabled:
        return SendAuthorization(
            request_id=request_id,
            authorized=True,
            tracked=False,
            reason="budget_disabled",
        )
    path = budget_path()
    if not path.exists():
        raise ModelBudgetReservationError(request_id, reason="database_missing")
    now = time.time()
    conn = _connect(path)
    try:
        conn.execute("BEGIN IMMEDIATE")
        _ensure_db(conn)
        row = conn.execute(
            """SELECT owner_id, status, sent_at, reserved_at, error_code
               FROM model_request_events WHERE request_id = ?""",
            (request_id,),
        ).fetchone()
        if campus() and row and row["owner_id"] != uid:
            raise ModelBudgetReservationError(request_id, reason="wrong_owner")
        if row is None:
            conn.execute("ROLLBACK")
            raise ModelBudgetReservationError(request_id, reason="reservation_missing")
        if row["sent_at"] is not None or row["status"] == "sent":
            conn.execute("ROLLBACK")
            raise ModelBudgetReservationError(request_id, reason="already_sent")
        if row["status"] != "reserved":
            reason = (
                "reservation_expired"
                if row["error_code"] == "reservation_expired"
                else (
                    "reservation_cancelled"
                    if row["status"] == "cancelled_before_send"
                    else f"illegal_status:{row['status']}"
                )
            )
            conn.execute("ROLLBACK")
            raise ModelBudgetReservationError(request_id, reason=reason)
        if float(row["reserved_at"]) < now - config.reservation_ttl_seconds:
            conn.execute(
                """UPDATE model_request_events
                   SET status = 'cancelled_before_send', finished_at = ?,
                       error_code = 'reservation_expired'
                   WHERE request_id = ? AND sent_at IS NULL""",
                (now, request_id),
            )
            conn.execute("COMMIT")
            raise ModelBudgetReservationError(request_id, reason="reservation_expired")
        cursor = conn.execute(
            """UPDATE model_request_events
               SET status = 'sent',
                   sent_at = ?,
                   worker_instance_id = ?,
                   worker_pid = ?,
                   last_heartbeat_at = ?,
                   lease_expires_at = ?
               WHERE request_id = ? AND status = 'reserved'
                 AND sent_at IS NULL AND reserved_at >= ?""",
            (
                now,
                _WORKER_INSTANCE_ID,
                _WORKER_PID,
                now,
                now + _LEASE_TTL_SECONDS,
                request_id,
                now - config.reservation_ttl_seconds,
            ),
        )
        if cursor.rowcount != 1:
            conn.execute("ROLLBACK")
            raise ModelBudgetReservationError(
                request_id,
                reason="authorization_conflict",
            )
        conn.execute("COMMIT")
    finally:
        conn.close()
    _track_live_request(request_id)
    return SendAuthorization(
        request_id=request_id,
        authorized=True,
        tracked=True,
    )


def cancel_request(
    request_id: str,
    *,
    sent: bool = False,
    reason: str = "cancelled",
    failure_category: str | None = None,
    sent_evidence: str | None = None,
    cancellation_status: str | None = None,
    total_elapsed: float | None = None,
) -> None:
    if not request_id:
        return
    path = budget_path()
    if not path.exists():
        return
    now = time.time()
    conn = _connect(path)
    try:
        conn.execute("BEGIN IMMEDIATE")
        _ensure_db(conn)
        conn.execute(
            """UPDATE model_request_events
               SET status = CASE
                       WHEN sent_at IS NOT NULL OR status = 'sent'
                       THEN 'cancelled_after_send'
                       ELSE 'cancelled_before_send'
                   END,
                   finished_at = COALESCE(finished_at, ?),
                   error_code = COALESCE(error_code, ?),
                   failure_category = CASE
                       WHEN ? != '' THEN ?
                       ELSE failure_category END,
                   sent_evidence = CASE
                       WHEN ? != '' THEN ?
                       WHEN sent_at IS NOT NULL OR status = 'sent' THEN 'exact_network_sent'
                       ELSE 'not_sent' END,
                   cancellation_status = CASE
                       WHEN ? != '' THEN ?
                       ELSE cancellation_status END,
                   total_elapsed = COALESCE(?, total_elapsed)
               WHERE request_id = ?
                 AND status NOT IN (
                     'success', 'usage_unknown', 'usage_estimated',
                     'cancelled_before_send', 'cancelled_after_send'
                 )""",
            (
                now,
                reason,
                failure_category or "",
                failure_category or "",
                sent_evidence or "",
                sent_evidence or "",
                cancellation_status or "",
                cancellation_status or "",
                total_elapsed,
                request_id,
            ),
        )
        conn.execute("COMMIT")
    except BaseException:
        with suppress(Exception):
            conn.execute("ROLLBACK")
        raise
    finally:
        conn.close()
    _untrack_live_request(request_id)


def settle_usage(
    request_id: str,
    record: dict[str, Any],
    *,
    status: str = "success",
) -> None:
    """Attach provider usage to the final attempt without duplicating it."""
    if not request_id:
        return
    path = budget_path()
    if not path.exists():
        return
    measured = any(
        record.get(key) is not None
        for key in ("prompt_tokens", "completion_tokens", "total_tokens")
    )
    estimated = bool(record.get("estimated")) and measured
    usage_known = measured and not estimated
    if status in {"completed", "success", "sent", "streaming"}:
        resolved_status = (
            "success"
            if usage_known
            else ("usage_estimated" if estimated else "usage_unknown")
        )
    else:
        resolved_status = status
    token_values = (
        (
            record.get("prompt_tokens"),
            record.get("completion_tokens"),
            record.get("total_tokens"),
        )
        if usage_known
        else (None, None, None)
    )
    estimated_values = (
        (
            record.get("prompt_tokens"),
            record.get("completion_tokens"),
            record.get("total_tokens"),
        )
        if estimated
        else (None, None, None)
    )
    usage_source = (
        "provider"
        if usage_known
        else ("estimated" if estimated else "unknown")
    )
    conn = _connect(path)
    try:
        conn.execute("BEGIN IMMEDIATE")
        _ensure_db(conn)
        conn.execute(
            """UPDATE model_request_events SET
               status = CASE
                   WHEN ? = 'usage_unknown'
                        AND status IN ('success', 'usage_estimated')
                   THEN status
                   ELSE ?
               END,
               finished_at = COALESCE(finished_at, ?),
               prompt_tokens = CASE
                   WHEN ? = 1 AND prompt_tokens IS NULL THEN ?
                   ELSE prompt_tokens END,
               completion_tokens = CASE
                   WHEN ? = 1 AND completion_tokens IS NULL THEN ?
                   ELSE completion_tokens END,
               total_tokens = CASE
                   WHEN ? = 1 AND total_tokens IS NULL THEN ?
                   ELSE total_tokens END,
               estimated_prompt_tokens = CASE
                   WHEN ? = 1 AND COALESCE(usage_source, '') != 'provider'
                        AND estimated_prompt_tokens IS NULL THEN ?
                   ELSE estimated_prompt_tokens END,
               estimated_completion_tokens = CASE
                   WHEN ? = 1 AND COALESCE(usage_source, '') != 'provider'
                        AND estimated_completion_tokens IS NULL THEN ?
                   ELSE estimated_completion_tokens END,
               estimated_total_tokens = CASE
                   WHEN ? = 1 AND COALESCE(usage_source, '') != 'provider'
                        AND estimated_total_tokens IS NULL THEN ?
                   ELSE estimated_total_tokens END,
               cache_read_input_tokens = COALESCE(?, cache_read_input_tokens),
               cache_creation_input_tokens = COALESCE(?, cache_creation_input_tokens),
               reasoning_tokens = COALESCE(?, reasoning_tokens),
               duration_seconds = COALESCE(?, duration_seconds),
               usage_source = CASE
                   WHEN usage_source = 'provider' THEN 'provider'
                   WHEN ? = 'provider' THEN 'provider'
                   ELSE COALESCE(usage_source, ?)
               END,
               estimated = CASE
                   WHEN usage_source = 'provider' THEN 0
                   ELSE COALESCE(estimated, ?)
               END,
               token_usage_source = CASE
                   WHEN usage_source = 'provider' THEN 'provider'
                   WHEN ? = 'provider' THEN 'provider'
                   ELSE COALESCE(NULLIF(token_usage_source, 'unknown'), ?)
               END,
               failure_category = CASE
                   WHEN ? != '' THEN ?
                   ELSE failure_category
               END,
               partial_response = CASE
                   WHEN ? = 1 THEN 1
                   ELSE partial_response
               END,
               cancellation_status = CASE
                   WHEN ? != '' THEN ?
                   ELSE cancellation_status
               END
               WHERE request_id = ?""",
            (
                resolved_status,
                resolved_status,
                time.time(),
                1 if usage_known else 0,
                token_values[0],
                1 if usage_known else 0,
                token_values[1],
                1 if usage_known else 0,
                token_values[2],
                1 if estimated else 0,
                estimated_values[0],
                1 if estimated else 0,
                estimated_values[1],
                1 if estimated else 0,
                estimated_values[2],
                record.get("cache_read_input_tokens"),
                record.get("cache_creation_input_tokens"),
                record.get("reasoning_tokens"),
                record.get("duration_seconds"),
                usage_source,
                usage_source,
                int(estimated),
                usage_source,
                str(record.get("token_usage_source") or usage_source),
                str(record.get("failure_category") or ""),
                str(record.get("failure_category") or ""),
                1 if record.get("partial_response") else 0,
                str(record.get("cancellation_status") or ""),
                str(record.get("cancellation_status") or ""),
                request_id,
            ),
        )
        conn.execute("COMMIT")
    except BaseException:
        with suppress(Exception):
            conn.execute("ROLLBACK")
        raise
    finally:
        conn.close()
    _untrack_live_request(request_id)


def request_records(
    start_at: float = 0,
    end_at: float = 9_999_999_999,
    *,
    path: Path | None = None,
) -> list[dict[str, Any]]:
    if campus():
        return request_records_readonly(start_at, end_at, path=path)
    path = path or budget_path()
    if not path.exists():
        return []
    conn = _connect(path)
    try:
        _ensure_db(conn)
        rows = conn.execute(
            """SELECT * FROM model_request_events
               WHERE reserved_at >= ? AND reserved_at < ?
               ORDER BY reserved_at, request_id""",
            (start_at, end_at),
        ).fetchall()
        return [dict(row) for row in rows]
    finally:
        conn.close()


def request_records_readonly(
    start_at: float = 0,
    end_at: float = 9_999_999_999,
    *,
    path: Path | None = None,
    owner_id: str | None = None,
    include_unowned_legacy: bool = True,
) -> list[dict[str, Any]]:
    """Strict file-read-only query for ``model_request_events`` (zero writes/migrations)."""
    if campus():
        owner_id = active_user().id
        include_unowned_legacy = False
        path = budget_path()
    path = path or budget_path()
    if not path.exists():
        return []
    conn = sqlite3.connect(f"{path.as_uri()}?mode=ro", uri=True, timeout=5)
    conn.row_factory = sqlite3.Row
    try:
        has_table = conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='model_request_events'"
        ).fetchone()
        if not has_table:
            return []
        if owner_id is not None:
            owner_clause = (
                "(owner_id = ? OR owner_id = '')"
                if include_unowned_legacy
                else "owner_id = ?"
            )
            rows = conn.execute(
                f"""SELECT * FROM model_request_events
                   WHERE reserved_at >= ? AND reserved_at < ?
                     AND {owner_clause}
                   ORDER BY reserved_at, request_id""",  # nosec B608 - fixed clause
                (start_at, end_at, owner_id),
            ).fetchall()
        else:
            rows = conn.execute(
                """SELECT * FROM model_request_events
                   WHERE reserved_at >= ? AND reserved_at < ?
                   ORDER BY reserved_at, request_id""",
                (start_at, end_at),
            ).fetchall()
        return [dict(row) for row in rows]
    finally:
        conn.close()


def budget_status(
    *,
    context: ModelCallContext | None = None,
) -> dict[str, Any]:
    context = context or build_model_call_context()
    config = load_budget_config()
    mode = _effective_runtime_mode(context)
    authorized = live_test_authorized()
    configured_precision = parse_budget_precision(config.precision)
    exact_network_enforced = strict_network_budget_required(config, mode=mode)
    if mode in {ModelRuntimeMode.OFFLINE_TEST, ModelRuntimeMode.LIVE_TEST}:
        effective_precision = ModelBudgetPrecision.EXACT_NETWORK.value
    elif config.enabled:
        effective_precision = configured_precision.value
    else:
        effective_precision = "unrestricted"
    if exact_network_enforced:
        precision_note = (
            "Strict exact_network budget enforcement is active: actual HTTP "
            "model sends are bounded and opaque SDK/CLI paths are refused."
        )
    elif config.enabled and configured_precision is ModelBudgetPrecision.INVOCATION_ONLY:
        precision_note = (
            "Explicit invocation_only budget mode is active: opaque SDK/CLI "
            "invocations are counted, but hidden internal network retries or "
            "sub-requests inside those runtimes are not observable."
        )
    else:
        precision_note = (
            "Model request budget is disabled in NORMAL mode; original SDK, "
            "CLI, and subagent paths run without budget restrictions."
        )
    path = budget_path()
    scopes: dict[str, Any] = {}
    limits = {
        "llm": config.llm_max_calls,
        "embedding": config.embedding_max_calls,
        "task": config.task_max_calls,
        "session": config.session_max_calls,
        "global": config.global_max_calls,
        "test_run": config.test_run_max_calls if context.test_run_id else None,
        "live": config.live_max_calls if mode is ModelRuntimeMode.LIVE_TEST else None,
    }
    usage_counts = {scope: 0 for scope in limits}
    if path.exists():
        conn = _connect(path)
        try:
            _ensure_db(conn)
            _reclaim_expired(
                conn,
                now=time.time(),
                ttl_seconds=config.reservation_ttl_seconds,
            )
            for scope in limits:
                count_scope = "service" if scope in {"llm", "embedding"} else scope
                scoped_context = (
                    replace(context, service_type=scope)
                    if scope in {"llm", "embedding"}
                    else context
                )
                usage_counts[scope] = _count_requested_scope(
                    conn,
                    count_scope,
                    scoped_context,
                )
        finally:
            conn.close()
    for scope, limit in limits.items():
        used = usage_counts[scope]
        enforced = (
            mode is ModelRuntimeMode.LIVE_TEST
            if scope == "live"
            else config.enabled
        )
        scopes[scope] = {
            "limit": limit,
            "used": used,
            "remaining": None if limit is None else max(0, limit - used),
            "exhausted": limit is not None and used >= limit,
            "enforced": enforced,
        }
    mode_blocked = False
    mode_reason = ""
    if mode is ModelRuntimeMode.LIVE_TEST:
        if not authorized:
            mode_blocked = True
            mode_reason = "live_test_not_authorized"
        elif config.live_max_calls is None:
            mode_blocked = True
            mode_reason = "live_test_budget_required"
    return {
        "enabled": config.enabled or mode is ModelRuntimeMode.LIVE_TEST,
        "configured_enabled": config.enabled,
        "precision": effective_precision,
        "configured_precision": configured_precision.value,
        "exact_network_enforced": exact_network_enforced,
        "opaque_providers_allowed": (
            not exact_network_enforced and mode is not ModelRuntimeMode.OFFLINE_TEST
        ),
        "precision_note": precision_note,
        "runtime_mode": mode.value,
        "live_test_authorized": authorized,
        "mode_blocked": mode_blocked,
        "mode_blocked_reason": mode_reason,
        "test_mode": context.test_mode,
        "test_run_id": context.test_run_id,
        "scope": {
            "owner_id": context.owner_id,
            "session_id": context.session_id,
            "task_id": context.task_id,
            "global": "current account usage.sqlite3 (not the whole deployment)",
        },
        "scopes": scopes,
    }


def _count_requested_scope_readonly(
    conn: sqlite3.Connection,
    scope: str,
    context: ModelCallContext,
    *,
    active_after: float,
) -> int:
    """Count active budget reservations/sends without mutating or migrating SQLite."""
    base = (
        "SELECT COUNT(*) FROM model_request_events "
        "WHERE (sent_at IS NOT NULL OR (status = 'reserved' AND reserved_at >= ?))"
    )
    args: list[Any] = [active_after]
    clauses: list[str] = []
    if campus():
        clauses.append("(sent_at >= ? OR status = 'reserved')")
        args.append(int((time.time() + 28800) // 86400) * 86400 - 28800)
    if scope != "global":
        clauses.append("owner_id = ?")
        args.append(context.owner_id)
    if scope == "service":
        clauses.append("service_type = ?")
        args.append(context.service_type)
    elif scope == "task":
        if not context.task_id:
            return 0
        clauses.append("task_id = ?")
        args.append(context.task_id)
    elif scope == "session":
        if not context.session_id:
            return 0
        clauses.append("session_id = ?")
        args.append(context.session_id)
    elif scope == "test_run":
        if not context.test_run_id:
            return 0
        clauses.append("test_run_id = ?")
        args.append(context.test_run_id)
    elif scope == "global":
        pass
    elif scope == "live":
        clauses.append("runtime_mode = ?")
        args.append(ModelRuntimeMode.LIVE_TEST.value)
    sql = base + (" AND " + " AND ".join(clauses) if clauses else "")
    return int(conn.execute(sql, tuple(args)).fetchone()[0])


def budget_status_readonly(
    *,
    context: ModelCallContext | None = None,
) -> dict[str, Any]:
    """Strict file-read-only RequestBudget status query (zero SQLite writes/migrations/reservations)."""
    context = context or build_model_call_context()
    config = load_budget_config()
    mode = _effective_runtime_mode(context)
    authorized = live_test_authorized()
    configured_precision = parse_budget_precision(config.precision)
    exact_network_enforced = strict_network_budget_required(config, mode=mode)
    if mode in {ModelRuntimeMode.OFFLINE_TEST, ModelRuntimeMode.LIVE_TEST}:
        effective_precision = ModelBudgetPrecision.EXACT_NETWORK.value
    elif config.enabled:
        effective_precision = configured_precision.value
    else:
        effective_precision = "unrestricted"
    if exact_network_enforced:
        precision_note = (
            "Strict exact_network budget enforcement is active: actual HTTP "
            "model sends are bounded and opaque SDK/CLI paths are refused."
        )
    elif config.enabled and configured_precision is ModelBudgetPrecision.INVOCATION_ONLY:
        precision_note = (
            "Explicit invocation_only budget mode is active: opaque SDK/CLI "
            "invocations are counted, but hidden internal network retries or "
            "sub-requests inside those runtimes are not observable."
        )
    else:
        precision_note = (
            "Model request budget is disabled in NORMAL mode; original SDK, "
            "CLI, and subagent paths run without budget restrictions."
        )

    path = budget_path()
    limits = {
        "llm": config.llm_max_calls,
        "embedding": config.embedding_max_calls,
        "task": config.task_max_calls,
        "session": config.session_max_calls,
        "global": config.global_max_calls,
        "test_run": config.test_run_max_calls if context.test_run_id else None,
        "live": config.live_max_calls if mode is ModelRuntimeMode.LIVE_TEST else None,
    }
    usage_counts = {scope: 0 for scope in limits}
    if path.exists():
        conn = sqlite3.connect(f"{path.as_uri()}?mode=ro", uri=True, timeout=5)
        conn.row_factory = sqlite3.Row
        try:
            has_table = conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='model_request_events'"
            ).fetchone()
            if has_table:
                active_after = time.time() - max(1, int(config.reservation_ttl_seconds))
                for scope in limits:
                    count_scope = "service" if scope in {"llm", "embedding"} else scope
                    scoped_context = (
                        replace(context, service_type=scope)
                        if scope in {"llm", "embedding"}
                        else context
                    )
                    usage_counts[scope] = _count_requested_scope_readonly(
                        conn,
                        count_scope,
                        scoped_context,
                        active_after=active_after,
                    )
        finally:
            conn.close()

    context_missing_scopes: list[str] = []
    if config.enabled:
        if config.task_max_calls is not None and not context.task_id:
            context_missing_scopes.append("task")
        if config.session_max_calls is not None and not context.session_id:
            context_missing_scopes.append("session")
        if config.test_run_max_calls is not None and not context.test_run_id:
            context_missing_scopes.append("test_run")

    scopes: dict[str, Any] = {}
    for scope, limit in limits.items():
        used = usage_counts[scope]
        enforced = (
            mode is ModelRuntimeMode.LIVE_TEST
            if scope == "live"
            else config.enabled
        )
        missing_ctx = scope in context_missing_scopes
        scopes[scope] = {
            "limit": limit,
            "used": None if missing_ctx else used,
            "remaining": None if (limit is None or missing_ctx) else max(0, limit - used),
            "exhausted": False if missing_ctx else (limit is not None and used >= limit),
            "enforced": enforced,
            "context_missing": missing_ctx,
        }

    mode_blocked = False
    mode_reason = ""
    if mode is ModelRuntimeMode.LIVE_TEST:
        if not authorized:
            mode_blocked = True
            mode_reason = "live_test_not_authorized"
        elif config.live_max_calls is None:
            mode_blocked = True
            mode_reason = "live_test_budget_required"
    return {
        "enabled": config.enabled or mode is ModelRuntimeMode.LIVE_TEST,
        "configured_enabled": config.enabled,
        "precision": effective_precision,
        "configured_precision": configured_precision.value,
        "exact_network_enforced": exact_network_enforced,
        "opaque_providers_allowed": (
            not exact_network_enforced and mode is not ModelRuntimeMode.OFFLINE_TEST
        ),
        "precision_note": precision_note,
        "runtime_mode": mode.value,
        "live_test_authorized": authorized,
        "mode_blocked": mode_blocked,
        "mode_blocked_reason": mode_reason,
        "test_mode": context.test_mode,
        "test_run_id": context.test_run_id,
        "strict_readonly_query": True,
        "ledger_write_performed": False,
        "context_missing_scopes": context_missing_scopes,
        "scope": {
            "owner_id": context.owner_id,
            "session_id": context.session_id,
            "task_id": context.task_id,
            "global": "current account usage.sqlite3 (not the whole deployment)",
        },
        "scopes": scopes,
    }


def _transport_proxy_url(transport: httpx.AsyncBaseTransport) -> str | None:
    """Return the configured proxy URL on an HTTPX transport, if any."""
    pool = getattr(transport, "_pool", None)
    if pool is None:
        return None
    proxy_url = getattr(pool, "_proxy_url", None)
    if proxy_url is None:
        return None
    if isinstance(proxy_url, str):
        return proxy_url.strip() or None
    raw_host = getattr(proxy_url, "host", None)
    raw_scheme = getattr(proxy_url, "scheme", None)
    port = getattr(proxy_url, "port", None)
    if raw_host is not None:
        host = (
            raw_host.decode("ascii", errors="ignore")
            if isinstance(raw_host, (bytes, bytearray))
            else str(raw_host)
        ).strip()
        scheme = (
            raw_scheme.decode("ascii", errors="ignore")
            if isinstance(raw_scheme, (bytes, bytearray))
            else str(raw_scheme or "http")
        ).strip() or "http"
        if ":" in host and not host.startswith("["):
            host = f"[{host}]"
        port_part = f":{port}" if port is not None else ""
        return f"{scheme}://{host}{port_part}"
    text = str(proxy_url).strip()
    return text or None


def enforce_metadata_discovery_policy(
    url: str | httpx.URL = "",
    *,
    opaque: bool = False,
    service_type: str = "model",
) -> ModelRuntimeMode:
    """Enforce runtime-mode network isolation and authorization for catalog probes.

    Budget exemption for model metadata discovery does not exempt network
    isolation in ``OFFLINE_TEST`` or authorization in ``LIVE_TEST``.
    """
    mode = model_runtime_mode()
    if mode is ModelRuntimeMode.OFFLINE_TEST:
        if opaque or not is_local_model_target(url):
            raise ModelBudgetExceeded(
                "OFFLINE_TEST refused a non-loopback model target.",
                reason="offline_external_model_blocked",
                limit=0,
                used=0,
                service_type=service_type,
            )
    elif mode is ModelRuntimeMode.LIVE_TEST:
        _enforce_live_test_policy(load_budget_config())
    return mode


def enforce_external_budget_policy(
    *,
    provider_id: str,
    model_id: str,
    service_type: str = "llm",
    source: str = "external-runtime",
) -> ModelBudgetPrecision:
    """Validate whether an opaque SDK/CLI path may execute before starting it."""
    mode = model_runtime_mode()
    if mode is ModelRuntimeMode.OFFLINE_TEST:
        raise ModelBudgetExceeded(
            "OFFLINE_TEST does not permit opaque external SDK or CLI invocation.",
            reason="offline_external_model_blocked",
            limit=0,
            used=0,
            service_type=service_type,
        )
    config = load_budget_config()
    _enforce_live_test_policy(config)
    if mode is ModelRuntimeMode.LIVE_TEST:
        rejection_context = build_model_call_context(
            provider_id=provider_id,
            model_id=model_id,
            service_type=service_type,
            source=source,
            budget_precision=ModelBudgetPrecision.INVOCATION_ONLY.value,
        )
        _record_capability_rejection(
            rejection_context,
            reason="live_test_requires_exact_network_budget",
        )
        raise ModelBudgetCapabilityError(
            f"LIVE_TEST enforces an exact network-send cap and refuses opaque "
            f"provider '{provider_id}' ({source}) before execution.",
            reason="live_test_requires_exact_network_budget",
            provider_id=provider_id,
            model_id=model_id,
            service_type=service_type,
            source=source,
        )
    configured_precision = parse_budget_precision(config.precision)
    if config.enabled and configured_precision is ModelBudgetPrecision.EXACT_NETWORK:
        rejection_context = build_model_call_context(
            provider_id=provider_id,
            model_id=model_id,
            service_type=service_type,
            source=source,
            budget_precision=ModelBudgetPrecision.INVOCATION_ONLY.value,
        )
        _record_capability_rejection(
            rejection_context,
            reason="opaque_transport_not_supported_in_exact_budget",
        )
        raise ModelBudgetCapabilityError(
            f"Strict exact_network model budget refuses opaque provider "
            f"'{provider_id}' ({source}) before execution because internal "
            "HTTP sends cannot be observed. Select precision='invocation_only' "
            "explicitly to allow invocation-level governance.",
            reason="opaque_transport_not_supported_in_exact_budget",
            provider_id=provider_id,
            model_id=model_id,
            service_type=service_type,
            source=source,
        )
    return ModelBudgetPrecision.INVOCATION_ONLY


class _CampusStream(httpx.AsyncByteStream):
    """Keep the concurrency slot until the response is consumed or closed."""

    def __init__(self, stream, request_id):
        self.stream = stream
        self.request_id = request_id
        self._hb_task = None
        if request_id:
            with suppress(RuntimeError):
                self._hb_task = asyncio.create_task(self._heartbeat_loop())

    async def _heartbeat_loop(self) -> None:
        while self.request_id:
            await asyncio.sleep(_HEARTBEAT_INTERVAL_SECONDS)
            if not self.request_id:
                break
            await asyncio.to_thread(heartbeat_request, self.request_id)

    async def __aiter__(self):
        try:
            async for part in self.stream:
                active_user()
                yield part
        finally:
            await self.aclose()

    async def aclose(self):
        if self._hb_task is not None:
            self._hb_task.cancel()
            with suppress(BaseException):
                await self._hb_task
            self._hb_task = None
        if self.request_id:
            request_id, self.request_id = self.request_id, ""
            try:
                await self.stream.aclose()
            finally:
                update_request(request_id, finished=True)


def _campus_request(request, service_type):
    """Restrict hosted inference to bounded OpenAI-compatible JSON requests."""
    import json

    def reject():
        raise ModelBudgetExceeded("Unbounded campus request", reason="campus_request_size",
                                  limit=4096, used=0, service_type=service_type)
    try:
        body = request.content
        if len(body) > 8 * 1024 * 1024:
            reject()
        payload = json.loads(body)
    except (httpx.RequestNotRead, ValueError):
        reject()
    if not isinstance(payload, dict) or request.method != "POST":
        reject()
    path = request.url.path.rstrip("/")
    if path.endswith("/embeddings"):
        if len(body) > 256 * 1024:
            reject()
        return request
    if path.endswith("/responses"):
        key = "max_output_tokens"
    elif path.endswith("/chat/completions"):
        key = "max_completion_tokens" if "max_completion_tokens" in payload else "max_tokens"
    else:
        reject()
    if payload.get("n", 1) != 1 or "best_of" in payload:
        reject()
    for field in ("max_tokens", "max_output_tokens", "max_completion_tokens"):
        if field in payload or field == key:
            value = payload.get(field, 4096)
            if type(value) is not int or value <= 0:
                reject()
            payload[field] = min(value, 4096)
    headers = request.headers.copy()
    for name in ("content-length", "transfer-encoding"):
        headers.pop(name, None)
    return httpx.Request(request.method, request.url, headers=headers,
                         json=payload, extensions=request.extensions)


class GovernedAsyncTransport(httpx.AsyncBaseTransport):
    """Count every real HTTP send made by SDK and raw-httpx clients."""

    def __init__(self, transport: httpx.AsyncBaseTransport) -> None:
        self._transport = transport

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        from deeptutor.multi_user.execution import checkpoint

        checkpoint()
        # 1. Determine trusted runtime mode first (invalid mode fails closed).
        context = _current_context.get()
        mode = _effective_runtime_mode(context)
        service_type = context.service_type if context is not None else "model"

        # 2. Enforce mode-specific network target, proxy, and authorization checks
        # BEFORE metadata budget exemption.
        if mode is ModelRuntimeMode.OFFLINE_TEST:
            if not is_local_model_target(request.url):
                raise ModelBudgetExceeded(
                    "OFFLINE_TEST refused a non-loopback model target.",
                    reason="offline_external_model_blocked",
                    limit=0,
                    used=0,
                    service_type=service_type,
                )
            proxy_url = _transport_proxy_url(self._transport)
            if proxy_url is not None and not is_local_model_target(proxy_url):
                raise ModelBudgetExceeded(
                    "OFFLINE_TEST refused to route a model request through a "
                    "non-loopback proxy.",
                    reason="offline_external_proxy_blocked",
                    limit=0,
                    used=0,
                    service_type=service_type,
                )
        config = load_budget_config()
        if mode is ModelRuntimeMode.LIVE_TEST:
            _enforce_live_test_policy(config)

        # 3. Legitimate metadata discovery probes (GET/HEAD /models) are exempt
        # from inference call accounting once mode policy has been satisfied.
        if _is_exempt_metadata_request(request):
            return await self._transport.handle_async_request(request)

        # 4. Non-metadata requests require a server-owned call context when
        # budgets or test isolation modes are active.
        if context is None:
            if campus() or config.enabled or mode is not ModelRuntimeMode.NORMAL:
                raise ModelBudgetContextMissing()
            return await self._transport.handle_async_request(request)

        # 5. Atomically reserve and authorize one exact HTTP send.
        if campus():
            request = _campus_request(request, service_type)
        reservation = reserve_request(precision=ModelBudgetPrecision.EXACT_NETWORK)
        active_span = _current_span.get()
        started_mono = time.monotonic()
        async def _request_lease_heartbeat() -> None:
            while True:
                await asyncio.sleep(_HEARTBEAT_INTERVAL_SECONDS)
                await asyncio.to_thread(heartbeat_request, reservation.request_id)

        hb_task = asyncio.create_task(_request_lease_heartbeat())
        try:
            mark_request_sent(
                reservation.request_id,
                tracked=reservation.tracked,
            )
            if active_span is not None:
                active_span.sent_request_ids.append(reservation.request_id)
                active_span.last_sent_evidence = "exact_network_sent"
            _note_measurement_request(reservation.request_id, sent=True)
            checkpoint()
            try:
                response = await self._transport.handle_async_request(request)
            finally:
                hb_task.cancel()
                with suppress(BaseException):
                    await hb_task
            try:
                checkpoint()
            except Exception:
                await response.aclose()
                raise
            elapsed = time.monotonic() - started_mono
            fail_cat = ""
            if response.status_code >= 400:
                from deeptutor.services.llm.reliability.error_classifier import classify_failure

                fail_cat = classify_failure(
                    RuntimeError(f"HTTP {response.status_code}"),
                    http_status=response.status_code,
                    response_headers=response.headers,
                    network_sent=True,
                    sent_evidence="exact_network_sent",
                ).category.value
            if active_span is not None:
                active_span.last_http_status = response.status_code
                active_span.last_failure_category = fail_cat
            update_request(
                reservation.request_id,
                status="success" if response.status_code < 400 else "failed",
                http_status=response.status_code,
                error_code=(
                    None if response.status_code < 400 else f"http_{response.status_code}"
                ),
                failure_category=fail_cat,
                sent_evidence="exact_network_sent",
                response_status=f"http_{response.status_code}",
                total_elapsed=elapsed,
                finished=not campus(),
            )
            if campus():
                if response.is_closed:
                    update_request(reservation.request_id, finished=True)
                else:
                    response.stream = _CampusStream(response.stream, reservation.request_id)
            return response
        except BaseException as exc:
            if not hb_task.done():
                hb_task.cancel()
                with suppress(BaseException):
                    await hb_task
            elapsed = time.monotonic() - started_mono
            from deeptutor.services.llm.reliability.error_classifier import classify_failure

            classified = classify_failure(
                exc,
                network_sent=True,
                sent_evidence="exact_network_sent",
            )
            if active_span is not None:
                active_span.last_failure_category = classified.category.value
            cancel_status = (
                "cancelled_after_send"
                if classified.category.value == "USER_CANCELLED"
                else "none"
            )
            cancel_request(
                reservation.request_id,
                sent=True,
                reason=type(exc).__name__,
                failure_category=classified.category.value,
                sent_evidence="exact_network_sent",
                cancellation_status=cancel_status,
                total_elapsed=elapsed,
            )
            raise

    async def aclose(self) -> None:
        await self._transport.aclose()


def governed_async_client(
    *,
    timeout: Any = None,
    verify: bool | Any = True,
    **kwargs: Any,
) -> httpx.AsyncClient:
    mode = model_runtime_mode()
    if mode is ModelRuntimeMode.OFFLINE_TEST and "trust_env" not in kwargs:
        # Isolate offline test clients from ambient HTTP_PROXY/HTTPS_PROXY
        # environment variables without affecting NORMAL mode proxy behavior.
        kwargs["trust_env"] = False
    client = httpx.AsyncClient(timeout=timeout, verify=verify, **kwargs)
    _govern_client_transports(client)
    return client


def _govern_client_transports(client: httpx.AsyncClient) -> None:
    """Wrap the root transport and every mounted proxy/custom transport.

    HTTPX 0.28.1 chooses a transport from ``_mounts`` after URL matching.
    Wrapping only ``client._transport`` leaves explicit proxies, environment
    proxies and custom mounts outside the send boundary. These are the private
    fields covered by the installed-version regression tests; public proxy and
    ``trust_env`` behavior remains unchanged.
    """
    transport = getattr(client, "_transport", None)
    if transport is not None and not isinstance(transport, GovernedAsyncTransport):
        client._transport = GovernedAsyncTransport(transport)
    mounts = getattr(client, "_mounts", None)
    if isinstance(mounts, dict):
        for pattern, mounted in list(mounts.items()):
            if mounted is not None and not isinstance(
                mounted, GovernedAsyncTransport
            ):
                mounts[pattern] = GovernedAsyncTransport(mounted)


def governed_openai_http_client_kwargs(
    *,
    disable_ssl_verify: bool = False,
    **kwargs: Any,
) -> dict[str, Any]:
    return {
        "http_client": governed_async_client(
            verify=not disable_ssl_verify,
            **kwargs,
        )
    }


async def governed_metadata_get_json(
    url: str,
    *,
    headers: dict[str, str],
    params: dict[str, Any] | None = None,
    timeout_seconds: float = 30.0,
    disable_ssl_verify: bool = False,
    follow_redirects: bool = True,
    max_redirects: int = 5,
    service_type: str = "model",
    aiohttp_session_factory: Any = None,
    real_aiohttp_session_cls: Any = None,
    aiohttp_connector_factory: Any = None,
    aiohttp_timeout: Any = None,
    pass_allow_redirects: bool = True,
) -> tuple[int, Any]:
    """Perform a read-only metadata GET with per-hop offline/live policy checks.

    Real traffic executes over ``governed_async_client`` (HTTPX wrapped in
    ``GovernedAsyncTransport``) so every hop, redirect target, ambient proxy,
    and authorization gate is enforced before network I/O. If a test monkeypatches
    ``aiohttp.ClientSession``, falls back to that session with ``allow_redirects``
    disabled and validates every redirect target hop-by-hop.
    """
    mode = enforce_metadata_discovery_policy(url, service_type=service_type)
    use_httpx = (
        aiohttp_session_factory is None
        or real_aiohttp_session_cls is None
        or aiohttp_session_factory is real_aiohttp_session_cls
    )
    if use_httpx:
        async with governed_async_client(
            timeout=timeout_seconds,
            verify=not disable_ssl_verify,
            follow_redirects=follow_redirects,
            max_redirects=max_redirects,
        ) as client:
            response = await client.get(
                url,
                headers=headers,
                params=params or None,
            )
            payload: Any = None
            if response.status_code == 200:
                payload = response.json()
            return response.status_code, payload

    connector = (
        aiohttp_connector_factory()
        if callable(aiohttp_connector_factory)
        else None
    )
    current_url = url
    current_params = dict(params) if params else None
    async with aiohttp_session_factory(
        timeout=aiohttp_timeout,
        connector=connector,
        trust_env=mode is not ModelRuntimeMode.OFFLINE_TEST,
    ) as session:
        hops = (max_redirects + 1) if follow_redirects else 1
        for _ in range(hops):
            enforce_metadata_discovery_policy(
                current_url,
                service_type=service_type,
            )
            req_kwargs: dict[str, Any] = {"headers": headers}
            if current_params:
                req_kwargs["params"] = current_params
            if pass_allow_redirects:
                req_kwargs["allow_redirects"] = False
            async with session.get(current_url, **req_kwargs) as resp:
                status = int(getattr(resp, "status", 0))
                if follow_redirects and status in {301, 302, 303, 307, 308}:
                    resp_headers = getattr(resp, "headers", None) or {}
                    location = (
                        resp_headers.get("Location")
                        or resp_headers.get("location")
                        or ""
                    )
                    if not location:
                        return status, None
                    current_url = urljoin(current_url, str(location))
                    current_params = None
                    enforce_metadata_discovery_policy(
                        current_url,
                        service_type=service_type,
                    )
                    continue
                payload = await resp.json() if status == 200 else None
                return status, payload
        raise RuntimeError(f"Exceeded max metadata redirects ({max_redirects}).")


async def governed_external_call(
    call: Any,
    *,
    provider_id: str,
    model_id: str,
    service_type: str = "llm",
    source: str = "external-runtime",
    result_is_success: Any = None,
) -> Any:
    """Guard a provider SDK/subprocess whose internal sends are opaque.

    This counts one observable invocation. It is invocation-level governance:
    hidden retries or sends inside the SDK are not observable. Under strict
    ``exact_network`` budgets, ``LIVE_TEST``, or ``OFFLINE_TEST``, opaque
    invocations are refused before ``call`` is started.
    """
    precision = enforce_external_budget_policy(
        provider_id=provider_id,
        model_id=model_id,
        service_type=service_type,
        source=source,
    )
    with model_call_scope(
        provider_id=provider_id,
        model_id=model_id,
        service_type=service_type,
        source=source,
        budget_precision=precision.value,
    ) as span:
        reservation = reserve_request(precision=precision)
        started_mono = time.monotonic()
        try:
            mark_request_sent(
                reservation.request_id,
                tracked=reservation.tracked,
            )
            span.sent_request_ids.append(reservation.request_id)
            span.last_sent_evidence = "invocation_sent"
            _note_measurement_request(reservation.request_id, sent=True)
            result = await call()
            successful = (
                True
                if result_is_success is None
                else bool(result_is_success(result))
            )
            update_request(
                reservation.request_id,
                status="success" if successful else "failed",
                error_code=None if successful else "provider_result_error",
                sent_evidence="invocation_sent",
                response_status="ok" if successful else "error",
                total_elapsed=time.monotonic() - started_mono,
                finished=True,
            )
            return result
        except BaseException as exc:
            cancel_request(
                reservation.request_id,
                sent=True,
                reason=type(exc).__name__,
                sent_evidence="invocation_sent",
                total_elapsed=time.monotonic() - started_mono,
            )
            raise


@asynccontextmanager
async def governed_external_context(
    factory: Any,
    *,
    provider_id: str,
    model_id: str,
    service_type: str = "llm",
    source: str = "external-runtime",
):
    """Guard an SDK context manager whose HTTP stack cannot be injected."""
    precision = enforce_external_budget_policy(
        provider_id=provider_id,
        model_id=model_id,
        service_type=service_type,
        source=source,
    )
    with model_call_scope(
        provider_id=provider_id,
        model_id=model_id,
        service_type=service_type,
        source=source,
        budget_precision=precision.value,
    ) as span:
        reservation = reserve_request(precision=precision)
        started_mono = time.monotonic()
        try:
            mark_request_sent(
                reservation.request_id,
                tracked=reservation.tracked,
            )
            span.sent_request_ids.append(reservation.request_id)
            span.last_sent_evidence = "invocation_sent"
            _note_measurement_request(reservation.request_id, sent=True)
            async with factory() as value:
                yield value
            update_request(
                reservation.request_id,
                status="success",
                sent_evidence="invocation_sent",
                response_status="ok",
                total_elapsed=time.monotonic() - started_mono,
                finished=True,
            )
        except BaseException as exc:
            cancel_request(
                reservation.request_id,
                sent=True,
                reason=type(exc).__name__,
                sent_evidence="invocation_sent",
                total_elapsed=time.monotonic() - started_mono,
            )
            raise


__all__ = [
    "BudgetConfig",
    "GovernedAsyncTransport",
    "ModelBudgetCapabilityError",
    "ModelBudgetContextMissing",
    "ModelBudgetError",
    "ModelBudgetExceeded",
    "ModelBudgetPrecision",
    "ModelBudgetReservationError",
    "ModelCallContext",
    "ModelRuntimeMode",
    "ModelRuntimeModeError",
    "RequestSpan",
    "SendAuthorization",
    "budget_error_from",
    "budget_exceeded_from",
    "budget_path",
    "budget_status",
    "budget_status_readonly",
    "build_model_call_context",
    "cancel_request",
    "current_model_call_context",
    "current_request_span",
    "current_test_run_id",
    "enforce_external_budget_policy",
    "enforce_metadata_discovery_policy",
    "governed_async_client",
    "governed_external_call",
    "governed_external_context",
    "governed_metadata_get_json",
    "governed_openai_http_client_kwargs",
    "heartbeat_request",
    "is_local_model_target",
    "live_test_authorized",
    "load_budget_config",
    "mark_request_sent",
    "mark_span_retry",
    "model_call_scope",
    "model_runtime_mode",
    "model_test_run_scope",
    "parse_budget_precision",
    "reclaim_orphaned_inflight_requests",
    "request_records",
    "request_records_readonly",
    "reserve_request",
    "settle_usage",
    "strict_network_budget_required",
    "update_request",
]
