"""3-state circuit breaker & half-open probe gate helpers (Task 02.6.6)."""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
import hashlib
import json
from typing import Any


class CircuitState(str, Enum):
    """Explicit provider/profile/model circuit breaker states."""

    CLOSED = "CLOSED"
    OPEN = "OPEN"
    HALF_OPEN = "HALF_OPEN"
    DISABLED = "DISABLED"


@dataclass(frozen=True, slots=True)
class ProbeLease:
    """Single-probe lease granted when a cooled circuit transitions to HALF_OPEN."""

    owner: str
    profile_id: str
    model_id: str
    config_fingerprint: str
    is_half_open_probe: bool


def config_isolation_fingerprint(config: Any) -> str:
    """Compute a non-secret fingerprint isolating credential/endpoint rotations.

    Same model under different profiles, different base URLs, or rotated API
    keys receives distinct circuit breaker state so stale OPEN/DISABLED state
    never leaks across configuration changes or accounts.
    """
    if config is None:
        return ""
    base_url = str(
        getattr(config, "effective_url", None)
        or getattr(config, "base_url", None)
        or ""
    ).strip()
    api_key = getattr(config, "api_key", None)
    key_material = ""
    if api_key:
        try:
            key_material = json.dumps(api_key, ensure_ascii=False, sort_keys=True)
        except TypeError:
            key_material = str(api_key)
    binding = str(
        getattr(config, "provider_name", None)
        or getattr(config, "binding", None)
        or ""
    ).strip().lower()
    raw = f"{binding}|{base_url}|{key_material}"
    if raw == "||":
        return ""
    return hashlib.sha256(raw.encode("utf-8", errors="replace")).hexdigest()[:16]


__all__ = [
    "CircuitState",
    "ProbeLease",
    "config_isolation_fingerprint",
]
