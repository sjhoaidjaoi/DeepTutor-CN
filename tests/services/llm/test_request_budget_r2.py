from __future__ import annotations

import contextlib
from contextlib import asynccontextmanager, contextmanager
from dataclasses import replace
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import sys
import threading
import types
from typing import Any
import uuid

import httpx
import pytest

from deeptutor.runtime.agentic.chain_client import ChainClient
from deeptutor.runtime.agentic.client import _ProviderOpenAIAdapter
from deeptutor.services.embedding.adapters.base import EmbeddingRequest
from deeptutor.services.embedding.adapters.dashscope_native import (
    DashScopeMultiModalEmbeddingAdapter,
)
from deeptutor.services.llm import factory, failover, request_budget
from deeptutor.services.llm.config import LLMConfig
from deeptutor.services.llm.exceptions import LLMConfigError, LLMRateLimitError
from deeptutor.services.llm.provider_core.anthropic_provider import AnthropicProvider
from deeptutor.services.llm.provider_core.base import LLMResponse
from deeptutor.services.llm.provider_core.claude_code_provider import ClaudeCodeProvider
from deeptutor.services.llm.provider_core.codebuddy_provider import CodeBuddyProvider
from deeptutor.services.llm.request_compat import is_transient_transport_error
from deeptutor.services.subagent.registry import get_backend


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
    mode: str | None = "normal",
    test_run_id: str = "r2-suite",
    live_authorized: bool = False,
    **values: Any,
) -> Path:
    path = tmp_path / f"{uuid.uuid4().hex}.sqlite3"
    if mode is None:
        monkeypatch.delenv("DEEPTUTOR_MODEL_RUNTIME_MODE", raising=False)
    else:
        monkeypatch.setenv("DEEPTUTOR_MODEL_RUNTIME_MODE", mode)
    monkeypatch.delenv("DEEPTUTOR_MODEL_BUDGET_TEST_MODE", raising=False)
    monkeypatch.setenv("DEEPTUTOR_MODEL_TEST_RUN_ID", test_run_id)
    if live_authorized:
        monkeypatch.setenv("DEEPTUTOR_MODEL_LIVE_TEST_AUTHORIZED", "1")
    else:
        monkeypatch.delenv("DEEPTUTOR_MODEL_LIVE_TEST_AUTHORIZED", raising=False)
    config = _config(**values)
    monkeypatch.setattr(request_budget, "budget_path", lambda: path)
    monkeypatch.setattr(request_budget, "load_budget_config", lambda: config)
    return path


def _chat_payload() -> dict[str, Any]:
    return {
        "id": "chatcmpl-r2",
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
        "usage": {"prompt_tokens": 5, "completion_tokens": 2, "total_tokens": 7},
    }


@contextmanager
def _local_model_and_metadata_server():
    received: list[tuple[str, str]] = []

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802
            received.append(("GET", self.path))
            payload = json.dumps(
                {"object": "list", "data": [{"id": "local-model"}]}
            ).encode()
            self.send_response(200)
            self.send_header("content-type", "application/json")
            self.send_header("content-length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        def do_HEAD(self):  # noqa: N802
            received.append(("HEAD", self.path))
            self.send_response(200)
            self.send_header("content-type", "application/json")
            self.send_header("content-length", "0")
            self.end_headers()

        def do_POST(self):  # noqa: N802
            length = int(self.headers.get("content-length") or 0)
            self.rfile.read(length)
            received.append(("POST", self.path))
            payload = json.dumps(_chat_payload()).encode()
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
def _dashscope_v2_server(*, dimensions: int = 1024):
    received: list[dict[str, Any]] = []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):  # noqa: N802
            body = json.loads(
                self.rfile.read(int(self.headers.get("content-length") or 0))
            )
            received.append({"path": self.path, "body": body})
            inputs = body.get("input", {}).get("texts", [])
            payload = json.dumps(
                {
                    "request_id": "dashscope-r2-ok",
                    "output": {
                        "embeddings": [
                            {"index": index, "embedding": [0.02] * dimensions}
                            for index, _ in enumerate(inputs)
                        ]
                    },
                    "usage": {"input_tokens": 6, "output_tokens": 0, "total_tokens": 6},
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


# ---------------------------------------------------------------------------
# Task 1 — Strict budget protection on opaque SDK / CLI / subagent paths
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_normal_disabled_budget_preserves_external_sdks_and_subagents(
    monkeypatch, tmp_path
):
    _install_budget(
        monkeypatch,
        tmp_path,
        mode="normal",
        enabled=False,
        llm_max_calls=0,
        global_max_calls=0,
    )
    calls = 0

    async def opaque_call():
        nonlocal calls
        calls += 1
        return "sdk-ok"

    assert (
        await request_budget.governed_external_call(
            opaque_call,
            provider_id="anthropic",
            model_id="claude-sonnet",
            service_type="llm",
            source="anthropic-sdk",
        )
        == "sdk-ok"
    )
    assert calls == 1

    entered = False

    @asynccontextmanager
    async def opaque_ctx():
        nonlocal entered
        entered = True
        yield "stream-ok"

    async with request_budget.governed_external_context(
        opaque_ctx,
        provider_id="anthropic",
        model_id="claude-sonnet",
        service_type="llm",
        source="anthropic-sdk-stream",
    ) as stream_value:
        assert stream_value == "stream-ok"
    assert entered is True


@pytest.mark.asyncio
async def test_exact_network_default_rejects_governed_external_call_before_execution(
    monkeypatch, tmp_path
):
    path = _install_budget(
        monkeypatch,
        tmp_path,
        mode="normal",
        enabled=True,
        llm_max_calls=1,
        global_max_calls=10,
    )
    called = 0

    async def opaque_sdk_double():
        nonlocal called
        called += 1
        return {"ok": True}

    with pytest.raises(request_budget.ModelBudgetCapabilityError) as rejected:
        await request_budget.governed_external_call(
            opaque_sdk_double,
            provider_id="anthropic",
            model_id="claude-sonnet",
            service_type="llm",
            source="anthropic-sdk",
        )

    assert called == 0
    assert rejected.value.retryable is False
    assert rejected.value.error_code == "model_budget_capability_unsupported"
    assert rejected.value.reason == "opaque_transport_not_supported_in_exact_budget"
    rows = request_budget.request_records(path=path)
    assert sum(bool(row["sent_at"]) for row in rows) == 0
    assert any(
        row["status"] == "rejected"
        and row["budget_precision"] == "invocation_only"
        and row["error_code"] == "model_budget_capability_unsupported"
        for row in rows
    )


@pytest.mark.asyncio
async def test_exact_network_rejects_external_context_manager_before_start(
    monkeypatch, tmp_path
):
    _install_budget(
        monkeypatch,
        tmp_path,
        mode="normal",
        enabled=True,
        llm_max_calls=1,
        global_max_calls=10,
    )
    factory_called = 0
    entered = False

    def stream_factory():
        nonlocal factory_called
        factory_called += 1

        @asynccontextmanager
        async def _cm():
            nonlocal entered
            entered = True
            yield object()

        return _cm()

    with pytest.raises(request_budget.ModelBudgetCapabilityError) as rejected:
        async with request_budget.governed_external_context(
            stream_factory,
            provider_id="anthropic",
            model_id="claude-sonnet",
            service_type="llm",
            source="anthropic-sdk-stream",
        ):
            raise AssertionError("opaque context must never yield")

    assert factory_called == 0
    assert entered is False
    assert rejected.value.retryable is False

    # Also verify AnthropicProvider.chat_stream refuses before touching the SDK.
    provider = AnthropicProvider.__new__(AnthropicProvider)
    provider.api_key = "synthetic-key"
    provider.api_base = None
    provider.default_model = "claude-sonnet"
    provider._binding = "anthropic"
    provider._supports_prompt_caching = False
    provider.extra_headers = None
    sdk_stream_calls = 0

    def fake_stream(**_kwargs):
        nonlocal sdk_stream_calls
        sdk_stream_calls += 1
        raise AssertionError("Anthropic SDK stream must not start")

    provider._client = types.SimpleNamespace(
        messages=types.SimpleNamespace(stream=fake_stream)
    )
    with pytest.raises(request_budget.ModelBudgetCapabilityError):
        await provider.chat_stream(messages=[{"role": "user", "content": "hi"}])
    assert sdk_stream_calls == 0


@pytest.mark.asyncio
async def test_invocation_only_mode_allows_opaque_paths_and_marks_precision(
    monkeypatch, tmp_path
):
    path = _install_budget(
        monkeypatch,
        tmp_path,
        mode="normal",
        enabled=True,
        llm_max_calls=2,
        global_max_calls=10,
        precision=request_budget.ModelBudgetPrecision.INVOCATION_ONLY.value,
    )
    calls = 0

    async def opaque_call():
        nonlocal calls
        calls += 1
        return f"call-{calls}"

    @asynccontextmanager
    async def opaque_ctx():
        nonlocal calls
        calls += 1
        yield f"ctx-{calls}"

    assert (
        await request_budget.governed_external_call(
            opaque_call,
            provider_id="anthropic",
            model_id="claude-sonnet",
            service_type="llm",
            source="anthropic-sdk",
        )
        == "call-1"
    )
    async with request_budget.governed_external_context(
        opaque_ctx,
        provider_id="anthropic",
        model_id="claude-sonnet",
        service_type="llm",
        source="anthropic-sdk-stream",
    ) as val:
        assert val == "ctx-2"

    with pytest.raises(request_budget.ModelBudgetExceeded):
        await request_budget.governed_external_call(
            opaque_call,
            provider_id="anthropic",
            model_id="claude-sonnet",
            service_type="llm",
            source="anthropic-sdk",
        )
    assert calls == 2

    rows = [
        row
        for row in request_budget.request_records(path=path)
        if row["sent_at"] is not None
    ]
    assert len(rows) == 2
    assert all(row["budget_precision"] == "invocation_only" for row in rows)

    status = request_budget.budget_status()
    assert status["precision"] == "invocation_only"
    assert status["configured_precision"] == "invocation_only"
    assert status["exact_network_enforced"] is False
    assert status["opaque_providers_allowed"] is True
    assert "invocation" in status["precision_note"].lower()


@pytest.mark.asyncio
async def test_strict_budget_failover_blocks_opaque_fallback_in_services_and_agentic_paths(
    monkeypatch, tmp_path
):
    _install_budget(
        monkeypatch,
        tmp_path,
        mode="normal",
        enabled=True,
        llm_max_calls=5,
        global_max_calls=10,
    )
    failover.REGISTRY.reset()
    try:
        # 1) Services-layer failover: primary fails with 429, backup is ClaudeCodeProvider.
        primary_cfg = LLMConfig(
            model="m-primary",
            api_key="sk-test",
            base_url="http://127.0.0.1:9/v1",
            binding="openai",
            provider_name="openai",
        )
        backup_cfg = LLMConfig(
            model="claude-code/default",
            api_key="",
            base_url=None,
            binding="claude_code",
            provider_name="claude_code",
        )
        primary_candidate = failover.Candidate("primary", "m-primary", primary_cfg)
        backup_candidate = failover.Candidate(
            "backup", "claude-code/default", backup_cfg
        )

        class _RateLimitedPrimary:
            def __init__(self) -> None:
                self.calls = 0

            async def chat_with_retry(self, **_kwargs):
                self.calls += 1
                raise LLMRateLimitError("429")

            async def aclose(self) -> None:
                return None

        primary_provider = _RateLimitedPrimary()
        claude_provider = ClaudeCodeProvider(default_model="claude-code/default")
        sdk_loaded = 0

        def _forbidden_load_sdk():
            nonlocal sdk_loaded
            sdk_loaded += 1
            raise AssertionError("Claude Code SDK must not be loaded in strict mode")

        from deeptutor.services.llm.provider_core import claude_code_provider as ccp

        monkeypatch.setattr(ccp, "_load_sdk", _forbidden_load_sdk)
        monkeypatch.setattr(factory, "chain_configured", lambda: True)
        monkeypatch.setattr(
            factory,
            "chain_from_config",
            lambda config, owner_id="anonymous": [primary_candidate, backup_candidate],
        )
        monkeypatch.setattr(
            factory,
            "acquire_runtime_provider",
            lambda cfg: contextlib.nullcontext(
                primary_provider if cfg.model == "m-primary" else claude_provider
            ),
        )

        with pytest.raises(request_budget.ModelBudgetCapabilityError):
            await factory.complete("hello", model="m-primary")
        assert primary_provider.calls == 1
        assert sdk_loaded == 0

        # 2) Agentic ChainClient failover: primary fails, backup is opaque adapter.
        class _FailingPrimaryClient:
            def __init__(self) -> None:
                self.calls = 0
                parent = self

                class _Completions:
                    async def create(self, **_kwargs):
                        parent.calls += 1
                        raise LLMRateLimitError("429")

                self.chat = types.SimpleNamespace(completions=_Completions())

        opaque_adapter = _ProviderOpenAIAdapter(claude_provider)
        assert getattr(opaque_adapter, "_is_opaque_budget_transport", False) is True

        chain = ChainClient(
            [primary_candidate, backup_candidate],
            [_FailingPrimaryClient(), opaque_adapter],
            owner_id="u-strict",
        )
        with pytest.raises(LLMRateLimitError):
            await chain.chat.completions.create(
                model="m-primary", messages=[{"role": "user", "content": "hi"}]
            )
        switched = chain.advance()
        assert switched is backup_candidate
        with pytest.raises(request_budget.ModelBudgetCapabilityError) as chain_err:
            await chain.chat.completions.create(
                model="claude-code/default",
                messages=[{"role": "user", "content": "hi"}],
            )
        assert chain_err.value.retryable is False
        assert sdk_loaded == 0

        # Wrapped ModelBudgetError must never be classified as transient transport error.
        wrapped = httpx.ConnectError("wrapped")
        wrapped.__cause__ = chain_err.value
        assert is_transient_transport_error(wrapped) is False
        assert request_budget.budget_error_from(wrapped) is chain_err.value
    finally:
        failover.REGISTRY.reset()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "enabled,precision",
    [
        (False, "exact_network"),
        (True, "invocation_only"),
    ],
)
async def test_live_test_hard_budget_rejects_opaque_paths(
    monkeypatch, tmp_path, enabled: bool, precision: str
):
    _install_budget(
        monkeypatch,
        tmp_path,
        mode="live_test",
        live_authorized=True,
        enabled=enabled,
        live_max_calls=2,
        precision=precision,
    )
    called = 0

    async def opaque_call():
        nonlocal called
        called += 1
        return "must-not-run"

    @asynccontextmanager
    async def opaque_ctx():
        nonlocal called
        called += 1
        yield "must-not-run"

    with pytest.raises(request_budget.ModelBudgetCapabilityError) as err1:
        await request_budget.governed_external_call(
            opaque_call,
            provider_id="anthropic",
            model_id="claude-sonnet",
            service_type="llm",
            source="anthropic-sdk",
        )
    assert err1.value.reason == "live_test_requires_exact_network_budget"

    with pytest.raises(request_budget.ModelBudgetCapabilityError) as err2:
        async with request_budget.governed_external_context(
            opaque_ctx,
            provider_id="anthropic",
            model_id="claude-sonnet",
            service_type="llm",
            source="anthropic-sdk-stream",
        ):
            raise AssertionError("must not enter")
    assert err2.value.reason == "live_test_requires_exact_network_budget"
    assert called == 0


@pytest.mark.asyncio
async def test_dashscope_v2_exact_http_continues_working_under_exact_network_budget(
    monkeypatch, tmp_path
):
    path = _install_budget(
        monkeypatch,
        tmp_path,
        mode="normal",
        enabled=True,
        embedding_max_calls=1,
        global_max_calls=10,
    )
    with _dashscope_v2_server(dimensions=1024) as (base_url, received):
        adapter = DashScopeMultiModalEmbeddingAdapter(
            {
                "api_key": "synthetic-key",
                "base_url": f"{base_url}/services/embeddings/text-embedding/text-embedding",
                "model": "text-embedding-v3",
                "dimensions": 1024,
                "request_timeout": 5,
            }
        )
        with request_budget.model_call_scope(
            provider_id="dashscope",
            model_id="text-embedding-v3",
            service_type="embedding",
        ):
            resp = await adapter.embed(
                EmbeddingRequest(texts=["strict-ok"], model="text-embedding-v3")
            )
            assert resp.dimensions == 1024
            with pytest.raises(request_budget.ModelBudgetExceeded):
                await adapter.embed(
                    EmbeddingRequest(texts=["strict-block"], model="text-embedding-v3")
                )
    assert len(received) == 1
    sent = [
        row
        for row in request_budget.request_records(path=path)
        if row["sent_at"] is not None
    ]
    assert len(sent) == 1
    assert sent[0]["budget_precision"] == "exact_network"


@pytest.mark.asyncio
async def test_dashscope_legacy_sdk_rejected_under_exact_network_and_allowed_under_invocation_only(
    monkeypatch, tmp_path
):
    calls = 0

    class FakeResponse:
        status_code = 200
        output = {"embeddings": [{"index": 0, "embedding": [0.5, 0.5]}]}
        usage = {"input_tokens": 3, "total_tokens": 3}
        code = ""
        message = ""
        request_id = "legacy-ok"

    def fake_call(**_kwargs):
        nonlocal calls
        calls += 1
        return FakeResponse()

    fake_module = types.SimpleNamespace(
        TextEmbedding=types.SimpleNamespace(call=fake_call),
        MultiModalEmbedding=types.SimpleNamespace(call=fake_call),
    )
    monkeypatch.setitem(sys.modules, "dashscope", fake_module)
    adapter = DashScopeMultiModalEmbeddingAdapter(
        {
            "api_key": "synthetic-key",
            "base_url": "http://127.0.0.1:9/api/v1/services/embeddings/text-embedding/text-embedding",
            "model": "text-embedding-v3",
            "dimensions": 2,
            "request_timeout": 5,
        }
    )

    _install_budget(
        monkeypatch,
        tmp_path,
        mode="normal",
        enabled=True,
        embedding_max_calls=1,
        global_max_calls=10,
    )
    with request_budget.model_call_scope(
        provider_id="dashscope",
        model_id="text-embedding-v3",
        service_type="embedding",
    ):
        with pytest.raises(request_budget.ModelBudgetCapabilityError):
            await adapter.embed(
                EmbeddingRequest(texts=["blocked"], model="text-embedding-v3")
            )
    assert calls == 0

    path = _install_budget(
        monkeypatch,
        tmp_path,
        mode="normal",
        enabled=True,
        embedding_max_calls=1,
        global_max_calls=10,
        precision="invocation_only",
    )
    with request_budget.model_call_scope(
        provider_id="dashscope",
        model_id="text-embedding-v3",
        service_type="embedding",
    ):
        resp = await adapter.embed(
            EmbeddingRequest(texts=["allowed"], model="text-embedding-v3")
        )
        assert resp.dimensions == 2
    assert calls == 1
    sent = next(
        row
        for row in request_budget.request_records(path=path)
        if row["sent_at"] is not None
    )
    assert sent["budget_precision"] == "invocation_only"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "enabled,precision",
    [
        (False, "exact_network"),
        (True, "invocation_only"),
    ],
)
async def test_offline_test_continues_rejecting_opaque_sdks(
    monkeypatch, tmp_path, enabled: bool, precision: str
):
    _install_budget(
        monkeypatch,
        tmp_path,
        mode="offline_test",
        enabled=enabled,
        llm_max_calls=10,
        precision=precision,
    )
    called = 0

    async def opaque_call():
        nonlocal called
        called += 1
        return "nope"

    with pytest.raises(request_budget.ModelBudgetExceeded) as err:
        await request_budget.governed_external_call(
            opaque_call,
            provider_id="subagent:codex",
            model_id="codex",
            service_type="llm",
            source="subagent-runtime",
        )
    assert err.value.reason == "offline_external_model_blocked"
    assert called == 0


@pytest.mark.asyncio
async def test_budget_rejection_never_spawns_external_processes_or_vendor_sdks(
    monkeypatch, tmp_path
):
    from deeptutor.services.llm.provider_core import (
        claude_code_provider as ccp,
        codebuddy_provider as cbp,
    )

    spawned = 0

    def _forbidden(*_args, **_kwargs):
        nonlocal spawned
        spawned += 1
        raise AssertionError("External process or SDK must never start on rejection")

    monkeypatch.setattr(ccp, "_load_sdk", _forbidden)
    monkeypatch.setattr(cbp, "_load_sdk", _forbidden)

    backend = get_backend("codex")
    assert backend is not None

    # Exact-network rejection
    _install_budget(
        monkeypatch,
        tmp_path,
        mode="normal",
        enabled=True,
        llm_max_calls=5,
        global_max_calls=10,
    )
    claude_provider = ClaudeCodeProvider(default_model="claude-code/default")
    codebuddy_provider = CodeBuddyProvider(default_model="codebuddy/hy3")
    with pytest.raises(request_budget.ModelBudgetCapabilityError):
        await claude_provider.chat(messages=[{"role": "user", "content": "hi"}])
    with pytest.raises(request_budget.ModelBudgetCapabilityError):
        await codebuddy_provider.chat(messages=[{"role": "user", "content": "hi"}])
    with pytest.raises(request_budget.ModelBudgetCapabilityError):
        await backend.consult("prompt", config=types.SimpleNamespace(model="codex"))
    assert spawned == 0

    # Invocation-only with zero remaining budget also blocks before spawning.
    _install_budget(
        monkeypatch,
        tmp_path,
        mode="normal",
        enabled=True,
        llm_max_calls=0,
        global_max_calls=10,
        precision="invocation_only",
    )
    with pytest.raises(request_budget.ModelBudgetExceeded):
        await claude_provider.chat(messages=[{"role": "user", "content": "hi"}])
    with pytest.raises(request_budget.ModelBudgetExceeded):
        await codebuddy_provider.chat(messages=[{"role": "user", "content": "hi"}])
    with pytest.raises(request_budget.ModelBudgetExceeded):
        await backend.consult("prompt", config=types.SimpleNamespace(model="codex"))
    assert spawned == 0


@pytest.mark.asyncio
async def test_legacy_model_budget_config_and_settings_api_precision(
    monkeypatch, tmp_path
):
    from pydantic import ValidationError

    from deeptutor.api.routers import settings as settings_router
    from deeptutor.services.config.runtime_settings import RuntimeSettingsService

    settings_dir = tmp_path / "settings"
    settings_dir.mkdir()
    # Legacy JSON without `precision` must default to strict `exact_network`.
    (settings_dir / "model_budget.json").write_text(
        json.dumps({"version": 1, "enabled": True, "llm_max_calls": 3}),
        encoding="utf-8",
    )
    service = RuntimeSettingsService(settings_dir, process_env={})
    loaded = service.load_model_budget()
    assert loaded["precision"] == "exact_network"

    env_service = RuntimeSettingsService(
        settings_dir,
        process_env={"DEEPTUTOR_MODEL_BUDGET_PRECISION": "invocation_only"},
    )
    assert env_service.load_model_budget()["precision"] == "invocation_only"

    for bad in ("best_effort", "exact", True, 1):
        with pytest.raises(ValueError):
            service.save_model_budget({"enabled": True, "precision": bad})

    with pytest.raises(ValidationError):
        settings_router.ModelBudgetSettingsUpdate(enabled=True, precision="best_effort")  # type: ignore[arg-type]

    saved: dict[str, Any] = {}

    class _FakeService:
        def save_model_budget(self, values):
            saved.clear()
            saved.update(values)
            return values

    monkeypatch.setattr(settings_router, "_require_settings_admin", lambda: None)
    monkeypatch.setattr(
        settings_router, "get_runtime_settings_service", lambda: _FakeService()
    )
    monkeypatch.setattr(settings_router, "_model_budget_payload", lambda: {})

    await settings_router.update_model_budget_settings(
        settings_router.ModelBudgetSettingsUpdate(enabled=True, llm_max_calls=2)
    )
    assert saved["precision"] == "exact_network"

    await settings_router.update_model_budget_settings(
        settings_router.ModelBudgetSettingsUpdate(
            enabled=True, llm_max_calls=2, precision="invocation_only"
        )
    )
    assert saved["precision"] == "invocation_only"


# ---------------------------------------------------------------------------
# Task 2 — Metadata requests obey offline / live network isolation policy
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize("method", ["GET", "HEAD"])
async def test_offline_test_rejects_external_metadata_before_transport(
    monkeypatch, tmp_path, method: str
):
    _install_budget(
        monkeypatch,
        tmp_path,
        mode="offline_test",
        enabled=False,
        global_max_calls=None,
    )
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(200, json={"data": []})

    client = request_budget.governed_async_client(
        mounts={"all://external.invalid": httpx.MockTransport(handler)}
    )
    try:
        with pytest.raises(request_budget.ModelBudgetExceeded) as blocked:
            await client.request(method, "https://external.invalid/v1/models")
        assert blocked.value.reason == "offline_external_model_blocked"
    finally:
        await client.aclose()
    assert calls == 0

    # Model catalog fetch helper must also reject external targets in OFFLINE_TEST.
    with pytest.raises(request_budget.ModelBudgetExceeded) as fetch_blocked:
        await factory.fetch_models("openai", "https://external.invalid/v1")
    assert fetch_blocked.value.reason == "offline_external_model_blocked"


@pytest.mark.asyncio
async def test_offline_test_allows_local_get_and_head_models(monkeypatch, tmp_path):
    _install_budget(
        monkeypatch,
        tmp_path,
        mode="offline_test",
        enabled=True,
        llm_max_calls=1,
        global_max_calls=10,
    )
    with _local_model_and_metadata_server() as (base_url, received):
        client = request_budget.governed_async_client()
        try:
            get_resp = await client.get(f"{base_url}/v1/models")
            head_resp = await client.head(f"{base_url}/v1/models")
            assert get_resp.status_code == 200
            assert head_resp.status_code == 200
        finally:
            await client.aclose()
    assert received == [("GET", "/v1/models"), ("HEAD", "/v1/models")]


@pytest.mark.asyncio
async def test_offline_test_blocks_non_local_proxy_for_loopback_requests(
    monkeypatch, tmp_path
):
    _install_budget(
        monkeypatch,
        tmp_path,
        mode="offline_test",
        enabled=True,
        llm_max_calls=2,
        global_max_calls=10,
    )
    monkeypatch.setenv("HTTP_PROXY", "http://proxy.external.invalid:8080")
    monkeypatch.setenv("http_proxy", "http://proxy.external.invalid:8080")
    monkeypatch.setenv("HTTPS_PROXY", "http://proxy.external.invalid:8080")
    monkeypatch.setenv("NO_PROXY", "")
    monkeypatch.setenv("no_proxy", "")

    # 1) Default offline client isolates local transport (trust_env=False) so
    # ambient proxy env vars cannot hijack loopback requests.
    with _local_model_and_metadata_server() as (base_url, received):
        client = request_budget.governed_async_client()
        try:
            assert (await client.get(f"{base_url}/v1/models")).status_code == 200
            with request_budget.model_call_scope(
                provider_id="openai", model_id="local", service_type="llm"
            ):
                assert (
                    await client.post(f"{base_url}/v1/chat/completions", json={})
                ).status_code == 200
        finally:
            await client.aclose()
    assert received == [("GET", "/v1/models"), ("POST", "/v1/chat/completions")]

    # 2) Explicit non-local proxy, trust_env=True with external env proxy, or
    # mounted non-local proxy transport must all be rejected before sending.
    for client in (
        request_budget.governed_async_client(
            proxy="http://proxy.external.invalid:8080"
        ),
        request_budget.governed_async_client(trust_env=True),
        request_budget.governed_async_client(
            mounts={
                "all://": httpx.AsyncHTTPTransport(
                    proxy="http://proxy.external.invalid:8080"
                )
            }
        ),
    ):
        try:
            with pytest.raises(request_budget.ModelBudgetExceeded) as get_blocked:
                await client.get("http://127.0.0.1:9/v1/models")
            assert get_blocked.value.reason == "offline_external_proxy_blocked"

            with request_budget.model_call_scope(
                provider_id="openai", model_id="local", service_type="llm"
            ):
                with pytest.raises(request_budget.ModelBudgetExceeded) as post_blocked:
                    await client.post("http://127.0.0.1:9/v1/chat/completions", json={})
                assert post_blocked.value.reason == "offline_external_proxy_blocked"
        finally:
            await client.aclose()


@pytest.mark.asyncio
async def test_normal_mode_catalog_query_and_zero_budget_and_non_consumption(
    monkeypatch, tmp_path
):
    # NORMAL mode catalog query stays compatible (even with budget=0) and keeps trust_env.
    _install_budget(
        monkeypatch,
        tmp_path,
        mode="normal",
        enabled=True,
        llm_max_calls=0,
        global_max_calls=0,
    )
    calls: list[tuple[str, str]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append((request.method, request.url.path))
        if request.url.path.endswith("/models"):
            return httpx.Response(200, json={"data": [{"id": "qwen-plus"}]})
        return httpx.Response(200, json=_chat_payload())

    client = request_budget.governed_async_client(
        mounts={"all://model.test": httpx.MockTransport(handler)}
    )
    try:
        assert client._trust_env is True
        assert (await client.get("https://model.test/v1/models")).status_code == 200
        assert (await client.head("https://model.test/v1/models")).status_code == 200
        with request_budget.model_call_scope(
            provider_id="openai", model_id="qwen-plus", service_type="llm"
        ):
            with pytest.raises(request_budget.ModelBudgetExceeded):
                await client.post("https://model.test/v1/chat/completions", json={})
    finally:
        await client.aclose()
    assert calls == [("GET", "/v1/models"), ("HEAD", "/v1/models")]

    # OFFLINE_TEST: legitimate local metadata probe consumes 0 LLM inference budget,
    # and works even when budget=0.
    _install_budget(
        monkeypatch,
        tmp_path,
        mode="offline_test",
        enabled=True,
        llm_max_calls=1,
        global_max_calls=1,
    )
    local_calls: list[tuple[str, str]] = []

    def local_handler(request: httpx.Request) -> httpx.Response:
        local_calls.append((request.method, request.url.path))
        if request.url.path.endswith("/models"):
            return httpx.Response(200, json={"data": [{"id": "local-model"}]})
        return httpx.Response(200, json=_chat_payload())

    client = request_budget.governed_async_client(
        mounts={"all://localhost": httpx.MockTransport(local_handler)}
    )
    try:
        assert (await client.get("http://localhost/v1/models")).status_code == 200
        assert request_budget.budget_status()["scopes"]["llm"]["used"] == 0
        with request_budget.model_call_scope(
            provider_id="openai", model_id="local-model", service_type="llm"
        ):
            assert (
                await client.post("http://localhost/v1/chat/completions", json={})
            ).status_code == 200
            assert request_budget.budget_status()["scopes"]["llm"]["used"] == 1
            assert (await client.get("http://localhost/v1/models")).status_code == 200
            assert request_budget.budget_status()["scopes"]["llm"]["used"] == 1
            with pytest.raises(request_budget.ModelBudgetExceeded):
                await client.post("http://localhost/v1/chat/completions", json={})
    finally:
        await client.aclose()
    assert local_calls == [
        ("GET", "/v1/models"),
        ("POST", "/v1/chat/completions"),
        ("GET", "/v1/models"),
    ]

    # Budget == 0 in OFFLINE_TEST: local GET /models succeeds, inference blocks.
    _install_budget(
        monkeypatch,
        tmp_path,
        mode="offline_test",
        enabled=True,
        llm_max_calls=0,
        global_max_calls=0,
    )
    zero_calls: list[tuple[str, str]] = []

    def zero_handler(request: httpx.Request) -> httpx.Response:
        zero_calls.append((request.method, request.url.path))
        return httpx.Response(200, json={"data": []})

    client = request_budget.governed_async_client(
        mounts={"all://localhost": httpx.MockTransport(zero_handler)}
    )
    try:
        assert (await client.get("http://localhost/v1/models")).status_code == 200
        with request_budget.model_call_scope(
            provider_id="openai", model_id="local-model", service_type="llm"
        ):
            with pytest.raises(request_budget.ModelBudgetExceeded):
                await client.post("http://localhost/v1/chat/completions", json={})
    finally:
        await client.aclose()
    assert zero_calls == [("GET", "/v1/models")]


@pytest.mark.asyncio
async def test_offline_redirect_to_external_target_rechecks_isolation(
    monkeypatch, tmp_path
):
    _install_budget(
        monkeypatch,
        tmp_path,
        mode="offline_test",
        enabled=True,
        llm_max_calls=5,
        global_max_calls=10,
    )
    external_calls = 0

    def local_redirect(request: httpx.Request) -> httpx.Response:
        if request.method == "GET":
            return httpx.Response(
                302, headers={"Location": "https://external.invalid/v1/models"}
            )
        return httpx.Response(
            307, headers={"Location": "https://external.invalid/v1/chat/completions"}
        )

    def external_handler(_request: httpx.Request) -> httpx.Response:
        nonlocal external_calls
        external_calls += 1
        return httpx.Response(200, json={"data": []})

    client = request_budget.governed_async_client(
        follow_redirects=True,
        mounts={
            "all://localhost": httpx.MockTransport(local_redirect),
            "all://external.invalid": httpx.MockTransport(external_handler),
        },
    )
    try:
        with pytest.raises(request_budget.ModelBudgetExceeded) as get_err:
            await client.get("http://localhost/v1/models")
        assert get_err.value.reason == "offline_external_model_blocked"

        with request_budget.model_call_scope(
            provider_id="openai", model_id="redirect-model", service_type="llm"
        ):
            with pytest.raises(request_budget.ModelBudgetExceeded) as post_err:
                await client.post("http://localhost/v1/chat/completions", json={})
            assert post_err.value.reason == "offline_external_model_blocked"
    finally:
        await client.aclose()
    assert external_calls == 0


@pytest.mark.asyncio
async def test_live_test_distinguishes_metadata_discovery_from_inference_budget(
    monkeypatch, tmp_path
):
    calls: list[tuple[str, str]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append((request.method, request.url.path))
        if request.url.path.endswith("/models"):
            return httpx.Response(200, json={"data": [{"id": "live-model"}]})
        return httpx.Response(200, json=_chat_payload())

    # 1) Unauthorized LIVE_TEST refuses BOTH metadata discovery and inference.
    _install_budget(
        monkeypatch,
        tmp_path,
        mode="live_test",
        live_authorized=False,
        enabled=False,
        live_max_calls=1,
    )
    client = request_budget.governed_async_client(
        mounts={"all://model.test": httpx.MockTransport(handler)}
    )
    try:
        with pytest.raises(request_budget.ModelBudgetExceeded) as unauth_meta:
            await client.get("https://model.test/v1/models")
        assert unauth_meta.value.reason == "live_test_not_authorized"
    finally:
        await client.aclose()
    assert calls == []

    # 2) Authorized LIVE_TEST without finite live_max_calls refuses metadata too.
    _install_budget(
        monkeypatch,
        tmp_path,
        mode="live_test",
        live_authorized=True,
        enabled=False,
        live_max_calls=None,
    )
    client = request_budget.governed_async_client(
        mounts={"all://model.test": httpx.MockTransport(handler)}
    )
    try:
        with pytest.raises(request_budget.ModelBudgetExceeded) as no_cap:
            await client.get("https://model.test/v1/models")
        assert no_cap.value.reason == "live_test_budget_required"
    finally:
        await client.aclose()
    assert calls == []

    # 3) Authorized LIVE_TEST with live_max_calls=0: metadata allowed, inference blocked.
    _install_budget(
        monkeypatch,
        tmp_path,
        mode="live_test",
        live_authorized=True,
        enabled=False,
        live_max_calls=0,
    )
    client = request_budget.governed_async_client(
        mounts={"all://model.test": httpx.MockTransport(handler)}
    )
    try:
        assert (await client.get("https://model.test/v1/models")).status_code == 200
        with pytest.raises(request_budget.ModelBudgetContextMissing):
            await client.post("https://model.test/v1/chat/completions", json={})
        with request_budget.model_call_scope(
            provider_id="openai", model_id="live-model", service_type="llm"
        ):
            with pytest.raises(request_budget.ModelBudgetExceeded) as zero_inf:
                await client.post("https://model.test/v1/chat/completions", json={})
            assert zero_inf.value.reason == "live_budget_exhausted"
    finally:
        await client.aclose()
    assert calls == [("GET", "/v1/models")]

    # 4) Authorized LIVE_TEST with live_max_calls=1: metadata does not consume the 1 slot.
    calls.clear()
    _install_budget(
        monkeypatch,
        tmp_path,
        mode="live_test",
        live_authorized=True,
        enabled=False,
        live_max_calls=1,
    )
    client = request_budget.governed_async_client(
        mounts={"all://model.test": httpx.MockTransport(handler)}
    )
    try:
        assert (await client.get("https://model.test/v1/models")).status_code == 200
        assert request_budget.budget_status()["scopes"]["live"]["used"] == 0
        with request_budget.model_call_scope(
            provider_id="openai", model_id="live-model", service_type="llm"
        ):
            assert (
                await client.post("https://model.test/v1/chat/completions", json={})
            ).status_code == 200
            assert request_budget.budget_status()["scopes"]["live"]["used"] == 1
            with pytest.raises(request_budget.ModelBudgetExceeded) as second_inf:
                await client.post("https://model.test/v1/chat/completions", json={})
            assert second_inf.value.reason == "live_budget_exhausted"
    finally:
        await client.aclose()
    assert calls == [("GET", "/v1/models"), ("POST", "/v1/chat/completions")]


# ---------------------------------------------------------------------------
# Task 3 — Runtime mode illegal value validation
# ---------------------------------------------------------------------------


def test_runtime_mode_defaults_aliases_and_legacy_env(monkeypatch):
    monkeypatch.delenv("DEEPTUTOR_MODEL_RUNTIME_MODE", raising=False)
    monkeypatch.delenv("DEEPTUTOR_MODEL_BUDGET_TEST_MODE", raising=False)
    assert request_budget.model_runtime_mode() is request_budget.ModelRuntimeMode.NORMAL

    expected_aliases = {
        "normal": request_budget.ModelRuntimeMode.NORMAL,
        "prod": request_budget.ModelRuntimeMode.NORMAL,
        "production": request_budget.ModelRuntimeMode.NORMAL,
        "offline": request_budget.ModelRuntimeMode.OFFLINE_TEST,
        "offline_test": request_budget.ModelRuntimeMode.OFFLINE_TEST,
        "test": request_budget.ModelRuntimeMode.OFFLINE_TEST,
        "live": request_budget.ModelRuntimeMode.LIVE_TEST,
        "live_test": request_budget.ModelRuntimeMode.LIVE_TEST,
        "  OFFLINE_TEST  ": request_budget.ModelRuntimeMode.OFFLINE_TEST,
    }
    for raw, expected in expected_aliases.items():
        monkeypatch.setenv("DEEPTUTOR_MODEL_RUNTIME_MODE", raw)
        assert request_budget.model_runtime_mode() is expected

    monkeypatch.delenv("DEEPTUTOR_MODEL_RUNTIME_MODE", raising=False)
    for truthy in ("1", "true", "yes", "on"):
        monkeypatch.setenv("DEEPTUTOR_MODEL_BUDGET_TEST_MODE", truthy)
        assert (
            request_budget.model_runtime_mode()
            is request_budget.ModelRuntimeMode.OFFLINE_TEST
        )
    for falsy in ("0", "false", "no", "off", ""):
        monkeypatch.setenv("DEEPTUTOR_MODEL_BUDGET_TEST_MODE", falsy)
        assert (
            request_budget.model_runtime_mode()
            is request_budget.ModelRuntimeMode.NORMAL
        )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "bad_mode",
    ["offline_tset", "offline-test", "live-test", "staging", "invalid"],
)
async def test_invalid_runtime_mode_fails_closed_everywhere(
    monkeypatch, tmp_path, bad_mode: str
):
    _install_budget(monkeypatch, tmp_path, mode="normal", enabled=False)
    calls = 0

    def handler(_request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(200, json={"data": []})

    # Build a client while mode is valid, then corrupt the env var before send.
    existing_client = request_budget.governed_async_client(
        mounts={"all://external.invalid": httpx.MockTransport(handler)}
    )
    monkeypatch.setenv("DEEPTUTOR_MODEL_RUNTIME_MODE", bad_mode)
    try:
        with pytest.raises(request_budget.ModelRuntimeModeError) as mode_err:
            request_budget.model_runtime_mode()
        assert isinstance(mode_err.value, LLMConfigError)
        assert mode_err.value.retryable is False
        assert mode_err.value.error_code == "model_runtime_mode_invalid"

        with pytest.raises(request_budget.ModelRuntimeModeError):
            request_budget.governed_async_client()

        with pytest.raises(request_budget.ModelRuntimeModeError):
            await existing_client.get("https://external.invalid/v1/models")

        with pytest.raises(request_budget.ModelRuntimeModeError):
            await existing_client.post(
                "https://external.invalid/v1/chat/completions", json={}
            )

        with pytest.raises(request_budget.ModelRuntimeModeError):
            request_budget.reserve_request()

        async def _never():
            nonlocal calls
            calls += 1
            return "nope"

        with pytest.raises(request_budget.ModelRuntimeModeError):
            await request_budget.governed_external_call(
                _never,
                provider_id="anthropic",
                model_id="claude",
                service_type="llm",
                source="test",
            )
    finally:
        await existing_client.aclose()
    assert calls == 0


def test_invalid_legacy_test_mode_env_fails_closed(monkeypatch):
    monkeypatch.delenv("DEEPTUTOR_MODEL_RUNTIME_MODE", raising=False)
    for bad in ("offline_typo", "maybe", "2"):
        monkeypatch.setenv("DEEPTUTOR_MODEL_BUDGET_TEST_MODE", bad)
        with pytest.raises(request_budget.ModelRuntimeModeError) as err:
            request_budget.model_runtime_mode()
        assert err.value.variable == "DEEPTUTOR_MODEL_BUDGET_TEST_MODE"
        assert err.value.retryable is False
