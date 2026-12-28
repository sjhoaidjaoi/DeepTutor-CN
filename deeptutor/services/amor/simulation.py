"""In-memory capability fixtures for offline simulations."""

from dataclasses import replace

from deeptutor.services.llm.capability_registry import (
    CapabilityRecord,
    CapabilitySupport,
    ModelCapabilityRegistry,
)


def _default_text_caps(*, reasoning=CapabilitySupport.UNKNOWN):
    return {
        "general_chat": CapabilitySupport.SUPPORTED,
        "reasoning_mode": reasoning,
        "multi_turn_context": CapabilitySupport.SUPPORTED,
    }


def _make_profile(*, provider_id, profile_id, model_id, display_name, caps):
    profile = ModelCapabilityRegistry().resolve(
        provider_id=provider_id,
        profile_id=profile_id,
        model_id=model_id,
        raw_model={"id": model_id, "model": model_id, "name": display_name},
        api_key="simulation-only",
        configured=True,
        apply_discovery_cache=False,
    )
    return replace(profile, capabilities={k: CapabilityRecord(k, v) for k, v in caps.items()})
