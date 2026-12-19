"""Phase 02.8-R1: production-path image security in the turn executor.

These tests drive ``TurnExecutor._secure_turn_attachments`` — the exact method
``TurnExecutor._run_turn`` awaits before any attachment is persisted and before
any model request is assembled — against a real on-disk attachment store.
They never call ``summarize_batch`` in isolation.
"""

from __future__ import annotations

import base64
import io
from pathlib import Path
from typing import Any

import pytest
from PIL import Image

from deeptutor.services.multimodal import ImageValidationError
from deeptutor.services.session.turns.executor import TurnExecutor
from deeptutor.services.storage.attachment_store import LocalDiskAttachmentStore

SESSION_ID = "sess-r1"


def _executor() -> TurnExecutor:
    # ``_secure_turn_attachments`` is a pure production method of the executor;
    # no runtime state is required to exercise it.
    return TurnExecutor.__new__(TurnExecutor)


class SpyStore:
    """Real disk store with an injectable failure set and a call log."""

    def __init__(self, root: Path, fail_ids: tuple[str, ...] = ()) -> None:
        self._inner = LocalDiskAttachmentStore(root=root)
        self._fail_ids = fail_ids
        self.put_calls: list[dict[str, Any]] = []

    async def put(self, **kwargs: Any) -> str:
        self.put_calls.append(dict(kwargs))
        attachment_id = str(kwargs.get("attachment_id") or "")
        if attachment_id in self._fail_ids:
            raise RuntimeError("injected attachment store failure")
        return await self._inner.put(**kwargs)

    def resolve_path(self, **kwargs: Any) -> Path | None:
        return self._inner.resolve_path(**kwargs)


def _png(size: tuple[int, int] = (64, 64), color: Any = "white") -> bytes:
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


def _record(raw: bytes, *, rid: str, filename: str, mime: str) -> dict[str, Any]:
    return {
        "type": "image",
        "url": "",
        "base64": base64.b64encode(raw).decode("ascii"),
        "filename": filename,
        "mime_type": mime,
        "id": rid,
    }


def _decoded_has_exif(data: bytes) -> bool:
    with Image.open(io.BytesIO(data)) as image:
        return bool(dict(image.getexif()))


@pytest.mark.asyncio
async def test_seven_images_are_refused_before_any_persistence(tmp_path: Path) -> None:
    store = SpyStore(tmp_path)
    records = [
        _record(
            _png((64, 64), (index * 20, index * 20, index * 20)),
            rid=f"a{index}",
            filename=f"a{index}.png",
            mime="image/png",
        )
        for index in range(7)
    ]

    with pytest.raises(ImageValidationError) as error:
        await _executor()._secure_turn_attachments(
            session_id=SESSION_ID,
            attachment_records=records,
            attachment_store=store,
        )

    assert error.value.code == "TOO_MANY_IMAGES"
    assert store.put_calls == [], "an over-limit batch must not persist anything"
    assert all(not record.get("url") for record in records)


@pytest.mark.asyncio
async def test_oversized_base64_is_refused_before_decoding(tmp_path: Path) -> None:
    store = SpyStore(tmp_path)
    # 11 MiB of decoded payload expressed as canonical base64: rejected from the
    # encoded length alone, so the payload is never materialised.
    oversized = base64.b64encode(b"\0" * (11 * 1024 * 1024)).decode("ascii")
    records = [
        _record(_png(), rid="ok", filename="ok.png", mime="image/png"),
        {
            "type": "image",
            "url": "",
            "base64": oversized,
            "filename": "huge.png",
            "mime_type": "image/png",
            "id": "huge",
        },
    ]

    with pytest.raises(ImageValidationError) as error:
        await _executor()._secure_turn_attachments(
            session_id=SESSION_ID,
            attachment_records=records,
            attachment_store=store,
        )

    assert error.value.code == "FILE_TOO_LARGE"
    assert store.put_calls == []
    assert records[0]["base64"], "the healthy image must not be partially persisted"


@pytest.mark.asyncio
async def test_batch_total_bytes_over_limit_is_refused_as_a_whole(tmp_path: Path) -> None:
    store = SpyStore(tmp_path)
    # Three ~9 MiB payloads: each is under the 10 MiB single-image cap but the
    # batch exceeds 25 MiB.
    payload = base64.b64encode(b"\0" * (9 * 1024 * 1024)).decode("ascii")
    records = [
        {
            "type": "image",
            "url": "",
            "base64": payload,
            "filename": f"big{index}.png",
            "mime_type": "image/png",
            "id": f"big{index}",
        }
        for index in range(3)
    ]

    with pytest.raises(ImageValidationError) as error:
        await _executor()._secure_turn_attachments(
            session_id=SESSION_ID,
            attachment_records=records,
            attachment_store=store,
        )

    assert error.value.code == "TOTAL_BYTES_EXCEEDED"
    assert store.put_calls == []


@pytest.mark.asyncio
async def test_valid_batch_persists_original_and_sanitized_copy(tmp_path: Path) -> None:
    store = SpyStore(tmp_path)
    records = [
        _record(_jpeg_with_gps(), rid="gps", filename="gps.jpg", mime="image/jpeg"),
        _record(_png(), rid="plain", filename="plain.png", mime="image/png"),
    ]

    await _executor()._secure_turn_attachments(
        session_id=SESSION_ID,
        attachment_records=records,
        attachment_store=store,
    )

    for record in records:
        meta = record["meta"]
        assert meta["source_kind"] == "processed_copy"
        assert meta["vision_url"], "the processed copy must be stored"
        assert record["url"], "the original stays available for preview"
        inline = base64.b64decode(record["base64"])
        assert not _decoded_has_exif(inline), "inline model bytes must be sanitized"

    stored_ids = {call["attachment_id"] for call in store.put_calls}
    assert {"gps", "gps-vision", "plain", "plain-vision"} == stored_ids


@pytest.mark.asyncio
async def test_original_store_failure_never_exposes_raw_bytes(tmp_path: Path) -> None:
    store = SpyStore(tmp_path, fail_ids=("gps",))
    records = [_record(_jpeg_with_gps(), rid="gps", filename="gps.jpg", mime="image/jpeg")]

    await _executor()._secure_turn_attachments(
        session_id=SESSION_ID,
        attachment_records=records,
        attachment_store=store,
    )

    record = records[0]
    assert record["url"] == "", "the failed original write must not be faked"
    assert record["meta"]["vision_url"], "the processed copy is still stored"
    assert not _decoded_has_exif(base64.b64decode(record["base64"]))


@pytest.mark.asyncio
async def test_vision_copy_store_failure_falls_back_to_in_memory_copy(tmp_path: Path) -> None:
    store = SpyStore(tmp_path, fail_ids=("gps-vision",))
    records = [_record(_jpeg_with_gps(), rid="gps", filename="gps.jpg", mime="image/jpeg")]

    await _executor()._secure_turn_attachments(
        session_id=SESSION_ID,
        attachment_records=records,
        attachment_store=store,
    )

    record = records[0]
    assert record["meta"]["vision_url"] == ""
    assert record["meta"]["source_kind"] == "processed_copy"
    inline = base64.b64decode(record["base64"])
    assert not _decoded_has_exif(inline), "the in-memory processed copy is used, never the raw upload"


@pytest.mark.asyncio
async def test_external_url_image_is_refused(tmp_path: Path) -> None:
    store = SpyStore(tmp_path)
    records = [
        {
            "type": "image",
            "url": "https://example.com/evil.png",
            "base64": "",
            "filename": "evil.png",
            "mime_type": "image/png",
            "id": "evil",
        }
    ]

    with pytest.raises(ImageValidationError) as error:
        await _executor()._secure_turn_attachments(
            session_id=SESSION_ID,
            attachment_records=records,
            attachment_store=store,
        )

    assert error.value.code == "UNTRUSTED_IMAGE_URL"
    assert store.put_calls == []


@pytest.mark.asyncio
async def test_cross_session_url_is_refused_by_the_session_acl(tmp_path: Path) -> None:
    store = SpyStore(tmp_path)
    other = LocalDiskAttachmentStore(root=tmp_path)
    url = await other.put(
        session_id="other-session",
        attachment_id="att",
        filename="att.png",
        data=_png(),
        mime_type="image/png",
    )
    records = [
        {
            "type": "image",
            "url": url,
            "base64": "",
            "filename": "att.png",
            "mime_type": "image/png",
            "id": "att",
        }
    ]

    with pytest.raises(ImageValidationError) as error:
        await _executor()._secure_turn_attachments(
            session_id=SESSION_ID,
            attachment_records=records,
            attachment_store=store,
        )

    assert error.value.code == "UNTRUSTED_IMAGE_URL"


@pytest.mark.asyncio
async def test_trusted_session_url_is_revalidated_and_resanitized(tmp_path: Path) -> None:
    store = SpyStore(tmp_path)
    inner = LocalDiskAttachmentStore(root=tmp_path)
    url = await inner.put(
        session_id=SESSION_ID,
        attachment_id="legacy",
        filename="legacy.jpg",
        data=_jpeg_with_gps(),
        mime_type="image/jpeg",
    )
    records = [
        {
            "type": "image",
            "url": url,
            "base64": "",
            "filename": "legacy.jpg",
            "mime_type": "image/jpeg",
            "id": "legacy",
        }
    ]

    await _executor()._secure_turn_attachments(
        session_id=SESSION_ID,
        attachment_records=records,
        attachment_store=store,
    )

    record = records[0]
    assert record["meta"]["source_kind"] == "processed_copy"
    assert not _decoded_has_exif(base64.b64decode(record["base64"]))


@pytest.mark.asyncio
async def test_corrupt_image_aborts_before_persistence(tmp_path: Path) -> None:
    store = SpyStore(tmp_path)
    records = [
        _record(b"not-an-image-at-all", rid="bad", filename="bad.png", mime="image/png")
    ]

    with pytest.raises(ImageValidationError) as error:
        await _executor()._secure_turn_attachments(
            session_id=SESSION_ID,
            attachment_records=records,
            attachment_store=store,
        )

    assert error.value.code == "CORRUPT_IMAGE"
    assert store.put_calls == []


@pytest.mark.asyncio
async def test_client_declared_mime_is_not_trusted(tmp_path: Path) -> None:
    store = SpyStore(tmp_path)
    records = [
        _record(_png(), rid="spoof", filename="spoof.png", mime="image/jpeg")
    ]

    with pytest.raises(ImageValidationError) as error:
        await _executor()._secure_turn_attachments(
            session_id=SESSION_ID,
            attachment_records=records,
            attachment_store=store,
        )

    assert error.value.code == "MIME_MISMATCH"
    assert store.put_calls == []
