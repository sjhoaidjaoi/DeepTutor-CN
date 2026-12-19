from __future__ import annotations

import asyncio
from contextlib import contextmanager
from dataclasses import replace
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import threading
import time
from typing import Any

import httpx
import pytest

from deeptutor.services.llm import request_budget


def _config(**values: Any) -> request_budget.BudgetConfig:
    base = request_budget.BudgetConfig(
        enabled=True,
        global_max_calls=100,
        reservation_ttl_seconds=30,
    )
    return replace(base, **values)


def _install_budget(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    *,
    mode: str = "offline_test",
    test_run_id: str = "r1-suite",
    **values: Any,
) -> Path:
    path = tmp_path / f"{uuid_name()}.sqlite3"
    monkeypatch.setenv("DEEPTUTOR_MODEL_RUNTIME_MODE", mode)
    monkeypatch.setenv("DEEPTUTOR_MODEL_TEST_RUN_ID", test_run_id)
    monkeypatch.setenv("NO_PROXY", "127.0.0.1,localhost")
    monkeypatch.setenv("no_proxy", "127.0.0.1,localhost")
    monkeypatch.delenv("DEEPTUTOR_MODEL_LIVE_TEST_AUTHORIZED", raising=False)
    config = _config(**values)
    monkeypatch.setattr(request_budget, "budget_path", lambda: path)
    monkeypatch.setattr(request_budget, "load_budget_config", lambda: config)
    return path


def uuid_name() -> str:
    import uuid

    return uuid.uuid4().hex


def _chat_response() -> bytes:
    return json.dumps(
        {
            "id": "chatcmpl-r1",
            "object": "chat.completion",
            "created": 1,
            "model": "test-model",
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
    ).encode()


@contextmanager
def _http_server(*, statuses: list[int] | None = None):
    received: list[tuple[str, bytes]] = []
    statuses = list(statuses or [200])
    lock = threading.Lock()

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):  # noqa: N802
            body = self.rfile.read(int(self.headers.get("content-length") or 0))
            with lock:
                received.append((self.path, body))
                status = statuses.pop(0) if len(statuses) > 1 else statuses[0]
            if status >= 400:
                payload = json.dumps(
                    {"error": {"message": "test failure", "type": "test_error"}}
                ).encode()
                self.send_response(status)
                self.send_header("content-type", "application/json")
                self.send_header("content-length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)
                return
            payload = _chat_response()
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
        yield f"http://127.0.0.1:{server.server_port}", received
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


@contextmanager
def _proxy_server(*, statuses: list[int] | None = None):
    received: list[tuple[str, bytes, dict[str, str]]] = []
    statuses = list(statuses or [200])

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):  # noqa: N802
            body = self.rfile.read(int(self.headers.get("content-length") or 0))
            received.append((self.path, body, dict(self.headers.items())))
            status = statuses.pop(0) if len(statuses) > 1 else statuses[0]
            if status >= 400:
                payload = json.dumps(
                    {"error": {"message": "proxy failure", "type": "rate_limit"}}
                ).encode()
            else:
                payload = _chat_response()
            self.send_response(status)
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
        yield f"http://127.0.0.1:{server.server_port}", received
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


@contextmanager
def _interrupting_sse_server():
    received: list[bytes] = []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):  # noqa: N802
            body = self.rfile.read(int(self.headers.get("content-length") or 0))
            received.append(body)
            first = {
                "id": "chatcmpl-stream-r1",
                "object": "chat.completion.chunk",
                "created": 1,
                "model": "stream-model",
                "choices": [
                    {
                        "index": 0,
                        "delta": {"role": "assistant", "content": "partial"},
                        "finish_reason": None,
                    }
                ],
            }
            payload = f"data: {json.dumps(first)}\n\n".encode()
            self.send_response(200)
            self.send_header("content-type", "text/event-stream")
            self.send_header("content-length", str(len(payload)))
            self.send_header("connection", "close")
            self.end_headers()
            self.wfile.write(payload)
            self.wfile.flush()
            self.close_connection = True

        def log_message(self, *_args):
            return

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    server.daemon_threads = True
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_port}/v1", received
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


@pytest.mark.asyncio
async def test_explicit_proxy_mount_and_missing_context_are_governed(
    monkeypatch, tmp_path
):
    path = _install_budget(
        monkeypatch,
        tmp_path,
        mode="normal",
        llm_max_calls=1,
        global_max_calls=100,
    )
    target = "http://model.invalid/v1/chat/completions"
    with _proxy_server() as (proxy_url, proxy_received):
        client = request_budget.governed_async_client(proxy=proxy_url)
        assert httpx.__version__.startswith("0.28.")
        assert all(
            isinstance(transport, request_budget.GovernedAsyncTransport)
            for transport in client._mounts.values()
            if transport is not None
        )
        try:
            with request_budget.model_call_scope(
                provider_id="openai",
                model_id="proxy-model",
                service_type="llm",
            ):
                first = await client.post(
                    target,
                    json={"model": "proxy-model", "messages": []},
                )
                assert first.status_code == 200
                with pytest.raises(request_budget.ModelBudgetExceeded):
                    await client.post(
                        target,
                        json={"model": "proxy-model", "messages": []},
                    )
        finally:
            await client.aclose()
    assert len(proxy_received) == 1
    assert proxy_received[0][0] == target

    _install_budget(
        monkeypatch,
        tmp_path,
        mode="normal",
        llm_max_calls=1,
        global_max_calls=100,
        test_run_id="mounted",
    )
    calls = 0

    def mounted(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(200, json=json.loads(_chat_response()))

    client = request_budget.governed_async_client(
        mounts={"all://model.test": httpx.MockTransport(mounted)}
    )
    try:
        with request_budget.model_call_scope(
            provider_id="openai",
            model_id="mounted-model",
            service_type="llm",
        ):
            await client.post("http://model.test/v1/chat/completions", json={})
            with pytest.raises(request_budget.ModelBudgetExceeded):
                await client.post("http://model.test/v1/chat/completions", json={})
        with pytest.raises(request_budget.ModelBudgetContextMissing):
            await client.post("http://model.test/v1/chat/completions", json={})
    finally:
        await client.aclose()
    assert calls == 1
    assert sum(bool(row["sent_at"]) for row in request_budget.request_records(path=path)) == 1


@pytest.mark.asyncio
async def test_only_model_metadata_get_is_exempt_from_missing_context(
    monkeypatch, tmp_path
):
    _install_budget(
        monkeypatch,
        tmp_path,
        mode="normal",
        llm_max_calls=0,
        global_max_calls=10,
    )
    calls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request.url.path)
        return httpx.Response(200, json={"data": []})

    client = request_budget.governed_async_client(
        mounts={"all://model.test": httpx.MockTransport(handler)}
    )
    try:
        assert (
            await client.get("http://model.test/v1/models")
        ).status_code == 200
        with pytest.raises(request_budget.ModelBudgetContextMissing):
            await client.get("http://model.test/v1/files")
    finally:
        await client.aclose()
    assert calls == ["/v1/models"]


@pytest.mark.asyncio
async def test_environment_proxy_and_no_proxy_paths_share_send_boundary(
    monkeypatch, tmp_path
):
    _install_budget(
        monkeypatch,
        tmp_path,
        mode="normal",
        llm_max_calls=1,
        global_max_calls=100,
    )
    target = "http://model.invalid/v1/chat/completions"
    with _proxy_server() as (proxy_url, proxy_received):
        monkeypatch.setenv("HTTP_PROXY", proxy_url)
        monkeypatch.setenv("http_proxy", proxy_url)
        monkeypatch.setenv("NO_PROXY", "")
        monkeypatch.setenv("no_proxy", "")
        client = request_budget.governed_async_client()
        try:
            with request_budget.model_call_scope(
                provider_id="openai",
                model_id="env-proxy",
                service_type="llm",
            ):
                assert (await client.post(target, json={})).status_code == 200
                with pytest.raises(request_budget.ModelBudgetExceeded):
                    await client.post(target, json={})
        finally:
            await client.aclose()
    assert len(proxy_received) == 1

    # A fresh database/counter isolates the NO_PROXY assertion.
    _install_budget(
        monkeypatch,
        tmp_path,
        mode="normal",
        llm_max_calls=1,
        global_max_calls=100,
        test_run_id="no-proxy",
    )
    with _http_server() as (base_url, direct_received), _proxy_server() as (
        proxy_url,
        proxy_received,
    ):
        monkeypatch.setenv("HTTP_PROXY", proxy_url)
        monkeypatch.setenv("NO_PROXY", "127.0.0.1,localhost")
        monkeypatch.setenv("no_proxy", "127.0.0.1,localhost")
        client = request_budget.governed_async_client()
        try:
            with request_budget.model_call_scope(
                provider_id="openai",
                model_id="no-proxy",
                service_type="llm",
            ):
                assert (
                    await client.post(f"{base_url}/v1/chat/completions", json={})
                ).status_code == 200
        finally:
            await client.aclose()
    assert len(direct_received) == 1
    assert proxy_received == []


@pytest.mark.asyncio
async def test_proxy_failure_keeps_slot_and_sdk_retry_is_blocked_before_resend(
    monkeypatch, tmp_path
):
    path = _install_budget(
        monkeypatch,
        tmp_path,
        mode="normal",
        llm_max_calls=1,
        global_max_calls=100,
    )
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    dead_port = sock.getsockname()[1]
    sock.close()
    client = request_budget.governed_async_client(
        proxy=f"http://127.0.0.1:{dead_port}",
        timeout=1,
    )
    try:
        with request_budget.model_call_scope(
            provider_id="openai",
            model_id="proxy-down",
            service_type="llm",
        ):
            with pytest.raises(httpx.TransportError):
                await client.post("http://model.invalid/v1/chat/completions", json={})
            with pytest.raises(request_budget.ModelBudgetExceeded):
                await client.post("http://model.invalid/v1/chat/completions", json={})
    finally:
        await client.aclose()
    rows = request_budget.request_records(path=path)
    assert sum(bool(row["sent_at"]) for row in rows) == 1

    _install_budget(
        monkeypatch,
        tmp_path,
        mode="normal",
        llm_max_calls=1,
        global_max_calls=100,
        test_run_id="sdk-retry",
    )
    from openai import AsyncOpenAI

    with _proxy_server(statuses=[429, 200]) as (proxy_url, received):
        http_client = request_budget.governed_async_client(proxy=proxy_url)
        sdk = AsyncOpenAI(
            api_key="test-key",
            base_url="http://model.invalid/v1",
            max_retries=1,
            http_client=http_client,
        )
        try:
            with request_budget.model_call_scope(
                provider_id="openai",
                model_id="retry-model",
                service_type="llm",
            ):
                with pytest.raises(Exception) as caught:
                    await sdk.chat.completions.create(
                        model="retry-model",
                        messages=[{"role": "user", "content": "retry"}],
                    )
                assert (
                    request_budget.budget_exceeded_from(caught.value)
                    is not None
                )
        finally:
            await sdk.close()
    assert len(received) == 1


@pytest.mark.asyncio
async def test_real_stream_interruption_keeps_budget_and_blocks_second_send(
    monkeypatch, tmp_path
):
    path = _install_budget(
        monkeypatch,
        tmp_path,
        mode="normal",
        llm_max_calls=1,
        global_max_calls=100,
        test_run_id="stream-interrupt",
    )
    from deeptutor.services.llm.provider_core.openai_compat_provider import (
        OpenAICompatProvider,
    )

    with _interrupting_sse_server() as (base_url, received):
        provider = OpenAICompatProvider(
            api_key="test-key",
            api_base=base_url,
            default_model="stream-model",
            provider_name="openai",
        )
        try:
            with request_budget.model_call_scope(
                provider_id="openai",
                model_id="stream-model",
                service_type="llm",
            ):
                caught: BaseException | None = None
                try:
                    result = await provider.chat_stream(
                        messages=[{"role": "user", "content": "stream"}],
                        model="stream-model",
                    )
                    assert result.finish_reason in {"error", "stop"}
                except BaseException as exc:
                    caught = exc
                assert received or caught is not None

                with pytest.raises(request_budget.ModelBudgetExceeded):
                    await provider.chat_with_retry(
                        messages=[{"role": "user", "content": "second"}],
                        model="stream-model",
                        retry_delays=(),
                    )
        finally:
            await provider.aclose()
    assert len(received) == 1
    rows = request_budget.request_records(path=path)
    assert sum(bool(row["sent_at"]) for row in rows) == 1
    assert all(
        row["status"] != "cancelled_before_send"
        for row in rows
        if row["sent_at"] is not None
    )


@pytest.mark.asyncio
async def test_runtime_modes_and_offline_target_policy(monkeypatch, tmp_path):
    target = "https://external.invalid/v1/chat/completions"
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(200, json=json.loads(_chat_response()))

    # OFFLINE_TEST blocks an external model target even when production budget
    # is disabled.
    _install_budget(
        monkeypatch,
        tmp_path,
        mode="offline_test",
        enabled=False,
        global_max_calls=None,
    )
    client = request_budget.governed_async_client(
        mounts={"all://external.invalid": httpx.MockTransport(handler)}
    )
    try:
        with request_budget.model_call_scope(
            provider_id="openai",
            model_id="external",
            service_type="llm",
        ):
            with pytest.raises(request_budget.ModelBudgetExceeded) as blocked:
                await client.post(target, json={})
            assert blocked.value.reason == "offline_external_model_blocked"
    finally:
        await client.aclose()
    assert calls == 0

    # OFFLINE_TEST allows loopback targets.
    with _http_server() as (base_url, received):
        _install_budget(
            monkeypatch,
            tmp_path,
            mode="offline_test",
            enabled=False,
            global_max_calls=None,
            test_run_id="offline-local",
        )
        client = request_budget.governed_async_client(trust_env=False)
        try:
            with request_budget.model_call_scope(
                provider_id="openai",
                model_id="local",
                service_type="llm",
            ):
                assert (
                    await client.post(f"{base_url}/v1/chat/completions", json={})
                ).status_code == 200
        finally:
            await client.aclose()
    assert len(received) == 1

    # LIVE_TEST defaults closed regardless of production budget state.
    _install_budget(
        monkeypatch,
        tmp_path,
        mode="live_test",
        enabled=False,
        live_max_calls=5,
        global_max_calls=None,
    )
    with request_budget.model_call_scope(
        provider_id="openai",
        model_id="live",
        service_type="llm",
    ):
        with pytest.raises(request_budget.ModelBudgetExceeded) as unauthorized:
            request_budget.reserve_request()
        assert unauthorized.value.reason == "live_test_not_authorized"

    monkeypatch.setenv("DEEPTUTOR_MODEL_LIVE_TEST_AUTHORIZED", "1")
    _install_budget(
        monkeypatch,
        tmp_path,
        mode="live_test",
        enabled=False,
        live_max_calls=None,
        global_max_calls=None,
        test_run_id="live-no-limit",
    )
    monkeypatch.setenv("DEEPTUTOR_MODEL_LIVE_TEST_AUTHORIZED", "1")
    with request_budget.model_call_scope(
        provider_id="openai",
        model_id="live",
        service_type="llm",
    ):
        with pytest.raises(request_budget.ModelBudgetExceeded) as no_limit:
            request_budget.reserve_request()
        assert no_limit.value.reason == "live_test_budget_required"

    _install_budget(
        monkeypatch,
        tmp_path,
        mode="live_test",
        enabled=False,
        live_max_calls=1,
        global_max_calls=None,
        test_run_id="live-one",
    )
    monkeypatch.setenv("DEEPTUTOR_MODEL_LIVE_TEST_AUTHORIZED", "1")
    with request_budget.model_call_scope(
        provider_id="openai",
        model_id="live",
        service_type="llm",
    ):
        first = request_budget.reserve_request()
        request_budget.mark_request_sent(first.request_id)
        with pytest.raises(request_budget.ModelBudgetExceeded) as exhausted:
            request_budget.reserve_request()
        assert exhausted.value.reason == "live_budget_exhausted"


def test_normal_budget_disabled_is_compatible_and_enabled_needs_no_live_auth(
    monkeypatch, tmp_path
):
    assert request_budget.ModelRuntimeMode.NORMAL.value == "normal"
    monkeypatch.setenv("DEEPTUTOR_MODEL_RUNTIME_MODE", "normal")
    monkeypatch.delenv("DEEPTUTOR_MODEL_LIVE_TEST_AUTHORIZED", raising=False)
    _install_budget(
        monkeypatch,
        tmp_path,
        mode="normal",
        enabled=False,
        global_max_calls=None,
    )
    with request_budget.model_call_scope(
        provider_id="openai",
        model_id="normal",
        service_type="llm",
    ):
        reservation = request_budget.reserve_request()
        assert reservation.tracked is False
        authorization = request_budget.mark_request_sent(reservation.request_id)
        assert authorization.authorized is True
        assert authorization.tracked is False

    _install_budget(
        monkeypatch,
        tmp_path,
        mode="normal",
        enabled=True,
        llm_max_calls=1,
        live_max_calls=0,
        global_max_calls=10,
        test_run_id="normal-enabled",
    )
    with request_budget.model_call_scope(
        provider_id="openai",
        model_id="normal",
        service_type="llm",
    ):
        reservation = request_budget.reserve_request()
        request_budget.mark_request_sent(reservation.request_id)
        with pytest.raises(request_budget.ModelBudgetExceeded):
            request_budget.reserve_request()


def test_send_authorization_state_machine_and_thread_race(monkeypatch, tmp_path):
    _install_budget(
        monkeypatch,
        tmp_path,
        llm_max_calls=20,
        global_max_calls=100,
        test_run_id="authorization",
    )
    with request_budget.model_call_scope(
        provider_id="openai",
        model_id="auth",
        service_type="llm",
    ):
        reservation = request_budget.reserve_request()
        request_budget.cancel_request(reservation.request_id)
        with pytest.raises(request_budget.ModelBudgetReservationError) as cancelled:
            request_budget.mark_request_sent(reservation.request_id)
        assert cancelled.value.reason == "reservation_cancelled"

        missing = "mreq_missing"
        with pytest.raises(request_budget.ModelBudgetReservationError) as missing_exc:
            request_budget.mark_request_sent(missing)
        assert missing_exc.value.reason == "reservation_missing"

        reservation = request_budget.reserve_request()
        barrier = threading.Barrier(3)
        results: list[str] = []
        lock = threading.Lock()

        def authorize() -> None:
            barrier.wait()
            try:
                request_budget.mark_request_sent(reservation.request_id)
                result = "authorized"
            except request_budget.ModelBudgetReservationError as exc:
                result = exc.reason
            with lock:
                results.append(result)

        threads = [threading.Thread(target=authorize) for _ in range(2)]
        for thread in threads:
            thread.start()
        barrier.wait()
        for thread in threads:
            thread.join(timeout=10)
        assert sorted(results) == ["already_sent", "authorized"]


def test_threaded_reservation_never_exceeds_shared_budget(monkeypatch, tmp_path):
    path = _install_budget(
        monkeypatch,
        tmp_path,
        llm_max_calls=5,
        global_max_calls=5,
        test_run_id="threaded",
    )
    barrier = threading.Barrier(21)
    results: list[str] = []
    lock = threading.Lock()

    def worker() -> None:
        barrier.wait()
        with request_budget.model_call_scope(
            provider_id="openai",
            model_id="threaded",
            service_type="llm",
        ):
            try:
                reservation = request_budget.reserve_request()
                request_budget.mark_request_sent(reservation.request_id)
                result = "ok"
            except request_budget.ModelBudgetExceeded:
                result = "rejected"
            except BaseException as exc:
                result = f"error:{type(exc).__name__}"
        with lock:
            results.append(result)

    threads = [threading.Thread(target=worker) for _ in range(20)]
    for thread in threads:
        thread.start()
    barrier.wait()
    for thread in threads:
        thread.join(timeout=30)
    assert results.count("ok") == 5
    assert results.count("rejected") == 15
    assert sum(bool(row["sent_at"]) for row in request_budget.request_records(path=path)) == 5


def test_real_processes_share_one_sqlite_budget(monkeypatch, tmp_path):
    path = tmp_path / "multiprocess.sqlite3"
    script = """
import os, time
from pathlib import Path
from deeptutor.services.llm import request_budget as rb
path = Path(os.environ["BUDGET_DB"])
rb.budget_path = lambda: path
rb.load_budget_config = lambda: rb.BudgetConfig(
    enabled=True, llm_max_calls=5, global_max_calls=5,
    reservation_ttl_seconds=30,
)
with rb.model_call_scope(provider_id="openai", model_id="mp", service_type="llm"):
    try:
        reservation = rb.reserve_request()
        rb.mark_request_sent(reservation.request_id)
        time.sleep(0.15)
        print("ok")
    except rb.ModelBudgetExceeded:
        print("rejected")
"""
    env = os.environ.copy()
    env["BUDGET_DB"] = str(path)
    env["DEEPTUTOR_MODEL_RUNTIME_MODE"] = "normal"
    env["PYTHONPATH"] = str(Path(__file__).resolve().parents[3])
    processes = [
        subprocess.Popen(
            [sys.executable, "-c", script],
            cwd=Path(__file__).resolve().parents[3],
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        for _ in range(12)
    ]
    outputs = [process.communicate(timeout=30) for process in processes]
    assert all(process.returncode == 0 for process in processes), outputs
    results = [stdout.strip() for stdout, _ in outputs]
    assert results.count("ok") == 5
    assert results.count("rejected") == 7
    assert sum(bool(row["sent_at"]) for row in request_budget.request_records(path=path)) == 5


def test_process_exit_after_send_preserves_consumed_slot(monkeypatch, tmp_path):
    path = tmp_path / "crashed-after-send.sqlite3"
    script = """
import os
from pathlib import Path
from deeptutor.services.llm import request_budget as rb
path = Path(os.environ["BUDGET_DB"])
rb.budget_path = lambda: path
rb.load_budget_config = lambda: rb.BudgetConfig(
    enabled=True, llm_max_calls=1, global_max_calls=1,
    reservation_ttl_seconds=30,
)
with rb.model_call_scope(provider_id="openai", model_id="crash", service_type="llm"):
    reservation = rb.reserve_request()
    rb.mark_request_sent(reservation.request_id, tracked=reservation.tracked)
    os._exit(7)
"""
    env = os.environ.copy()
    env["BUDGET_DB"] = str(path)
    env["DEEPTUTOR_MODEL_RUNTIME_MODE"] = "normal"
    process = subprocess.run(
        [sys.executable, "-c", script],
        cwd=Path(__file__).resolve().parents[3],
        env=env,
        text=True,
        capture_output=True,
        timeout=30,
    )
    assert process.returncode == 7
    monkeypatch.setenv("DEEPTUTOR_MODEL_RUNTIME_MODE", "normal")
    monkeypatch.setattr(request_budget, "budget_path", lambda: path)
    monkeypatch.setattr(
        request_budget,
        "load_budget_config",
        lambda: _config(llm_max_calls=1, global_max_calls=1),
    )
    with request_budget.model_call_scope(
        provider_id="openai",
        model_id="after-crash",
        service_type="llm",
    ):
        with pytest.raises(request_budget.ModelBudgetExceeded):
            request_budget.reserve_request()
    rows = request_budget.request_records(path=path)
    assert len([row for row in rows if row["sent_at"] is not None]) == 1


def test_expiry_reclaim_races_send_authorization_without_reactivation(
    monkeypatch, tmp_path
):
    path = _install_budget(
        monkeypatch,
        tmp_path,
        mode="normal",
        llm_max_calls=1,
        global_max_calls=1,
        test_run_id="expiry-race",
    )
    with request_budget.model_call_scope(
        provider_id="openai",
        model_id="expiry-race",
        service_type="llm",
    ):
        old = request_budget.reserve_request()
        conn = request_budget._connect(path)
        try:
            conn.execute(
                "UPDATE model_request_events SET reserved_at = ? WHERE request_id = ?",
                (time.time() - 60, old.request_id),
            )
        finally:
            conn.close()

        barrier = threading.Barrier(2)
        outcomes: list[str] = []

        def authorize_old() -> None:
            barrier.wait()
            try:
                request_budget.mark_request_sent(old.request_id)
                outcomes.append("old_sent")
            except request_budget.ModelBudgetReservationError as exc:
                outcomes.append(exc.reason)

        thread = threading.Thread(target=authorize_old)
        thread.start()
        barrier.wait()
        try:
            fresh = request_budget.reserve_request()
            outcomes.append("fresh_reserved")
            request_budget.mark_request_sent(fresh.request_id)
        except request_budget.ModelBudgetExceeded:
            outcomes.append("fresh_rejected")
        thread.join(timeout=30)
    rows = request_budget.request_records(path=path)
    assert sum(bool(row["sent_at"]) for row in rows) == 1
    assert "old_sent" not in outcomes or "fresh_reserved" not in outcomes


@pytest.mark.asyncio
async def test_http_timeout_failure_and_missing_usage_still_consume(
    monkeypatch, tmp_path
):
    path = _install_budget(
        monkeypatch,
        tmp_path,
        mode="normal",
        llm_max_calls=1,
        global_max_calls=10,
        test_run_id="timeout",
    )
    received: list[bytes] = []

    class SlowHandler(BaseHTTPRequestHandler):
        def do_POST(self):  # noqa: N802
            received.append(
                self.rfile.read(int(self.headers.get("content-length") or 0))
            )
            time.sleep(0.5)

        def log_message(self, *_args):
            return

    server = ThreadingHTTPServer(("127.0.0.1", 0), SlowHandler)
    server.daemon_threads = True
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    client = request_budget.governed_async_client(timeout=0.05, trust_env=False)
    try:
        with request_budget.model_call_scope(
            provider_id="openai",
            model_id="timeout",
            service_type="llm",
        ):
            with pytest.raises(httpx.TimeoutException):
                await client.post(
                    f"http://127.0.0.1:{server.server_port}/v1/chat/completions",
                    json={},
                )
            with pytest.raises(request_budget.ModelBudgetExceeded):
                await client.post(
                    f"http://127.0.0.1:{server.server_port}/v1/chat/completions",
                    json={},
                )
    finally:
        await client.aclose()
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)
    assert len(received) == 1
    row = next(
        row for row in request_budget.request_records(path=path) if row["sent_at"]
    )
    assert row["status"] == "cancelled_after_send"
    assert row["total_tokens"] is None


@pytest.mark.asyncio
async def test_api_cannot_persist_test_mode_or_authorization(monkeypatch):
    from deeptutor.api.routers import settings as settings_router

    saved: dict[str, Any] = {}

    class Service:
        def save_model_budget(self, values):
            saved.update(values)
            return values

    monkeypatch.setattr(settings_router, "_require_settings_admin", lambda: None)
    monkeypatch.setattr(
        settings_router,
        "get_runtime_settings_service",
        lambda: Service(),
    )
    monkeypatch.setattr(settings_router, "_model_budget_payload", lambda: {})
    await settings_router.update_model_budget_settings(
        settings_router.ModelBudgetSettingsUpdate(
            enabled=True,
            llm_max_calls=1,
            test_mode=True,
            live_enabled=True,
        )
    )
    assert "test_mode" not in saved
    assert "live_enabled" not in saved


def test_scope_attribution_retries_and_token_truth(monkeypatch, tmp_path):
    path = _install_budget(
        monkeypatch,
        tmp_path,
        llm_max_calls=20,
        embedding_max_calls=20,
        global_max_calls=100,
        test_run_id="attribution",
    )
    with request_budget.model_call_scope(
        provider_id="openai",
        model_id="outer-model",
        service_type="llm",
    ) as outer:
        outer_reservation = request_budget.reserve_request()
        request_budget.mark_request_sent(outer_reservation.request_id)
        with request_budget.model_call_scope(
            provider_id="dashscope",
            model_id="text-embedding-v3",
            service_type="embedding",
        ):
            embedded = request_budget.reserve_request()
            request_budget.mark_request_sent(embedded.request_id)

        request_budget.mark_span_retry(fallback=True)
        retried = request_budget.reserve_request()
        request_budget.mark_request_sent(retried.request_id)

        provider_usage = request_budget.reserve_request()
        request_budget.mark_request_sent(provider_usage.request_id)
        request_budget.settle_usage(
            provider_usage.request_id,
            {
                "prompt_tokens": 10,
                "completion_tokens": 4,
                "total_tokens": 14,
                "estimated": False,
            },
        )
        request_budget.settle_usage(
            provider_usage.request_id,
            {
                "prompt_tokens": 99,
                "completion_tokens": 99,
                "total_tokens": 198,
                "estimated": True,
            },
        )

    rows = request_budget.request_records(path=path)
    embedding_row = next(row for row in rows if row["service_type"] == "embedding")
    assert embedding_row["provider_id"] == "dashscope"
    assert embedding_row["model_id"] == "text-embedding-v3"
    assert embedding_row["parent_request_id"] == outer.context.logical_request_id
    retry_rows = [row for row in rows if row["retry"]]
    assert retry_rows
    assert all(row["fallback"] == 1 for row in retry_rows)
    logical_ids = {
        row["logical_request_id"]
        for row in rows
        if row["service_type"] == "llm"
    }
    assert outer.context.logical_request_id in logical_ids
    assert provider_usage.request_id != outer_reservation.request_id
    provider_row = next(
        row for row in rows if row["request_id"] == provider_usage.request_id
    )
    assert provider_row["total_tokens"] == 14
    assert provider_row["estimated_total_tokens"] is None
    assert provider_row["usage_source"] == "provider"

    with request_budget.model_call_scope(
        provider_id="openai",
        model_id="token-kinds",
        service_type="llm",
    ):
        estimated = request_budget.reserve_request()
        request_budget.mark_request_sent(estimated.request_id)
        request_budget.settle_usage(
            estimated.request_id,
            {
                "prompt_tokens": 7,
                "completion_tokens": 3,
                "total_tokens": 10,
                "estimated": True,
            },
        )
        unknown = request_budget.reserve_request()
        request_budget.mark_request_sent(unknown.request_id)
        request_budget.settle_usage(unknown.request_id, {})
    rows = request_budget.request_records(path=path)
    estimated_row = next(row for row in rows if row["request_id"] == estimated.request_id)
    unknown_row = next(row for row in rows if row["request_id"] == unknown.request_id)
    assert estimated_row["total_tokens"] is None
    assert estimated_row["estimated_total_tokens"] == 10
    assert estimated_row["usage_source"] == "estimated"
    assert unknown_row["total_tokens"] is None
    assert unknown_row["estimated_total_tokens"] is None
    assert unknown_row["usage_source"] == "unknown"
    assert unknown_row["status"] == "usage_unknown"


@pytest.mark.asyncio
async def test_fallback_and_external_agent_calls_record_actual_owner(
    monkeypatch, tmp_path
):
    path = _install_budget(
        monkeypatch,
        tmp_path,
        mode="normal",
        llm_max_calls=10,
        global_max_calls=20,
        test_run_id="fallback-owner",
        precision="invocation_only",
    )
    with request_budget.model_call_scope(
        provider_id="openai",
        model_id="primary-model",
        service_type="llm",
    ):
        primary = request_budget.reserve_request()
        request_budget.mark_request_sent(primary.request_id)
    with request_budget.model_call_scope(
        provider_id="anthropic",
        model_id="fallback-model",
        service_type="llm",
        fallback=True,
    ):
        fallback = request_budget.reserve_request()
        request_budget.mark_request_sent(fallback.request_id)

    async def external_agent():
        return {"ok": True}

    await request_budget.governed_external_call(
        external_agent,
        provider_id="subagent:codex",
        model_id="external-agent-model",
        service_type="llm",
        source="subagent-test",
    )
    rows = request_budget.request_records(path=path)
    primary_row = next(row for row in rows if row["request_id"] == primary.request_id)
    fallback_row = next(row for row in rows if row["request_id"] == fallback.request_id)
    external_row = next(row for row in rows if row["provider_id"] == "subagent:codex")
    assert (primary_row["provider_id"], primary_row["model_id"]) == (
        "openai",
        "primary-model",
    )
    assert (fallback_row["provider_id"], fallback_row["model_id"]) == (
        "anthropic",
        "fallback-model",
    )
    assert fallback_row["fallback"] == 1
    assert external_row["source"] == "subagent-test"
    assert external_row["service_type"] == "llm"
    assert external_row["budget_precision"] == "invocation_only"


def test_empty_ledger_status_test_run_isolation_and_config_rejection(
    monkeypatch, tmp_path
):
    path = tmp_path / "does-not-exist.sqlite3"
    monkeypatch.setattr(request_budget, "budget_path", lambda: path)
    monkeypatch.setattr(
        request_budget,
        "load_budget_config",
        lambda: _config(
            llm_max_calls=3,
            embedding_max_calls=2,
            test_run_max_calls=4,
            global_max_calls=7,
        ),
    )
    monkeypatch.setenv("DEEPTUTOR_MODEL_RUNTIME_MODE", "normal")
    context = request_budget.build_model_call_context()
    status = request_budget.budget_status(context=context)
    assert not path.exists()
    assert status["scopes"]["llm"] == {
        "limit": 3,
        "used": 0,
        "remaining": 3,
        "exhausted": False,
        "enforced": True,
    }
    assert status["scopes"]["embedding"]["remaining"] == 2
    assert "not the whole deployment" in status["scope"]["global"]

    _install_budget(
        monkeypatch,
        tmp_path,
        llm_max_calls=10,
        test_run_max_calls=1,
        global_max_calls=100,
        test_run_id="batch-a",
    )
    with request_budget.model_test_run_scope("batch-a"):
        first = request_budget.reserve_request()
        request_budget.mark_request_sent(first.request_id)
        with pytest.raises(request_budget.ModelBudgetExceeded):
            request_budget.reserve_request()
    with request_budget.model_test_run_scope("batch-b"):
        second = request_budget.reserve_request()
        request_budget.mark_request_sent(second.request_id)

    from deeptutor.services.config.runtime_settings import (
        MODEL_BUDGET_LIMIT_MAX,
        RuntimeSettingsService,
    )

    service = RuntimeSettingsService(tmp_path / "settings")
    for bad in (
        -1,
        True,
        1.5,
        "1.5",
        "-1",
        "nan",
        "inf",
        "1e3",
        MODEL_BUDGET_LIMIT_MAX + 1,
    ):
        with pytest.raises(ValueError):
            service.save_model_budget({"enabled": True, "llm_max_calls": bad})
    stored = service.save_model_budget(
        {
            "enabled": True,
            "llm_max_calls": "3",
            "test_mode": True,
            "live_enabled": True,
        }
    )
    assert stored["llm_max_calls"] == 3
    assert stored["test_mode"] is False
    assert stored["live_enabled"] is False

    from pydantic import ValidationError
    from deeptutor.api.routers.settings import ModelBudgetSettingsUpdate

    with pytest.raises(ValidationError):
        ModelBudgetSettingsUpdate(enabled=True, llm_max_calls=True)
    with pytest.raises(ValidationError):
        ModelBudgetSettingsUpdate(enabled=True, llm_max_calls=1.5)
