"""Phase 02.8 experiment: real loopback HTTP multimodal vision protocol.

Starts the local ``127.0.0.1`` mock vision server, builds messages through the
app-layer constructor :func:`deeptutor.services.llm.multimodal.prepare_multimodal_messages`,
sends them with the OpenAI SDK against the mock endpoint, and verifies the
server-side request summaries against independently computed expectations.

Constraints honoured here:
- loopback only, no external network;
- synthetic credentials (``sk-test-local``) and Pillow-generated images;
- no paid model calls; the fixed mock reply is not a vision result.
"""

from __future__ import annotations

import base64
from datetime import datetime, timezone
import hashlib
import io
import json
import os
from pathlib import Path
from types import SimpleNamespace
import sys
from typing import Any

import httpx
import openai
from openai import OpenAI
from PIL import Image, ImageDraw, ImageFont

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from deeptutor.services.llm.multimodal import (  # noqa: E402
    PRIOR_IMAGE_NOTE,
    prepare_multimodal_messages,
)
from scripts.multimodal.local_vision_mock_server import (  # noqa: E402
    LocalVisionMockServer,
    mock_reply_text,
)

OUT_PATH = REPO_ROOT / "docs-cn" / "phase-02-8" / "logs" / "local-vision-protocol-results.json"
SYNTHETIC_API_KEY = "sk-test-local"
SYSTEM_TEXT = "你是本地视觉协议测试助手，只回复协议标记文本。"


# ---------------------------------------------------------------------------
# Synthetic images (Pillow-drawn; never read from user files)
# ---------------------------------------------------------------------------


def _load_cjk_font(size: int) -> ImageFont.FreeTypeFont | None:
    fonts_dir = Path(os.environ.get("WINDIR", r"C:\Windows")) / "Fonts"
    for name in ("msyh.ttc", "msyhbd.ttc", "simhei.ttf", "simsun.ttc"):
        candidate = fonts_dir / name
        if not candidate.is_file():
            continue
        try:
            return ImageFont.truetype(str(candidate), size)
        except OSError:
            continue
    return None


def build_test_images() -> list[dict[str, Any]]:
    """Return two small synthetic PNG images with their raw bytes."""
    font = _load_cjk_font(18)

    first = Image.new("RGB", (180, 110), "white")
    draw_first = ImageDraw.Draw(first)
    draw_first.rectangle((4, 4, 175, 105), outline="black", width=2)
    draw_first.ellipse((12, 52, 60, 100), fill="steelblue")
    draw_first.text(
        (14, 14),
        "图像一 Vision-A" if font else "Vision-A",
        fill="black",
        font=font or ImageFont.load_default(),
    )

    second = Image.new("RGB", (180, 110), "lightyellow")
    draw_second = ImageDraw.Draw(second)
    draw_second.rectangle((20, 20, 160, 90), fill="seagreen")
    draw_second.line((0, 100, 180, 10), fill="darkred", width=3)
    draw_second.text(
        (14, 14),
        "图像二 Vision-B" if font else "Vision-B",
        fill="black",
        font=font or ImageFont.load_default(),
    )

    images: list[dict[str, Any]] = []
    for name, image in (("synthetic-a.png", first), ("synthetic-b.png", second)):
        buffer = io.BytesIO()
        image.save(buffer, format="PNG")
        raw = buffer.getvalue()
        images.append(
            {
                "filename": name,
                "mime": "image/png",
                "raw": raw,
                "b64": base64.b64encode(raw).decode("ascii"),
                "decoded_bytes": len(raw),
                "sha256_12": hashlib.sha256(raw).hexdigest()[:12],
            }
        )
    return images


def image_attachment(image: dict[str, Any], *, historical: bool = False) -> SimpleNamespace:
    """Mimic a ``deeptutor.core.context.Attachment`` without importing storage."""
    return SimpleNamespace(
        type="image",
        url="",
        base64=image["b64"],
        filename=image["filename"],
        mime_type=image["mime"],
        historical=historical,
    )


def build_turn_messages(
    user_text: str,
    attachments: list[Any],
    *,
    history: list[dict[str, Any]] | None = None,
    model: str = "local-vision-mock",
) -> list[dict[str, Any]]:
    messages = list(history or [{"role": "system", "content": SYSTEM_TEXT}])
    messages.append({"role": "user", "content": user_text})
    prepared = prepare_multimodal_messages(
        messages,
        attachments,
        binding="openai",
        model=model,
    )
    return prepared.messages


# ---------------------------------------------------------------------------
# HTTP client helpers
# ---------------------------------------------------------------------------


def make_client(base_url: str) -> OpenAI:
    return OpenAI(
        api_key=SYNTHETIC_API_KEY,
        base_url=base_url,
        max_retries=0,
        timeout=15.0,
        http_client=httpx.Client(trust_env=False, timeout=15.0),
    )


def call_chat(
    client: OpenAI,
    *,
    model: str,
    messages: list[dict[str, Any]],
    stream: bool = False,
    tools: list[dict[str, Any]] | None = None,
) -> Any:
    kwargs: dict[str, Any] = {"model": model, "messages": messages, "stream": stream}
    if tools is not None:
        kwargs["tools"] = tools
    return client.chat.completions.create(**kwargs)


def collect_stream(stream: Any) -> tuple[str, list[str], list[str]]:
    pieces: list[str] = []
    finish_reasons: list[str] = []
    for chunk in stream:
        choices = getattr(chunk, "choices", None)
        if not choices:
            continue
        choice = choices[0]
        delta = getattr(choice, "delta", None)
        content = getattr(delta, "content", None) if delta is not None else None
        if content:
            pieces.append(content)
        finish_reason = getattr(choice, "finish_reason", None)
        if finish_reason:
            finish_reasons.append(str(finish_reason))
    return "".join(pieces), pieces, finish_reasons


# ---------------------------------------------------------------------------
# Scenario bookkeeping
# ---------------------------------------------------------------------------


def _new_result(name: str, model: str, stream: bool) -> dict[str, Any]:
    return {
        "name": name,
        "model": model,
        "stream": stream,
        "requests": [],
        "client_outcome": {},
        "checks": [],
        "passed": False,
    }


def _check(result: dict[str, Any], label: str, expected: Any, actual: Any) -> None:
    result["checks"].append(
        {
            "check": label,
            "expected": expected,
            "actual": actual,
            "ok": expected == actual,
        }
    )


def _expected_image(image: dict[str, Any]) -> dict[str, Any]:
    return {
        "mime": image["mime"],
        "decoded_bytes": image["decoded_bytes"],
        "sha256_12": image["sha256_12"],
    }


def _validate_record(
    result: dict[str, Any],
    prefix: str,
    expected: dict[str, Any],
    record: dict[str, Any],
) -> None:
    _check(result, f"{prefix}.model", expected["model"], record.get("model"))
    _check(result, f"{prefix}.stream", expected["stream"], record.get("stream"))
    _check(
        result,
        f"{prefix}.message_count",
        expected["message_count"],
        record.get("message_count"),
    )
    _check(
        result,
        f"{prefix}.image_part_count",
        expected["image_part_count"],
        record.get("image_part_count"),
    )
    _check(
        result,
        f"{prefix}.text_part_count",
        expected["text_part_count"],
        record.get("text_part_count"),
    )
    _check(
        result,
        f"{prefix}.has_tool_schema",
        expected["has_tool_schema"],
        record.get("has_tool_schema"),
    )
    _check(
        result,
        f"{prefix}.authorization_present",
        True,
        record.get("authorization_present"),
    )
    _check(
        result,
        f"{prefix}.response_status",
        expected["response_status"],
        record.get("response_status"),
    )
    _check(
        result,
        f"{prefix}.stream_aborted",
        expected["stream_aborted"],
        record.get("stream_aborted"),
    )

    expected_images = [
        (item["mime"], item["decoded_bytes"], item["sha256_12"])
        for item in expected["images"]
    ]
    actual_images = [
        (item.get("mime"), item.get("decoded_bytes"), item.get("sha256_12"))
        for item in record.get("images") or []
    ]
    _check(result, f"{prefix}.images", expected_images, actual_images)
    _check(result, f"{prefix}.received_at_present", True, bool(record.get("received_at")))


def _finish(result: dict[str, Any]) -> dict[str, Any]:
    result["passed"] = all(check["ok"] for check in result["checks"]) and bool(
        result["checks"]
    )
    return result


# ---------------------------------------------------------------------------
# Scenarios (each returns a result dict)
# ---------------------------------------------------------------------------


def scenario_single_image(
    client: OpenAI, server: LocalVisionMockServer, images: list[dict[str, Any]]
) -> dict[str, Any]:
    result = _new_result("single_image", "local-vision-mock", False)
    start = len(server.records())
    messages = build_turn_messages("请查看这张合成图片并确认收到。", [image_attachment(images[0])])
    response = call_chat(client, model="local-vision-mock", messages=messages)
    content = response.choices[0].message.content

    _check(result, "client.reply_text", mock_reply_text(1), content)
    record = server.records()[start]
    _validate_record(
        result,
        "record",
        {
            "model": "local-vision-mock",
            "stream": False,
            "message_count": 2,
            "image_part_count": 1,
            "text_part_count": 2,
            "has_tool_schema": False,
            "images": [_expected_image(images[0])],
            "response_status": 200,
            "stream_aborted": False,
        },
        record,
    )
    result["requests"].append({"expected": "1 image / non-stream", "record": record})
    return _finish(result)


def scenario_two_images(
    client: OpenAI, server: LocalVisionMockServer, images: list[dict[str, Any]]
) -> dict[str, Any]:
    result = _new_result("two_images", "local-vision-mock", False)
    start = len(server.records())
    messages = build_turn_messages(
        "请同时查看这两张合成图片。",
        [image_attachment(images[0]), image_attachment(images[1])],
    )
    response = call_chat(client, model="local-vision-mock", messages=messages)
    content = response.choices[0].message.content

    _check(result, "client.reply_text", mock_reply_text(2), content)
    record = server.records()[start]
    _validate_record(
        result,
        "record",
        {
            "model": "local-vision-mock",
            "stream": False,
            "message_count": 2,
            "image_part_count": 2,
            "text_part_count": 2,
            "has_tool_schema": False,
            "images": [_expected_image(images[0]), _expected_image(images[1])],
            "response_status": 200,
            "stream_aborted": False,
        },
        record,
    )
    result["requests"].append({"expected": "2 images / non-stream", "record": record})
    return _finish(result)


def scenario_text_plus_image(
    client: OpenAI, server: LocalVisionMockServer, images: list[dict[str, Any]]
) -> dict[str, Any]:
    result = _new_result("text_plus_image", "local-vision-mock", False)
    start = len(server.records())
    messages = build_turn_messages(
        "第一段说明：这是一张本地合成的测试图。第二段追问：图中包含哪些几何形状？",
        [image_attachment(images[1])],
    )
    # The prepared content must be a parts array mixing text and image_url.
    prepared_content = messages[-1]["content"]
    if isinstance(prepared_content, list):
        part_types = [part.get("type") for part in prepared_content]
    else:
        part_types = ["<not-a-list>"]
    _check(result, "client.content_part_types", ["text", "image_url"], part_types)

    response = call_chat(client, model="local-vision-mock", messages=messages)
    _check(result, "client.reply_text", mock_reply_text(1), response.choices[0].message.content)
    record = server.records()[start]
    _validate_record(
        result,
        "record",
        {
            "model": "local-vision-mock",
            "stream": False,
            "message_count": 2,
            "image_part_count": 1,
            "text_part_count": 2,
            "has_tool_schema": False,
            "images": [_expected_image(images[1])],
            "response_status": 200,
            "stream_aborted": False,
        },
        record,
    )
    result["requests"].append({"expected": "text+image / non-stream", "record": record})
    return _finish(result)


def scenario_multi_turn(
    client: OpenAI, server: LocalVisionMockServer, images: list[dict[str, Any]]
) -> dict[str, Any]:
    result = _new_result("multi_turn_followup", "local-vision-mock", False)
    start = len(server.records())

    first_messages = build_turn_messages(
        "第一轮：请描述这张合成图片。", [image_attachment(images[0])]
    )
    first_response = call_chat(client, model="local-vision-mock", messages=first_messages)
    history = list(first_messages) + [
        {"role": "assistant", "content": first_response.choices[0].message.content}
    ]
    second_messages = build_turn_messages(
        "第二轮：刚才那张图里的主色调是什么？",
        [image_attachment(images[0], historical=True)],
        history=history,
    )
    second_response = call_chat(client, model="local-vision-mock", messages=second_messages)

    _check(result, "client.turn1_reply", mock_reply_text(1), first_response.choices[0].message.content)
    _check(result, "client.turn2_reply", mock_reply_text(2), second_response.choices[0].message.content)
    _check(
        result,
        "client.history_note_present",
        True,
        any(
            isinstance(part, dict) and part.get("text") == PRIOR_IMAGE_NOTE
            for part in second_messages[-1]["content"]
        ),
    )

    records = server.records()[start:]
    _check(result, "record.count", 2, len(records))
    if len(records) == 2:
        _validate_record(
            result,
            "record.turn1",
            {
                "model": "local-vision-mock",
                "stream": False,
                "message_count": 2,
                "image_part_count": 1,
                "text_part_count": 2,
                "has_tool_schema": False,
                "images": [_expected_image(images[0])],
                "response_status": 200,
                "stream_aborted": False,
            },
            records[0],
        )
        _validate_record(
            result,
            "record.turn2",
            {
                "model": "local-vision-mock",
                "stream": False,
                "message_count": 4,
                "image_part_count": 2,
                "text_part_count": 5,
                "has_tool_schema": False,
                "images": [_expected_image(images[0]), _expected_image(images[0])],
                "response_status": 200,
                "stream_aborted": False,
            },
            records[1],
        )
    result["requests"] = [
        {"expected": f"turn {index + 1}", "record": record}
        for index, record in enumerate(records)
    ]
    return _finish(result)


def scenario_tool_schema(
    client: OpenAI, server: LocalVisionMockServer, images: list[dict[str, Any]]
) -> dict[str, Any]:
    result = _new_result("image_with_tool_schema", "local-vision-mock", False)
    start = len(server.records())
    messages = build_turn_messages(
        "请观察图片并调用工具记录观察结果。", [image_attachment(images[1])]
    )
    tools = [
        {
            "type": "function",
            "function": {
                "name": "record_observation",
                "description": "Record a structured observation about the image.",
                "parameters": {
                    "type": "object",
                    "properties": {"summary": {"type": "string"}},
                    "required": ["summary"],
                },
            },
        }
    ]
    response = call_chat(client, model="local-vision-mock", messages=messages, tools=tools)

    _check(result, "client.reply_text", mock_reply_text(1), response.choices[0].message.content)
    record = server.records()[start]
    _validate_record(
        result,
        "record",
        {
            "model": "local-vision-mock",
            "stream": False,
            "message_count": 2,
            "image_part_count": 1,
            "text_part_count": 2,
            "has_tool_schema": True,
            "images": [_expected_image(images[1])],
            "response_status": 200,
            "stream_aborted": False,
        },
        record,
    )
    result["requests"].append({"expected": "image + tools schema", "record": record})
    return _finish(result)


def scenario_text_only_reject(
    client: OpenAI, server: LocalVisionMockServer, images: list[dict[str, Any]]
) -> dict[str, Any]:
    result = _new_result("text_only_model_rejects_image", "text-only-mock", False)
    start = len(server.records())
    messages = build_turn_messages(
        "这张图应该被不支持视觉的模型拒绝。",
        [image_attachment(images[0])],
        model="text-only-mock",
    )
    error: Exception | None = None
    try:
        call_chat(client, model="text-only-mock", messages=messages)
    except openai.APIError as exc:
        error = exc

    _check(result, "client.error_type", "BadRequestError", type(error).__name__)
    _check(result, "client.error_status", 400, getattr(error, "status_code", None))
    result["client_outcome"] = {
        "error_type": type(error).__name__,
        "status_code": getattr(error, "status_code", None),
        "message": getattr(error, "message", None),
    }

    record = server.records()[start]
    _validate_record(
        result,
        "record",
        {
            "model": "text-only-mock",
            "stream": False,
            "message_count": 2,
            "image_part_count": 1,
            "text_part_count": 2,
            "has_tool_schema": False,
            "images": [_expected_image(images[0])],
            "response_status": 400,
            "stream_aborted": False,
        },
        record,
    )
    result["requests"].append({"expected": "image -> HTTP 400", "record": record})
    return _finish(result)


def scenario_fail_500(
    client: OpenAI, server: LocalVisionMockServer, images: list[dict[str, Any]]
) -> dict[str, Any]:
    result = _new_result("model_returns_500", "fail-500-mock", False)
    start = len(server.records())
    messages = build_turn_messages(
        "文本请求应触发本地 Mock 的 500。", [], model="fail-500-mock"
    )
    error: Exception | None = None
    try:
        call_chat(client, model="fail-500-mock", messages=messages)
    except openai.APIError as exc:
        error = exc

    _check(result, "client.error_type", "InternalServerError", type(error).__name__)
    _check(result, "client.error_status", 500, getattr(error, "status_code", None))
    result["client_outcome"] = {
        "error_type": type(error).__name__,
        "status_code": getattr(error, "status_code", None),
    }

    record = server.records()[start]
    _validate_record(
        result,
        "record",
        {
            "model": "fail-500-mock",
            "stream": False,
            "message_count": 2,
            "image_part_count": 0,
            "text_part_count": 2,
            "has_tool_schema": False,
            "images": [],
            "response_status": 500,
            "stream_aborted": False,
        },
        record,
    )
    result["requests"].append({"expected": "text -> HTTP 500", "record": record})
    return _finish(result)


def scenario_stream_single_image(
    client: OpenAI, server: LocalVisionMockServer, images: list[dict[str, Any]]
) -> dict[str, Any]:
    result = _new_result("stream_single_image", "local-vision-mock", True)
    start = len(server.records())
    messages = build_turn_messages("请流式返回这张图片的协议确认。", [image_attachment(images[0])])
    stream = call_chat(client, model="local-vision-mock", messages=messages, stream=True)
    text, pieces, finish_reasons = collect_stream(stream)

    _check(result, "client.delta_count_at_least_two", True, len(pieces) >= 2)
    _check(result, "client.stream_text", mock_reply_text(1), text)
    _check(result, "client.finish_reasons", ["stop"], finish_reasons)
    result["client_outcome"] = {"delta_count": len(pieces), "finish_reasons": finish_reasons}

    record = server.records()[start]
    _validate_record(
        result,
        "record",
        {
            "model": "local-vision-mock",
            "stream": True,
            "message_count": 2,
            "image_part_count": 1,
            "text_part_count": 2,
            "has_tool_schema": False,
            "images": [_expected_image(images[0])],
            "response_status": 200,
            "stream_aborted": False,
        },
        record,
    )
    result["requests"].append({"expected": "stream / [DONE]", "record": record})
    return _finish(result)


def scenario_stream_break(
    client: OpenAI, server: LocalVisionMockServer, images: list[dict[str, Any]]
) -> dict[str, Any]:
    result = _new_result("stream_break_mid_stream", "stream-break-mock", True)
    start = len(server.records())
    messages = build_turn_messages(
        "这个请求会在流式输出中途被本地 Mock 中断。",
        [image_attachment(images[0])],
        model="stream-break-mock",
    )

    pieces: list[str] = []
    error: Exception | None = None
    try:
        stream = call_chat(
            client, model="stream-break-mock", messages=messages, stream=True
        )
        for chunk in stream:
            choices = getattr(chunk, "choices", None)
            if not choices:
                continue
            delta = getattr(choices[0], "delta", None)
            content = getattr(delta, "content", None) if delta is not None else None
            if content:
                pieces.append(content)
    except openai.APIError as exc:
        error = exc

    _check(result, "client.interrupted", True, error is not None)
    _check(result, "client.partial_text_before_break", True, bool("".join(pieces)))
    _check(
        result,
        "client.partial_text_shorter_than_reply",
        True,
        len("".join(pieces)) < len(mock_reply_text(1)),
    )
    result["client_outcome"] = {
        "error_type": type(error).__name__ if error is not None else None,
        "partial_text": "".join(pieces),
    }

    record = server.records()[start]
    _validate_record(
        result,
        "record",
        {
            "model": "stream-break-mock",
            "stream": True,
            "message_count": 2,
            "image_part_count": 1,
            "text_part_count": 2,
            "has_tool_schema": False,
            "images": [_expected_image(images[0])],
            "response_status": 200,
            "stream_aborted": True,
        },
        record,
    )
    result["requests"].append({"expected": "stream aborted after 2 deltas", "record": record})
    return _finish(result)


SCENARIOS = (
    scenario_single_image,
    scenario_two_images,
    scenario_text_plus_image,
    scenario_multi_turn,
    scenario_tool_schema,
    scenario_text_only_reject,
    scenario_fail_500,
    scenario_stream_single_image,
    scenario_stream_break,
)


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------


def main() -> int:
    images = build_test_images()
    started_at = datetime.now(timezone.utc).isoformat(timespec="seconds")

    with LocalVisionMockServer("127.0.0.1", 0) as server:
        with make_client(server.base_url) as client:
            results = [scenario(client, server, images) for scenario in SCENARIOS]
        records = server.records()
        base_url = server.base_url

    global_checks: list[dict[str, Any]] = []

    records_json = json.dumps(records, ensure_ascii=False)
    leaked = [
        image["filename"]
        for image in images
        if image["b64"] in records_json or image["b64"][:64] in records_json
    ]
    global_checks.append(
        {
            "check": "records_contain_no_full_base64",
            "expected": [],
            "actual": leaked,
            "ok": leaked == [],
        }
    )

    expected_indices = list(range(1, len(records) + 1))
    actual_indices = [record.get("request_index") for record in records]
    global_checks.append(
        {
            "check": "request_index_sequential",
            "expected": expected_indices,
            "actual": actual_indices,
            "ok": expected_indices == actual_indices,
        }
    )

    scenario_count = len(results)
    passed_count = sum(1 for result in results if result["passed"])
    all_passed = passed_count == scenario_count and all(
        check["ok"] for check in global_checks
    )

    payload = {
        "phase": "02.8",
        "kind": "local_vision_protocol_experiment",
        "synthetic_mock": True,
        "paid_calls": 0,
        "does_not_prove_real_vision_accuracy": True,
        "limitations": (
            "Loopback mock only: validates HTTP/message/stream protocol shape, "
            "not real model vision accuracy or provider behaviour."
        ),
        "started_at": started_at,
        "finished_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "python": sys.version.split()[0],
        "openai_sdk": openai.__version__,
        "base_url": base_url,
        "credential": "synthetic non-secret local placeholder",
        "scenario_count": scenario_count,
        "scenarios_passed": passed_count,
        "request_count": len(records),
        "all_passed": all_passed,
        "global_checks": global_checks,
        "scenarios": results,
        "request_records": records,
    }

    OUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    OUT_PATH.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    print(
        f"[phase-02.8] local vision protocol mock: "
        f"{passed_count}/{scenario_count} scenarios passed, "
        f"{len(records)} HTTP requests, all_passed={all_passed}"
    )
    for result in results:
        failed = [check["check"] for check in result["checks"] if not check["ok"]]
        status = "PASS" if result["passed"] else f"FAIL {failed}"
        print(f"  - {result['name']}: {status}")
    for check in global_checks:
        if not check["ok"]:
            print(f"  ! {check['check']}: expected={check['expected']} actual={check['actual']}")
    print(f"results: {OUT_PATH}")

    return 0 if all_passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
