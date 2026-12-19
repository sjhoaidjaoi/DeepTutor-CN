"""Per-session JWT revocation store (separate from 3-file account authority_state)."""
from __future__ import annotations

import hashlib
import json
import math
from pathlib import Path
import time

from . import paths
from .campus import campus
from .store import locked, publish, unavailable, unique_object


def revoked_sessions_file() -> Path:
    return Path(paths.SYSTEM_ROOT) / "auth" / "revoked_sessions.json"


def _record(entries: dict) -> dict:
    encoded = json.dumps(entries, sort_keys=True, allow_nan=False).encode()
    return {"version": 1, "entries": entries, "sha256": hashlib.sha256(encoded).hexdigest()}


def read_sessions(path: Path, *, legacy=False) -> dict[str, float]:
    """Validate a ledger under the identity lock, or a private archive copy."""
    try:
        if path.resolve() != path.absolute() or path.stat().st_nlink != 1:
            raise ValueError
        raw = json.loads(path.read_text("utf8"), object_pairs_hook=unique_object)
        if isinstance(raw, dict) and "entries" in raw:
            if raw != _record(raw["entries"]):
                raise ValueError
            raw = raw["entries"]
        elif not legacy:
            raise ValueError
        if not isinstance(raw, dict) or any(
            not key or key != key.strip() or type(exp) not in (int, float)
            or not math.isfinite(exp) or exp <= 0 for key, exp in raw.items()
        ):
            raise ValueError
        return raw
    except (OSError, ValueError, TypeError, OverflowError, RecursionError) as exc:
        raise unavailable() from exc


def _read_locked(path: Path) -> dict[str, float]:
    if not campus() and not path.exists():
        return {}
    return read_sessions(path, legacy=not campus())


def migrate_offline(directory: Path) -> None:
    """Explicit legacy upgrade with services stopped. Retire all prior JWTs."""
    import secrets
    from .revocation import verify_authority, seal_authority
    from deeptutor.utils.secret_files import write_secret_text

    path = directory / "revoked_sessions.json"
    with locked(directory):
        verify_authority(directory)
        if (directory / "restore.pending").exists() or path.is_symlink():
            raise unavailable()
        entries = read_sessions(path, legacy=True) if path.exists() else {}
        if path.exists() and "entries" in json.loads(path.read_text("utf8")):
            raise ValueError("Session ledger already upgraded")
        # Publish a fresh key before allowing any empty ledger. A crash before
        # resealing leaves the existing authority check closed.
        temporary = directory / ".new-session-key"
        write_secret_text(temporary, secrets.token_hex(32))
        temporary.replace(directory / "auth_secret")
        seal_authority(directory)
        publish(path, _record(entries))


def revoke_session(jti: str, exp: float | None = None) -> None:
    """Record a single session token's JTI as revoked until its expiry."""
    token_id = str(jti or "").strip()
    if not token_id:
        return
    path = revoked_sessions_file()
    now = time.time()
    expiry = float(exp) if exp is not None else (now + 86400.0)
    with locked(path.parent):
        data = _read_locked(path)
        pruned = {k: v for k, v in data.items() if v >= now - 60.0}
        pruned[token_id] = expiry
        publish(path, _record(pruned))


def is_session_revoked(jti: str) -> bool:
    """Return True if *jti* has been revoked."""
    token_id = str(jti or "").strip()
    if not token_id:
        return False
    path = revoked_sessions_file()
    with locked(path.parent):
        data = _read_locked(path)
    return token_id in data


def export_revoked_sessions() -> dict[str, float]:
    """Read current non-expired revoked session JTIs for backup reconciliation."""
    path = revoked_sessions_file()
    now = time.time()
    with locked(path.parent):
        return {k: v for k, v in _read_locked(path).items() if v >= now - 60.0}


def merge_revoked_sessions(incoming: dict[str, float], *, path: Path | None = None) -> int:
    """Merge external revoked session JTIs into the local ledger."""
    path = path or revoked_sessions_file()
    now = time.time()
    with locked(path.parent):
        current = read_sessions(path)
        merged = {k: v for k, v in current.items() if v >= now - 60.0}
        added = 0
        for k, v in incoming.items():
            if isinstance(k, str) and k and float(v) >= now - 60.0 and k not in merged:
                merged[k] = float(v)
                added += 1
        publish(path, _record(merged))
    return added
