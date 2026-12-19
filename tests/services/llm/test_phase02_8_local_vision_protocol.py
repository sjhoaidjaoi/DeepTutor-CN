"""Phase 02.8: real loopback HTTP tests for the multimodal vision protocol.

Each test boots the mock OpenAI-compatible server on a random 127.0.0.1 port
(port ``0``), so parallel runs cannot collide. No external network, no paid
calls: the server returns fixed marker text.
"""

from __future__ import annotations

import base64
import json
from types import SimpleNamespace
from typing import Any

import openai
import pytest

from deeptutor.services.llm.multimodal import prepare_multimodal_messages
from scripts.multimodal.local_vision_mock_server import (
    LocalVisionMockServer,
    mock_reply_text,
)
from scripts.multimodal.run_phase02_8_vision_protocol import (
    build_test_images,
    build_turn_messages,
    collect_stream,
    image_attachment,
    make_client,
)


@pytest.fixture(scope="module")
def images() -> list[dict[str, Any]]:
    return build_test_images()


@pytest.fixture()
def vision_server() -> Any:
    with LocalVisionMockServer("127.0.0.1", 0) as server:
        yield server


@pytest.fixture()
def client(vision_server: LocalVisionMockServer) -> Any:
    with make_client(vision_server.base_url) as openai_client:
        yield openai_client


def _last_record(server: LocalVisionMockServer) -> dict[str, Any]:
    records = server.records()
    assert records, "expected at least one recorded request"
    return records[-1]


def _sanitized(image: dict[str, Any]) -> bytes:
    """The processed copy the production path must send instead of the raw upload."""
    from deeptutor.services.multimodal import prepare_vision_image

    return prepare_vision_image(
        image["raw"], filename=image["filename"], declared_mime=image["mime"]
    ).data


def _sha12(data: bytes) -> str:
    import hashlib

    return hashlib.sha256(data).hexdigest()[:12]


def test_single_and_double_image_record_fields(
    client: Any, vision_server: LocalVisionMockServer, images: list[dict[str, Any]]
) -> None:
    single_messages = build_turn_messages(
        "请确认收到这张合成图片。", [image_attachment(images[0])]
    )
    single_reply = client.chat.completions.create(
        model="local-vision-mock", messages=single_messages
    )
    assert single_reply.choices[0].message.content == mock_reply_text(1)

    single = _last_record(vision_server)
    assert single["request_index"] == 1
    assert single["model"] == "local-vision-mock"
    assert single["stream"] is False
    assert single["message_count"] == 2
    assert single["image_part_count"] == 1
    assert single["text_part_count"] == 2
    assert single["has_tool_schema"] is False
    assert single["authorization_present"] is True
    assert single["response_status"] == 200
    assert single["stream_aborted"] is False
    assert single["received_at"]

    double_messages = build_turn_messages(
        "请同时确认这两张合成图片。",
        [image_attachment(images[0]), image_attachment(images[1])],
    )
    double_reply = client.chat.completions.create(
        model="local-vision-mock", messages=double_messages
    )
    assert double_reply.choices[0].message.content == mock_reply_text(2)

    double = _last_record(vision_server)
    assert double["request_index"] == 2
    assert double["message_count"] == 2
    assert double["image_part_count"] == 2
    assert double["images"] == [
        {
            "source": "data_url",
            "mime": images[0]["mime"],
            "decoded_bytes": len(_sanitized(images[0])),
            "sha256_12": _sha12(_sanitized(images[0])),
        },
        {
            "source": "data_url",
            "mime": images[1]["mime"],
            "decoded_bytes": len(_sanitized(images[1])),
            "sha256_12": _sha12(_sanitized(images[1])),
        },
    ]


def test_data_url_is_decoded_with_correct_mime_and_count(
    client: Any, vision_server: LocalVisionMockServer, images: list[dict[str, Any]]
) -> None:
    messages = build_turn_messages(
        "这两张 data URL 必须能在服务端解码。",
        [image_attachment(images[0]), image_attachment(images[1])],
    )
    client.chat.completions.create(model="local-vision-mock", messages=messages)

    record = _last_record(vision_server)
    assert record["image_part_count"] == len(record["images"]) == 2
    for recorded, source in zip(record["images"], images):
        assert recorded["source"] == "data_url"
        assert recorded["mime"] == "image/png"
        assert recorded["decoded_bytes"] == len(_sanitized(source))
        assert recorded["decoded_bytes"] > 0
        assert recorded["sha256_12"] == _sha12(_sanitized(source))


def test_text_only_model_returns_400_and_client_receives_error(
    client: Any, vision_server: LocalVisionMockServer, images: list[dict[str, Any]]
) -> None:
    messages = build_turn_messages(
        "不支持视觉的模型应拒绝图片。",
        [image_attachment(images[0])],
        model="text-only-mock",
    )
    with pytest.raises(openai.BadRequestError) as excinfo:
        client.chat.completions.create(model="text-only-mock", messages=messages)

    assert excinfo.value.status_code == 400
    assert "does not support image input" in str(excinfo.value)

    record = _last_record(vision_server)
    assert record["model"] == "text-only-mock"
    assert record["response_status"] == 400
    assert record["image_part_count"] == 1
    assert record["stream"] is False


def test_streaming_returns_at_least_two_deltas_and_finishes(
    client: Any, vision_server: LocalVisionMockServer, images: list[dict[str, Any]]
) -> None:
    messages = build_turn_messages(
        "请流式返回协议确认。", [image_attachment(images[0])]
    )
    stream = client.chat.completions.create(
        model="local-vision-mock", messages=messages, stream=True
    )
    text, pieces, finish_reasons = collect_stream(stream)

    assert len(pieces) >= 2
    assert text == mock_reply_text(1)
    assert finish_reasons == ["stop"]

    record = _last_record(vision_server)
    assert record["stream"] is True
    assert record["stream_aborted"] is False
    assert record["response_status"] == 200


def test_stream_break_is_observable_by_the_client(
    client: Any, vision_server: LocalVisionMockServer, images: list[dict[str, Any]]
) -> None:
    messages = build_turn_messages(
        "这个流会在中途被本地 Mock 中断。",
        [image_attachment(images[0])],
        model="stream-break-mock",
    )

    pieces: list[str] = []
    with pytest.raises(openai.APIError):
        stream = client.chat.completions.create(
            model="stream-break-mock", messages=messages, stream=True
        )
        for chunk in stream:
            if not chunk.choices:
                continue
            delta = chunk.choices[0].delta
            content = getattr(delta, "content", None) if delta is not None else None
            if content:
                pieces.append(content)

    assert "".join(pieces), "client should observe partial content before the break"

    record = _last_record(vision_server)
    assert record["model"] == "stream-break-mock"
    assert record["stream"] is True
    assert record["stream_aborted"] is True


def test_records_never_contain_full_base64(
    client: Any, vision_server: LocalVisionMockServer, images: list[dict[str, Any]]
) -> None:
    messages = build_turn_messages(
        "记录中不得出现完整 base64。",
        [image_attachment(images[0]), image_attachment(images[1])],
    )
    client.chat.completions.create(model="local-vision-mock", messages=messages)

    serialized = json.dumps(vision_server.records(), ensure_ascii=False)
    for source in images:
        assert source["b64"] not in serialized
        assert source["b64"][:64] not in serialized
    assert "data:image/png;base64," not in serialized


def test_prepare_multimodal_messages_builds_image_url_parts(
    images: list[dict[str, Any]],
) -> None:
    attachment = SimpleNamespace(
        type="image",
        url="",
        base64=images[0]["b64"],
        filename=images[0]["filename"],
        mime_type="image/png",
        historical=False,
    )
    messages: list[dict[str, Any]] = [
        {"role": "system", "content": "system"},
        {"role": "user", "content": "请描述这张图。"},
    ]
    result = prepare_multimodal_messages(
        messages, [attachment], binding="openai", model="local-vision-mock"
    )

    content = result.messages[-1]["content"]
    assert isinstance(content, list)
    assert [part["type"] for part in content] == ["text", "image_url"]
    assert content[0]["text"] == "请描述这张图。"

    image_part = content[1]
    assert set(image_part) == {"type", "image_url"}
    assert image_part["image_url"]["url"].startswith("data:image/png;base64,")
    encoded = image_part["image_url"]["url"].split(",", 1)[1]
    assert base64.b64decode(encoded) == _sanitized(images[0])
    assert base64.b64decode(encoded) != images[0]["raw"], "the raw upload must not be sent"
    assert result.url_images_dropped == 0
