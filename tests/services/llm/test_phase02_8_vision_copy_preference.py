"""Phase 02.8-R1: the model receives a sanitized copy, never the raw upload."""

from __future__ import annotations

import base64
import io
from types import SimpleNamespace

import pytest
from PIL import Image

from deeptutor.services.llm import multimodal


def _png_bytes(size: tuple[int, int] = (64, 64), color: str = "white") -> bytes:
    buffer = io.BytesIO()
    Image.new("RGB", size, color).save(buffer, format="PNG")
    return buffer.getvalue()


def _jpeg_with_gps(size: tuple[int, int] = (80, 60)) -> bytes:
    buffer = io.BytesIO()
    image = Image.new("RGB", size, "red")
    exif = Image.Exif()
    exif[34853] = {1: "N", 2: (30.0, 15.0, 0.0), 3: "E", 4: (120.0, 30.0, 0.0)}
    image.save(buffer, format="JPEG", exif=exif, quality=92)
    return buffer.getvalue()


def _attachment(**overrides) -> SimpleNamespace:
    base = dict(
        type="image",
        url="/files/attachments/s/a/original.jpg",
        base64="",
        filename="original.jpg",
        mime_type="image/jpeg",
        historical=False,
        meta={},
    )
    base.update(overrides)
    return SimpleNamespace(**base)


def _sent_bytes(messages: list[dict]) -> bytes:
    parts = messages[0]["content"]
    image_part = next(part for part in parts if part.get("type") == "image_url")
    return base64.b64decode(image_part["image_url"]["url"].split(",", 1)[1])


def _has_exif(data: bytes) -> bool:
    with Image.open(io.BytesIO(data)) as image:
        return bool(dict(image.getexif()))


def test_vision_copy_is_preferred_for_current_turn_image(monkeypatch) -> None:
    calls: list[str] = []
    vision_bytes = _png_bytes((48, 48))

    def _resolve(url: str):
        calls.append(url)
        if url.endswith("vision.png"):
            return base64.b64encode(vision_bytes).decode("ascii"), "image/png"
        raise AssertionError("the original must not be resolved when a processed copy exists")

    monkeypatch.setattr(multimodal, "_resolve_local_attachment_url", _resolve)
    messages = [{"role": "user", "content": "请解释这张图片"}]
    result = multimodal.prepare_multimodal_messages(
        messages,
        [
            _attachment(
                meta={
                    "contract_version": "mm-1",
                    "original_url": "/files/attachments/s/a/original.jpg",
                    "vision_url": "/files/attachments/s/a/vision.png",
                }
            )
        ],
        binding="openai",
        model="qwen-vl-max",
    )

    content = result.messages[0]["content"]
    image_parts = [part for part in content if part.get("type") == "image_url"]
    assert len(image_parts) == 1
    url = image_parts[0]["image_url"]["url"]
    assert url.startswith("data:image/png;base64,")
    assert _sent_bytes(result.messages) == vision_bytes
    assert "/files/attachments/s/a/vision.png" in calls
    # The original attachment URL is untouched for preview/deletion.
    att = _attachment(meta={"vision_url": "/files/attachments/s/a/vision.png"})
    assert att.url.endswith("original.jpg")


def test_raw_upload_is_sanitized_when_no_vision_copy_exists() -> None:
    """No stored processed copy must never mean "send the original": the raw
    bytes are re-sanitized before they reach the model."""
    raw = _jpeg_with_gps()
    attachment = _attachment(base64=base64.b64encode(raw).decode("ascii"))

    result = multimodal.prepare_multimodal_messages(
        [{"role": "user", "content": "看图"}],
        [attachment],
        binding="openai",
        model="qwen-vl-max",
    )

    sent = _sent_bytes(result.messages)
    assert sent != raw, "the raw upload must not be forwarded verbatim"
    assert not _has_exif(sent), "EXIF/GPS must be stripped before the model sees the image"
    assert attachment.meta["source_kind"] == "processed_copy"


def test_unprocessable_image_aborts_the_request() -> None:
    attachment = _attachment(base64=base64.b64encode(b"not-an-image").decode("ascii"))

    with pytest.raises(multimodal.UnsafeImageSourceError):
        multimodal.prepare_multimodal_messages(
            [{"role": "user", "content": "看图"}],
            [attachment],
            binding="openai",
            model="qwen-vl-max",
        )
