from __future__ import annotations

import asyncio
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import threading
import time

import pytest

from deeptutor.services.embedding.adapters.base import EmbeddingRequest
from deeptutor.services.embedding.adapters.openai_compatible import (
    OpenAICompatibleEmbeddingAdapter,
)
from deeptutor.runtime.agentic.client import LLMClientConfig, build_openai_client
from deeptutor.services.llm import request_budget
from deeptutor.services.llm.provider_core.openai_compat_provider import (
    OpenAICompatProvider,
)

@contextmanager
def local_model_server(*, status: int = 200):
    requests: list[tuple[str, dict]] = []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):  # noqa: N802
            length = int(self.headers.get("content-length") or 0)
            raw = self.rfile.read(length)
            payload = json.loads(raw or b"{}")
            requests.append((self.path, payload))
            if status >= 400:
                body = {"error": {"message": "server error", "type": "test_error"}}
                encoded = json.dumps(body).encode()
                self.send_response(status)
                self.send_header("content-type", "application/json")
                self.send_header("content-length", str(len(encoded)))
                self.end_headers()
                self.wfile.write(encoded)
                return
            if self.path.endswith("/embeddings"):
                body = {
                    "object": "list",
                    "model": payload.get("model", "text-embedding-v3"),
                    "data": [
                        {"object": "embedding", "index": index, "embedding": [0.1, 0.2]}
                        for index, _ in enumerate(payload.get("input") or [])
                    ],
                    "usage": {"prompt_tokens": 7, "total_tokens": 7},
                }
            else:
                body = {
                    "id": "chatcmpl-test",
                    "object": "chat.completion",
                    "created": 1,
                    "model": payload.get("model", "test-model"),
                    "choices": [
                        {
                            "index": 0,
                            "message": {"role": "assistant", "content": "ok"},
                            "finish_reason": "stop",
                        }
                    ],
                    "usage": {
                        "prompt_tokens": 5,
                        "completion_tokens": 2,
                        "total_tokens": 7,
                    },
                }
            encoded = json.dumps(body).encode()
            self.send_response(200)
            self.send_header("content-type", "application/json")
            self.send_header("content-length", str(len(encoded)))
            self.end_headers()
            self.wfile.write(encoded)

        def log_message(self, *_args):
            return

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_port}/v1", requests
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


@pytest.fixture
def budget(monkeypatch, tmp_path):
    monkeypatch.setenv("NO_PROXY", "127.0.0.1,localhost")
    monkeypatch.setenv("no_proxy", "127.0.0.1,localhost")
    monkeypatch.setenv("DEEPTUTOR_MODEL_RUNTIME_MODE", "offline_test")
    monkeypatch.setenv("DEEPTUTOR_MODEL_TEST_RUN_ID", "pytest-request-budget")
    monkeypatch.setattr(
        request_budget,
        "load_budget_config",
        lambda: request_budget.BudgetConfig(
            enabled=True,
            llm_max_calls=100,
            embedding_max_calls=100,
            global_max_calls=100,
            test_run_max_calls=100,
            live_max_calls=None,
            test_mode=True,
            reservation_ttl_seconds=30,
        ),
    )
    monkeypatch.setattr(request_budget, "budget_path", lambda: tmp_path / "usage.sqlite3")
    return tmp_path / "usage.sqlite3"


def set_limits(monkeypatch, **values):
    from dataclasses import replace

    base = request_budget.BudgetConfig(
        enabled=True,
        test_mode=True,
        test_run_max_calls=100,
        live_max_calls=None,
        reservation_ttl_seconds=30,
    )
    resolved = replace(base, **values)
    monkeypatch.setattr(request_budget, "load_budget_config", lambda: resolved)


@pytest.mark.asyncio
async def test_production_openai_adapter_blocks_before_local_server_receives(
    budget, monkeypatch
):
    set_limits(monkeypatch, llm_max_calls=1, global_max_calls=10)
    with local_model_server() as (base_url, received):
        provider = OpenAICompatProvider(
            api_key="test-key",
            api_base=base_url,
            default_model="test-model",
            provider_name="openai",
        )
        try:
            first = await provider.chat_with_retry(
                messages=[{"role": "user", "content": "first"}],
                model="test-model",
                retry_delays=(),
            )
            assert first.content == "ok"
            assert len(received) == 1
            with pytest.raises(request_budget.ModelBudgetExceeded) as rejected:
                await provider.chat_with_retry(
                    messages=[{"role": "user", "content": "second"}],
                    model="test-model",
                    retry_delays=(),
                )
            assert rejected.value.reason == "service_budget_exhausted"
            await asyncio.sleep(0.05)
            assert len(received) == 1
        finally:
            await provider.aclose()

    records = request_budget.request_records(path=budget)
    assert [row["status"] for row in records].count("rejected") == 1
    assert [row["status"] for row in records].count("success") == 1
    assert records[0]["session_id"] == ""
    assert records[0]["background"] == 1


@pytest.mark.asyncio
async def test_actual_agentic_client_concurrency_never_exceeds_budget(
    budget, monkeypatch
):
    set_limits(monkeypatch, llm_max_calls=10, global_max_calls=10)
    with local_model_server() as (base_url, received):
        client = build_openai_client(
            LLMClientConfig(
                binding="openai",
                model="test-model",
                api_key="test-key",
                base_url=base_url,
            )
        )

        async def one(index: int):
            try:
                await client.chat.completions.create(
                    model="test-model",
                    messages=[{"role": "user", "content": f"q{index}"}],
                )
                return "ok"
            except request_budget.ModelBudgetExceeded:
                return "rejected"

        try:
            results = await asyncio.gather(*(one(i) for i in range(100)))
        finally:
            await client.close()
    assert results.count("ok") == 10
    assert results.count("rejected") == 90
    assert len(received) == 10
    assert len(request_budget.request_records(path=budget)) == 100


@pytest.mark.asyncio
async def test_transport_retry_must_reserve_again(budget, monkeypatch):
    set_limits(monkeypatch, llm_max_calls=2, global_max_calls=10)
    with local_model_server(status=503) as (base_url, received):
        provider = OpenAICompatProvider(
            api_key="test-key",
            api_base=base_url,
            default_model="test-model",
            provider_name="openai",
        )
        try:
            with pytest.raises(request_budget.ModelBudgetExceeded):
                result = await provider.chat_with_retry(
                    messages=[{"role": "user", "content": "retry"}],
                    model="test-model",
                    retry_delays=(0.001, 0.001, 0.001),
                )
                raise AssertionError(
                    f"retry returned {result.finish_reason}: {result.content}; "
                    f"records={request_budget.request_records(path=budget)}"
                )
            assert len(received) == 2
        finally:
            await provider.aclose()
    rows = request_budget.request_records(path=budget)
    assert sum(bool(row["retry"]) for row in rows) >= 1


@pytest.mark.asyncio
async def test_embedding_production_adapter_has_independent_budget(
    budget, monkeypatch
):
    set_limits(monkeypatch, llm_max_calls=0, embedding_max_calls=1, global_max_calls=10)
    with local_model_server() as (base_url, received):
        adapter = OpenAICompatibleEmbeddingAdapter(
            {
                "api_key": "test-key",
                "base_url": f"{base_url}/embeddings",
                "model": "text-embedding-v3",
                "dimensions": 2,
                "request_timeout": 5,
            }
        )
        with request_budget.model_call_scope(
            provider_id="openai",
            model_id="text-embedding-v3",
            service_type="embedding",
        ):
            first = await adapter.embed(
                EmbeddingRequest(texts=["one"], model="text-embedding-v3")
            )
            assert first.dimensions == 2
            with pytest.raises(request_budget.ModelBudgetExceeded):
                await adapter.embed(
                    EmbeddingRequest(texts=["two"], model="text-embedding-v3")
                )
    assert len(received) == 1
    rows = request_budget.request_records(path=budget)
    assert rows[0]["service_type"] == "embedding"
    assert rows[-1]["status"] == "rejected"


def test_pre_send_cancel_releases_and_post_send_cancel_counts(budget):
    with request_budget.model_call_scope(
        provider_id="openai",
        model_id="m",
        service_type="llm",
    ):
        first = request_budget.reserve_request()
        request_budget.cancel_request(first.request_id)
        second = request_budget.reserve_request()
        request_budget.mark_request_sent(second.request_id)
        request_budget.cancel_request(second.request_id, sent=True)
    rows = request_budget.request_records(path=budget)
    assert [row["status"] for row in rows] == [
        "cancelled_before_send",
        "cancelled_after_send",
    ]


def test_invalid_budget_configuration_is_rejected(tmp_path):
    from deeptutor.services.config.runtime_settings import RuntimeSettingsService

    service = RuntimeSettingsService(tmp_path)
    with pytest.raises(ValueError):
        service.save_model_budget({"enabled": True, "llm_max_calls": -1})
    with pytest.raises(ValueError):
        service.save_model_budget({"enabled": True, "embedding_max_calls": "many"})


def test_sent_interrupted_request_keeps_its_budget_slot(budget, monkeypatch):
    """Final business status is mutable; the send fact must stay consumed."""
    set_limits(monkeypatch, llm_max_calls=1, global_max_calls=10)
    with request_budget.model_call_scope(
        provider_id="openai",
        model_id="m",
        service_type="llm",
    ):
        first = request_budget.reserve_request()
        request_budget.mark_request_sent(first.request_id)
        request_budget.settle_usage(first.request_id, {}, status="interrupted")

        with pytest.raises(request_budget.ModelBudgetExceeded):
            request_budget.reserve_request()


def test_expired_reservation_cannot_be_authorized_for_send(budget, monkeypatch):
    """Reclamation and send authorization must be one atomic state decision."""
    set_limits(monkeypatch, llm_max_calls=1, global_max_calls=10)
    with request_budget.model_call_scope(
        provider_id="openai",
        model_id="m",
        service_type="llm",
    ):
        old = request_budget.reserve_request()
        conn = request_budget._connect(budget)
        try:
            conn.execute(
                "UPDATE model_request_events SET reserved_at = ? WHERE request_id = ?",
                (time.time() - 60, old.request_id),
            )
        finally:
            conn.close()

        current = request_budget.reserve_request()
        with pytest.raises(request_budget.ModelBudgetReservationError):
            request_budget.mark_request_sent(old.request_id)
        request_budget.mark_request_sent(current.request_id)
