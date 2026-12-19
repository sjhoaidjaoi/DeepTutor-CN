"""Phase 02.8-R1.1: strict Base64 canonical validation and URL batch accounting.

Both gates are exercised through ``TurnExecutor._secure_turn_attachments`` —
the production method ``_run_turn`` awaits before any persistence — so a pass
here means the boundary holds on the real upload path, not just in a helper.
"""

from __future__ import annotations

import asyncio
import base64
import contextlib
import io
from pathlib import Path
from typing import Any

import pytest
from PIL import Image

from deeptutor.services.multimodal import (
    ImageLimits,
    ImageValidationError,
    canonical_base64_text,
    decode_base64_image,
    estimate_decoded_bytes,
    preflight_image_batch,
)
from deeptutor.services.llm import factory, request_budget
from deeptutor.services.llm.config import LLMConfig
from deeptutor.services.llm.provider_core.base import LLMResponse
from deeptutor.services.session._turn_runtime_shared import _TurnExecution
from deeptutor.services.session.turns.executor import TurnExecutor
from deeptutor.services.storage.attachment_store import LocalDiskAttachmentStore

SESSION_ID = "sess-r11"
MIB = 1024 * 1024


def _executor() -> TurnExecutor:
    return TurnExecutor.__new__(TurnExecutor)


class SpyStore:
    """Real disk store with a call log and an injectable path override."""

    def __init__(
        self,
        root: Path,
        *,
        fail_ids: tuple[str, ...] = (),
        path_override: dict[str, Any] | None = None,
    ) -> None:
        self._inner = LocalDiskAttachmentStore(root=root)
        self._fail_ids = fail_ids
        self._path_override = path_override or {}
        self.put_calls: list[dict[str, Any]] = []

    async def put(self, **kwargs: Any) -> str:
        self.put_calls.append(dict(kwargs))
        if str(kwargs.get("attachment_id") or "") in self._fail_ids:
            raise RuntimeError("injected attachment store failure")
        return await self._inner.put(**kwargs)

    def resolve_path(self, *, session_id: str, attachment_id: str, filename: str) -> Any:
        if attachment_id in self._path_override:
            return self._path_override[attachment_id]
        return self._inner.resolve_path(
            session_id=session_id, attachment_id=attachment_id, filename=filename
        )


class LyingPath:
    """Reports a small size, returns different bytes (simulates a size change)."""

    def __init__(self, real: Path, reported_size: int) -> None:
        self._real = real
        self._reported = reported_size
        self.name = real.name

    def exists(self) -> bool:
        return True

    def stat(self) -> Any:
        return type("Stat", (), {"st_size": self._reported})()

    def read_bytes(self) -> bytes:
        return self._real.read_bytes()


def _png(size: tuple[int, int] = (64, 64)) -> bytes:
    buffer = io.BytesIO()
    Image.new("RGB", size, "white").save(buffer, format="PNG")
    return buffer.getvalue()


def _jpeg(size: tuple[int, int] = (80, 60)) -> bytes:
    buffer = io.BytesIO()
    Image.new("RGB", size, "red").save(buffer, format="JPEG", quality=92)
    return buffer.getvalue()


def _b64(data: bytes) -> str:
    return base64.b64encode(data).decode("ascii")


def _record(encoded: str, *, rid: str, filename: str, mime: str = "image/png") -> dict[str, Any]:
    return {
        "type": "image",
        "url": "",
        "base64": encoded,
        "filename": filename,
        "mime_type": mime,
        "id": rid,
    }


def _url_record(url: str, *, rid: str, filename: str, size_hint: int | None = None) -> dict[str, Any]:
    record: dict[str, Any] = {
        "type": "image",
        "url": url,
        "base64": "",
        "filename": filename,
        "mime_type": "image/png",
        "id": rid,
    }
    if size_hint is not None:
        # A client-declared size must never influence the server accounting.
        record["size"] = size_hint
        record["file_size"] = size_hint
        record["bytes"] = size_hint
    return record


async def _put_file(store: LocalDiskAttachmentStore, raw: bytes, *, session_id: str,
                    attachment_id: str, filename: str) -> str:
    return await store.put(
        session_id=session_id,
        attachment_id=attachment_id,
        filename=filename,
        data=raw,
        mime_type="image/png",
    )


class _ProviderProbe:
    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []

    async def chat_with_retry(self, **kwargs: Any) -> LLMResponse:
        self.calls.append(dict(kwargs))
        return LLMResponse(content="provider-probe", finish_reason="stop")

    async def aclose(self) -> None:
        return None


@pytest.mark.asyncio
async def test_provider_sentinel_observes_the_actual_factory_boundary(monkeypatch) -> None:
    """Positive control: the sentinel fails if the production factory is invoked."""
    provider = _ProviderProbe()
    config = LLMConfig(
        model="gpt-4o-mini",
        api_key="sk-test-local",
        base_url="http://127.0.0.1:9/v1",
        effective_url="http://127.0.0.1:9/v1",
        binding="openai",
        provider_name="openai",
        provider_mode="standard",
        extra_headers={},
    )
    monkeypatch.setattr(factory, "get_llm_config", lambda: config)
    monkeypatch.setattr(factory, "chain_configured", lambda: False)
    monkeypatch.setattr(
        factory,
        "acquire_runtime_provider",
        lambda _config: contextlib.nullcontext(provider),
    )

    assert await factory.complete("sentinel positive control") == "provider-probe"
    assert len(provider.calls) == 1
    assert provider.calls[0]["messages"]


async def _drive_production_turn_rejection(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    records: list[dict[str, Any]],
) -> tuple[SpyStore, list[str], list[dict[str, Any]], list[str], Path]:
    """Run the real ``_run_turn`` body until its image gate rejects the batch.

    The provider sentinel is installed on ``llm.factory.acquire_runtime_provider``
    (the same entry used by production completion/stream calls), not on a test
    callback hidden behind an exception.
    """
    store = SpyStore(tmp_path)
    provider_calls: list[str] = []
    budget_calls: list[str] = []
    published: list[dict[str, Any]] = []
    budget_db = tmp_path / "request-budget.sqlite3"

    monkeypatch.setattr(
        "deeptutor.services.storage.get_attachment_store",
        lambda: store,
    )

    def _provider_factory(*_args: Any, **_kwargs: Any) -> Any:
        provider_calls.append("acquire_runtime_provider")
        raise AssertionError("provider factory must never be reached for a rejected image batch")

    monkeypatch.setattr(factory, "acquire_runtime_provider", _provider_factory)
    monkeypatch.setattr(request_budget, "budget_path", lambda: budget_db)

    def _budget_spy(name: str):
        def _spy(*_args: Any, **_kwargs: Any) -> Any:
            budget_calls.append(name)
            raise AssertionError(f"RequestBudget.{name} must not be reached")

        return _spy

    for name in ("reserve_request", "mark_request_sent", "settle_usage"):
        monkeypatch.setattr(request_budget, name, _budget_spy(name))

    executor = TurnExecutor.__new__(TurnExecutor)
    executor._reply_queues = {}
    executor._inboxes = {}
    executor._lock = asyncio.Lock()
    executor._executions = {}
    executor.coordinator = None
    executor.store = object()
    executor.turn_engine = object()

    async def _publish(_execution: Any, event: Any) -> dict[str, Any]:
        payload = event.to_dict()
        published.append(payload)
        return payload

    async def _flush(_execution: Any) -> None:
        return None

    async def _transition(*_args: Any, **_kwargs: Any) -> bool:
        return True

    executor._publish_live_event = _publish
    executor._flush_buffered_events = _flush
    executor._transition_execution = _transition

    execution = _TurnExecution(
        turn_id="turn-r11-provider-sentinel",
        session_id=SESSION_ID,
        capability="chat",
        payload={
            "content": "describe the images",
            "attachments": records,
            "capability": "chat",
            "language": "zh",
            "persist_user_message": True,
        },
    )
    await TurnExecutor._run_turn.__wrapped__(executor, execution)
    return store, provider_calls, published, budget_calls, budget_db


# ---------------------------------------------------------------------------
# Task 1 — canonical Base64 validation
# ---------------------------------------------------------------------------


def test_standard_base64_is_accepted_and_size_is_exact() -> None:
    raw = b"abc" * 100
    encoded = _b64(raw)
    assert estimate_decoded_bytes(encoded) == len(raw)
    assert decode_base64_image(encoded) == raw


def test_png_and_jpeg_base64_are_accepted() -> None:
    for raw in (_png(), _jpeg()):
        encoded = _b64(raw)
        assert decode_base64_image(encoded) == raw


def test_valid_data_uri_is_accepted() -> None:
    raw = _png()
    assert decode_base64_image(f"data:image/png;base64,{_b64(raw)}") == raw


def test_trailing_extra_padding_is_refused() -> None:
    encoded = _b64(b"abc" * 100)
    with pytest.raises(ImageValidationError) as error:
        decode_base64_image(encoded + "=" * 100)
    assert error.value.code == "NON_CANONICAL_BASE64"


def test_padding_in_the_middle_is_refused() -> None:
    with pytest.raises(ImageValidationError) as error:
        decode_base64_image("YW=Jj")
    assert error.value.code == "NON_CANONICAL_BASE64"


def test_illegal_characters_are_refused() -> None:
    encoded = _b64(_png())
    for payload in (encoded + "!!!!", encoded[:10] + " " + encoded[11:], encoded + "\n"):
        with pytest.raises(ImageValidationError) as error:
            decode_base64_image(payload)
        assert error.value.code == "NON_CANONICAL_BASE64"


def test_illegal_padding_length_is_refused() -> None:
    # A canonical payload plus one spurious '=' is no longer a multiple of 4.
    encoded = _b64(_png())
    while encoded.endswith("="):
        encoded = encoded[:-1]
    with pytest.raises(ImageValidationError) as error:
        decode_base64_image(encoded + "=")
    assert error.value.code == "NON_CANONICAL_BASE64"


def test_truncated_encoding_is_refused() -> None:
    encoded = _b64(_png())
    with pytest.raises(ImageValidationError) as error:
        decode_base64_image(encoded[:-1])
    assert error.value.code == "NON_CANONICAL_BASE64"


def test_non_base64_data_uri_is_refused() -> None:
    with pytest.raises(ImageValidationError) as error:
        decode_base64_image("data:text/plain,hello")
    assert error.value.code == "NON_CANONICAL_BASE64"


def test_canonical_text_round_trips() -> None:
    encoded = _b64(_png())
    assert canonical_base64_text(encoded) == encoded


def test_padding_inflation_cannot_hide_an_oversized_payload() -> None:
    """The exact reported bypass: a canonical 11 MiB payload plus 6 MiB of '='."""
    encoded = _b64(b"\0" * (11 * MIB))
    attack = encoded + "=" * (6 * MIB)
    # The old estimator subtracted every '=' and reported far less than 11 MiB.
    old_estimate = (len(attack) * 3) // 4 - attack.count("=")
    assert old_estimate < 11 * MIB, "the old formula really did under-count"
    with pytest.raises(ImageValidationError) as error:
        decode_base64_image(attack)
    assert error.value.code == "NON_CANONICAL_BASE64"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("case", "expected_error_code"),
    [
        ("base64", "image_file_too_large"),
        ("url", "image_total_bytes_exceeded"),
        ("mixed", "image_total_bytes_exceeded"),
    ],
)
async def test_overlimit_batch_never_reaches_provider_or_request_budget(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    case: str,
    expected_error_code: str,
) -> None:
    if case == "base64":
        records = [
            _record(_b64(b"\0" * (11 * MIB)), rid="base64", filename="base64.png")
        ]
    elif case == "url":
        inner = LocalDiskAttachmentStore(root=tmp_path)
        records = []
        for index in range(3):
            url = await _put_file(
                inner,
                b"\0" * (9 * MIB),
                session_id=SESSION_ID,
                attachment_id=f"url-{index}",
                filename=f"url-{index}.png",
            )
            records.append(_url_record(url, rid=f"url-{index}", filename=f"url-{index}.png"))
    else:
        inner = LocalDiskAttachmentStore(root=tmp_path)
        url = await _put_file(
            inner,
            b"\0" * (9 * MIB),
            session_id=SESSION_ID,
            attachment_id="mixed-url",
            filename="mixed-url.png",
        )
        nine_mib = _b64(b"\0" * (9 * MIB))
        records = [
            _record(nine_mib, rid="mixed-1", filename="mixed-1.png"),
            _record(nine_mib, rid="mixed-2", filename="mixed-2.png"),
            _url_record(url, rid="mixed-url", filename="mixed-url.png"),
        ]

    store, provider_calls, events, budget_calls, budget_db = (
        await _drive_production_turn_rejection(tmp_path, monkeypatch, records)
    )

    error_events = [
        event for event in events if event.get("type") == "error"
    ]
    assert error_events, "the production executor must surface the image rejection"
    assert error_events[-1]["metadata"]["error_code"] == expected_error_code

    assert provider_calls == [], "the provider factory must not be acquired"
    assert store.put_calls == [], "no original or vision copy may be persisted"
    assert budget_calls == [], "no reserve, send authorization, or usage settlement may occur"
    assert not budget_db.exists(), "the rejected path must not even create the budget database"
    assert request_budget.request_records_readonly(path=budget_db) == []
    assert list(tmp_path.rglob("*vision*")) == []


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("payload", "code"),
    [
        ("extra-padding", "NON_CANONICAL_BASE64"),
        ("mid-padding", "NON_CANONICAL_BASE64"),
        ("illegal-char", "NON_CANONICAL_BASE64"),
        ("truncated", "NON_CANONICAL_BASE64"),
        ("oversized", "FILE_TOO_LARGE"),
    ],
)
async def test_rejected_encodings_never_persist(
    tmp_path: Path, payload: str, code: str
) -> None:
    store = SpyStore(tmp_path)
    canonical = _b64(_png())
    attack = {
        "extra-padding": canonical + "=" * 20,
        "mid-padding": canonical[:8] + "=" + canonical[9:],
        "illegal-char": canonical + "!!!!",
        "truncated": canonical[:-1],
        "oversized": _b64(b"\0" * (11 * MIB)),
    }[payload]
    records = [
        _record(canonical, rid="ok", filename="ok.png"),
        _record(attack, rid="bad", filename="bad.png"),
    ]

    with pytest.raises(ImageValidationError) as error:
        await _executor()._secure_turn_attachments(
            session_id=SESSION_ID,
            attachment_records=records,
            attachment_store=store,
        )

    assert error.value.code == code
    assert store.put_calls == [], "no image file and no vision copy may be written"
    assert records[0]["url"] == "", "no partial persistence of the healthy image"


# ---------------------------------------------------------------------------
# Task 2 — URL attachments count toward the batch budget
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_trusted_session_url_image_passes(tmp_path: Path) -> None:
    store = SpyStore(tmp_path)
    inner = LocalDiskAttachmentStore(root=tmp_path)
    url = await _put_file(inner, _png(), session_id=SESSION_ID, attachment_id="a", filename="a.png")

    await _executor()._secure_turn_attachments(
        session_id=SESSION_ID,
        attachment_records=[_url_record(url, rid="a", filename="a.png")],
        attachment_store=store,
    )


@pytest.mark.asyncio
async def test_external_url_is_refused(tmp_path: Path) -> None:
    store = SpyStore(tmp_path)
    with pytest.raises(ImageValidationError) as error:
        await _executor()._secure_turn_attachments(
            session_id=SESSION_ID,
            attachment_records=[
                _url_record("https://example.com/cat.png", rid="ext", filename="cat.png")
            ],
            attachment_store=store,
        )
    assert error.value.code == "UNTRUSTED_IMAGE_URL"
    assert store.put_calls == []


@pytest.mark.asyncio
async def test_cross_session_url_is_refused(tmp_path: Path) -> None:
    store = SpyStore(tmp_path)
    inner = LocalDiskAttachmentStore(root=tmp_path)
    url = await _put_file(
        inner, _png(), session_id="other-session", attachment_id="x", filename="x.png"
    )
    with pytest.raises(ImageValidationError) as error:
        await _executor()._secure_turn_attachments(
            session_id=SESSION_ID,
            attachment_records=[_url_record(url, rid="x", filename="x.png")],
            attachment_store=store,
        )
    assert error.value.code == "UNTRUSTED_IMAGE_URL"


@pytest.mark.asyncio
async def test_hosted_single_image_over_ten_mib_is_refused(tmp_path: Path) -> None:
    store = SpyStore(tmp_path)
    inner = LocalDiskAttachmentStore(root=tmp_path)
    url = await _put_file(
        inner, b"\0" * (11 * MIB), session_id=SESSION_ID, attachment_id="big", filename="big.png"
    )
    with pytest.raises(ImageValidationError) as error:
        await _executor()._secure_turn_attachments(
            session_id=SESSION_ID,
            attachment_records=[
                _url_record(url, rid="big", filename="big.png", size_hint=1024)
            ],
            attachment_store=store,
        )
    assert error.value.code == "FILE_TOO_LARGE"
    assert store.put_calls == [], "the forged client size hint must not help"


@pytest.mark.asyncio
async def test_three_hosted_nine_mib_images_exceed_the_batch_total(tmp_path: Path) -> None:
    store = SpyStore(tmp_path)
    inner = LocalDiskAttachmentStore(root=tmp_path)
    records = []
    for index in range(3):
        url = await _put_file(
            inner,
            b"\0" * (9 * MIB),
            session_id=SESSION_ID,
            attachment_id=f"u{index}",
            filename=f"u{index}.png",
        )
        records.append(
            _url_record(url, rid=f"u{index}", filename=f"u{index}.png", size_hint=1024)
        )

    with pytest.raises(ImageValidationError) as error:
        await _executor()._secure_turn_attachments(
            session_id=SESSION_ID,
            attachment_records=records,
            attachment_store=store,
        )

    assert error.value.code == "TOTAL_BYTES_EXCEEDED"
    assert store.put_calls == [], "an over-limit batch must not persist anything"
    assert all(not record.get("url") or record["url"] == original for record, original in zip(
        records, [r["url"] for r in records]
    ))


@pytest.mark.asyncio
async def test_mixed_base64_and_hosted_images_exceed_the_batch_total(tmp_path: Path) -> None:
    store = SpyStore(tmp_path)
    inner = LocalDiskAttachmentStore(root=tmp_path)
    hosted_url = await _put_file(
        inner, b"\0" * (9 * MIB), session_id=SESSION_ID, attachment_id="h", filename="h.png"
    )
    nine_mib_b64 = _b64(b"\0" * (9 * MIB))
    records = [
        _record(nine_mib_b64, rid="b1", filename="b1.png"),
        _record(nine_mib_b64, rid="b2", filename="b2.png"),
        _url_record(hosted_url, rid="h", filename="h.png", size_hint=1024),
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
async def test_hosted_size_change_between_preflight_and_read_is_refused(tmp_path: Path) -> None:
    real = tmp_path / "changed.png"
    real.write_bytes(_png())
    lying = LyingPath(real, reported_size=2 * MIB)
    store = SpyStore(tmp_path, path_override={"lied": lying})
    url = f"/files/attachments/{SESSION_ID}/lied/changed.png"

    with pytest.raises(ImageValidationError) as error:
        await _executor()._secure_turn_attachments(
            session_id=SESSION_ID,
            attachment_records=[_url_record(url, rid="lied", filename="changed.png")],
            attachment_store=store,
        )

    assert error.value.code == "IMAGE_SIZE_MISMATCH"
    assert store.put_calls == []


def test_batch_preflight_fails_closed_without_a_url_resolver() -> None:
    records = [_url_record("/files/attachments/s/a/a.png", rid="a", filename="a.png")]
    summary = preflight_image_batch(records)
    assert summary["has_unaccounted"] is True
    assert "UNVERIFIED_IMAGE_SOURCE" in summary["reasons"]

    with pytest.raises(ImageValidationError) as error:
        from deeptutor.services.multimodal import enforce_image_batch

        enforce_image_batch(records)
    assert error.value.code == "UNVERIFIED_IMAGE_SOURCE"


def test_batch_preflight_counts_url_bytes_via_the_resolver() -> None:
    records = [
        _url_record(f"/files/attachments/s/a{i}/a.png", rid=f"a{i}", filename=f"a{i}.png")
        for i in range(3)
    ]
    summary = preflight_image_batch(
        records, ImageLimits(), url_size_resolver=lambda record: 9 * MIB
    )
    assert summary["total_bytes"] == 27 * MIB
    assert summary["exceeds_total_bytes"] is True
