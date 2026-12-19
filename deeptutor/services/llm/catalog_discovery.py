"""Safe model catalog discovery, caching, and non-destructive refresh.

Extends DeepTutor's existing ``provider_probe`` / ``factory.fetch_models`` and
``model_catalog`` layers while adding:
- Local file-backed last-success discovery cache (no redundant network probes
  on every settings page open)
- Non-destructive merge keeping user custom models, overrides, active selections,
  and task overrides intact
- Unavailable/deprecated status marking when previously discovered models vanish
- Per-profile asyncio concurrency lock so simultaneous refreshes serialize cleanly
- Full inheritance of Phase 02.1 ``OFFLINE_TEST`` / ``LIVE_TEST`` isolation rules
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from copy import deepcopy
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import sys
import tempfile
import threading
from typing import Any

from deeptutor.services.path_service import get_path_service
from deeptutor.services.provider_registry import canonical_provider_name

from .model_registry import (
    ModelOrigin,
    ModelStatus,
    _base_url_fingerprint,
    get_domestic_provider_meta,
)
from .request_budget import ModelBudgetError, enforce_metadata_discovery_policy

_MEMORY_LOCK = threading.RLock()
_LOCK_LOCAL = threading.local()
# Outer key is resolved discovery cache file path -> isolates DEEPTUTOR_HOME / workspaces.
_MEMORY_CACHE: dict[str, dict[str, dict[str, Any]]] = {}
_IN_FLIGHT_LOCK = threading.Lock()
_IN_FLIGHT_REFRESHES: dict[tuple[int, str, str, str], asyncio.Future[dict[str, Any]]] = {}
_CACHE_GENERATIONS: dict[tuple[str, str], int] = {}

_DISCOVERY_SUFFIXES = (
    "/embeddings",
    "/audio/speech",
    "/audio/transcriptions",
    "/images/generations",
    "/videos/generations",
    "/chat/completions",
    "/responses",
    "/messages",
    "/api/embed",
    "/api/embeddings",
)


def _cache_file_path() -> Path:
    env_home = os.getenv("DEEPTUTOR_HOME", "").strip()
    if env_home:
        non_admin_user = False
        try:
            from deeptutor.multi_user.context import get_current_user_or_none

            user = get_current_user_or_none()
            non_admin_user = user is not None and not user.is_admin
        except Exception:
            non_admin_user = False
        if not non_admin_user:
            return (
                Path(env_home).expanduser().resolve()
                / "data"
                / "user"
                / "settings"
                / "model_discovery_cache.json"
            )
    return Path(get_path_service().get_settings_file("model_discovery_cache"))


def _normalized_cache_path_key(path: Path | None = None) -> str:
    target = path or _cache_file_path()
    return str(target.resolve())


def _discovery_endpoint_fingerprint(base_url: str | None) -> str:
    fp = _base_url_fingerprint(base_url)
    if not fp:
        return ""
    for suffix in _DISCOVERY_SUFFIXES:
        if fp.endswith(suffix):
            return fp[: -len(suffix)].rstrip("/")
    return fp.rstrip("/")


def _cache_key(
    provider_id: str,
    profile_id: str = "",
    base_url: str = "",
    service_type: str = "llm",
) -> str:
    canonical = canonical_provider_name((provider_id or "").strip().lower())
    svc = (service_type or "llm").strip().lower() or "llm"
    endpoint = _discovery_endpoint_fingerprint(base_url)
    return f"{svc}|{canonical}|{profile_id.strip()}|{endpoint}"


def _config_fingerprint(
    *,
    canonical: str,
    profile_id: str,
    base_url: str,
    service_type: str,
    api_key: Any,
    api_format: str,
    api_version: str,
    extra_headers: dict[str, str] | None,
) -> str:
    payload = {
        "provider": canonical,
        "profile_id": profile_id.strip(),
        "service_type": (service_type or "llm").strip().lower() or "llm",
        "endpoint": _discovery_endpoint_fingerprint(base_url),
        "api_format": (api_format or "auto").strip().lower(),
        "api_version": (api_version or "").strip(),
        "api_key_hash": hashlib.sha256(str(api_key or "").encode("utf-8")).hexdigest()[:16],
        "headers_hash": hashlib.sha256(
            json.dumps(extra_headers or {}, sort_keys=True, ensure_ascii=False).encode("utf-8")
        ).hexdigest()[:16],
    }
    return hashlib.sha256(
        json.dumps(payload, sort_keys=True, ensure_ascii=False).encode("utf-8")
    ).hexdigest()


@contextmanager
def _discovery_cache_file_lock(path: Path) -> Iterator[None]:
    """Serialize discovery cache reads/writes across threads and OS processes."""
    with _MEMORY_LOCK:
        depth = getattr(_LOCK_LOCAL, "depth", 0)
        if depth > 0:
            _LOCK_LOCAL.depth = depth + 1
            try:
                yield
            finally:
                _LOCK_LOCAL.depth -= 1
            return
        lock_path = path.parent / ".locks" / f"{path.name}.lock"
        lock_path.parent.mkdir(parents=True, exist_ok=True)
        with lock_path.open("a+b") as handle:
            handle.seek(0, os.SEEK_END)
            if handle.tell() == 0:
                handle.write(b"\0")
                handle.flush()
            handle.seek(0)
            if sys.platform == "win32":
                import msvcrt

                msvcrt.locking(handle.fileno(), msvcrt.LK_LOCK, 1)
            else:
                import fcntl

                fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
            _LOCK_LOCAL.depth = 1
            try:
                yield
            finally:
                _LOCK_LOCAL.depth = 0
                handle.seek(0)
                if sys.platform == "win32":
                    msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
                else:
                    fcntl.flock(handle.fileno(), fcntl.LOCK_UN)


def _read_cache_store(path: Path | None = None) -> dict[str, Any]:
    target = path or _cache_file_path()
    path_key = _normalized_cache_path_key(target)
    with _MEMORY_LOCK:
        if not target.exists():
            return {"version": 1, "entries": deepcopy(_MEMORY_CACHE.get(path_key, {}))}
        try:
            raw = json.loads(target.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {"version": 1, "entries": deepcopy(_MEMORY_CACHE.get(path_key, {}))}
        entries = raw.get("entries") if isinstance(raw, dict) else {}
        if not isinstance(entries, dict):
            entries = {}
        _MEMORY_CACHE[path_key] = deepcopy(entries)
        return {"version": 1, "entries": entries}


def _write_cache_store(store: dict[str, Any], path: Path | None = None) -> None:
    target = path or _cache_file_path()
    path_key = _normalized_cache_path_key(target)
    target.parent.mkdir(parents=True, exist_ok=True)
    payload = json.dumps(store, ensure_ascii=False, indent=2)
    with _discovery_cache_file_lock(target):
        entries = store.get("entries")
        if isinstance(entries, dict):
            _MEMORY_CACHE[path_key] = deepcopy(entries)
        fd, tmp_name = tempfile.mkstemp(
            dir=str(target.parent), prefix=".discovery_cache_", suffix=".tmp"
        )
        try:
            with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
                handle.write(payload)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(tmp_name, target)
        finally:
            if os.path.exists(tmp_name):
                try:
                    os.unlink(tmp_name)
                except OSError:
                    pass


def _update_cache_entry(
    key: str,
    updater: Callable[[dict[str, Any]], dict[str, Any]],
    *,
    path: Path | None = None,
) -> dict[str, Any]:
    """Atomically read-modify-write a single entry without clobbering sibling keys."""
    target = path or _cache_file_path()
    with _discovery_cache_file_lock(target):
        store = _read_cache_store(target)
        entries = store.setdefault("entries", {})
        prev_entry = entries.get(key) if isinstance(entries.get(key), dict) else {}
        next_entry = updater(deepcopy(prev_entry))
        entries[key] = next_entry
        _write_cache_store(store, target)
        return next_entry


def clear_discovery_cache(*, all_paths: bool = False) -> None:
    """Clear in-memory and on-disk discovery cache for current (or all) paths."""
    target = _cache_file_path()
    path_key = _normalized_cache_path_key(target)
    with _MEMORY_LOCK:
        if all_paths:
            _MEMORY_CACHE.clear()
        else:
            _MEMORY_CACHE.pop(path_key, None)
        if target.exists():
            try:
                target.unlink()
            except OSError:
                pass
    with _IN_FLIGHT_LOCK:
        if all_paths:
            _IN_FLIGHT_REFRESHES.clear()
            _CACHE_GENERATIONS.clear()
        else:
            for key in [k for k in _IN_FLIGHT_REFRESHES if k[1] == path_key]:
                _IN_FLIGHT_REFRESHES.pop(key, None)
            for key in [k for k in _CACHE_GENERATIONS if k[0] == path_key]:
                _CACHE_GENERATIONS.pop(key, None)


def _model_id_from_custom(item: dict[str, Any]) -> str:
    return str(item.get("vendor_model_id") or item.get("model") or item.get("id") or "").strip()


def _lifecycle_state(
    *,
    origin: str,
    status: str,
    configured: bool,
    auto_routing_eligible: bool,
) -> str:
    if not configured:
        return (
            "official_declared"
            if origin == ModelOrigin.OFFICIAL_REGISTERED.value
            else "discovered_unconfigured"
        )
    if origin == ModelOrigin.USER_CUSTOM.value:
        return "user_custom"
    if status == ModelStatus.ACTIVE.value and auto_routing_eligible:
        return "configured_auto_routing_eligible"
    return "user_added"


def _dedup_catalog_entries(
    *,
    provider_id: str,
    discovered_items: list[dict[str, Any]],
    custom_models: list[dict[str, Any]],
    unavailable_items: list[dict[str, Any]] | None = None,
    service_type: str = "llm",
) -> list[dict[str, Any]]:
    """Merge official, discovered, retired, and user-configured models cleanly."""
    canonical = canonical_provider_name((provider_id or "").strip().lower())
    meta = get_domestic_provider_meta(canonical)
    merged: dict[str, dict[str, Any]] = {}

    if meta is not None and service_type in {"llm", "task"}:
        for model_id in meta.official_model_ids:
            key = model_id.strip().lower()
            if not key:
                continue
            merged[key] = {
                "model_id": model_id,
                "display_name": model_id,
                "origin": ModelOrigin.OFFICIAL_REGISTERED.value,
                "status": ModelStatus.ACTIVE.value,
                "configured": False,
                "auto_routing_eligible": False,
                "model_state": "official_declared",
                "services": [],
                "discovered_capabilities": {},
            }

    for item in discovered_items:
        model_id = str(item.get("id") or item.get("model_id") or "").strip()
        if not model_id:
            continue
        key = model_id.lower()
        prev = merged.get(key, {})
        services = list(item.get("services") or prev.get("services") or [])
        caps = dict(prev.get("discovered_capabilities") or {})
        if isinstance(item.get("discovered_capabilities"), dict):
            caps.update(item["discovered_capabilities"])
        origin = str(prev.get("origin") or ModelOrigin.DISCOVERED.value)
        merged[key] = {
            "model_id": model_id,
            "display_name": str(item.get("name") or prev.get("display_name") or model_id),
            "origin": origin,
            "status": ModelStatus.ACTIVE.value,
            "configured": False,
            "auto_routing_eligible": False,
            "model_state": _lifecycle_state(
                origin=origin,
                status=ModelStatus.ACTIVE.value,
                configured=False,
                auto_routing_eligible=False,
            ),
            "services": services,
            "discovered_capabilities": caps,
        }

    for retired in unavailable_items or ():
        model_id = str(retired.get("id") or retired.get("model_id") or "").strip()
        if not model_id:
            continue
        key = model_id.lower()
        prev = merged.get(key)
        if prev is not None and prev.get("status") == ModelStatus.ACTIVE.value and any(
            str(d.get("id") or d.get("model_id") or "").strip().lower() == key
            for d in discovered_items
        ):
            # Active in current authoritative listing takes precedence.
            continue
        services = list(retired.get("services") or (prev or {}).get("services") or [])
        origin = str(retired.get("origin") or (prev or {}).get("origin") or ModelOrigin.DISCOVERED.value)
        merged[key] = {
            "model_id": model_id,
            "display_name": str((prev or {}).get("display_name") or model_id),
            "origin": origin,
            "status": ModelStatus.UNAVAILABLE.value,
            "configured": False,
            "auto_routing_eligible": False,
            "model_state": _lifecycle_state(
                origin=origin,
                status=ModelStatus.UNAVAILABLE.value,
                configured=False,
                auto_routing_eligible=False,
            ),
            "services": services,
            "discovered_capabilities": dict((prev or {}).get("discovered_capabilities") or {}),
        }

    for custom in custom_models:
        if not isinstance(custom, dict):
            continue
        model_id = _model_id_from_custom(custom)
        if not model_id:
            continue
        key = model_id.lower()
        existing = merged.get(key)
        raw_origin = str(custom.get("origin") or "").strip().lower()
        if not raw_origin:
            if custom.get("discovered") is True or custom.get("managed_by"):
                raw_origin = ModelOrigin.DISCOVERED.value
            elif meta is not None and model_id in meta.official_model_ids:
                raw_origin = ModelOrigin.OFFICIAL_REGISTERED.value
            else:
                raw_origin = ModelOrigin.USER_CUSTOM.value

        if existing is None:
            status = str(custom.get("status") or ModelStatus.ACTIVE.value)
            auto_elig = (
                bool(custom.get("auto_routing_eligible"))
                if isinstance(custom.get("auto_routing_eligible"), bool)
                else (status == ModelStatus.ACTIVE.value)
            )
            merged[key] = {
                "model_id": model_id,
                "catalog_entry_id": str(custom.get("id") or model_id),
                "display_name": str(custom.get("name") or model_id),
                "origin": raw_origin,
                "status": status,
                "configured": True,
                "auto_routing_eligible": auto_elig,
                "model_state": _lifecycle_state(
                    origin=raw_origin,
                    status=status,
                    configured=True,
                    auto_routing_eligible=auto_elig,
                ),
                "services": [],
                "discovered_capabilities": {},
            }
        else:
            existing["catalog_entry_id"] = str(custom.get("id") or model_id)
            existing["display_name"] = str(custom.get("name") or existing["display_name"])
            existing["configured"] = True
            # Custom user-created models stay active unless explicitly disabled by user.
            if raw_origin == ModelOrigin.USER_CUSTOM.value:
                existing["origin"] = ModelOrigin.USER_CUSTOM.value
                existing["status"] = str(custom.get("status") or ModelStatus.ACTIVE.value)
            elif (
                existing["status"] != ModelStatus.UNAVAILABLE.value
                or str(custom.get("status") or "").strip().lower()
                in {ModelStatus.UNAVAILABLE.value, ModelStatus.DEPRECATED.value}
            ) and custom.get("status"):
                existing["status"] = str(custom["status"])
            auto_elig = (
                bool(custom.get("auto_routing_eligible"))
                if isinstance(custom.get("auto_routing_eligible"), bool)
                else (existing["status"] == ModelStatus.ACTIVE.value)
            )
            existing["auto_routing_eligible"] = auto_elig
            existing["model_state"] = _lifecycle_state(
                origin=existing["origin"],
                status=existing["status"],
                configured=True,
                auto_routing_eligible=auto_elig,
            )

    return list(merged.values())


def _resolve_cache_entry(
    store: dict[str, Any],
    *,
    provider_id: str,
    profile_id: str = "",
    base_url: str = "",
    service_type: str = "llm",
) -> dict[str, Any] | None:
    entries = store.get("entries")
    if not isinstance(entries, dict):
        return None
    exact_key = _cache_key(provider_id, profile_id, base_url, service_type=service_type)
    exact = entries.get(exact_key)
    if isinstance(exact, dict):
        return exact
    # If caller omitted base_url and scoped by a specific profile_id, allow fallback
    # ONLY when that profile_id has one unique cached entry for the same service & provider.
    if profile_id.strip() and not _discovery_endpoint_fingerprint(base_url):
        canonical = canonical_provider_name((provider_id or "").strip().lower())
        svc = (service_type or "llm").strip().lower() or "llm"
        prefix = f"{svc}|{canonical}|{profile_id.strip()}|"
        matches = [v for k, v in entries.items() if k.startswith(prefix) and isinstance(v, dict)]
        if len(matches) == 1:
            return matches[0]
    return None


def get_persisted_discovery_status_map(
    provider_id: str,
    *,
    profile_id: str = "",
    base_url: str = "",
    service_type: str = "llm",
) -> dict[str, dict[str, Any]]:
    """Return persisted per-model discovery status (`active` / `unavailable`) without network I/O."""
    store = _read_cache_store()
    entry = _resolve_cache_entry(
        store,
        provider_id=provider_id,
        profile_id=profile_id,
        base_url=base_url,
        service_type=service_type,
    )
    if not entry:
        return {}

    snapshot_complete = bool(entry.get("snapshot_complete", False))
    checked_at = entry.get("last_success_at") or entry.get("last_checked_at")
    status_map: dict[str, dict[str, Any]] = {}

    for item in entry.get("discovered_models") or ():
        if not isinstance(item, dict):
            continue
        mid = str(item.get("id") or item.get("model_id") or "").strip()
        if not mid:
            continue
        status_map[mid.lower()] = {
            "model_id": mid,
            "status": ModelStatus.ACTIVE.value,
            "snapshot_complete": snapshot_complete,
            "checked_at": checked_at,
            "discovered_capabilities": dict(item.get("discovered_capabilities") or {}),
        }

    for item in entry.get("unavailable_models") or ():
        if not isinstance(item, dict):
            continue
        mid = str(item.get("id") or item.get("model_id") or "").strip()
        if not mid:
            continue
        status_map[mid.lower()] = {
            "model_id": mid,
            "status": ModelStatus.UNAVAILABLE.value,
            "snapshot_complete": snapshot_complete,
            "checked_at": item.get("marked_unavailable_at") or checked_at,
            "discovered_capabilities": {},
        }

    return status_map


def get_cached_provider_catalog(
    provider_id: str,
    *,
    profile_id: str = "",
    base_url: str = "",
    service_type: str = "llm",
    custom_models: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Read merged official + cached discovered/unavailable + custom models without network calls."""
    store = _read_cache_store()
    entry = _resolve_cache_entry(
        store,
        provider_id=provider_id,
        profile_id=profile_id,
        base_url=base_url,
        service_type=service_type,
    ) or {}
    cached_items = (
        entry.get("discovered_models")
        if isinstance(entry.get("discovered_models"), list)
        else []
    )
    unavailable_items = (
        entry.get("unavailable_models")
        if isinstance(entry.get("unavailable_models"), list)
        else []
    )
    models = _dedup_catalog_entries(
        provider_id=provider_id,
        discovered_items=cached_items,
        unavailable_items=unavailable_items,
        custom_models=list(custom_models or []),
        service_type=service_type,
    )
    return {
        "provider_id": canonical_provider_name((provider_id or "").strip().lower()),
        "profile_id": profile_id,
        "service_type": (service_type or "llm").strip().lower() or "llm",
        "cache_hit": bool(entry),
        "snapshot_complete": bool(entry.get("snapshot_complete", False)),
        "last_success_at": entry.get("last_success_at"),
        "refresh_status": entry.get("last_status", "cached" if entry else "never_refreshed"),
        "using_stale_cache": False,
        "models": models,
    }


def merge_discovered_models_into_profile(
    profile: dict[str, Any],
    discovered_ids: list[str],
    *,
    mark_missing_unavailable: bool = True,
) -> dict[str, Any]:
    """Safely update a profile's model list without overwriting custom configs.

    - Preserves all existing user overrides (``capabilities``, ``context_window``,
      ``name``, ``dimension``, ``reasoning_effort``, custom ``id``).
    - Marks previously ``discovered`` models absent from ``discovered_ids`` as
      ``status="unavailable"`` rather than deleting them (preventing active
      or task-model references from breaking), and recovers them to ``active``
      if they reappear.
    - Never marks ``user_custom`` entries unavailable solely for missing in listing.
    - Appends genuinely new discovered models without touching ``active_model_id``.
    """
    updated = deepcopy(profile)
    existing_models: list[dict[str, Any]] = [
        dict(m) for m in (updated.get("models") or []) if isinstance(m, dict)
    ]
    discovered_set = {m.strip() for m in discovered_ids if str(m).strip()}
    discovered_lower = {m.lower() for m in discovered_set}

    known_lower: set[str] = set()
    for item in existing_models:
        model_id = str(item.get("vendor_model_id") or item.get("model") or "").strip()
        if model_id:
            known_lower.add(model_id.lower())
        origin = str(item.get("origin") or "").strip().lower()
        is_discovered = origin == ModelOrigin.DISCOVERED.value or item.get("discovered") is True
        if is_discovered and origin != ModelOrigin.USER_CUSTOM.value:
            if model_id.lower() in discovered_lower:
                item["status"] = ModelStatus.ACTIVE.value
            elif mark_missing_unavailable and model_id and discovered_lower:
                item["status"] = ModelStatus.UNAVAILABLE.value

    for raw_id in discovered_ids:
        clean_id = str(raw_id or "").strip()
        if not clean_id or clean_id.lower() in known_lower:
            continue
        known_lower.add(clean_id.lower())
        existing_models.append(
            {
                "id": clean_id,
                "name": clean_id,
                "model": clean_id,
                "origin": ModelOrigin.DISCOVERED.value,
                "discovered": True,
                "status": ModelStatus.ACTIVE.value,
            }
        )

    updated["models"] = existing_models
    return updated


async def _execute_refresh(
    *,
    canonical: str,
    profile_id: str,
    base_url: str,
    service_type: str,
    cache_path: Path,
    cache_key: str,
    generation: int,
    api_key: str | None,
    api_format: str,
    extra_headers: dict[str, str] | None,
    api_version: str,
    custom_models: list[dict[str, Any]],
) -> dict[str, Any]:
    from deeptutor.services.settings.provider_probe import probe_provider

    path_key = _normalized_cache_path_key(cache_path)
    previous = get_cached_provider_catalog(
        canonical,
        profile_id=profile_id,
        base_url=base_url,
        service_type=service_type,
        custom_models=custom_models,
    )

    try:
        probe_result = await probe_provider(
            canonical,
            base_url,
            api_key,
            api_format=api_format,
            extra_headers=extra_headers,
            api_version=api_version,
        )
    except ModelBudgetError:
        raise

    status = str(probe_result.get("status") or "http_error")
    checked_at = datetime.now(timezone.utc).isoformat()
    warning = probe_result.get("warning")

    if status == "connected":
        discovered = [
            {
                "id": item["id"],
                "services": item.get("services", []),
            }
            for item in probe_result.get("models", [])
            if isinstance(item, dict) and item.get("id")
        ]
        is_partial = (warning == "partial_models") or bool(probe_result.get("partial"))
        is_empty = len(discovered) == 0
        is_authoritative_complete = (not is_partial) and (not is_empty)
        new_ids_lower = {item["id"].strip().lower() for item in discovered if item.get("id")}

        def _update_entry(prev_entry: dict[str, Any]) -> dict[str, Any]:
            prev_discovered = [
                item
                for item in (prev_entry.get("discovered_models") or ())
                if isinstance(item, dict) and item.get("id")
            ]
            prev_unavailable = [
                item
                for item in (prev_entry.get("unavailable_models") or ())
                if isinstance(item, dict) and (item.get("id") or item.get("model_id"))
            ]

            if not is_authoritative_complete:
                # Incomplete / empty snapshot: NEVER treat missing models as retired
                # and NEVER drop previously known discovered models on partial pagination.
                merged_partial: dict[str, dict[str, Any]] = {}
                for prev_item in prev_discovered:
                    pid = str(prev_item.get("id") or "").strip().lower()
                    if pid:
                        merged_partial[pid] = dict(prev_item)
                for cur_item in discovered:
                    cid = str(cur_item.get("id") or "").strip().lower()
                    if cid:
                        merged_partial[cid] = dict(cur_item)
                kept_discovered = list(merged_partial.values()) if merged_partial else prev_discovered
                return {
                    "provider_id": canonical,
                    "profile_id": profile_id,
                    "service_type": service_type,
                    "base_url_fingerprint": _discovery_endpoint_fingerprint(base_url),
                    "last_success_at": (
                        checked_at if discovered else prev_entry.get("last_success_at")
                    ),
                    "last_checked_at": checked_at,
                    "last_status": "connected",
                    "snapshot_complete": False,
                    "discovered_models": kept_discovered,
                    "unavailable_models": prev_unavailable,
                    "warning": warning or ("empty_models" if is_empty else None),
                }

            # Authoritative complete snapshot:
            # 1) Models present in `discovered` recover to active and drop from unavailable.
            # 2) Previously known non-custom models absent from `discovered` persist as unavailable.
            unavailable_by_key: dict[str, dict[str, Any]] = {}
            for old_unavail in prev_unavailable:
                uid = str(old_unavail.get("id") or old_unavail.get("model_id") or "").strip()
                if uid and uid.lower() not in new_ids_lower:
                    unavailable_by_key[uid.lower()] = {
                        "id": uid,
                        "model_id": uid,
                        "origin": str(old_unavail.get("origin") or ModelOrigin.DISCOVERED.value),
                        "status": ModelStatus.UNAVAILABLE.value,
                        "services": list(old_unavail.get("services") or []),
                        "marked_unavailable_at": old_unavail.get("marked_unavailable_at") or checked_at,
                    }

            for old_item in prev_discovered:
                old_id = str(old_item.get("id") or "").strip()
                if old_id and old_id.lower() not in new_ids_lower:
                    unavailable_by_key[old_id.lower()] = {
                        "id": old_id,
                        "model_id": old_id,
                        "origin": ModelOrigin.DISCOVERED.value,
                        "status": ModelStatus.UNAVAILABLE.value,
                        "services": list(old_item.get("services") or []),
                        "marked_unavailable_at": checked_at,
                    }

            for configured_item in custom_models:
                if not isinstance(configured_item, dict):
                    continue
                origin = str(configured_item.get("origin") or "").strip().lower()
                is_non_custom = (
                    origin == ModelOrigin.DISCOVERED.value
                    or configured_item.get("discovered") is True
                )
                if not is_non_custom or origin == ModelOrigin.USER_CUSTOM.value:
                    continue
                mid = _model_id_from_custom(configured_item)
                if mid and mid.lower() not in new_ids_lower:
                    unavailable_by_key[mid.lower()] = {
                        "id": mid,
                        "model_id": mid,
                        "origin": ModelOrigin.DISCOVERED.value,
                        "status": ModelStatus.UNAVAILABLE.value,
                        "services": [],
                        "marked_unavailable_at": checked_at,
                    }

            return {
                "provider_id": canonical,
                "profile_id": profile_id,
                "service_type": service_type,
                "base_url_fingerprint": _discovery_endpoint_fingerprint(base_url),
                "last_success_at": checked_at,
                "last_checked_at": checked_at,
                "last_status": "connected",
                "snapshot_complete": True,
                "discovered_models": discovered,
                "unavailable_models": list(unavailable_by_key.values()),
                "warning": warning,
            }

        with _IN_FLIGHT_LOCK:
            current_gen = _CACHE_GENERATIONS.get((path_key, cache_key), generation)
        if generation >= current_gen:
            written = _update_cache_entry(cache_key, _update_entry, path=cache_path)
        else:
            # A newer refresh superseded this one; do not overwrite newer disk state.
            latest_store = _read_cache_store(cache_path)
            written = latest_store.get("entries", {}).get(cache_key) or _update_entry({})

        merged = _dedup_catalog_entries(
            provider_id=canonical,
            discovered_items=list(written.get("discovered_models") or []),
            unavailable_items=list(written.get("unavailable_models") or []),
            custom_models=custom_models,
            service_type=service_type,
        )
        return {
            "provider_id": canonical,
            "profile_id": profile_id,
            "service_type": service_type,
            "refresh_status": str(written.get("last_status") or "connected"),
            "snapshot_complete": bool(written.get("snapshot_complete", False)),
            "checked_at": checked_at,
            "using_stale_cache": False,
            "warning": written.get("warning"),
            "discovered_count": len(discovered),
            "unavailable_count": len(written.get("unavailable_models") or []),
            "models": merged,
        }

    # Failure path: preserve previous successful cache intact
    return {
        "provider_id": canonical,
        "profile_id": profile_id,
        "service_type": service_type,
        "refresh_status": status,
        "http_status": probe_result.get("http_status"),
        "checked_at": checked_at,
        "snapshot_complete": bool(previous.get("snapshot_complete", False)),
        "using_stale_cache": bool(previous["cache_hit"]),
        "last_success_at": previous["last_success_at"],
        "models": previous["models"],
    }


async def refresh_provider_catalog(
    provider_id: str,
    base_url: str,
    api_key: str | None = None,
    *,
    profile_id: str = "",
    service_type: str = "llm",
    api_format: str = "auto",
    extra_headers: dict[str, str] | None = None,
    api_version: str = "",
    custom_models: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Manually refresh a provider's model catalog with true in-flight coalescing & cache fallback.

    - Enforces ``OFFLINE_TEST`` / ``LIVE_TEST`` policy upfront and never swallows ``ModelBudgetError``.
    - Coalesces concurrent identical refreshes onto a single network probe so N callers trigger 1 probe.
    - Isolates cache keys & memory state by ``(cache_file_path, service_type, provider_id, profile_id, endpoint)``.
    - Persists ``unavailable_models`` strictly from complete non-partial non-empty snapshots.
    """
    canonical = canonical_provider_name((provider_id or "").strip().lower())
    svc = (service_type or "llm").strip().lower() or "llm"
    enforce_metadata_discovery_policy(base_url, service_type="model")

    cache_path = _cache_file_path()
    path_key = _normalized_cache_path_key(cache_path)
    key = _cache_key(canonical, profile_id, base_url, service_type=svc)
    fp = _config_fingerprint(
        canonical=canonical,
        profile_id=profile_id,
        base_url=base_url,
        service_type=svc,
        api_key=api_key,
        api_format=api_format,
        api_version=api_version,
        extra_headers=extra_headers,
    )
    loop_id = id(asyncio.get_running_loop())
    flight_key = (loop_id, path_key, key, fp)

    created_owner = False
    with _IN_FLIGHT_LOCK:
        task = _IN_FLIGHT_REFRESHES.get(flight_key)
        if task is None or task.done():
            generation = _CACHE_GENERATIONS.get((path_key, key), 0) + 1
            _CACHE_GENERATIONS[(path_key, key)] = generation
            task = asyncio.ensure_future(
                _execute_refresh(
                    canonical=canonical,
                    profile_id=profile_id,
                    base_url=base_url,
                    service_type=svc,
                    cache_path=cache_path,
                    cache_key=key,
                    generation=generation,
                    api_key=api_key,
                    api_format=api_format,
                    extra_headers=extra_headers,
                    api_version=api_version,
                    custom_models=list(custom_models or []),
                )
            )
            _IN_FLIGHT_REFRESHES[flight_key] = task
            created_owner = True

    try:
        result = await asyncio.shield(task) if not created_owner else await task
        return deepcopy(result)
    finally:
        if created_owner:
            with _IN_FLIGHT_LOCK:
                if _IN_FLIGHT_REFRESHES.get(flight_key) is task:
                    _IN_FLIGHT_REFRESHES.pop(flight_key, None)


__all__ = [
    "clear_discovery_cache",
    "get_cached_provider_catalog",
    "get_persisted_discovery_status_map",
    "merge_discovered_models_into_profile",
    "refresh_provider_catalog",
]
