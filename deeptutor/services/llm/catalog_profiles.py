"""Share the same redacted profile resolution across catalog preview and offline routing."""

from typing import Any

from deeptutor.services.config import get_model_catalog_service, restore_catalog_secrets
from deeptutor.services.config.settings_draft import get_settings_draft_service


def resolve_catalog_profiles_for_filter(
    *,
    service_type: str | None,
    use_draft: bool,
    include_discovered_unconfigured: bool = False,
    catalog_svc=None,
    draft_svc=None,
) -> list[Any]:
    """Resolve redacted catalog model profiles for read-only candidate filtering."""
    from deeptutor.services.llm.capability_registry import get_capability_registry
    from deeptutor.services.llm.catalog_discovery import get_cached_provider_catalog

    catalog_svc = catalog_svc or get_model_catalog_service()
    catalog = catalog_svc.load_readonly()
    if use_draft:
        draft_catalog = (draft_svc or get_settings_draft_service()).load().get("catalog")
        if isinstance(draft_catalog, dict):
            catalog = restore_catalog_secrets(draft_catalog, catalog)
            catalog = catalog_svc.resolve_connections(catalog)
    services = catalog.get("services", {})
    target_services = (
        (service_type,)
        if service_type
        else ("llm", "task", "embedding", "tts", "stt", "imagegen", "videogen")
    )
    registry = get_capability_registry()
    resolved_profiles: list[Any] = []
    for svc_name in target_services:
        svc = services.get(svc_name)
        if not isinstance(svc, dict):
            continue
        for profile in svc.get("profiles") or ():
            if not isinstance(profile, dict):
                continue
            profile_id = str(profile.get("id") or "")
            binding = str(profile.get("binding") or profile.get("provider") or "custom")
            base_url = str(profile.get("base_url") or "")
            api_key = profile.get("api_key")
            api_format = str(profile.get("api_format") or "auto")
            wire_api = str(profile.get("wire_api") or "auto")
            configured_models = [
                raw_model
                for raw_model in (profile.get("models") or ())
                if isinstance(raw_model, dict)
            ]
            seen_ids: set[str] = set()
            for raw_model in configured_models:
                model_id = str(
                    raw_model.get("vendor_model_id")
                    or raw_model.get("model")
                    or raw_model.get("id")
                    or ""
                )
                if model_id:
                    seen_ids.add(model_id.strip().lower())
                resolved_profiles.append(
                    registry.resolve(
                        provider_id=binding,
                        model_id=model_id,
                        profile_id=profile_id,
                        service_type=svc_name,
                        raw_model=raw_model,
                        base_url=base_url,
                        api_key=api_key,
                        api_format=api_format,
                        wire_api=wire_api,
                        configured=True,
                    )
                )
            if include_discovered_unconfigured:
                cached = get_cached_provider_catalog(
                    binding,
                    profile_id=profile_id,
                    base_url=base_url,
                    service_type=svc_name,
                    custom_models=configured_models,
                )
                for entry in cached.get("models") or ():
                    if not isinstance(entry, dict) or entry.get("configured", True):
                        continue
                    mid = str(entry.get("model_id") or "").strip()
                    if not mid or mid.lower() in seen_ids:
                        continue
                    seen_ids.add(mid.lower())
                    resolved_profiles.append(
                        registry.resolve(
                            provider_id=binding,
                            model_id=mid,
                            profile_id=profile_id,
                            service_type=svc_name,
                            raw_model={
                                "id": mid,
                                "name": entry.get("display_name") or mid,
                                "model": mid,
                                "origin": entry.get("origin") or "discovered",
                                "status": entry.get("status") or "active",
                                "discovered": True,
                                "configured": False,
                                "discovered_capabilities": entry.get("discovered_capabilities")
                                or {},
                            },
                            base_url=base_url,
                            api_key=api_key,
                            api_format=api_format,
                            wire_api=wire_api,
                            configured=False,
                        )
                    )
    return resolved_profiles
