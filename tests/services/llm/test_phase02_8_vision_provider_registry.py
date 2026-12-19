"""Phase 02.8.2: DashScope vision model capability seed registration tests."""

from __future__ import annotations

from deeptutor.services.llm.capability_registry import (
    CapabilityEvidenceType,
    CapabilitySupport,
    ModelCapabilityRegistry,
    OFFICIAL_MODEL_CAPABILITIES,
)

_CHECKED_AT = "2026-12-09"

_VISION_SEEDS = {
    "qwen-vl-max": {
        "doc_url": "https://help.aliyun.com/zh/model-studio/qwen-vl-max",
        "context_window": 131_072,
        "max_output_tokens": 8_192,
    },
    "qwen-vl-plus": {
        "doc_url": "https://help.aliyun.com/zh/model-studio/qwen-vl-plus",
        "context_window": 131_072,
        "max_output_tokens": 8_192,
    },
    "qwen3-vl-plus": {
        "doc_url": "https://help.aliyun.com/zh/model-studio/qwen3-vl-plus",
        "context_window": 262_144,
        "max_output_tokens": 32_768,
    },
    "qwen3-vl-flash": {
        "doc_url": "https://docs.bailian.console.aliyun.com/zh/model-studio/qwen3-vl-flash",
        "context_window": 262_144,
        "max_output_tokens": 32_768,
    },
    "qwen2.5-vl-72b-instruct": {
        "doc_url": "https://help.aliyun.com/zh/model-studio/model-deployment-token",
        "context_window": None,
        "max_output_tokens": None,
    },
}

_DOCUMENTED_TOOL_CALLING = {
    "qwen-vl-max": CapabilitySupport.UNSUPPORTED,
    "qwen-vl-plus": CapabilitySupport.UNSUPPORTED,
    "qwen3-vl-plus": CapabilitySupport.SUPPORTED,
    "qwen3-vl-flash": CapabilitySupport.SUPPORTED,
}


def _resolve(model_id: str):
    return ModelCapabilityRegistry().resolve(
        provider_id="dashscope",
        model_id=model_id,
        profile_id="dashscope-default",
    )


def test_dashscope_vision_models_resolve_image_input_supported() -> None:
    registry = ModelCapabilityRegistry()
    for model_id, expected in _VISION_SEEDS.items():
        profile = registry.resolve(
            provider_id="dashscope",
            model_id=model_id,
            profile_id="dashscope-default",
        )
        assert (
            profile.state_of("image_input") is CapabilitySupport.SUPPORTED
        ), f"{model_id} should be image-capable"
        assert profile.state_of("text_input") is CapabilitySupport.SUPPORTED
        assert profile.state_of("text_output") is CapabilitySupport.SUPPORTED

        record = profile.capabilities["image_input"]
        official = [
            ev
            for ev in record.evidences
            if ev.evidence_type is CapabilityEvidenceType.OFFICIAL_DOC
        ]
        assert official, f"{model_id} image_input needs an official-doc evidence"
        assert official[-1].source_url_or_version == expected["doc_url"]
        assert official[-1].checked_at == _CHECKED_AT
        assert official[-1].source.strip()

        assert profile.limits.context_window == expected["context_window"]
        assert profile.limits.max_output_tokens == expected["max_output_tokens"]

    for model_id, tool_state in _DOCUMENTED_TOOL_CALLING.items():
        profile = registry.resolve(
            provider_id="dashscope",
            model_id=model_id,
            profile_id="dashscope-default",
        )
        assert profile.state_of("tool_calling") is tool_state


def test_dashscope_text_models_remain_image_unsupported() -> None:
    for model_id in ("qwen-plus", "qwen-max", "qwen-turbo"):
        profile = _resolve(model_id)
        assert (
            profile.state_of("image_input") is CapabilitySupport.UNSUPPORTED
        ), f"{model_id} must stay text-only"


def test_unregistered_qwen_text_model_is_not_marked_vision_supported() -> None:
    profile = _resolve("qwen-legacy-text-unregistered")
    assert profile.state_of("image_input") is not CapabilitySupport.SUPPORTED


def test_every_official_seed_has_doc_url_and_source_label() -> None:
    for (provider_id, model_id), seed in OFFICIAL_MODEL_CAPABILITIES.items():
        assert seed.doc_url.strip(), f"{provider_id}/{model_id} missing doc_url"
        assert seed.source_label.strip(), f"{provider_id}/{model_id} missing source_label"

    for model_id in _VISION_SEEDS:
        seed = OFFICIAL_MODEL_CAPABILITIES[("dashscope", model_id)]
        assert seed.checked_at == _CHECKED_AT, f"{model_id} must record the 2026-12-09 check"
