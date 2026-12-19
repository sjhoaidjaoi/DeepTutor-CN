"""Phase 02.8-R1: fail-closed multimodal assembly and vision gate.

Covers the two security invariants that must hold on the production request
path:

* an image part is never built from unsanitized bytes;
* an unknown model is never promoted to SUPPORTED, and a broken capability
  registry fails closed.
"""

from __future__ import annotations

import base64
import io
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from PIL import Image

from deeptutor.services.llm import multimodal
from deeptutor.services.llm.capabilities import set_catalog_capability_overrides
from deeptutor.services.llm.multimodal import (
    UnsafeImageSourceError,
    prepare_multimodal_messages,
)
from deeptutor.services.llm.vision_gate import (
    VisionCapabilityError,
    assert_vision_capability,
    vision_support_state,
)
from deeptutor.services.session.source_inventory import collect_prior_image_attachments
from deeptutor.services.storage.attachment_store import LocalDiskAttachmentStore

SESSION_ID = "sess-r1"


def _jpeg_with_gps(size: tuple[int, int] = (80, 60)) -> bytes:
    buffer = io.BytesIO()
    image = Image.new("RGB", size, "red")
    exif = Image.Exif()
    exif[34853] = {1: "N", 2: (30.0, 15.0, 0.0), 3: "E", 4: (120.0, 30.0, 0.0)}
    image.save(buffer, format="JPEG", exif=exif, quality=92)
    return buffer.getvalue()


def _png(size: tuple[int, int] = (64, 64)) -> bytes:
    buffer = io.BytesIO()
    Image.new("RGB", size, "white").save(buffer, format="PNG")
    return buffer.getvalue()


def _attachment(**overrides: Any) -> SimpleNamespace:
    base = dict(
        type="image",
        url="",
        base64="",
        filename="photo.jpg",
        mime_type="image/jpeg",
        historical=False,
        meta={},
    )
    base.update(overrides)
    return SimpleNamespace(**base)


def _sent_bytes(messages: list[dict[str, Any]]) -> bytes:
    parts = messages[-1]["content"]
    image_part = next(part for part in parts if part.get("type") == "image_url")
    encoded = image_part["image_url"]["url"].split(",", 1)[1]
    return base64.b64decode(encoded)


def _has_exif(data: bytes) -> bool:
    with Image.open(io.BytesIO(data)) as image:
        return bool(dict(image.getexif()))


def test_inline_upload_is_sanitized_before_it_reaches_the_model() -> None:
    raw = _jpeg_with_gps()
    attachment = _attachment(base64=base64.b64encode(raw).decode("ascii"))

    result = prepare_multimodal_messages(
        [{"role": "user", "content": "看图"}],
        [attachment],
        binding="openai",
        model="qwen-vl-max",
    )

    sent = _sent_bytes(result.messages)
    assert not _has_exif(sent), "raw EXIF/GPS must never reach the model"
    assert attachment.meta["source_kind"] == "processed_copy"


def test_stored_processed_copy_is_preferred(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("CHAT_ATTACHMENT_DIR", str(tmp_path))
    from deeptutor.services.storage import attachment_store as attachment_store_module

    attachment_store_module.reset_attachment_store()
    store = attachment_store_module.get_attachment_store()
    import asyncio

    vision_url = asyncio.run(
        store.put(
            session_id=SESSION_ID,
            attachment_id="att-vision",
            filename="vision.jpg",
            data=_png(),
            mime_type="image/png",
        )
    )
    attachment = _attachment(
        base64=base64.b64encode(_jpeg_with_gps()).decode("ascii"),
        meta={"source_kind": "processed_copy", "vision_url": vision_url},
    )

    try:
        result = prepare_multimodal_messages(
            [{"role": "user", "content": "看图"}],
            [attachment],
            binding="openai",
            model="qwen-vl-max",
        )
    finally:
        attachment_store_module.reset_attachment_store()

    sent = _sent_bytes(result.messages)
    with Image.open(io.BytesIO(sent)) as image:
        assert image.format == "PNG", "the stored processed copy must be used verbatim"


def test_corrupt_image_aborts_instead_of_sending_raw_bytes() -> None:
    attachment = _attachment(base64=base64.b64encode(b"not-an-image").decode("ascii"))

    with pytest.raises(UnsafeImageSourceError) as error:
        prepare_multimodal_messages(
            [{"role": "user", "content": "看图"}],
            [attachment],
            binding="openai",
            model="qwen-vl-max",
        )

    assert error.value.error_code == "image_unprocessed_source"
    assert error.value.retryable is False


def test_external_url_image_is_refused() -> None:
    attachment = _attachment(url="https://example.com/cat.png", base64="")

    with pytest.raises(UnsafeImageSourceError):
        prepare_multimodal_messages(
            [{"role": "user", "content": "看图"}],
            [attachment],
            binding="openai",
            model="qwen-vl-max",
        )


def test_missing_local_attachment_is_dropped_without_sending_anything(tmp_path: Path) -> None:
    attachment = _attachment(
        url=f"/files/attachments/{SESSION_ID}/gone/photo.jpg", base64=""
    )

    result = prepare_multimodal_messages(
        [{"role": "user", "content": "看图"}],
        [attachment],
        binding="openai",
        model="qwen-vl-max",
    )

    assert result.url_images_dropped == 1
    assert not any(
        part.get("type") == "image_url" for part in result.messages[-1]["content"]
    )


@pytest.mark.asyncio
async def test_prior_image_collector_carries_the_processed_copy_reference() -> None:
    class _Store:
        async def get_messages(self, session_id: str) -> list[dict[str, Any]]:
            return [
                {
                    "id": 1,
                    "role": "user",
                    "content": "看图",
                    "parent_message_id": None,
                    "attachments": [
                        {
                            "id": "img-1",
                            "type": "image",
                            "filename": "fig.png",
                            "mime_type": "image/png",
                            "url": f"/files/attachments/{SESSION_ID}/img-1/fig.png",
                            "meta": {
                                "contract_version": "mm-1",
                                "source_kind": "processed_copy",
                                "vision_url": f"/files/attachments/{SESSION_ID}/img-1-vision/vision.png",
                            },
                        }
                    ],
                }
            ]

    records = await collect_prior_image_attachments(
        _Store(), session_id=SESSION_ID, leaf_message_id=None
    )

    assert records[0]["meta"]["source_kind"] == "processed_copy"
    assert records[0]["meta"]["vision_url"].endswith("vision.png")


# ---------------------------------------------------------------------------
# Vision gate
# ---------------------------------------------------------------------------


@pytest.fixture(autouse=True)
def _reset_overrides():
    set_catalog_capability_overrides([])
    yield
    set_catalog_capability_overrides([])


def _image() -> SimpleNamespace:
    return SimpleNamespace(type="image", mime_type="image/png", url="/files/x.png")


def test_registry_failure_is_fail_closed(monkeypatch) -> None:
    from deeptutor.services.llm import capability_registry

    def _boom():
        raise RuntimeError("registry unavailable")

    monkeypatch.setattr(capability_registry, "get_capability_registry", _boom)

    assert vision_support_state("dashscope", "qwen-vl-max") == "UNKNOWN"
    with pytest.raises(VisionCapabilityError) as error:
        assert_vision_capability([_image()], provider="dashscope", model="qwen-vl-max")
    assert error.value.code == "vision_capability_unknown"
    assert error.value.state == "UNKNOWN"


def test_provider_level_generalisation_never_grants_supported() -> None:
    # ``openai`` declares provider-wide vision support; an unregistered model
    # must still be UNKNOWN instead of inheriting it.
    assert vision_support_state("openai", "my-unregistered-model") == "UNKNOWN"
    with pytest.raises(VisionCapabilityError):
        assert_vision_capability([_image()], provider="openai", model="my-unregistered-model")


def test_model_level_declarations_still_pass() -> None:
    assert vision_support_state("dashscope", "qwen-vl-max") == "SUPPORTED"
    assert vision_support_state("dashscope", "qwen3-vl-plus") == "SUPPORTED"
    assert vision_support_state("dashscope", "qwen3-vl-flash") == "SUPPORTED"
    assert vision_support_state("openai", "gpt-4o") == "SUPPORTED"


def test_text_only_model_stays_unsupported() -> None:
    assert vision_support_state("dashscope", "qwen-plus") == "UNSUPPORTED"


def test_explicit_catalog_declaration_still_wins() -> None:
    set_catalog_capability_overrides([("custom", "my-private-vl", {"vision": True})])
    assert vision_support_state("custom", "my-private-vl") == "SUPPORTED"


def test_unknown_provider_stays_unknown() -> None:
    assert vision_support_state("acme-vision", "mystery-model") == "UNKNOWN"


def test_multimodal_module_exposes_the_abort_error() -> None:
    assert multimodal.UnsafeImageSourceError.error_code == "image_unprocessed_source"
