"""Tests for Phase 02.2 Settings API endpoints & backward compatibility."""

from __future__ import annotations

from copy import deepcopy
from pathlib import Path
from typing import Any

import pytest

from deeptutor.api.routers import settings as settings_router
from deeptutor.services.config.model_catalog import ModelCatalogService, _default_catalog


@pytest.mark.asyncio
async def test_phase02_2_settings_endpoints_and_secret_redaction(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("DEEPTUTOR_HOME", str(tmp_path))
    monkeypatch.setattr(settings_router, "_require_settings_admin", lambda: None)

    catalog: dict[str, Any] = deepcopy(_default_catalog())
    catalog["services"]["llm"]["profiles"] = [
        {
            "id": "p-dash",
            "name": "Bailian",
            "binding": "dashscope",
            "base_url": "https://dashscope.aliyuncs.com/compatible-mode/v1",
            "api_key": "sk-real-secret-must-never-leak",
            "models": [
                {
                    "id": "qp",
                    "name": "Qwen Plus Display",
                    "model": "qwen-plus",
                    "context_window": "131072",
                }
            ],
        },
        {
            "id": "p-custom",
            "name": "Campus Gateway",
            "binding": "custom",
            "base_url": "http://127.0.0.1:8000/v1",
            "api_key": "sk-custom-secret",
            "models": [
                {"id": "cm1", "name": "Campus LLM", "model": "campus-unverified-7b"},
            ],
        },
    ]
    catalog["services"]["embedding"]["profiles"] = [
        {
            "id": "p-emb",
            "name": "DashScope Emb",
            "binding": "dashscope",
            "base_url": "https://dashscope.aliyuncs.com/api/v1/services/embeddings/text-embedding/text-embedding",
            "api_key": "sk-emb-secret",
            "models": [
                {"id": "emb1", "name": "Embedding v3", "model": "text-embedding-v3", "dimension": "1024"}
            ],
        }
    ]
    svc = ModelCatalogService(tmp_path / "model_catalog.json")
    svc.save(catalog)
    monkeypatch.setattr(settings_router, "get_model_catalog_service", lambda: svc)

    # 1. Existing /model-capabilities endpoint remains intact
    legacy = await settings_router.resolve_model_capabilities(
        settings_router.ModelCapabilitiesQuery(binding="ollama", model="llama3")
    )
    assert legacy == {
        "binding": "ollama",
        "model": "llama3",
        "defaults": {"tools": False, "vision": False, "json_output": True},
    }

    # 2. Structured capability profile endpoint returns domestic info, tri-state, no raw key
    qwen_res = await settings_router.resolve_model_capability_profile(
        settings_router.ModelCapabilityProfileQuery(
            binding="dashscope",
            model="qwen-plus",
            profile_id="p-dash",
            service_type="llm",
        )
    )
    assert "sk-real-secret-must-never-leak" not in str(qwen_res)
    assert qwen_res["credentials_configured"] is True
    assert qwen_res["domestic_provider"]["domestic_cn"] is True
    assert qwen_res["budget_precision"] == "exact_network"
    assert qwen_res["profile"]["capabilities"]["tool_calling"]["state"] == "supported"
    assert qwen_res["profile"]["capabilities"]["image_input"]["state"] == "unsupported"
    assert qwen_res["profile"]["capabilities"]["audio_input"]["state"] == "unknown"

    # Unverified custom model keeps unknown capabilities & null prices/limits
    custom_res = await settings_router.resolve_model_capability_profile(
        settings_router.ModelCapabilityProfileQuery(
            binding="custom",
            model="campus-unverified-7b",
            profile_id="p-custom",
            service_type="llm",
        )
    )
    assert custom_res["profile"]["capabilities"]["tool_calling"]["state"] == "unknown"
    assert custom_res["profile"]["cost_availability"]["input_price"] is None
    assert custom_res["profile"]["limits"]["context_window"] is None

    # 3. Deterministic candidate filter endpoint
    cand_res = await settings_router.query_model_candidates(
        settings_router.ModelCandidatesQuery(
            service_type="llm",
            tool_calling=True,
            require_exact_network_budget=True,
        )
    )
    assert cand_res["counts"] == {"eligible": 1, "ineligible": 0, "unknown": 1}
    assert cand_res["eligible"][0]["vendor_model_id"] == "qwen-plus"
    assert cand_res["unknown"][0]["vendor_model_id"] == "campus-unverified-7b"

    # 4. Catalog refresh endpoint honors OFFLINE_TEST isolation & returns sanitized output
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    import json
    import threading
    from fastapi import HTTPException
    from deeptutor.services.config.settings_draft import SettingsDraftService

    draft_svc = SettingsDraftService(tmp_path / "settings_draft.json")
    monkeypatch.setattr(settings_router, "get_settings_draft_service", lambda: draft_svc)
    monkeypatch.setenv("DEEPTUTOR_MODEL_RUNTIME_MODE", "offline_test")

    class _Handler(BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802
            body = json.dumps({"data": [{"id": "campus-fresh-v2"}]}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, format: str, *args: object) -> None:  # noqa: A002
            return None

    server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        local_refresh = await settings_router.refresh_provider_catalog_endpoint(
            settings_router.CatalogRefreshPayload(
                binding="custom",
                base_url=f"http://127.0.0.1:{server.server_port}/v1",
                api_key="***",
                profile_id="p-custom",
                service="llm",
            )
        )
        assert local_refresh["refresh_status"] == "connected"
        assert any(m["model_id"] == "campus-fresh-v2" for m in local_refresh["models"])
        assert "sk-custom-secret" not in str(local_refresh)
    finally:
        server.shutdown()
        server.server_close()

    with pytest.raises(HTTPException) as blocked_exc:
        await settings_router.refresh_provider_catalog_endpoint(
            settings_router.CatalogRefreshPayload(
                binding="custom",
                base_url="https://evil.example/v1",
                api_key="***",
                profile_id="p-custom",
                service="llm",
            )
        )
    assert blocked_exc.value.status_code == 403
