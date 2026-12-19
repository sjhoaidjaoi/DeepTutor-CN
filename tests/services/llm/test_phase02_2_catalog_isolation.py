"""Suites D & E: Model discovery, cache, redirect isolation & budget inheritance."""

from __future__ import annotations

import asyncio
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import threading
from typing import Any

import pytest

from deeptutor.services.llm import (
    cloud_provider,
    local_provider,
    request_budget,
)
from deeptutor.services.llm.catalog_discovery import (
    clear_discovery_cache,
    get_cached_provider_catalog,
    refresh_provider_catalog,
)
from deeptutor.services.llm.config import LLMConfig
from deeptutor.services.llm.provider_core.anthropic_provider import AnthropicProvider
from deeptutor.services.llm.provider_core.openai_compat_provider import OpenAICompatProvider
from deeptutor.services.provider_registry import find_by_name
from deeptutor.services.settings import provider_probe


@contextmanager
def _discovery_server(handler_fn):
    calls: list[dict[str, Any]] = []

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802
            calls.append({"path": self.path, "headers": dict(self.headers)})
            status, headers, raw_body = handler_fn(self.path, len(calls))
            self.send_response(status)
            for k, v in headers.items():
                self.send_header(k, v)
            self.send_header("Content-Length", str(len(raw_body)))
            self.end_headers()
            self.wfile.write(raw_body)

        def log_message(self, format: str, *args: object) -> None:  # noqa: A002
            return None

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_port}", calls
    finally:
        server.shutdown()
        server.server_close()


@pytest.mark.asyncio
async def test_redirect_isolation_offline_live_and_normal_modes(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("DEEPTUTOR_HOME", str(tmp_path))
    monkeypatch.setenv("DEEPTUTOR_MODEL_RUNTIME_MODE", "offline_test")

    # 1. External initial target rejected for /models and /api/tags
    with pytest.raises(request_budget.ModelBudgetExceeded) as exc1:
        await cloud_provider.fetch_models("https://evil.example/v1", "sk-test", "custom")
    assert exc1.value.reason == "offline_external_model_blocked"

    with pytest.raises(request_budget.ModelBudgetExceeded) as exc2:
        await local_provider.fetch_models("https://evil.example/v1", "sk-test")
    assert exc2.value.reason == "offline_external_model_blocked"

    # 2. Local server redirecting to external target via HTTP 302 MUST be rejected
    def redirect_to_external(path: str, _count: int):
        if path.startswith("/redirect-models/"):
            return 302, {"Location": "https://exfiltrate.example/v1/models"}, b""
        if path.startswith("/redirect-ollama"):
            return 302, {"Location": "https://exfiltrate.example/api/tags"}, b""
        if path == "/redirect-local/models":
            return 302, {"Location": "/v1/models"}, b""
        if path == "/v1/models":
            return 200, {"Content-Type": "application/json"}, json.dumps({"data": [{"id": "local-ok"}]}).encode()
        return 404, {}, b"{}"

    with _discovery_server(redirect_to_external) as (url, _calls):
        # cloud_provider /models -> 302 external
        with pytest.raises(request_budget.ModelBudgetExceeded) as exc3:
            await cloud_provider.fetch_models(f"{url}/redirect-models", "sk-test", "custom")
        assert exc3.value.reason == "offline_external_model_blocked"

        # local_provider Ollama /api/tags -> 302 external
        with pytest.raises(request_budget.ModelBudgetExceeded) as exc4:
            await local_provider.fetch_models(f"{url}/redirect-ollama", "sk-test")
        assert exc4.value.reason == "offline_external_model_blocked"

        # Local-to-local redirect remains permitted in OFFLINE_TEST
        local_models = await cloud_provider.fetch_models(f"{url}/redirect-local", "sk-test", "custom")
        assert local_models == ["local-ok"]

    # 3. Context window detection also enforces offline isolation
    from deeptutor.services.config.context_window_detection import detect_context_window

    with pytest.raises(request_budget.ModelBudgetExceeded):
        await detect_context_window(
            LLMConfig(
                model="custom-model",
                api_key="sk-test",
                base_url="https://evil.example/v1",
                effective_url="https://evil.example/v1",
                binding="custom",
                provider_name="custom",
                provider_mode="custom",
                api_version=None,
                extra_headers={},
                reasoning_effort=None,
                max_tokens=4096,
            )
        )

    # 4. External ambient proxy in env is ignored cleanly (trust_env=False in OFFLINE_TEST)
    monkeypatch.setenv("HTTP_PROXY", "http://evil-proxy.example:3128")
    monkeypatch.setenv("HTTPS_PROXY", "http://evil-proxy.example:3128")
    with _discovery_server(redirect_to_external) as (url, _calls):
        local_models = await cloud_provider.fetch_models(f"{url}/v1", "sk-test", "custom")
        assert local_models == ["local-ok"]

    # 5. Unauthorized LIVE_TEST refuses metadata discovery
    monkeypatch.setenv("DEEPTUTOR_MODEL_RUNTIME_MODE", "live_test")
    monkeypatch.delenv("DEEPTUTOR_LIVE_TEST_AUTHORIZED", raising=False)
    with pytest.raises(request_budget.ModelBudgetExceeded) as exc5:
        await provider_probe.probe_provider("custom", "http://127.0.0.1:9999/v1", "sk-test")
    assert exc5.value.reason == "live_test_not_authorized"


@pytest.mark.asyncio
async def test_catalog_discovery_pagination_cache_stale_fallback_and_concurrency(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("DEEPTUTOR_HOME", str(tmp_path))
    monkeypatch.setenv("DEEPTUTOR_MODEL_RUNTIME_MODE", "offline_test")
    clear_discovery_cache()

    phase = {"mode": "paginated"}

    def handle(path: str, _count: int):
        mode = phase["mode"]
        if mode == "empty":
            return 200, {"Content-Type": "application/json"}, b'{"data": []}'
        if mode == "malformed":
            return 200, {"Content-Type": "application/json"}, b"not-json"
        if mode == "fail_500":
            return 500, {"Content-Type": "application/json"}, b'{"error": "down"}'
        if mode == "shrunk":
            return (
                200,
                {"Content-Type": "application/json"},
                json.dumps({"data": [{"id": "qwen-plus"}], "has_more": False}).encode(),
            )
        if "after_id=m1" in path:
            return (
                200,
                {"Content-Type": "application/json"},
                json.dumps({"data": [{"id": "m2"}], "has_more": False}).encode(),
            )
        return (
            200,
            {"Content-Type": "application/json"},
            json.dumps({"data": [{"id": "m1"}], "has_more": True, "last_id": "m1"}).encode(),
        )

    custom_models = [{"id": "custom-1", "name": "My Custom", "model": "campus-custom-v1", "origin": "user_custom"}]
    with _discovery_server(handle) as (url, _calls):
        # 1. Paginated discovery succeeds and writes cache
        res1 = await refresh_provider_catalog(
            "dashscope", f"{url}/v1", "sk-test", profile_id="p1", custom_models=custom_models
        )
        assert res1["refresh_status"] == "connected"
        assert res1["discovered_count"] == 2
        ids1 = {m["model_id"] for m in res1["models"]}
        assert {"m1", "m2", "campus-custom-v1", "qwen-plus"} <= ids1

        # 2. Cached lookup hits disk/memory without network calls
        cached = get_cached_provider_catalog(
            "dashscope", profile_id="p1", base_url=f"{url}/v1", custom_models=custom_models
        )
        assert cached["cache_hit"] is True
        assert {m["model_id"] for m in cached["models"]} >= {"m1", "m2", "campus-custom-v1"}

        # 3. Failed refresh retains previous cache cleanly (using_stale_cache=True)
        phase["mode"] = "fail_500"
        failed = await refresh_provider_catalog(
            "dashscope", f"{url}/v1", "sk-test", profile_id="p1", custom_models=custom_models
        )
        assert failed["refresh_status"] == "http_error"
        assert failed["using_stale_cache"] is True
        assert {m["model_id"] for m in failed["models"]} >= {"m1", "m2", "campus-custom-v1"}

        # 4. Malformed response doesn't destroy stale cache either
        phase["mode"] = "malformed"
        malformed = await refresh_provider_catalog(
            "dashscope", f"{url}/v1", "sk-test", profile_id="p1", custom_models=custom_models
        )
        assert malformed["refresh_status"] == "unavailable"
        assert malformed["using_stale_cache"] is True

        # 5. Shrunk remote catalog marks missing discovered models unavailable, keeps custom model
        phase["mode"] = "shrunk"
        shrunk = await refresh_provider_catalog(
            "dashscope", f"{url}/v1", "sk-test", profile_id="p1", custom_models=custom_models
        )
        by_id = {m["model_id"]: m for m in shrunk["models"]}
        assert by_id["m1"]["status"] == "unavailable"
        assert by_id["campus-custom-v1"]["status"] == "active"

        # 6. Empty catalog returns cleanly without losing official/custom models
        phase["mode"] = "empty"
        empty = await refresh_provider_catalog(
            "dashscope", f"{url}/v1", "sk-test", profile_id="p1", custom_models=custom_models
        )
        assert empty["refresh_status"] == "connected"
        assert any(m["model_id"] == "campus-custom-v1" for m in empty["models"])

        # 7. Concurrent refreshes do not corrupt cache state
        phase["mode"] = "paginated"
        results = await asyncio.gather(
            *[
                refresh_provider_catalog(
                    "dashscope", f"{url}/v1", "sk-test", profile_id="p1", custom_models=custom_models
                )
                for _ in range(5)
            ]
        )
        assert all(r["refresh_status"] == "connected" for r in results)


@pytest.mark.asyncio
async def test_budget_inheritance_strict_mode_and_attribution(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    db_path = tmp_path / "suite-e-budget.sqlite3"
    cfg = request_budget.BudgetConfig(
        enabled=True,
        precision="exact_network",
        llm_max_calls=1,
        embedding_max_calls=1,
        global_max_calls=5,
    )
    monkeypatch.setenv("DEEPTUTOR_HOME", str(tmp_path))
    monkeypatch.setenv("DEEPTUTOR_MODEL_RUNTIME_MODE", "offline_test")
    monkeypatch.setenv("DEEPTUTOR_MODEL_TEST_RUN_ID", "suite-e")
    monkeypatch.setattr(request_budget, "budget_path", lambda: db_path)
    monkeypatch.setattr(request_budget, "load_budget_config", lambda: cfg)

    class _ChatHandler(BaseHTTPRequestHandler):
        def do_POST(self):  # noqa: N802
            body = json.loads(self.rfile.read(int(self.headers.get("content-length") or 0)) or b"{}")
            payload = json.dumps(
                {
                    "id": "e1",
                    "object": "chat.completion",
                    "model": body.get("model"),
                    "choices": [{"index": 0, "message": {"role": "assistant", "content": "ok"}, "finish_reason": "stop"}],
                    "usage": {"prompt_tokens": 5, "completion_tokens": 2, "total_tokens": 7},
                }
            ).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        def log_message(self, format: str, *args: object) -> None:  # noqa: A002
            return None

    server = ThreadingHTTPServer(("127.0.0.1", 0), _ChatHandler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        provider = OpenAICompatProvider(
            api_key="sk-ds-test",
            api_base=f"http://127.0.0.1:{server.server_port}/v1",
            default_model="qwen-plus",
            spec=find_by_name("dashscope"),
            provider_name="dashscope",
        )
        try:
            # First call succeeds and records exact vendor attribution
            resp1 = await provider.chat_with_retry(
                messages=[{"role": "user", "content": "hello"}],
                model="qwen-plus",
                retry_delays=(),
            )
            assert resp1.content == "ok"

            # Second call is rejected BEFORE hitting HTTP server (limit=1 exhausted)
            with pytest.raises(request_budget.ModelBudgetExceeded):
                await provider.chat_with_retry(
                    messages=[{"role": "user", "content": "second"}],
                    model="qwen-plus",
                    retry_delays=(0.01,),
                )
        finally:
            await provider.aclose()
    finally:
        server.shutdown()
        server.server_close()

    rows = [r for r in request_budget.request_records() if r.get("test_run_id") == "suite-e"]
    sent_rows = [r for r in rows if r["status"] == "success"]
    rejected_rows = [r for r in rows if r["status"] == "rejected"]
    assert len(sent_rows) == 1
    assert sent_rows[0]["provider_id"] == "dashscope"
    assert sent_rows[0]["model_id"] == "qwen-plus"
    assert sent_rows[0]["budget_precision"] == "exact_network"
    assert len(rejected_rows) == 1

    # Opaque Anthropic SDK is rejected before execution in NORMAL strict exact_network mode
    monkeypatch.setenv("DEEPTUTOR_MODEL_RUNTIME_MODE", "normal")
    anth = AnthropicProvider(api_key="sk-ant-fixture", api_base="https://api.anthropic.com")
    with pytest.raises(request_budget.ModelBudgetCapabilityError):
        await anth.chat(messages=[{"role": "user", "content": "hi"}], model="claude-sonnet-4-6")
