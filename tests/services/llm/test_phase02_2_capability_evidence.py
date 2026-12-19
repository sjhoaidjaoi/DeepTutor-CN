"""Suite B & Task 02.2.9: Model capability registration, evidence & candidate filtering tests."""

from __future__ import annotations

import pytest

from deeptutor.services.llm.candidate_filter import (
    TaskCapabilityRequirements,
    filter_model_candidates,
)
from deeptutor.services.llm.capability_registry import (
    ALL_CAPABILITY_NAMES,
    CapabilityEvidence,
    CapabilityEvidenceType,
    CapabilitySupport,
    ModelCapabilityRegistry,
)


def test_capability_profile_covers_all_fields_and_preserves_unknowns() -> None:
    registry = ModelCapabilityRegistry()
    profile = registry.resolve(
        provider_id="custom",
        model_id="unverified-campus-model",
        profile_id="custom-1",
        base_url="http://127.0.0.1:8000/v1",
        api_key="dummy-key",
    )

    assert set(profile.capabilities) == set(ALL_CAPABILITY_NAMES)
    # Unknown custom relay model MUST stay UNKNOWN, not falsely checked supported
    assert profile.state_of("tool_calling") is CapabilitySupport.UNKNOWN
    assert profile.state_of("image_input") is CapabilitySupport.UNKNOWN
    assert profile.state_of("reasoning_mode") is CapabilitySupport.UNKNOWN
    # Unknown price MUST stay None (never 0 / free)
    assert profile.cost_availability.input_price is None
    assert profile.cost_availability.output_price is None
    # Unknown context window MUST stay None (never guessed default large window)
    assert profile.limits.context_window is None
    assert profile.limits.budget_precision == "exact_network"


def test_supported_unsupported_unknown_and_simulated_vs_real_vendor_evidence() -> None:
    registry = ModelCapabilityRegistry()
    # Record a local simulated protocol test for qwen-plus tool_calling
    registry.record_evidence(
        provider_id="dashscope",
        model_id="qwen-plus",
        profile_id="dash-1",
        evidence=CapabilityEvidence(
            capability="tool_calling",
            state=CapabilitySupport.SUPPORTED,
            evidence_type=CapabilityEvidenceType.SIMULATED_PROTOCOL_TEST,
            source="local_http_fixture:dashscope_chat_completions",
            source_url_or_version="fixture://127.0.0.1",
            checked_at="2026-12-08",
            verification_type="local_protocol_simulation",
            verification_result="passed_local_only",
            known_limitations="Local HTTP test only; does not constitute real vendor E2E signoff.",
        ),
    )

    profile = registry.resolve(
        provider_id="dashscope",
        model_id="qwen-plus",
        profile_id="dash-1",
        api_key="sk-test-fixture",
    )

    assert profile.state_of("tool_calling") is CapabilitySupport.SUPPORTED
    assert profile.state_of("image_input") is CapabilitySupport.UNSUPPORTED
    assert profile.state_of("audio_input") is CapabilitySupport.UNKNOWN

    tool_record = profile.capabilities["tool_calling"]
    ev_types = {ev.evidence_type for ev in tool_record.evidences}
    assert CapabilityEvidenceType.OFFICIAL_DOC in ev_types
    assert CapabilityEvidenceType.SIMULATED_PROTOCOL_TEST in ev_types
    assert CapabilityEvidenceType.REAL_VENDOR_VERIFIED not in ev_types
    # Simulated local test MUST NOT claim real vendor verification
    assert tool_record.real_vendor_verified is False

    # Updating evidence later with a real vendor verification flips real_vendor_verified=True
    registry.record_evidence(
        provider_id="dashscope",
        model_id="qwen-plus",
        profile_id="dash-1",
        evidence=CapabilityEvidence(
            capability="tool_calling",
            state=CapabilitySupport.SUPPORTED,
            evidence_type=CapabilityEvidenceType.REAL_VENDOR_VERIFIED,
            source="manual_smoke_record",
            source_url_or_version="vendor://dashscope",
            checked_at="2026-12-08",
            verification_type="real_vendor_probe",
            verification_result="passed",
        ),
    )
    updated = registry.resolve(
        provider_id="dashscope",
        model_id="qwen-plus",
        profile_id="dash-1",
        api_key="sk-test-fixture",
    )
    assert updated.capabilities["tool_calling"].real_vendor_verified is True


def test_conflicting_capability_evidence_preserves_sources_without_faking_certainty() -> None:
    registry = ModelCapabilityRegistry()
    # qwen-plus has OFFICIAL_DOC image_input=UNSUPPORTED. Suppose a relay probe claims SUPPORTED.
    registry.record_evidence(
        provider_id="dashscope",
        model_id="qwen-plus",
        profile_id="conflict-prof",
        evidence=CapabilityEvidence(
            capability="image_input",
            state=CapabilitySupport.SUPPORTED,
            evidence_type=CapabilityEvidenceType.SIMULATED_PROTOCOL_TEST,
            source="third_party_probe_claim",
            source_url_or_version="local://claim",
            checked_at="2026-12-08",
            verification_type="synthetic_probe",
            verification_result="claimed_supported",
        ),
    )

    profile = registry.resolve(
        provider_id="dashscope",
        model_id="qwen-plus",
        profile_id="conflict-prof",
        api_key="sk-dummy",
    )
    rec = profile.capabilities["image_input"]
    assert rec.conflicted is True
    assert "Conflicting capability evidence" in rec.conflict_detail
    # Without user override, conflict downgrades certainty to UNKNOWN
    assert rec.state is CapabilitySupport.UNKNOWN
    assert "image_input" in profile.summary["conflicted_capabilities"]

    # Explicit user override breaks the tie deterministically while still preserving conflict trace
    overridden = registry.resolve(
        provider_id="dashscope",
        model_id="qwen-plus",
        profile_id="conflict-prof",
        api_key="sk-dummy",
        raw_model={"id": "qp", "model": "qwen-plus", "capabilities": {"vision": False}},
    )
    assert overridden.capabilities["image_input"].state is CapabilitySupport.UNSUPPORTED
    assert overridden.capabilities["image_input"].conflicted is True


def test_deterministic_candidate_filter_partitions_eligible_ineligible_and_unknown() -> None:
    registry = ModelCapabilityRegistry()
    profiles = [
        registry.resolve(
            provider_id="deepseek",
            model_id="deepseek-reasoner",
            profile_id="p-ds",
            api_key="sk-ds",
            raw_model={
                "id": "r1",
                "model": "deepseek-reasoner",
                "context_window": "128000",
            },
        ),
        registry.resolve(
            provider_id="zhipu",
            model_id="glm-4.6v",
            profile_id="p-zhipu",
            api_key="sk-zp",
        ),
        registry.resolve(
            provider_id="custom",
            model_id="mystery-model",
            profile_id="p-custom",
            api_key="sk-custom",
        ),
        registry.resolve(
            provider_id="anthropic",
            model_id="claude-sonnet-4-6",
            profile_id="p-anth",
            api_key="sk-anth",
        ),
        registry.resolve(
            provider_id="dashscope",
            model_id="text-embedding-v3",
            profile_id="p-emb",
            service_type="embedding",
            api_key="sk-dash",
            raw_model={
                "id": "emb",
                "model": "text-embedding-v3",
                "dimension": "1024",
            },
        ),
    ]

    # Query 1: reasoning + tool_calling + image_input + strict exact_network budget
    vision_tool_req = TaskCapabilityRequirements(
        reasoning_mode=True,
        tool_calling=True,
        image_input=True,
        min_context_window=65536,
        require_exact_network_budget=True,
    )
    res1 = filter_model_candidates(profiles, vision_tool_req)
    assert [c.vendor_model_id for c in res1.eligible] == ["glm-4.6v"]
    assert {c.vendor_model_id for c in res1.ineligible} == {
        "deepseek-reasoner",
        "claude-sonnet-4-6",
        "text-embedding-v3",
    }
    assert [c.vendor_model_id for c in res1.unknown] == ["mystery-model"]

    by_id = {c.canonical_key: c for c in res1.ineligible}
    assert "unsupported_capability:image_input" in by_id["llm:p-ds:r1"].exclusion_reasons
    assert "budget_precision_insufficient:invocation_only" in by_id["llm:p-anth:claude-sonnet-4-6"].exclusion_reasons
    assert "tool_calling" in res1.eligible[0].evidences

    # Query 2: Embedding 1024-dim requirement
    emb_req = TaskCapabilityRequirements(
        service_type="embedding",
        require_embedding=True,
        required_embedding_dimension=1024,
        require_exact_network_budget=True,
    )
    res2 = filter_model_candidates(profiles, emb_req)
    assert [c.vendor_model_id for c in res2.eligible] == ["text-embedding-v3"]
    assert "embedding_dim=1024" in res2.eligible[0].matched_requirements
