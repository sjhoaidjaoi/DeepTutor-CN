"""Phase 02.4 Task 02.4.12 tests: ChainClient required-capability preflight closure over real local HTTP."""

from __future__ import annotations

from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import threading
from typing import Any

import pytest

from deeptutor.runtime.agentic.chain_client import ChainClient, build_chain_client
from deeptutor.runtime.agentic.client import LLMClientConfig
from deeptutor.services.llm import request_budget
from deeptutor.services.llm.config import LLMConfig
from deeptutor.services.llm.exceptions import LLMProviderTransportError
from deeptutor.services.llm.failover import REGISTRY, Candidate
from deeptutor.services.llm.parameter_adapter import UnsupportedModelCapabilityError
from deeptutor.services.llm.request_budget import ModelBudgetExceeded


@contextmanager
def _mock_openai_http_server(handler_fn):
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
            if isinstance(payload, list):
                self.end_headers()
                for chunk in payload:
                    self.wfile.write(chunk)
                    self.wfile.flush()
            else:
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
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


def _setup_budget(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, *, max_calls: int = 20) -> None:
    db_path = tmp_path / "chain-preflight-budget.sqlite3"
    cfg = request_budget.BudgetConfig(enabled=True, llm_max_calls=max_calls, global_max_calls=max_calls + 10)
    monkeypatch.setenv("DEEPTUTOR_HOME", str(tmp_path))
    monkeypatch.setenv("DEEPTUTOR_MODEL_RUNTIME_MODE", "offline_test")
    monkeypatch.setenv("DEEPTUTOR_MODEL_TEST_RUN_ID", "phase024-chain")
    monkeypatch.setattr(request_budget, "budget_path", lambda: db_path)
    monkeypatch.setattr(request_budget, "load_budget_config", lambda: cfg)
    REGISTRY.reset()


def _ok_chat_payload(model: str = "qwen3-vl-plus") -> bytes:
    return json.dumps(
        {
            "id": "chatcmpl-ok",
            "object": "chat.completion",
            "model": model,
            "choices": [
                {
                    "index": 0,
                    "message": {"role": "assistant", "content": "ok"},
                    "finish_reason": "stop",
                }
            ],
            "usage": {"prompt_tokens": 10, "completion_tokens": 2, "total_tokens": 12},
        }
    ).encode("utf-8")


def _ok_sse_chunks(model: str = "qwen3-vl-plus") -> list[bytes]:
    c1 = json.dumps(
        {
            "id": "chatcmpl-stream",
            "object": "chat.completion.chunk",
            "model": model,
            "choices": [{"index": 0, "delta": {"role": "assistant", "content": "hi"}, "finish_reason": None}],
        }
    )
    c2 = json.dumps(
        {
            "id": "chatcmpl-stream",
            "object": "chat.completion.chunk",
            "model": model,
            "choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}],
        }
    )
    return [f"data: {c1}\n\n".encode(), f"data: {c2}\n\n".encode(), b"data: [DONE]\n\n"]


@pytest.mark.asyncio
async def test_chain_client_capability_closure_cases_1_to_6(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Covers: supported pass, unsupported 0 sends, tool loop follow-up, streaming, fallback recheck, budget=0, and non-leakage."""
    _setup_budget(monkeypatch, tmp_path, max_calls=20)

    def handler(entry, idx):
        body = entry["body"]
        if body.get("stream"):
            return 200, {"Content-Type": "text/event-stream"}, _ok_sse_chunks(body.get("model", "qwen3-vl-plus"))
        return 200, {"Content-Type": "application/json"}, _ok_chat_payload(body.get("model", "qwen3-vl-plus"))

    with _mock_openai_http_server(handler) as (url, captured):
        # 1. Supported capability succeeds & strips internal keys
        tpl_ok = LLMClientConfig(
            binding="dashscope",
            model="qwen3-vl-plus",
            api_key="sk-test-local",
            base_url=f"{url}/v1",
            profile_id="p-vl",
            required_capabilities=("image_input", "tool_calling"),
            strict_capability_preflight=True,
        )
        c_ok = build_chain_client(tpl_ok, owner_id="u1")
        assert isinstance(c_ok, ChainClient)
        img_msgs = [
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": "describe"},
                    {"type": "image_url", "image_url": {"url": "data:image/png;base64,AAAA"}},
                ],
            }
        ]
        # Vision alone does not imply tool support. Reject this combination before any send.
        from dataclasses import replace

        vision_only = build_chain_client(replace(tpl_ok, model="qwen-vl-max"), owner_id="u1")
        with pytest.raises(UnsupportedModelCapabilityError) as exc_tools:
            await vision_only.chat.completions.create(model="qwen-vl-max", messages=img_msgs)
        assert "tool_calling" in exc_tools.value.missing_capabilities
        assert not captured
        await vision_only.close()

        resp = await c_ok.chat.completions.create(
            model="qwen3-vl-plus",
            messages=img_msgs,
            tools=[{"type": "function", "function": {"name": "search", "parameters": {"type": "object", "properties": {}}}}],
            amor_decision_id="amor-123",
            amor_routing_metadata={"internal": True},
        )
        assert resp.choices[0].message.content == "ok"
        assert len(captured) == 1
        sent_keys = set(captured[0]["body"].keys())
        assert "amor_decision_id" not in sent_keys
        assert "amor_routing_metadata" not in sent_keys
        assert "required_capabilities" not in sent_keys
        assert "strict_capability_preflight" not in sent_keys

        # 2. Tool-calling follow-up round retains constraint & rejects if a required capability is missing
        with pytest.raises(UnsupportedModelCapabilityError):
            await c_ok.chat.completions.create(
                model="qwen3-vl-plus",
                messages=img_msgs + [{"role": "assistant", "content": "calling"}, {"role": "tool", "tool_call_id": "1", "content": "done"}],
                required_capabilities=["audio_input"],
                require_verified_capabilities=True,
            )
        assert len(captured) == 1  # Still 1: 0 extra sends!

        # 3. Streaming supported works, streaming unsupported sends 0 requests
        stream = await c_ok.chat.completions.create(model="qwen3-vl-plus", messages=img_msgs, stream=True)
        chunks = [ch async for ch in stream]
        assert len(chunks) >= 1
        assert len(captured) == 2

        tpl_bad = LLMClientConfig(
            binding="dashscope",
            model="qwen-plus",  # vision=UNSUPPORTED
            api_key="sk-test-local",
            base_url=f"{url}/v1",
            profile_id="p-text",
            required_capabilities=("image_input",),
            strict_capability_preflight=True,
        )
        c_bad = build_chain_client(tpl_bad, owner_id="u1")
        with pytest.raises(UnsupportedModelCapabilityError):
            await c_bad.chat.completions.create(model="qwen-plus", messages=img_msgs, stream=True)
        assert len(captured) == 2  # 0 requests sent for unsupported streaming!

        # 4. Fallback re-checks target backup model BEFORE sending -> 0 sends to incapable backup!
        cand_primary = Candidate(
            "p-vl",
            "qwen3-vl-plus",
            LLMConfig(
                model="qwen3-vl-plus",
                api_key="sk-test-local",
                base_url=f"{url}/v1",
                binding="dashscope",
                provider_name="dashscope",
                profile_id="p-vl",
            ),
        )
        cand_backup_no_vision = Candidate(
            "p-text-backup",
            "qwen-plus",
            LLMConfig(
                model="qwen-plus",
                api_key="sk-test-local",
                base_url=f"{url}/v1",
                binding="dashscope",
                provider_name="dashscope",
                profile_id="p-text-backup",
            ),
        )
        chain_fb = build_chain_client(
            tpl_ok,
            owner_id="u1",
            candidates=[cand_primary, cand_backup_no_vision],
        )
        chain_fb.record_failure(LLMProviderTransportError("429 rate limit"))
        next_cand = chain_fb.advance()
        assert next_cand is not None and next_cand.model_id == "qwen-plus"
        with pytest.raises(UnsupportedModelCapabilityError) as exc_fb:
            await chain_fb.chat.completions.create(model="qwen3-vl-plus", messages=img_msgs)
        assert "image_input" in exc_fb.value.missing_capabilities
        assert len(captured) == 2  # Still 2! Incapable backup received 0 HTTP requests!
        await c_ok.close()
        await c_bad.close()
        await chain_fb.close()

    # 5. Budget exhausted rejects BEFORE sending
    _setup_budget(monkeypatch, tmp_path / "zero_budget", max_calls=0)
    with _mock_openai_http_server(handler) as (url, captured_zero):
        tpl_zero = LLMClientConfig(
            binding="dashscope",
            model="qwen-plus",
            api_key="sk-test-local",
            base_url=f"{url}/v1",
            profile_id="p-zero",
            required_capabilities=("tool_calling",),
            strict_capability_preflight=True,
        )
        c_zero = build_chain_client(tpl_zero, owner_id="u1")
        with pytest.raises(ModelBudgetExceeded):
            await c_zero.chat.completions.create(
                model="qwen-plus",
                messages=[{"role": "user", "content": "hi"}],
            )
        assert len(captured_zero) == 0
        await c_zero.close()


@pytest.mark.asyncio
async def test_chain_client_same_name_profile_isolation_and_nonstrict_compat(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Case 7: Same vendor_model_id across different profiles stays isolated; non-strict legacy works."""
    _setup_budget(monkeypatch, tmp_path, max_calls=20)

    def handler(entry, idx):
        return 200, {"Content-Type": "application/json"}, _ok_chat_payload(entry["body"].get("model", "custom-model"))

    with _mock_openai_http_server(handler) as (url, captured):
        img_msgs = [
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": "see"},
                    {"type": "image_url", "image_url": {"url": "data:image/png;base64,AAAA"}},
                ],
            }
        ]
        # Same model 'shared-model' on Profile A (vision=True) vs Profile B (vision=False)
        cand_a = Candidate(
            "prof-a",
            "shared-model",
            LLMConfig(
                model="shared-model",
                api_key="sk-test-local",
                base_url=f"{url}/v1",
                binding="custom",
                provider_name="custom",
                profile_id="prof-a",
                capabilities={"vision": True},
            ),
        )
        cand_b = Candidate(
            "prof-b",
            "shared-model",
            LLMConfig(
                model="shared-model",
                api_key="sk-test-local",
                base_url=f"{url}/v1",
                binding="custom",
                provider_name="custom",
                profile_id="prof-b",
                capabilities={"vision": False},
            ),
        )
        tpl = LLMClientConfig(
            binding="custom",
            model="shared-model",
            api_key="sk-test-local",
            base_url=f"{url}/v1",
            profile_id="prof-a",
            capabilities={"vision": True},
            required_capabilities=("image_input",),
            strict_capability_preflight=True,
        )
        client = build_chain_client(tpl, owner_id="u1", candidates=[cand_a, cand_b])
        await client.chat.completions.create(model="shared-model", messages=img_msgs)
        assert len(captured) == 1

        # Advance to prof-b with same vendor model name -> MUST be blocked because prof-b has vision=False
        client.record_failure(LLMProviderTransportError("503 unavailable"))
        assert client.advance() is not None
        with pytest.raises(UnsupportedModelCapabilityError):
            await client.chat.completions.create(model="shared-model", messages=img_msgs)
        assert len(captured) == 1

        # Non-strict manual call keeps legacy compatibility even on qwen-plus + image
        tpl_nonstrict = LLMClientConfig(
            binding="dashscope",
            model="qwen-plus",
            api_key="sk-test-local",
            base_url=f"{url}/v1",
            strict_capability_preflight=False,
        )
        legacy_client = build_chain_client(tpl_nonstrict, owner_id="u1")
        await legacy_client.chat.completions.create(model="qwen-plus", messages=img_msgs)
        assert len(captured) == 2
        await client.close()
        await legacy_client.close()
