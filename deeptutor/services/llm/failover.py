"""Ordered provider fallback with bounded 3-state circuit breaker & failback (issue #2693 + Phase 02.6)."""

from __future__ import annotations

from collections import OrderedDict
from dataclasses import dataclass
import threading
import time
from typing import Any, Awaitable, Callable, Sequence

from deeptutor.services.llm.config import LLMConfig
from deeptutor.services.llm.reliability.circuit_breaker import (
    CircuitState,
    ProbeLease,
    config_isolation_fingerprint,
)
from deeptutor.services.llm.reliability.error_classifier import (
    FailureCategory,
    classify_failure,
)

#: Mirrors the catalog validation bound (four *fallbacks*). The chain itself is
#: the primary plus those, so five entries — the bound that keeps a failure
#: from multiplying the retry budget.
MAX_CANDIDATES = 5

#: Cooldowns. Rate limits honour their own hint; transport failures get a short
#: cooldown because they are often a blip; consecutive failures escalate.
RATE_LIMIT_COOLDOWN_S = 60.0
TRANSPORT_COOLDOWN_S = 30.0
COOLDOWN_LADDER_S = (60.0, 300.0, 900.0)
DEFAULT_MAX_HEALTH_ENTRIES = 1024

#: Trace metadata contract for a switch, so the loop/UI can render one notice.
SwitchHook = Callable[["SwitchReport"], Awaitable[None]]
CandidateValidator = Callable[["Candidate"], bool]


@dataclass(frozen=True, slots=True)
class Candidate:
    """One ``(profile, model)`` the request may run on."""

    profile_id: str
    model_id: str
    config: LLMConfig

    @property
    def key(self) -> tuple[str, str]:
        return (self.profile_id, self.model_id)

    @property
    def label(self) -> str:
        provider = getattr(self.config, "provider_name", "") or self.profile_id
        model = getattr(self.config, "model", "") or self.model_id
        return f"{provider} / {model}"


@dataclass(frozen=True, slots=True)
class SwitchReport:
    """Why a request moved on, and where to."""

    failed: Candidate
    next_candidate: Candidate | None
    reason: str
    error: str


@dataclass(slots=True)
class _Health:
    state: str = "closed"  # closed | cooling | half_open | disabled
    until: float = 0.0
    failures: int = 0
    in_flight_probes: int = 0


class ProviderHealthRegistry:
    """Bounded process-local cooldown & 3-state circuit breaker, keyed by owner, candidate, and config fingerprint.

    Keyed by owner + profile + model + config_fingerprint because:
    * a per-user API key that runs out of quota must not cool the same profile
      down for everybody else;
    * same model names under different profiles must never share circuit state;
    * rotating an API key or changing base URL immediately isolates stale OPEN
      or DISABLED state.
    """

    def __init__(
        self,
        clock: Callable[[], float] = time.monotonic,
        *,
        max_entries: int = DEFAULT_MAX_HEALTH_ENTRIES,
        failure_threshold: int = 1,
        max_half_open_probes: int = 1,
    ) -> None:
        self._clock = clock
        self._max_entries = max(16, int(max_entries))
        self._failure_threshold = max(1, int(failure_threshold))
        self._max_half_open_probes = max(1, int(max_half_open_probes))
        self._lock = threading.Lock()
        self._health: OrderedDict[tuple[str, str, str, str], _Health] = OrderedDict()

    def _key(self, owner: str, candidate: Candidate) -> tuple[str, str, str, str]:
        fp = config_isolation_fingerprint(getattr(candidate, "config", None))
        return (owner, candidate.profile_id, candidate.model_id, fp)

    def _touch_or_create_locked(self, key: tuple[str, str, str, str]) -> _Health:
        existing = self._health.get(key)
        if existing is not None:
            self._health.move_to_end(key)
            return existing
        while len(self._health) >= self._max_entries:
            # Prefer evicting non-active entries first
            evict_key = None
            for k, h in self._health.items():
                if h.in_flight_probes == 0:
                    evict_key = k
                    break
            if evict_key is None:
                break
            self._health.pop(evict_key, None)
        entry = _Health()
        self._health[key] = entry
        return entry

    def is_available(self, owner: str, candidate: Candidate) -> bool:
        with self._lock:
            key = self._key(owner, candidate)
            health = self._health.get(key)
            if health is None:
                return True
            if health.state == "closed":
                return True
            if health.state == "disabled":
                return False
            if health.state == "half_open":
                return health.in_flight_probes < self._max_half_open_probes
            if health.state == "cooling" and health.until <= self._clock():
                return health.in_flight_probes < self._max_half_open_probes
            return False

    def circuit_state_for(self, owner: str, candidate: Candidate) -> CircuitState:
        """Return explicit 3-state (+ DISABLED) circuit status."""
        with self._lock:
            health = self._health.get(self._key(owner, candidate))
            if health is None or health.state == "closed":
                return CircuitState.CLOSED
            if health.state == "disabled":
                return CircuitState.DISABLED
            if health.state == "half_open":
                return CircuitState.HALF_OPEN
            if health.state == "cooling":
                if health.until <= self._clock():
                    return CircuitState.HALF_OPEN
                return CircuitState.OPEN
            return CircuitState.CLOSED

    def try_acquire_probe(self, owner: str, candidate: Candidate) -> ProbeLease | None:
        """Acquire execution permission; caps concurrent HALF_OPEN recovery probes."""
        key = self._key(owner, candidate)
        with self._lock:
            health = self._health.get(key)
            if health is None or health.state == "closed":
                return ProbeLease(
                    owner=owner,
                    profile_id=candidate.profile_id,
                    model_id=candidate.model_id,
                    config_fingerprint=key[3],
                    is_half_open_probe=False,
                )
            if health.state == "disabled":
                return None
            if health.state == "cooling":
                if health.until > self._clock():
                    return None
                health.state = "half_open"
            if health.state == "half_open":
                if health.in_flight_probes >= self._max_half_open_probes:
                    return None
                health.in_flight_probes += 1
                self._health.move_to_end(key)
                return ProbeLease(
                    owner=owner,
                    profile_id=candidate.profile_id,
                    model_id=candidate.model_id,
                    config_fingerprint=key[3],
                    is_half_open_probe=True,
                )
            return None

    def release_probe(
        self,
        lease: ProbeLease | None,
        candidate: Candidate,
        *,
        success: bool | None = None,
        exc: Exception | None = None,
    ) -> str | None:
        """Release a HALF_OPEN probe lease and update circuit state cleanly."""
        if lease is None:
            return None
        key = (lease.owner, lease.profile_id, lease.model_id, lease.config_fingerprint)
        with self._lock:
            health = self._health.get(key)
            if health is not None and lease.is_half_open_probe and health.in_flight_probes > 0:
                health.in_flight_probes -= 1
        if success is True:
            self.record_success(lease.owner, candidate)
            return None
        if exc is not None:
            return self.record_failure(lease.owner, candidate, exc)
        # Cancelled or aborted without provider response -> re-open briefly if probe failed to finish
        if lease.is_half_open_probe:
            with self._lock:
                health = self._health.get(key)
                if health is not None and health.state == "half_open" and health.in_flight_probes == 0:
                    health.state = "cooling"
                    health.until = self._clock()
        return None

    def record_failure(self, owner: str, candidate: Candidate, exc: Exception) -> str:
        """Record a failure and return the reason used for the switch notice.

        User cancellations, budget rejections, deadline expirations, and invalid
        requests NEVER pollute provider failure statistics.
        """
        classified = classify_failure(exc)
        reason = _reason_from_classified(classified.category)
        if not classified.counts_as_provider_failure:
            return reason

        key = self._key(owner, candidate)
        with self._lock:
            health = self._touch_or_create_locked(key)
            health.failures += 1
            if classified.category in {
                FailureCategory.AUTHENTICATION_FAILED,
                FailureCategory.PERMISSION_DENIED,
                FailureCategory.MODEL_NOT_FOUND,
            }:
                # Retrying cannot help until the operator edits the profile or key.
                health.state = "disabled"
                health.until = 0.0
            elif health.state != "half_open" and health.failures < self._failure_threshold:
                health.state = "closed"
                health.until = 0.0
            elif classified.category is FailureCategory.QUOTA_EXHAUSTED:
                cooldown = COOLDOWN_LADDER_S[-1]
                health.state = "cooling"
                health.until = self._clock() + cooldown
            elif classified.category is FailureCategory.RATE_LIMITED:
                hint = classified.retry_after_seconds
                cooldown = float(hint) if hint is not None else _ladder(health.failures, RATE_LIMIT_COOLDOWN_S)
                health.state = "cooling"
                health.until = self._clock() + cooldown
            else:
                cooldown = _ladder(health.failures, TRANSPORT_COOLDOWN_S)
                health.state = "cooling"
                health.until = self._clock() + cooldown
        return reason

    def record_success(self, owner: str, candidate: Candidate) -> None:
        with self._lock:
            self._health.pop(self._key(owner, candidate), None)

    def state_for(self, owner: str, candidate: Candidate) -> str:
        with self._lock:
            health = self._health.get(self._key(owner, candidate))
            if health is None:
                return "closed"
            if health.state == "cooling" and health.until <= self._clock():
                return "closed"
            return health.state

    def entry_count(self) -> int:
        with self._lock:
            return len(self._health)

    def reset(self) -> None:
        with self._lock:
            self._health.clear()


def _reason_from_classified(category: FailureCategory) -> str:
    if category in {FailureCategory.RATE_LIMITED, FailureCategory.QUOTA_EXHAUSTED}:
        return "rate_limit"
    if category in {FailureCategory.AUTHENTICATION_FAILED, FailureCategory.PERMISSION_DENIED}:
        return "auth"
    if category is FailureCategory.MODEL_NOT_FOUND:
        return "model_missing"
    if category in {FailureCategory.PROVIDER_SERVER_ERROR, FailureCategory.PROVIDER_UNAVAILABLE}:
        return "server"
    if category in {
        FailureCategory.CONNECTION_FAILED,
        FailureCategory.CONNECT_TIMEOUT,
        FailureCategory.READ_TIMEOUT,
    }:
        return "transport"
    return "other"


def _ladder(failures: int, first: float) -> float:
    """Escalate 60s → 5min → 15min so a flapping primary cannot ping-pong."""
    if failures <= 1:
        return first
    index = min(failures - 1, len(COOLDOWN_LADDER_S) - 1)
    return max(first, COOLDOWN_LADDER_S[index])


REGISTRY = ProviderHealthRegistry()


def classify_error(exc: Exception) -> str:
    """Bucket an exception for the cooldown table."""
    return _reason_from_classified(classify_failure(exc).category)


def is_switchable(exc: Exception) -> bool:
    """Whether moving to the next candidate could plausibly help."""
    from .request_budget import budget_error_from

    if budget_error_from(exc) is not None:
        return False
    if getattr(exc, "partial_response", False):
        return False
    classified = classify_failure(exc)
    if not classified.fallback_allowed:
        return False
    return classified.category is not FailureCategory.UNKNOWN_ERROR


def current_owner() -> str:
    """The account a request is charged to, for per-owner cooldowns."""
    try:
        from deeptutor.multi_user.context import get_current_user

        return str(get_current_user().id or "anonymous")
    except Exception:
        return "anonymous"


def chain_configured() -> bool:
    """Whether the catalog declares at least one fallback (cheap check)."""
    try:
        from deeptutor.services.config import get_model_catalog_service
        from deeptutor.services.model_selection.fallbacks import configured_fallbacks

        return bool(configured_fallbacks(get_model_catalog_service().load()))
    except Exception:
        return False


def declared_candidates(owner_id: str = "anonymous") -> list[Candidate]:
    """Only the catalog's declared fallbacks, resolved and de-duplicated."""
    from deeptutor.services.config import get_model_catalog_service
    from deeptutor.services.model_selection.fallbacks import configured_fallbacks
    from deeptutor.services.model_selection.runtime import resolve_llm_config_for_selection

    try:
        catalog = get_model_catalog_service().load()
    except Exception:
        return []
    candidates: list[Candidate] = []
    seen: set[tuple[str, str]] = set()
    for entry in configured_fallbacks(catalog):
        key = (entry["profile_id"], entry["model_id"])
        if key in seen:
            continue
        seen.add(key)
        try:
            config = resolve_llm_config_for_selection(
                {"profile_id": entry["profile_id"], "model_id": entry["model_id"]}
            )
        except Exception:
            continue
        candidates.append(Candidate(entry["profile_id"], entry["model_id"], config))
        if len(candidates) >= MAX_CANDIDATES - 1:
            break
    return candidates


def chain_from_config(config: Any, owner_id: str = "anonymous") -> list[Candidate]:
    """Chain for a caller that already resolved its own config (task models)."""
    from deeptutor.services.model_selection.fallbacks import configured_fallbacks
    from deeptutor.services.model_selection.runtime import resolve_llm_config_for_selection

    primary_profile = str(
        getattr(config, "profile_id", "") or getattr(config, "provider_name", "primary")
    )
    primary = Candidate(
        primary_profile,
        str(getattr(config, "model", "model")),
        config,
    )
    candidates = [primary]
    for entry in configured_fallbacks():
        try:
            resolved = resolve_llm_config_for_selection(
                {"profile_id": entry["profile_id"], "model_id": entry["model_id"]}
            )
        except Exception:
            continue
        candidates.append(Candidate(entry["profile_id"], entry["model_id"], resolved))
        if len(candidates) >= MAX_CANDIDATES:
            break
    return candidates


def resolve_candidates(owner_id: str = "anonymous") -> list[Candidate]:
    """The ordered chain for this request: active model, then declared fallbacks."""
    from deeptutor.services.config import get_model_catalog_service
    from deeptutor.services.model_selection.fallbacks import configured_fallbacks
    from deeptutor.services.model_selection.runtime import resolve_llm_config_for_selection

    try:
        catalog = get_model_catalog_service().load()
    except Exception:
        return []
    services = catalog.get("services") if isinstance(catalog, dict) else None
    llm = services.get("llm") if isinstance(services, dict) else None
    if not isinstance(llm, dict):
        return []

    candidates: list[Candidate] = []
    seen: set[tuple[str, str]] = set()
    for entry in active_and_declared(llm, configured_fallbacks(catalog)):
        key = (entry["profile_id"], entry["model_id"])
        if key in seen:
            continue
        seen.add(key)
        try:
            config = resolve_llm_config_for_selection(
                {"profile_id": entry["profile_id"], "model_id": entry["model_id"]}
            )
        except Exception:
            continue
        candidates.append(Candidate(entry["profile_id"], entry["model_id"], config))
        if len(candidates) >= MAX_CANDIDATES:
            break
    return candidates


def active_and_declared(
    llm: dict[str, Any], declared: Sequence[dict[str, str]]
) -> list[dict[str, str]]:
    """Active model first, then the declared fallbacks, as plain selections."""
    entries: list[dict[str, str]] = []
    active_profile = str(llm.get("active_profile_id") or "").strip()
    active_model = str(llm.get("active_model_id") or "").strip()
    if active_profile and active_model:
        entries.append({"profile_id": active_profile, "model_id": active_model})
    entries.extend(declared)
    seen: set[tuple[str, str]] = set()
    unique: list[dict[str, str]] = []
    for entry in entries:
        key = (entry["profile_id"], entry["model_id"])
        if key in seen:
            continue
        seen.add(key)
        unique.append(entry)
    return unique


def non_cooling(candidates: Sequence[Candidate], owner_id: str) -> list[Candidate]:
    """Candidates worth trying now, primary first."""
    return [item for item in candidates if REGISTRY.is_available(owner_id, item)]


def drop_foreign_message_state(messages: Sequence[dict[str, Any]]) -> list[dict[str, Any]]:
    """Copy messages without provider-private replay state."""
    private = {
        "thinking_blocks",
        "_provider_response_state",
        "_responses_output_items",
        "provider_specific_fields",
    }
    cleaned: list[dict[str, Any]] = []
    for message in messages:
        if not isinstance(message, dict):
            continue
        cleaned.append({key: value for key, value in message.items() if key not in private})
    return cleaned


async def call_with_failover(
    call: Callable[[Candidate], Awaitable[Any]],
    *,
    owner_id: str = "anonymous",
    on_switch: SwitchHook | None = None,
    candidates: Sequence[Candidate] | None = None,
    candidate_validator: CandidateValidator | None = None,
    registry: ProviderHealthRegistry | None = None,
) -> Any:
    """Run ``call`` against the first healthy & eligible candidate, switching on failure."""
    chain = list(candidates) if candidates is not None else resolve_candidates(owner_id)
    if not chain:
        raise RuntimeError("No LLM candidate is configured")

    health_reg = registry or REGISTRY
    last_error: Exception | None = None
    attempted: list[str] = []
    for index, candidate in enumerate(chain):
        if index > 0 and candidate_validator is not None and not candidate_validator(candidate):
            continue
        lease = health_reg.try_acquire_probe(owner_id, candidate)
        if lease is None:
            attempted.append(candidate.label)
            continue
        attempted.append(candidate.label)
        try:
            result = await call(candidate)
        except Exception as exc:  # noqa: BLE001 - re-raised below when fatal
            if not is_switchable(exc):
                health_reg.release_probe(lease, candidate, success=False, exc=exc)
                raise
            last_error = exc
            reason = health_reg.release_probe(lease, candidate, success=False, exc=exc) or "other"
            if on_switch is not None:
                await on_switch(
                    SwitchReport(
                        failed=candidate,
                        next_candidate=_next_candidate(chain, index + 1, owner_id, health_reg),
                        reason=reason,
                        error=str(exc)[:300],
                    )
                )
            continue
        health_reg.release_probe(lease, candidate, success=True)
        return result

    raise AllProvidersUnavailable(attempted, last_error)


def _next_candidate(
    candidates: Sequence[Candidate],
    start: int,
    owner_id: str,
    health_reg: ProviderHealthRegistry | None = None,
) -> Candidate | None:
    reg = health_reg or REGISTRY
    for candidate in candidates[start:]:
        if reg.is_available(owner_id, candidate):
            return candidate
    return None


class AllProvidersUnavailable(RuntimeError):
    """Every candidate failed or is cooling down."""

    def __init__(self, attempted: Sequence[str], last_error: Exception | None) -> None:
        self.attempted = list(attempted)
        self.last_error = last_error
        detail = "; ".join(self.attempted) or "none"
        super().__init__(
            f"All model providers are unavailable (attempted: {detail}). "
            f"Last error: {last_error or 'cooling down'}"
        )


__all__ = [
    "AllProvidersUnavailable",
    "COOLDOWN_LADDER_S",
    "Candidate",
    "CircuitState",
    "DEFAULT_MAX_HEALTH_ENTRIES",
    "MAX_CANDIDATES",
    "ProviderHealthRegistry",
    "REGISTRY",
    "SwitchReport",
    "active_and_declared",
    "call_with_failover",
    "chain_configured",
    "chain_from_config",
    "classify_error",
    "current_owner",
    "declared_candidates",
    "drop_foreign_message_state",
    "is_switchable",
    "non_cooling",
    "resolve_candidates",
]
