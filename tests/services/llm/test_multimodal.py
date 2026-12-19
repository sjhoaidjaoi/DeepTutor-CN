"""Tests for the two-stage multimodal pipeline.

Stage 1 (:func:`prepare_multimodal_messages`) injects image attachments for
*every* provider/model — there is no ``supports_vision`` pre-flight gate. Since
Phase 02.8-R1 every emitted image part is built from a **sanitized processed
copy**: raw uploads are re-validated and re-encoded, a stored processed copy is
reused, and anything that cannot be sanitized aborts the request instead of
silently sending unsanitized bytes.

Stage 2 (:func:`should_degrade_to_text` + :func:`strip_image_parts*`) is the
post-failure fallback: applied at each call site's retry seam, it strips images
and retries text-only only when the model is *not* in the known-vision
allowlist.
"""

from __future__ import annotations

import base64
import io
from types import SimpleNamespace
from urllib.parse import quote

import pytest
from PIL import Image

from deeptutor.services.llm.multimodal import (
    PRIOR_IMAGE_NOTE,
    UnsafeImageSourceError,
    has_image_parts,
    prepare_multimodal_messages,
    should_degrade_to_text,
    strip_image_parts,
    strip_image_parts_inplace,
)
from deeptutor.services.storage import attachment_store


def _msgs() -> list[dict]:
    return [{"role": "user", "content": "describe"}]


def _png_bytes(size: tuple[int, int] = (64, 64), color: str = "white") -> bytes:
    buffer = io.BytesIO()
    Image.new("RGB", size, color).save(buffer, format="PNG")
    return buffer.getvalue()


def _jpeg_bytes(size: tuple[int, int] = (64, 64)) -> bytes:
    buffer = io.BytesIO()
    Image.new("RGB", size, "blue").save(buffer, format="JPEG", quality=92)
    return buffer.getvalue()


def _b64(data: bytes) -> str:
    return base64.b64encode(data).decode("ascii")


def _img_part_url(message: dict) -> str:
    parts = message["content"]
    img = next(p for p in parts if p.get("type") == "image_url")
    return img["image_url"]["url"]


def _sent_image(message: dict) -> Image.Image:
    encoded = _img_part_url(message).split(",", 1)[1]
    return Image.open(io.BytesIO(base64.b64decode(encoded)))


# ---------------------------------------------------------------------------
# Stage 1: optimistic injection of *sanitized* copies
# ---------------------------------------------------------------------------
def test_openai_compat_refuses_unvalidatable_external_url() -> None:
    """An external URL cannot be validated, so it is refused (fail closed)
    instead of being forwarded to the provider unchecked."""
    att = SimpleNamespace(type="image", url="https://example.com/cat.png", base64="")
    with pytest.raises(UnsafeImageSourceError):
        prepare_multimodal_messages(_msgs(), [att], binding="openai", model="gpt-4o")


def test_openai_compat_sanitizes_base64_when_both_present() -> None:
    """When base64 is set we inline a sanitized copy — works for everyone."""
    att = SimpleNamespace(
        type="image",
        url="https://example.com/cat.png",
        base64=_b64(_png_bytes()),
        mime_type="image/png",
    )
    result = prepare_multimodal_messages(_msgs(), [att], binding="openai", model="gpt-4o")
    url = _img_part_url(result.messages[0])
    assert url.startswith("data:image/png;base64,")
    assert _sent_image(result.messages[0]).size == (64, 64)


def test_unknown_provider_still_injects_images() -> None:
    """Regression for the Doubao/VolcEngine bug: a provider with no capability
    entry (``supports_vision`` defaults False) must STILL receive the image —
    Stage 1 never gates on the capability flag."""
    att = SimpleNamespace(type="image", base64=_b64(_png_bytes()), mime_type="image/png")
    result = prepare_multimodal_messages(
        _msgs(), [att], binding="some-unregistered-provider", model="doubao-1.5-vision-pro"
    )
    assert _img_part_url(result.messages[0]).startswith("data:image/png;base64,")


def test_text_only_model_still_injects_images() -> None:
    """A plain Moonshot text model no longer strips images at Stage 1 — the
    image is injected optimistically; degrade happens later via Stage 2."""
    att = SimpleNamespace(type="image", base64=_b64(_png_bytes()), mime_type="image/png")
    result = prepare_multimodal_messages(
        _msgs(), [att], binding="moonshot", model="moonshot-v1-8k"
    )
    assert _img_part_url(result.messages[0]).startswith("data:image/png;base64,")


def test_corrupt_bytes_abort_instead_of_being_sent() -> None:
    att = SimpleNamespace(type="image", base64=_b64(b"definitely-not-an-image"), mime_type="image/png")
    with pytest.raises(UnsafeImageSourceError):
        prepare_multimodal_messages(_msgs(), [att], binding="openai", model="gpt-4o")


# ---------------------------------------------------------------------------
# Stage 1: URL→base64 resolution from the attachment store
# ---------------------------------------------------------------------------
def test_moonshot_kimi_refuses_external_url_only_attachment() -> None:
    """Moonshot rejects URL-form image_url, and an external url-only attachment
    can never be validated — the request aborts instead of sending bytes we
    never inspected."""
    att = SimpleNamespace(type="image", url="https://example.com/cat.png", base64="")
    with pytest.raises(UnsafeImageSourceError):
        prepare_multimodal_messages(_msgs(), [att], binding="moonshot", model="kimi-k2.6")


def test_moonshot_kimi_resolves_local_attachment_url(tmp_path, monkeypatch) -> None:
    """A ``/files/attachments/...`` URL is read from the AttachmentStore,
    sanitized and re-encoded as inline base64 before being sent to Moonshot."""
    monkeypatch.setenv("CHAT_ATTACHMENT_DIR", str(tmp_path))
    attachment_store.reset_attachment_store()

    sid, aid, name = "sess1", "att1", "cat.png"
    session_dir = tmp_path / sid
    session_dir.mkdir(parents=True)
    (session_dir / f"{aid}_{name}").write_bytes(_png_bytes())

    url = f"/files/attachments/{quote(sid)}/{quote(aid)}/{quote(name)}"
    att = SimpleNamespace(type="image", url=url, base64="")

    try:
        result = prepare_multimodal_messages(
            _msgs(), [att], binding="moonshot", model="kimi-k2.6"
        )
    finally:
        attachment_store.reset_attachment_store()

    assert result.url_images_dropped == 0
    assert _img_part_url(result.messages[0]).startswith("data:image/png;base64,")


def test_resolved_local_attachment_mime_wins_over_filename_guess(tmp_path, monkeypatch) -> None:
    """The MIME of the sanitized copy follows the real container format, not the
    declared/guessed filename."""
    monkeypatch.setenv("CHAT_ATTACHMENT_DIR", str(tmp_path))
    attachment_store.reset_attachment_store()

    sid, aid, name = "sess1", "att1", "photo.jpg"
    session_dir = tmp_path / sid
    session_dir.mkdir(parents=True)
    (session_dir / f"{aid}_{name}").write_bytes(_jpeg_bytes())

    url = f"/files/attachments/{quote(sid)}/{quote(aid)}/{quote(name)}"
    att = SimpleNamespace(type="image", url=url, base64="")

    try:
        result = prepare_multimodal_messages(
            _msgs(), [att], binding="moonshot", model="kimi-k2.6"
        )
    finally:
        attachment_store.reset_attachment_store()

    assert _img_part_url(result.messages[0]).startswith("data:image/jpeg;base64,")


def test_anthropic_url_only_attachment_is_refused_not_sent_empty() -> None:
    """An unvalidatable url-only attachment aborts; an empty base64 source is
    never emitted."""
    att = SimpleNamespace(type="image", url="https://example.com/cat.png", base64="")
    with pytest.raises(UnsafeImageSourceError):
        prepare_multimodal_messages(
            _msgs(), [att], binding="anthropic", model="claude-3-5-sonnet"
        )


def test_anthropic_emits_base64_source_block() -> None:
    att = SimpleNamespace(type="image", base64=_b64(_png_bytes()), mime_type="image/png")
    result = prepare_multimodal_messages(
        _msgs(), [att], binding="anthropic", model="claude-3-5-sonnet"
    )
    parts = result.messages[0]["content"]
    image_part = next(p for p in parts if p.get("type") == "image")
    assert image_part["source"]["type"] == "base64"
    assert image_part["source"]["data"]


# ---------------------------------------------------------------------------
# Stage 1: prior-turn image origin note (#2632)
#
# Prior-turn images are re-attached by the turn executor with
# ``historical=True``; without an origin note the model reads them as fresh
# uploads of the current message ("in the screenshot you sent...").
# ---------------------------------------------------------------------------
def _note_indexes(parts: list[dict]) -> list[int]:
    return [
        i for i, p in enumerate(parts) if p.get("type") == "text" and p["text"] == PRIOR_IMAGE_NOTE
    ]


def test_prior_turn_image_is_preceded_by_origin_note() -> None:
    att = SimpleNamespace(
        type="image", base64=_b64(_png_bytes()), mime_type="image/png", historical=True
    )
    result = prepare_multimodal_messages(_msgs(), [att], binding="openai", model="gpt-4o")
    parts = result.messages[0]["content"]
    notes = _note_indexes(parts)
    assert notes == [1], "exactly one note, between the message text and the image"
    assert parts[0]["text"] == "describe"
    assert parts[2]["type"] == "image_url"


def test_current_turn_upload_gets_no_origin_note() -> None:
    # No ``historical`` attribute at all — every pre-#2632 caller shape.
    att = SimpleNamespace(type="image", base64=_b64(_png_bytes()), mime_type="image/png")
    result = prepare_multimodal_messages(_msgs(), [att], binding="openai", model="gpt-4o")
    parts = result.messages[0]["content"]
    assert _note_indexes(parts) == []
    assert [p["type"] for p in parts] == ["text", "image_url"]


def test_current_turn_upload_with_explicit_historical_false_gets_no_note() -> None:
    att = SimpleNamespace(
        type="image", base64=_b64(_png_bytes()), mime_type="image/png", historical=False
    )
    result = prepare_multimodal_messages(_msgs(), [att], binding="openai", model="gpt-4o")
    assert _note_indexes(result.messages[0]["content"]) == []


def test_mixed_uploads_note_only_the_prior_turn_image() -> None:
    """Current-turn uploads first (executor order), prior images after: the
    note must precede only the historical image."""
    fresh = SimpleNamespace(
        type="image", base64=_b64(_png_bytes((64, 64), "white")), mime_type="image/png"
    )
    prior = SimpleNamespace(
        type="image",
        base64=_b64(_png_bytes((32, 32), "black")),
        mime_type="image/png",
        historical=True,
    )
    result = prepare_multimodal_messages(_msgs(), [fresh, prior], binding="openai", model="gpt-4o")
    parts = result.messages[0]["content"]
    img_idx = [i for i, p in enumerate(parts) if p.get("type") == "image_url"]
    assert img_idx == [1, 3]
    assert _note_indexes(parts) == [2], "note sits directly before the prior image only"


def test_anthropic_prior_turn_image_also_gets_origin_note() -> None:
    att = SimpleNamespace(
        type="image", base64=_b64(_png_bytes()), mime_type="image/png", historical=True
    )
    result = prepare_multimodal_messages(
        _msgs(), [att], binding="anthropic", model="claude-3-5-sonnet"
    )
    parts = result.messages[0]["content"]
    assert _note_indexes(parts) == [1]
    assert parts[2]["type"] == "image"


def test_dropped_prior_turn_image_leaves_no_orphan_note() -> None:
    """A local attachment whose file is gone carries no bytes at all, so it is
    dropped — and its origin note must not survive alone."""
    att = SimpleNamespace(
        type="image",
        url="/files/attachments/gone-session/gone-att/old.png",
        base64="",
        historical=True,
    )
    result = prepare_multimodal_messages(_msgs(), [att], binding="moonshot", model="kimi-k2.6")
    assert result.url_images_dropped == 1
    assert _note_indexes(result.messages[0]["content"]) == []


# ---------------------------------------------------------------------------
# Stage 2: fallback decision + stripping
# ---------------------------------------------------------------------------
def _img_messages() -> list[dict]:
    return [
        {
            "role": "user",
            "content": [
                {"type": "text", "text": "what is this"},
                {"type": "image_url", "image_url": {"url": "data:image/png;base64,QUJD"}},
            ],
        }
    ]


def test_should_degrade_only_for_non_vision_model_with_images() -> None:
    msgs = _img_messages()
    # Not in the known-vision allowlist → degrade to text on failure.
    assert should_degrade_to_text("moonshot", "moonshot-v1-8k", msgs) is True
    # Known vision-capable model → keep images, surface the real error.
    assert should_degrade_to_text("openai", "gpt-4o", msgs) is False
    # Codex uses the Responses API and must not silently retry without its image.
    assert should_degrade_to_text("openai_codex", "gpt-5.6-sol", msgs) is False
    # Qwen3.8-Max is multimodal even though its model ID has no ``-vl`` suffix.
    assert should_degrade_to_text("dashscope", "qwen3.8-max", msgs) is False
    # DeepSeek-V4.1-Flash is natively multimodal under its dated gateway id.
    assert should_degrade_to_text("dashscope", "deepseek-v4.1-flash-1017", msgs) is False
    # An allowlisted provider (VolcEngine) is trusted even for a model we have
    # no per-model entry for.
    assert should_degrade_to_text("volcengine", "doubao-1.5-vision-pro", msgs) is False


def test_should_degrade_is_false_without_images() -> None:
    text_only = [{"role": "user", "content": "hi"}]
    assert should_degrade_to_text("moonshot", "moonshot-v1-8k", text_only) is False


def test_strip_image_parts_inplace_mutates_and_reports() -> None:
    msgs = _img_messages()
    assert has_image_parts(msgs) is True
    changed = strip_image_parts_inplace(msgs)
    assert changed is True
    assert has_image_parts(msgs) is False
    # The text block survives; the image becomes a placeholder.
    types = [p["type"] for p in msgs[0]["content"]]
    assert types == ["text", "text"]
    # No-op on a message list without images.
    assert strip_image_parts_inplace([{"role": "user", "content": "hi"}]) is False


def test_strip_image_parts_returns_new_list_without_mutating() -> None:
    msgs = _img_messages()
    stripped = strip_image_parts(msgs)
    assert has_image_parts(stripped) is False
    # Original is untouched (new-list variant).
    assert has_image_parts(msgs) is True
