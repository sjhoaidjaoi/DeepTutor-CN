"""Permanent UID history. Reusing a name never erases old generations."""
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path

from . import paths
from .campus import campus
from .store import locked, publish, unavailable, unique_object


def revoked_file() -> Path:
    return Path(paths.SYSTEM_ROOT) / "auth" / "revoked.json"


def read_ledger(path: Path) -> dict:
    """Strict parser shared with offline recovery, even outside campus mode."""
    try:
        data = json.loads(path.read_text(encoding="utf8"), object_pairs_hook=unique_object)
        if not isinstance(data, dict):
            raise ValueError
        for name, row in data.items():
            if not name or not isinstance(row, dict):
                raise ValueError
            if not isinstance(row["user_id"], str) or not isinstance(row["reason"], str):
                raise ValueError
            datetime.fromisoformat(row["revoked_at"])
            history = row.get("history", [])
            if not isinstance(history, list) or not all(isinstance(x, str) for x in history):
                raise ValueError
        return data
    except (KeyError, TypeError, ValueError, RecursionError) as exc:
        raise unavailable() from exc


def _read() -> dict:
    path = revoked_file()
    try:
        if campus():
            with locked(path.parent):
                if (path.parent / "restore.pending").exists():
                    raise unavailable()
                verify_authority(path.parent, provisioning=True)
                return read_ledger(path)
        return read_ledger(path)
    except FileNotFoundError as exc:
        try:
            path.with_suffix(".initialized").stat()
        except FileNotFoundError:
            if campus():
                raise unavailable() from exc
            return {}
        except OSError:
            pass
        raise unavailable() from exc
    except (OSError, KeyError, TypeError, ValueError, RecursionError) as exc:
        raise unavailable() from exc


def authority_state(directory: Path) -> dict:
    """Local consistency check only. An entire volume can still roll back."""
    state = {}
    for name in ("revoked.json", "users.json", "auth_secret"):
        path = directory / name
        if path.resolve() != path.absolute():
            raise unavailable()
        if path.is_file():
            state[name] = hashlib.sha256(path.read_bytes()).hexdigest()
    return state


def verify_authority(directory: Path, *, provisioning=False):
    marker = directory / "revoked.initialized"
    try:
        if marker.resolve() != marker.absolute():
            raise unavailable()
        saved = json.loads(marker.read_text("utf8"), object_pairs_hook=unique_object)
        actual = authority_state(directory)
        if (not isinstance(saved, dict) or "revoked.json" not in saved
                or any(actual.get(k) != v for k, v in saved.items())
                or (not provisioning and (len(actual) != 3 or saved != actual))):
            raise unavailable()
        read_ledger(directory / "revoked.json")
    except (OSError, ValueError, RecursionError) as exc:
        raise unavailable() from exc


def seal_authority(directory: Path):
    # Called under the identity lock. A crash before publication leaves a
    # mismatch which requires offline reconciliation, never an automatic reset.
    publish(directory / "revoked.initialized", authority_state(directory))


def migrate_verified_marker(directory: Path, trusted: Path):
    """Offline R1.1 migration only. The operator supplies independently held hashes."""
    if trusted.resolve().is_relative_to(directory.resolve()):
        raise unavailable()
    with locked(directory):
        marker = directory / "revoked.initialized"
        if ((directory / "restore.pending").exists() or not marker.is_file()
                or marker.read_text("utf8").strip() != "{}"):
            raise unavailable()
        expected = json.loads(trusted.read_text("utf8"), object_pairs_hook=unique_object)
        actual = authority_state(directory)
        if len(actual) != 3 or expected != actual:
            raise unavailable()
        read_ledger(directory / "revoked.json")
        seal_authority(directory)


def managed(directory: Path) -> bool:
    # Personal installations can still have the pre-campus empty sentinel.
    marker = directory / "revoked.initialized"
    return campus() or (marker.is_file() and marker.read_text("utf8").strip() != "{}")


def initialize():
    path = revoked_file()
    with locked(path.parent):
        if path.exists() or path.with_suffix(".initialized").exists():
            verify_authority(path.parent, provisioning=True)
        else:
            from .session_revocation import _record

            sessions = path.parent / "revoked_sessions.json"
            if not sessions.exists():
                publish(sessions, _record({}))
            publish(path, {})
        seal_authority(path.parent)


def is_revoked(username: str, user_id: str = "") -> bool:
    row = _read().get(username)
    return bool(row and (not user_id or not row["user_id"] or
                         user_id == row["user_id"] or user_id in row.get("history", [])))


def revoke(username: str, *, user_id: str = "", reason: str = "deleted") -> None:
    path = revoked_file()
    with locked(path.parent):
        data = _read()
        previous = data.get(username)
        history = set(previous.get("history", [])) if previous else set()
        if previous:
            history.add(previous["user_id"])
        data[username] = dict(user_id=user_id, reason=reason, history=sorted(history),
                              revoked_at=datetime.now(timezone.utc).isoformat())
        sealed = managed(path.parent)
        if sealed:
            verify_authority(path.parent, provisioning=True)
        else:
            publish(path.with_suffix(".initialized"), {})
        publish(path, data)
        if sealed:
            seal_authority(path.parent)


def merge_for_restore(live: Path, archived: Path) -> None:
    """Union tombstones only. Never import credentials, grants or signing keys."""
    with locked(live.parent):
        current = read_ledger(live)
        verify_authority(live.parent)
        if not archived.is_file():
            return  # R1 data-only archive
        for name, incoming in read_ledger(archived).items():
            row = current.setdefault(name, incoming)
            ids = {row["user_id"], incoming["user_id"],
                   *row.get("history", []), *incoming.get("history", [])}
            if "" in ids:  # retain legacy wildcard tombstones
                row["user_id"] = ""
            row["history"] = sorted(ids - {row["user_id"]})
        publish(live, current)
        seal_authority(live.parent)
