"""Phase 02.8: fail-closed vision capability preflight."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from deeptutor.services.llm.capabilities import set_catalog_capability_overrides
from deeptutor.services.llm.vision_gate import (
    VisionCapabilityError,
    assert_vision_capability,
    image_attachment_count,
    vision_support_state,
)


@pytest.fixture(autouse=True)
def _reset_overrides():
    set_catalog_capability_overrides([])
    yield
    set_catalog_capability_overrides([])


def _image() -> SimpleNamespace:
    return SimpleNamespace(type="image", mime_type="image/png", url="/files/x.png")


def _pdf() -> SimpleNamespace:
    return SimpleNamespace(type="file", mime_type="application/pdf", url="/files/x.pdf")


def test_text_only_model_is_blocked_before_sending():
    with pytest.raises(VisionCapabilityError) as exc:
        assert_vision_capability([_image()], provider="dashscope", model="qwen-plus")
    assert exc.value.code == "vision_capability_unsupported"
    assert exc.value.state == "UNSUPPORTED"
    assert exc.value.retryable is False
    assert "不支持图片输入" in str(exc.value)
    assert "qwen-plus" in str(exc.value)


def test_declared_vision_model_passes():
    state = assert_vision_capability(
        [_image(), _image()], provider="dashscope", model="qwen-vl-max"
    )
    assert state == "SUPPORTED"
    assert vision_support_state("dashscope", "qwen-vl-max") == "SUPPORTED"


def test_official_registry_seed_beats_generic_qwen_text_prefix():
    # qwen3-vl-* starts with the generic "qwen" text prefix; the official
    # Phase 02.8 seed must win and let the image through.
    assert vision_support_state("dashscope", "qwen3-vl-plus") == "SUPPORTED"
    assert vision_support_state("dashscope", "qwen3-vl-flash") == "SUPPORTED"


def test_custom_endpoint_is_not_assumed_vision_capable():
    with pytest.raises(VisionCapabilityError) as exc:
        assert_vision_capability([_image()], provider="custom", model="my-private-vl")
    assert exc.value.code == "vision_capability_unknown"
    assert exc.value.state == "UNKNOWN"


def test_custom_endpoint_requires_explicit_vision_declaration():
    set_catalog_capability_overrides([("custom", "my-private-vl", {"vision": True})])
    assert vision_support_state("custom", "my-private-vl") == "SUPPORTED"
    assert (
        assert_vision_capability([_image()], provider="custom", model="my-private-vl")
        == "SUPPORTED"
    )


def test_unknown_provider_is_unknown_not_supported():
    assert vision_support_state("acme-vision", "mystery-model") == "UNKNOWN"
    with pytest.raises(VisionCapabilityError) as exc:
        assert_vision_capability([_image()], provider="acme-vision", model="mystery-model")
    assert exc.value.code == "vision_capability_unknown"
    assert "UNKNOWN" in str(exc.value)


def test_text_only_turn_is_never_blocked():
    assert assert_vision_capability([_pdf()], provider="dashscope", model="qwen-plus") == (
        "UNSUPPORTED"
    )
    assert assert_vision_capability(None, provider="dashscope", model="qwen-plus") == (
        "UNSUPPORTED"
    )


def test_attachment_count_ignores_non_images():
    assert image_attachment_count([_pdf(), _image(), _pdf()]) == 1
    assert image_attachment_count([]) == 0
