from __future__ import annotations

from contextlib import contextmanager
from dataclasses import replace
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import sys
import threading
import types
from typing import Any

import pytest

from deeptutor.services.embedding.adapters.base import EmbeddingRequest
from deeptutor.services.embedding.adapters.dashscope_native import (
    DashScopeMultiModalEmbeddingAdapter,
)
from deeptutor.services.embedding.client import EmbeddingClient
from deeptutor.services.embedding.config import EmbeddingConfig
from deeptutor.services.llm import request_budget


def _install_budget(monkeypatch, tmp_path: Path, **values: Any) -> Path:
    path = tmp_path / "dashscope-budget.sqlite3"
    config = replace(
        request_budget.BudgetConfig(
            enabled=True,
            llm_max_calls=1,
            embedding_max_calls=1,
            global_max_calls=10,
            reservation_ttl_seconds=30,
        ),
        **values,
    )
    monkeypatch.setenv("DEEPTUTOR_MODEL_RUNTIME_MODE", "offline_test")
    monkeypatch.setenv("DEEPTUTOR_MODEL_TEST_RUN_ID", "dashscope-native")
    monkeypatch.setattr(request_budget, "budget_path", lambda: path)
    monkeypatch.setattr(request_budget, "load_budget_config", lambda: config)
    return path


@pytest.mark.asyncio
async def test_native_v3_splits_text_into_documented_batch_sizes(
    monkeypatch, tmp_path, record_property,
):
    _install_budget(monkeypatch, tmp_path, embedding_max_calls=3)
    with _dashscope_server(dimensions=1024) as (root, received):
        endpoint = root + "/services/embeddings/text-embedding/text-embedding"
        client = EmbeddingClient(EmbeddingConfig(
            model="text-embedding-v3", binding="aliyun", api_key="sk-test-local",
            base_url=endpoint, effective_url=endpoint, dim=1024, batch_size=23,
        ))
        vectors = await client.embed([f"中文课件 {i}" for i in range(23)])
    assert len(vectors) == 23
    assert [len(row["body"]["input"]["texts"]) for row in received] == [10, 10, 3]
    assert all(row["body"]["parameters"]["dimension"] == 1024 for row in received)
    record_property("loopback_native_requests", json.dumps([
        {
            "path": row["path"], "model": row["body"]["model"],
            "input_count": len(row["body"]["input"]["texts"]),
            "dimension": row["body"]["parameters"]["dimension"],
        }
        for row in received
    ]))


@contextmanager
def _dashscope_server(*, status: int = 200, dimensions: int = 1024):
    received: list[dict[str, Any]] = []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):  # noqa: N802
            body = json.loads(
                self.rfile.read(int(self.headers.get("content-length") or 0))
            )
            received.append({"path": self.path, "body": body})
            if status >= 400:
                payload = json.dumps(
                    {
                        "request_id": "dashscope-error",
                        "code": "InvalidParameter",
                        "message": "controlled failure",
                    }
                ).encode()
                self.send_response(status)
                self.send_header("content-type", "application/json")
                self.send_header("content-length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)
                return

            if self.path.endswith("/text-embedding/text-embedding"):
                inputs = body.get("input", {}).get("texts", [])
            else:
                inputs = body.get("input", {}).get("contents", [])
            payload = json.dumps(
                {
                    "request_id": "dashscope-ok",
                    "output": {
                        "embeddings": [
                            {"index": index, "embedding": [0.01] * dimensions}
                            for index, _ in enumerate(inputs)
                        ]
                    },
                    "usage": {
                        "input_tokens": 7,
                        "output_tokens": 0,
                        "total_tokens": 7,
                    },
                }
            ).encode()
            self.send_response(200)
            self.send_header("content-type", "application/json")
            self.send_header("content-length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        def log_message(self, *_args):
            return

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    server.daemon_threads = True
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_port}/api/v1", received
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def _adapter(base_url: str, model: str, dimensions: int = 1024):
    return DashScopeMultiModalEmbeddingAdapter(
        {
            "api_key": "synthetic-dashscope-key",
            "base_url": base_url
            + (
                "/services/embeddings/text-embedding/text-embedding"
                if model.startswith("text-embedding")
                else "/services/embeddings/multimodal-embedding/multimodal-embedding"
            ),
            "model": model,
            "dimensions": dimensions,
            "request_timeout": 5,
        }
    )


@pytest.mark.asyncio
async def test_native_text_embedding_uses_async_sdk_transport_and_1024_dimensions(
    monkeypatch, tmp_path
):
    path = _install_budget(monkeypatch, tmp_path, embedding_max_calls=1)
    with _dashscope_server(dimensions=1024) as (base_url, received):
        adapter = _adapter(base_url, "text-embedding-v3", dimensions=1024)
        with request_budget.model_call_scope(
            provider_id="dashscope",
            model_id="text-embedding-v3",
            service_type="embedding",
        ) as span:
            response = await adapter.embed(
                EmbeddingRequest(texts=["hello", "world"], model="text-embedding-v3")
            )
            assert response.dimensions == 1024
            assert len(response.embeddings) == 2
            request_budget.settle_usage(
                span.last_request_id,
                {
                    "prompt_tokens": 7,
                    "completion_tokens": 0,
                    "total_tokens": 7,
                    "estimated": False,
                },
            )
            with pytest.raises(request_budget.ModelBudgetExceeded):
                await adapter.embed(
                    EmbeddingRequest(
                        texts=["must-not-send"],
                        model="text-embedding-v3",
                    )
                )
    assert len(received) == 1
    assert received[0]["path"].endswith("/services/embeddings/text-embedding/text-embedding")
    assert received[0]["body"]["parameters"]["dimension"] == 1024
    rows = request_budget.request_records(path=path)
    sent = [row for row in rows if row["sent_at"] is not None]
    assert len(sent) == 1
    assert sent[0]["provider_id"] == "dashscope"
    assert sent[0]["model_id"] == "text-embedding-v3"
    assert sent[0]["service_type"] == "embedding"
    assert sent[0]["total_tokens"] == 7


@pytest.mark.asyncio
async def test_native_multimodal_path_and_independent_llm_embedding_budget(
    monkeypatch, tmp_path
):
    _install_budget(
        monkeypatch,
        tmp_path,
        llm_max_calls=1,
        embedding_max_calls=1,
    )
    with _dashscope_server(dimensions=1024) as (base_url, received):
        adapter = _adapter(base_url, "qwen3-vl-embedding", dimensions=1024)
        with request_budget.model_call_scope(
            provider_id="dashscope",
            model_id="qwen3-vl-embedding",
            service_type="embedding",
        ):
            response = await adapter.embed(
                EmbeddingRequest(
                    texts=[],
                    model="qwen3-vl-embedding",
                    contents=[
                        {"text": "a slide"},
                        {"image": "https://example.invalid/image.png"},
                    ],
                    enable_fusion=True,
                )
            )
            assert response.dimensions == 1024
        with request_budget.model_call_scope(
            provider_id="openai",
            model_id="qwen-plus",
            service_type="llm",
        ):
            llm = request_budget.reserve_request()
            request_budget.mark_request_sent(llm.request_id)
    assert len(received) == 1
    assert received[0]["path"].endswith(
        "/services/embeddings/multimodal-embedding/multimodal-embedding"
    )
    assert received[0]["body"]["parameters"]["enable_fusion"] is True


@pytest.mark.asyncio
async def test_native_sdk_failure_is_failed_not_success_and_no_hidden_retry(
    monkeypatch, tmp_path
):
    path = _install_budget(monkeypatch, tmp_path, embedding_max_calls=1)
    with _dashscope_server(status=500) as (base_url, received):
        adapter = _adapter(base_url, "text-embedding-v3")
        with request_budget.model_call_scope(
            provider_id="dashscope",
            model_id="text-embedding-v3",
            service_type="embedding",
        ):
            with pytest.raises(Exception):
                await adapter.embed(
                    EmbeddingRequest(
                        texts=["failure"],
                        model="text-embedding-v3",
                    )
                )
            with pytest.raises(request_budget.ModelBudgetExceeded):
                await adapter.embed(
                    EmbeddingRequest(
                        texts=["blocked"],
                        model="text-embedding-v3",
                    )
                )
    assert len(received) == 1
    rows = request_budget.request_records(path=path)
    sent = next(row for row in rows if row["sent_at"] is not None)
    assert sent["status"] == "failed"
    assert sent["http_status"] == 500


@pytest.mark.asyncio
async def test_zero_embedding_budget_stops_before_sdk_network(monkeypatch, tmp_path):
    _install_budget(monkeypatch, tmp_path, embedding_max_calls=0)
    with _dashscope_server() as (base_url, received):
        adapter = _adapter(base_url, "text-embedding-v3")
        with request_budget.model_call_scope(
            provider_id="dashscope",
            model_id="text-embedding-v3",
            service_type="embedding",
        ):
            with pytest.raises(request_budget.ModelBudgetExceeded):
                await adapter.embed(
                    EmbeddingRequest(texts=["blocked"], model="text-embedding-v3")
                )
    assert received == []


@pytest.mark.asyncio
async def test_legacy_sdk_fallback_is_explicit_invocation_level_and_failure_aware(
    monkeypatch, tmp_path
):
    path = _install_budget(
        monkeypatch,
        tmp_path,
        embedding_max_calls=1,
        precision="invocation_only",
    )
    monkeypatch.setenv("DEEPTUTOR_MODEL_RUNTIME_MODE", "normal")
    calls = 0

    class FakeResponse:
        status_code = 400
        output = {"embeddings": []}
        usage = {}
        code = "InvalidParameter"
        message = "legacy controlled failure"
        request_id = "legacy-error"

    def fake_call(**kwargs):
        nonlocal calls
        calls += 1
        return FakeResponse()

    fake_module = types.SimpleNamespace(
        TextEmbedding=types.SimpleNamespace(call=fake_call),
        MultiModalEmbedding=types.SimpleNamespace(call=fake_call),
    )
    monkeypatch.setitem(sys.modules, "dashscope", fake_module)
    adapter = _adapter(
        "http://127.0.0.1:9/api/v1",
        "text-embedding-v3",
    )
    with request_budget.model_call_scope(
        provider_id="dashscope",
        model_id="text-embedding-v3",
        service_type="embedding",
    ):
        with pytest.raises(RuntimeError):
            await adapter.embed(
                EmbeddingRequest(texts=["legacy"], model="text-embedding-v3")
            )
    assert calls == 1
    sent = next(
        row
        for row in request_budget.request_records(path=path)
        if row["sent_at"] is not None
    )
    assert sent["status"] == "failed"
    assert sent["source"] == "dashscope-native-embedding-invocation"
    assert sent["budget_precision"] == "invocation_only"


@pytest.mark.asyncio
async def test_legacy_sdk_fallback_is_rejected_in_default_exact_budget_mode(
    monkeypatch, tmp_path
):
    _install_budget(monkeypatch, tmp_path, embedding_max_calls=1)
    monkeypatch.setenv("DEEPTUTOR_MODEL_RUNTIME_MODE", "normal")
    calls = 0

    def fake_call(**kwargs):
        nonlocal calls
        calls += 1
        raise AssertionError("legacy SDK must not run in exact_network mode")

    fake_module = types.SimpleNamespace(
        TextEmbedding=types.SimpleNamespace(call=fake_call),
        MultiModalEmbedding=types.SimpleNamespace(call=fake_call),
    )
    monkeypatch.setitem(sys.modules, "dashscope", fake_module)
    adapter = _adapter(
        "http://127.0.0.1:9/api/v1",
        "text-embedding-v3",
    )
    with request_budget.model_call_scope(
        provider_id="dashscope",
        model_id="text-embedding-v3",
        service_type="embedding",
    ):
        with pytest.raises(request_budget.ModelBudgetCapabilityError):
            await adapter.embed(
                EmbeddingRequest(texts=["legacy"], model="text-embedding-v3")
            )
    assert calls == 0
