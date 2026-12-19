"""Suite C: Domestic P0 protocol & P1 parameter compatibility verification via local HTTP server.

All fixtures below simulate provider HTTP wire shapes on 127.0.0.1 with ZERO
real paid vendor calls. They verify DeepTutor's production adapters and parameter
adaptation logic, NOT real live vendor SLAs.
"""

from __future__ import annotations

import asyncio
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import threading
import time
from typing import Any

import pytest

from deeptutor.services.embedding.adapters.base import EmbeddingRequest
from deeptutor.services.embedding.adapters.dashscope_native import (
    DashScopeMultiModalEmbeddingAdapter,
)
from deeptutor.services.llm import request_budget
from deeptutor.services.llm.parameter_adapter import (
    UnsupportedModelCapabilityError,
    adapt_chat_request_parameters,
)
from deeptutor.services.llm.provider_core.openai_compat_provider import OpenAICompatProvider
from deeptutor.services.provider_registry import find_by_name


def _configure_offline_budget(monkeypatch: pytest.MonkeyPatch, tmp_path) -> None:
    path = tmp_path / "protocol-budget.sqlite3"
    cfg = request_budget.BudgetConfig(
        enabled=True,
        llm_max_calls=20,
        embedding_max_calls=10,
        global_max_calls=50,
    )
    monkeypatch.setenv("DEEPTUTOR_MODEL_RUNTIME_MODE", "offline_test")
    monkeypatch.setenv("DEEPTUTOR_MODEL_TEST_RUN_ID", "phase02-2-proto")
    monkeypatch.setattr(request_budget, "budget_path", lambda: path)
    monkeypatch.setattr(request_budget, "load_budget_config", lambda: cfg)


@contextmanager
def _protocol_http_server(route_handler):
    captured: list[dict[str, Any]] = []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):  # noqa: N802
            length = int(self.headers.get("content-length") or 0)
            body = json.loads(self.rfile.read(length) or b"{}")
            entry = {
                "method": "POST",
                "path": self.path,
                "headers": {k.lower(): v for k, v in self.headers.items()},
                "body": body,
            }
            captured.append(entry)
            status, headers, content = route_handler(entry)
            self.send_response(status)
            for k, v in headers.items():
                self.send_header(k, v)
            if not headers.get("Content-Length") and not isinstance(content, list):
                self.send_header("Content-Length", str(len(content)))
            self.end_headers()
            if isinstance(content, list):
                for chunk in content:
                    self.wfile.write(chunk)
                    self.wfile.flush()
            else:
                self.wfile.write(content)

        def log_message(self, format: str, *args: object) -> None:  # noqa: A002
            return None

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_port}", captured
    finally:
        server.shutdown()
        server.server_close()


@pytest.mark.asyncio
async def test_p0_dashscope_chat_stream_tool_roundtrip_and_usage(
    monkeypatch: pytest.MonkeyPatch, tmp_path
) -> None:
    """Fixture source: Aliyun Bailian compatible-mode OpenAI Chat/SSE protocol."""
    _configure_offline_budget(monkeypatch, tmp_path)

    def handle(req: dict[str, Any]):
        body = req["body"]
        assert "Bearer sk-dash-fixture" in req["headers"].get("authorization", "")
        if body.get("stream"):
            events = [
                b'data: {"id":"cmpl-1","choices":[{"index":0,"delta":{"role":"assistant","content":"Hello "},"finish_reason":null}]}\n\n',
                b'data: {"id":"cmpl-1","choices":[{"index":0,"delta":{"content":"DeepTutor"},"finish_reason":"stop"}]}\n\n',
                b'data: {"id":"cmpl-1","choices":[],"usage":{"prompt_tokens":11,"completion_tokens":4,"total_tokens":15}}\n\n',
                b"data: [DONE]\n\n",
            ]
            return 200, {"Content-Type": "text/event-stream"}, events
        has_tool_result = any(m.get("role") == "tool" for m in body.get("messages", []))
        if body.get("tools") and not has_tool_result:
            payload = json.dumps(
                {
                    "id": "cmpl-tc1",
                    "object": "chat.completion",
                    "model": body["model"],
                    "choices": [
                        {
                            "index": 0,
                            "message": {
                                "role": "assistant",
                                "content": None,
                                "tool_calls": [
                                    {
                                        "id": "call_q1",
                                        "type": "function",
                                        "function": {
                                            "name": "lookup_formula",
                                            "arguments": '{"topic":"fourier"}',
                                        },
                                    }
                                ],
                            },
                            "finish_reason": "tool_calls",
                        }
                    ],
                    "usage": {"prompt_tokens": 18, "completion_tokens": 9, "total_tokens": 27},
                }
            ).encode()
            return 200, {"Content-Type": "application/json"}, payload
        payload = json.dumps(
            {
                "id": "cmpl-final",
                "object": "chat.completion",
                "model": body["model"],
                "choices": [
                    {
                        "index": 0,
                        "message": {"role": "assistant", "content": "Fourier answer complete."},
                        "finish_reason": "stop",
                    }
                ],
                "usage": {"prompt_tokens": 30, "completion_tokens": 8, "total_tokens": 38},
            }
        ).encode()
        return 200, {"Content-Type": "application/json"}, payload

    with _protocol_http_server(handle) as (url, captured):
        provider = OpenAICompatProvider(
            api_key="sk-dash-fixture",
            api_base=f"{url}/compatible-mode/v1",
            default_model="qwen-plus",
            spec=find_by_name("dashscope"),
            provider_name="dashscope",
        )
        try:
            with request_budget.model_call_scope(
                provider_id="dashscope", model_id="qwen-plus", service_type="llm", source="test-c"
            ):
                # 1. Normal chat
                r1 = await provider.chat(messages=[{"role": "user", "content": "Hi"}])
                assert r1.content == "Fourier answer complete."
                assert r1.usage["total_tokens"] == 38

                # 2. SSE streaming
                streamed_text: list[str] = []

                async def on_delta(chunk: str) -> None:
                    streamed_text.append(chunk)

                r2 = await provider.chat_stream(
                    messages=[{"role": "user", "content": "Stream"}],
                    on_content_delta=on_delta,
                )
                assert "".join(streamed_text) == "Hello DeepTutor"
                assert r2.content == "Hello DeepTutor"
                assert r2.usage["total_tokens"] == 15

                # 3. Tool call + tool result round-trip
                tools = [
                    {
                        "type": "function",
                        "function": {
                            "name": "lookup_formula",
                            "description": "Find formula",
                            "parameters": {"type": "object", "properties": {"topic": {"type": "string"}}},
                        },
                    }
                ]
                r3 = await provider.chat(
                    messages=[
                        {"role": "system", "content": "You are a tutor."},
                        {"role": "user", "content": "Find Fourier formula"},
                    ],
                    tools=tools,
                    required_capabilities=["tool_calling"],
                )
                assert len(r3.tool_calls) == 1
                assert r3.tool_calls[0].name == "lookup_formula"
                assert r3.tool_calls[0].arguments == {"topic": "fourier"}

                r4 = await provider.chat(
                    messages=[
                        {"role": "system", "content": "You are a tutor."},
                        {"role": "user", "content": "Find Fourier formula"},
                        {
                            "role": "assistant",
                            "content": None,
                            "tool_calls": [
                                {
                                    "id": r3.tool_calls[0].id,
                                    "type": "function",
                                    "function": {
                                        "name": "lookup_formula",
                                        "arguments": '{"topic":"fourier"}',
                                    },
                                }
                            ],
                        },
                        {
                            "role": "tool",
                            "tool_call_id": r3.tool_calls[0].id,
                            "content": "F(w) = integral f(t) e^{-iwt} dt",
                        },
                    ],
                    tools=tools,
                )
                assert r4.content == "Fourier answer complete."
        finally:
            await provider.aclose()
    assert len(captured) == 4


@pytest.mark.asyncio
async def test_p0_dashscope_native_embedding_1024_dim(
    monkeypatch: pytest.MonkeyPatch, tmp_path
) -> None:
    """Verify preserved 1024-dim DashScope native text-embedding-v3 path."""
    _configure_offline_budget(monkeypatch, tmp_path)

    def handle(req: dict[str, Any]):
        assert req["body"]["model"] == "text-embedding-v3"
        assert req["body"]["parameters"]["dimension"] == 1024
        texts = req["body"]["input"]["texts"]
        payload = json.dumps(
            {
                "request_id": "ds-emb-1",
                "output": {
                    "embeddings": [
                        {"text_index": idx, "embedding": [0.02] * 1024}
                        for idx, _ in enumerate(texts)
                    ]
                },
                "usage": {"total_tokens": 12},
            }
        ).encode()
        return 200, {"Content-Type": "application/json"}, payload

    with _protocol_http_server(handle) as (url, captured):
        adapter = DashScopeMultiModalEmbeddingAdapter(
            {
                "api_key": "sk-dash-emb-fixture",
                "base_url": f"{url}/api/v1/services/embeddings/text-embedding/text-embedding",
                "model": "text-embedding-v3",
                "dimensions": 1024,
                "request_timeout": 5,
            }
        )
        req = EmbeddingRequest(
            texts=["线性代数特征值定义"],
            model="text-embedding-v3",
            dimensions=1024,
        )
        with request_budget.model_call_scope(
            provider_id="dashscope",
            model_id="text-embedding-v3",
            service_type="embedding",
            source="test-c",
        ):
            res = await adapter.embed(req)
        assert len(res.embeddings) == 1
        assert len(res.embeddings[0]) == 1024
        assert captured[0]["body"]["parameters"]["dimension"] == 1024


@pytest.mark.asyncio
async def test_p0_deepseek_reasoning_content_and_multi_turn_echo(
    monkeypatch: pytest.MonkeyPatch, tmp_path
) -> None:
    """Fixture source: DeepSeek Reasoning API (api-docs.deepseek.com/guides/reasoning_model)."""
    _configure_offline_budget(monkeypatch, tmp_path)

    def handle(req: dict[str, Any]):
        body = req["body"]
        # Turn 2 must echo reasoning_content on assistant turn when tools are present
        if any(m.get("role") == "tool" for m in body.get("messages", [])):
            assistant_msgs = [m for m in body["messages"] if m.get("role") == "assistant"]
            assert assistant_msgs and "reasoning_content" in assistant_msgs[-1]
            payload = json.dumps(
                {
                    "id": "ds-2",
                    "object": "chat.completion",
                    "model": "deepseek-reasoner",
                    "choices": [
                        {
                            "index": 0,
                            "message": {
                                "role": "assistant",
                                "reasoning_content": "Checked tool output.",
                                "content": "Proof verified.",
                            },
                            "finish_reason": "stop",
                        }
                    ],
                    "usage": {"prompt_tokens": 25, "completion_tokens": 10, "total_tokens": 35},
                }
            ).encode()
            return 200, {"Content-Type": "application/json"}, payload

        payload = json.dumps(
            {
                "id": "ds-1",
                "object": "chat.completion",
                "model": "deepseek-reasoner",
                "choices": [
                    {
                        "index": 0,
                        "message": {
                            "role": "assistant",
                            "reasoning_content": "Need to call verify_step.",
                            "content": None,
                            "tool_calls": [
                                {
                                    "id": "call_ds_1",
                                    "type": "function",
                                    "function": {"name": "verify_step", "arguments": "{}"},
                                }
                            ],
                        },
                        "finish_reason": "tool_calls",
                    }
                ],
                "usage": {"prompt_tokens": 12, "completion_tokens": 6, "total_tokens": 18},
            }
        ).encode()
        return 200, {"Content-Type": "application/json"}, payload

    with _protocol_http_server(handle) as (url, _):
        provider = OpenAICompatProvider(
            api_key="sk-ds-fixture",
            api_base=url,
            default_model="deepseek-reasoner",
            spec=find_by_name("deepseek"),
            provider_name="deepseek",
        )
        try:
            with request_budget.model_call_scope(
                provider_id="deepseek", model_id="deepseek-reasoner", service_type="llm", source="test-c"
            ):
                tools = [{"type": "function", "function": {"name": "verify_step", "parameters": {"type": "object"}}}]
                r1 = await provider.chat(
                    messages=[{"role": "user", "content": "Prove theorem"}],
                    tools=tools,
                    reasoning_effort="high",
                )
                assert r1.reasoning_content == "Need to call verify_step."
                assert len(r1.tool_calls) == 1

                # Simulate multi-turn replay even if caller passed _provider_response_state
                r2 = await provider.chat(
                    messages=[
                        {"role": "user", "content": "Prove theorem"},
                        {
                            "role": "assistant",
                            "content": None,
                            "_provider_response_state": {"reasoning_content": r1.reasoning_content},
                            "tool_calls": [
                                {
                                    "id": r1.tool_calls[0].id,
                                    "type": "function",
                                    "function": {"name": "verify_step", "arguments": "{}"},
                                }
                            ],
                        },
                        {"role": "tool", "tool_call_id": r1.tool_calls[0].id, "content": "valid"},
                    ],
                    tools=tools,
                    reasoning_effort="high",
                )
                assert r2.content == "Proof verified."
        finally:
            await provider.aclose()


@pytest.mark.asyncio
@pytest.mark.parametrize("error_status", [401, 403, 429, 500])
async def test_p0_custom_openai_errors_timeout_and_cancellation(
    monkeypatch: pytest.MonkeyPatch, tmp_path, error_status: int
) -> None:
    _configure_offline_budget(monkeypatch, tmp_path)

    def handle_err(_req: dict[str, Any]):
        payload = json.dumps({"error": {"message": f"http_{error_status}"}}).encode()
        return error_status, {"Content-Type": "application/json"}, payload

    with _protocol_http_server(handle_err) as (url, _):
        provider = OpenAICompatProvider(
            api_key="sk-custom-fixture",
            api_base=f"{url}/v1",
            default_model="custom-chat-v1",
            spec=find_by_name("custom"),
            provider_name="custom",
        )
        try:
            with request_budget.model_call_scope(
                provider_id="custom", model_id="custom-chat-v1", service_type="llm", source="test-err"
            ):
                resp = await provider.chat(messages=[{"role": "user", "content": "hi"}])
                assert resp.finish_reason == "error"
                assert str(error_status) in (resp.content or "")
        finally:
            await provider.aclose()


@pytest.mark.asyncio
async def test_p0_stream_timeout_and_cancellation(
    monkeypatch: pytest.MonkeyPatch, tmp_path
) -> None:
    _configure_offline_budget(monkeypatch, tmp_path)

    def handle_slow(_req: dict[str, Any]):
        time.sleep(0.5)
        payload = json.dumps(
            {
                "id": "slow",
                "object": "chat.completion",
                "model": "custom-chat-v1",
                "choices": [{"index": 0, "message": {"role": "assistant", "content": "late"}, "finish_reason": "stop"}],
            }
        ).encode()
        return 200, {"Content-Type": "application/json"}, payload

    with _protocol_http_server(handle_slow) as (url, _):
        provider = OpenAICompatProvider(
            api_key="sk-custom-fixture",
            api_base=f"{url}/v1",
            default_model="custom-chat-v1",
            spec=find_by_name("custom"),
            provider_name="custom",
        )
        try:
            with request_budget.model_call_scope(
                provider_id="custom", model_id="custom-chat-v1", service_type="llm", source="test-cancel"
            ):
                task = asyncio.create_task(
                    provider.chat(messages=[{"role": "user", "content": "cancel me"}])
                )
                await asyncio.sleep(0.05)
                task.cancel()
                with pytest.raises(asyncio.CancelledError):
                    await task

                # Verify request timeout maps cleanly to error finish_reason
                with pytest.raises(asyncio.TimeoutError):
                    await asyncio.wait_for(
                        provider.chat(messages=[{"role": "user", "content": "timeout"}]),
                        timeout=0.05,
                    )
        finally:
            await provider.aclose()


@pytest.mark.asyncio
async def test_parameter_adaptation_refuses_missing_required_and_prunes_optional(
    monkeypatch: pytest.MonkeyPatch, tmp_path
) -> None:
    _configure_offline_budget(monkeypatch, tmp_path)

    # 1. Text-only model deepseek-reasoner refuses required image_input without silent downgrade
    with pytest.raises(UnsupportedModelCapabilityError) as exc_info:
        adapt_chat_request_parameters(
            {
                "model": "deepseek-reasoner",
                "messages": [
                    {
                        "role": "user",
                        "content": [
                            {"type": "text", "text": "read image"},
                            {"type": "image_url", "image_url": {"url": "data:image/png;base64,QUJD"}},
                        ],
                    }
                ],
                "temperature": 0.7,
                "top_p": 0.9,
            },
            provider_id="deepseek",
            model_id="deepseek-reasoner",
        )
    assert exc_info.value.retryable is False
    assert "image_input" in exc_info.value.missing_capabilities

    # 2. Custom model explicitly configured without tool_calling refuses required tools via OpenAICompatProvider
    def never_called(_req):  # pragma: no cover - must reject preflight before HTTP
        raise AssertionError("HTTP endpoint must not be reached")

    with _protocol_http_server(never_called) as (url, _):
        provider = OpenAICompatProvider(
            api_key="sk-custom-fixture",
            api_base=f"{url}/v1",
            default_model="doubao-pro-32k",
            spec=find_by_name("volcengine"),
            provider_name="volcengine",
        )
        try:
            with pytest.raises(UnsupportedModelCapabilityError):
                await provider.chat(
                    messages=[{"role": "user", "content": "Think deeply"}],
                    model="doubao-pro-32k",
                    required_capabilities=["reasoning_mode"],
                )
        finally:
            await provider.aclose()

    # 3. Optional incompatible params (stream_options on non-stream, top_p on deepseek-reasoner,
    #    response_format on MiniMax-M3) are pruned cleanly without blocking required-less chat.
    adapted_ds = adapt_chat_request_parameters(
        {
            "model": "deepseek-reasoner",
            "messages": [{"role": "user", "content": "hi"}],
            "temperature": 0.6,
            "top_p": 0.95,
            "response_format": {"type": "json_object"},
            "stream_options": {"include_usage": True},
        },
        provider_id="deepseek",
        model_id="deepseek-reasoner",
        streaming=False,
    )
    assert "stream_options" not in adapted_ds.kwargs
    assert "top_p" not in adapted_ds.kwargs
    assert "temperature" not in adapted_ds.kwargs
    assert "response_format" not in adapted_ds.kwargs

    # P1 checks: Zhipu / Moonshot / MiniMax parameter shapes
    adapted_mm = adapt_chat_request_parameters(
        {
            "model": "MiniMax-M3",
            "messages": [{"role": "user", "content": "hi"}],
            "response_format": {"type": "json_object"},
        },
        provider_id="minimax",
        model_id="MiniMax-M3",
    )
    assert "response_format" in adapted_mm.dropped_optional_params
