"""Phase 02.2-R1 Task 2 closed-loop tests: required-capability preflight across ALL production chains."""

from __future__ import annotations

from contextlib import contextmanager
from copy import deepcopy
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import threading
from pathlib import Path
from typing import Any

import pytest

from deeptutor.services.config.model_catalog import ModelCatalogService, _default_catalog
from deeptutor.services.llm import factory, request_budget
from deeptutor.services.llm.config import LLMConfig
from deeptutor.services.llm.exceptions import LLMConfigError
from deeptutor.services.llm.failover import REGISTRY
from deeptutor.services.llm.parameter_adapter import (
    UnsupportedModelCapabilityError,
    adapt_chat_request_parameters,
    validate_required_capabilities,
)
from deeptutor.services.llm.provider_core.openai_compat_provider import OpenAICompatProvider
from deeptutor.services.provider_registry import find_by_name


@contextmanager
def _mock_llm_server(handler_fn):
    captured: list[dict[str, Any]] = []
    lock = threading.Lock()

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):  # noqa: N802
            length = int(self.headers.get("content-length") or 0)
            body = json.loads(self.rfile.read(length) or b"{}")
            entry = {"path": self.path, "body": body}
            with lock:
                captured.append(entry)
                idx = len(captured)
            status, headers, payload = handler_fn(entry, idx)
            self.send_response(status)
            for k, v in headers.items():
                self.send_header(k, v)
            if not isinstance(payload, list):
                self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            if isinstance(payload, list):
                for chunk in payload:
                    self.wfile.write(chunk)
                    self.wfile.flush()
            else:
                self.wfile.write(payload)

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


def _setup_budget(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    db_path = tmp_path / "r1-preflight.sqlite3"
    cfg = request_budget.BudgetConfig(enabled=True, llm_max_calls=20, global_max_calls=50)
    monkeypatch.setenv("DEEPTUTOR_HOME", str(tmp_path))
    monkeypatch.setenv("DEEPTUTOR_MODEL_RUNTIME_MODE", "offline_test")
    monkeypatch.setenv("DEEPTUTOR_MODEL_TEST_RUN_ID", "r1-preflight")
    monkeypatch.setattr(request_budget, "budget_path", lambda: db_path)
    monkeypatch.setattr(request_budget, "load_budget_config", lambda: cfg)


@pytest.mark.asyncio
async def test_preflight_blocks_chat_stream_and_responses_api_before_send(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _setup_budget(monkeypatch, tmp_path)

    def handle(_entry, _idx):
        return (
            200,
            {"Content-Type": "application/json"},
            json.dumps(
                {
                    "id": "resp-ok",
                    "model": "qwen-plus",
                    "output": [
                        {
                            "type": "message",
                            "content": [{"type": "output_text", "text": "ok"}],
                        }
                    ],
                }
            ).encode(),
        )

    with _mock_llm_server(handle) as (url, captured):
        # 1. Chat Completions + Chat Stream blocked for qwen-plus image_input (UNSUPPORTED)
        chat_provider = OpenAICompatProvider(
            api_key="sk-test",
            api_base=f"{url}/v1",
            default_model="qwen-plus",
            spec=find_by_name("dashscope"),
            wire_api="chat",
        )
        img_msgs = [
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": "Read this slide"},
                    {"type": "image_url", "image_url": {"url": "data:image/png;base64,AAAA"}},
                ],
            }
        ]
        try:
            with pytest.raises(UnsupportedModelCapabilityError) as e_chat:
                await chat_provider.chat_with_retry(
                    messages=img_msgs,
                    strict_capability_preflight=True,
                )
            assert "image_input" in e_chat.value.missing_capabilities

            with pytest.raises(UnsupportedModelCapabilityError) as e_stream:
                await chat_provider.chat_stream_with_retry(
                    messages=img_msgs,
                    strict_capability_preflight=True,
                )
            assert "image_input" in e_stream.value.missing_capabilities

            # 2. Responses API + Responses Stream MUST block BEFORE network send!
            resp_provider = OpenAICompatProvider(
                api_key="sk-test",
                api_base=f"{url}/v1",
                default_model="qwen-plus",
                spec=find_by_name("dashscope"),
                wire_api="responses",
            )
            try:
                with pytest.raises(UnsupportedModelCapabilityError):
                    await resp_provider.chat_with_retry(
                        messages=img_msgs,
                        required_capabilities=["image_input"],
                    )
                with pytest.raises(UnsupportedModelCapabilityError):
                    await resp_provider.chat_stream_with_retry(
                        messages=img_msgs,
                        required_capabilities=["image_input"],
                    )
                # require_verified_capabilities=True MUST reject UNKNOWN capability before send
                with pytest.raises(UnsupportedModelCapabilityError) as e_unk:
                    await resp_provider.chat_with_retry(
                        messages=[{"role": "user", "content": "hi"}],
                        required_capabilities=["audio_input"],
                        require_verified_capabilities=True,
                    )
                assert "audio_input" in e_unk.value.missing_capabilities

                # Zero HTTP requests should have reached the server so far!
                assert len(captured) == 0

                # Valid Responses call MUST NOT leak control kwargs into wire body
                ok_resp = await resp_provider.chat_with_retry(
                    messages=[{"role": "user", "content": "hi"}],
                    required_capabilities=["tool_calling"],
                    strict_capability_preflight=True,
                    require_verified_capabilities=True,
                )
                assert ok_resp.content == "ok"
                assert len(captured) == 1
                wire_body = captured[0]["body"]
                for secret_ctrl in (
                    "required_capabilities",
                    "strict_capability_preflight",
                    "require_verified_capabilities",
                ):
                    assert secret_ctrl not in wire_body
            finally:
                await resp_provider.aclose()
        finally:
            await chat_provider.aclose()


@pytest.mark.asyncio
async def test_preflight_preserved_across_responses_fallback_and_compat_retries(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _setup_budget(monkeypatch, tmp_path)

    def handle(entry, _idx):
        body = entry["body"]
        if entry["path"].endswith("/responses"):
            return (
                404,
                {"Content-Type": "application/json"},
                json.dumps({"error": {"message": "responses endpoint unsupported"}}).encode(),
            )
        # Trigger forced tool_choice retry on named function, then succeed on "required"
        if isinstance(body.get("tool_choice"), dict):
            return (
                400,
                {"Content-Type": "application/json"},
                json.dumps({"error": {"message": "forced tool_choice unsupported"}}).encode(),
            )
        payload = json.dumps(
            {
                "id": "c1",
                "object": "chat.completion",
                "model": body["model"],
                "choices": [
                    {
                        "index": 0,
                        "message": {"role": "assistant", "content": "fallback-ok"},
                        "finish_reason": "stop",
                    }
                ],
            }
        ).encode()
        return 200, {"Content-Type": "application/json"}, payload

    with _mock_llm_server(handle) as (url, captured):
        # Allow responses API for a model supporting tool_calling, falling back to Chat + retry
        provider = OpenAICompatProvider(
            api_key="sk-test",
            api_base=f"{url}/v1",
            default_model="qwen-plus",
            spec=find_by_name("dashscope"),
            wire_api="auto",
        )
        # Force _should_use_responses_api True on first attempt
        calls_to_should = {"n": 0}
        orig_should = provider._should_use_responses_api

        def _force_responses(*args, **kwargs):
            calls_to_should["n"] += 1
            if calls_to_should["n"] <= 1:
                return True
            return orig_should(*args, **kwargs)

        monkeypatch.setattr(provider, "_should_use_responses_api", _force_responses)
        try:
            res = await provider.chat_with_retry(
                messages=[{"role": "user", "content": "Call tool"}],
                tools=[{"type": "function", "function": {"name": "search", "parameters": {}}}],
                tool_choice={"type": "function", "function": {"name": "search"}},
                required_capabilities=["tool_calling", "structured_json_output"],
                strict_capability_preflight=True,
                require_verified_capabilities=True,
                response_format={"type": "json_object"},
                retry_delays=(),
            )
            assert res.content == "fallback-ok"
            # Both Responses attempt, Chat forced-tool refusal, and Chat retry ran with zero leaked controls
            assert len(captured) >= 3
            for item in captured:
                assert "required_capabilities" not in item["body"]
                assert "strict_capability_preflight" not in item["body"]
                assert "require_verified_capabilities" not in item["body"]
            # response_format required by structured_json_output MUST NOT be dropped
            chat_bodies = [c["body"] for c in captured if not c["path"].endswith("/responses")]
            assert all(b.get("response_format") == {"type": "json_object"} for b in chat_bodies)
        finally:
            await provider.aclose()


@pytest.mark.real_llm_resolver
@pytest.mark.asyncio
async def test_factory_sanitize_preserves_required_json_and_fallback_target_preflight(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _setup_budget(monkeypatch, tmp_path)
    REGISTRY.reset()

    def handle(entry, _idx):
        if "/primary/" in entry["path"]:
            return (
                429,
                {"Content-Type": "application/json"},
                json.dumps({"error": {"message": "429 rate limit exceeded"}}).encode(),
            )
        return (
            200,
            {"Content-Type": "application/json"},
            json.dumps(
                {
                    "id": "fb-ok",
                    "object": "chat.completion",
                    "model": entry["body"].get("model"),
                    "choices": [
                        {"index": 0, "message": {"role": "assistant", "content": "fb"}, "finish_reason": "stop"}
                    ],
                }
            ).encode(),
        )

    with _mock_llm_server(handle) as (url, captured):
        catalog: dict[str, Any] = deepcopy(_default_catalog())
        catalog["services"]["llm"]["active_profile_id"] = "p-primary"
        catalog["services"]["llm"]["active_model_id"] = "m-primary"
        catalog["services"]["llm"]["fallbacks"] = [
            {"profile_id": "p-fallback", "model_id": "m-fallback"}
        ]
        catalog["services"]["llm"]["profiles"] = [
            {
                "id": "p-primary",
                "name": "Primary Dash",
                "binding": "dashscope",
                "base_url": f"{url}/primary/v1",
                "api_key": "sk-p",
                "models": [
                    {
                        "id": "m-primary",
                        "name": "qwen-plus",
                        "model": "qwen-plus",
                    }
                ],
            },
            {
                "id": "p-fallback",
                "name": "Fallback DeepSeek",
                "binding": "deepseek",
                "base_url": f"{url}/fallback/v1",
                "api_key": "sk-fb",
                "models": [
                    {
                        "id": "m-fallback",
                        "name": "deepseek-chat",
                        "model": "deepseek-chat",
                        # DeepSeek-chat does not support structured_json_output / image_input!
                    }
                ],
            },
        ]
        svc = ModelCatalogService(tmp_path / "model_catalog.json")
        svc.save(catalog)
        # Use our saved catalog cleanly and reset cached LLMConfig
        import deeptutor.services.config as cfg_pkg
        import deeptutor.services.config.model_catalog as mc_mod
        import deeptutor.services.config.provider_runtime as pr_mod
        import deeptutor.services.llm.config as llm_cfg_mod

        llm_cfg_mod.clear_llm_config_cache()
        monkeypatch.setattr(cfg_pkg, "get_model_catalog_service", lambda: svc)
        monkeypatch.setattr(mc_mod, "get_model_catalog_service", lambda: svc)
        monkeypatch.setattr(pr_mod, "get_model_catalog_service", lambda: svc)
        monkeypatch.setattr(llm_cfg_mod, "get_model_catalog_service", lambda: svc)

        # Verify _sanitize_call_kwargs does NOT drop response_format when structured_json_output is required
        sanitized_req = factory._sanitize_call_kwargs(
            binding="deepseek",
            model="deepseek-chat",
            kwargs={
                "response_format": {"type": "json_object"},
                "required_capabilities": ["structured_json_output"],
            },
        )
        assert sanitized_req["response_format"] == {"type": "json_object"}
        sanitized_opt = factory._sanitize_call_kwargs(
            binding="deepseek",
            model="deepseek-chat",
            kwargs={"response_format": {"type": "json_object"}},
        )
        assert "response_format" not in sanitized_opt

        # Primary (qwen-plus) supports structured_json_output -> hits /primary/ -> 503 -> switches to fallback.
        # Fallback (deepseek-chat) has structured_json_output=UNSUPPORTED -> MUST reject BEFORE hitting /fallback/!
        with pytest.raises(LLMConfigError):
            await factory.complete(
                "Return JSON",
                max_retries=1,
                retry_delay=0.0,
                exponential_backoff=False,
                response_format={"type": "json_object"},
                required_capabilities=["structured_json_output"],
                strict_capability_preflight=True,
            )

        assert any("/primary/" in item["path"] for item in captured)
        assert not any("/fallback/" in item["path"] for item in captured)


def test_normal_nonstrict_image_call_keeps_legacy_compatibility() -> None:
    # Non-strict call with allow_image_fallback semantics does NOT raise in adapt_chat_request_parameters
    adapted = adapt_chat_request_parameters(
        {
            "model": "qwen-plus",
            "messages": [
                {
                    "role": "user",
                    "content": [{"type": "image_url", "image_url": {"url": "data:image/png;base64,AA"}}],
                }
            ],
        },
        provider_id="dashscope",
        model_id="qwen-plus",
        enforce_implicit_modalities=False,
    )
    assert adapted.kwargs["model"] == "qwen-plus"
    # Direct validate helper confirms profile-scoped override
    prof, _, _ = validate_required_capabilities(
        provider_id="custom",
        model_id="my-relay",
        profile_id="prof-x",
        raw_model={"id": "rx", "model": "my-relay", "capabilities": {"tools": True}},
        required_capabilities=["tool_calling"],
        require_verified=True,
    )
    assert prof.identity.profile_id == "prof-x"
