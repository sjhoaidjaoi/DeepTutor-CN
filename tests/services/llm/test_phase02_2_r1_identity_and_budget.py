"""Phase 02.2-R1 Task 3 closed-loop tests: real model identity propagation, profile-scoped capability isolation, and honest budget precision."""

from __future__ import annotations

from contextlib import contextmanager
from copy import deepcopy
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import sqlite3
import threading
from pathlib import Path
from typing import Any

import pytest

from deeptutor.api.routers import settings as settings_router
from deeptutor.services.config.model_catalog import ModelCatalogService, _default_catalog
from deeptutor.services.config.provider_runtime import resolve_llm_runtime_config
from deeptutor.services.config.settings_draft import SettingsDraftService
from deeptutor.services.llm import capabilities as legacy_caps
from deeptutor.services.llm import factory, request_budget
from deeptutor.services.llm.candidate_filter import (
    TaskCapabilityRequirements,
    filter_model_candidates,
)
from deeptutor.services.llm.capability_registry import (
    CapabilityEvidence,
    CapabilityEvidenceType,
    CapabilitySupport,
    ModelCapabilityRegistry,
)
from deeptutor.services.llm.model_registry import provider_budget_precision
from deeptutor.services.llm.parameter_adapter import UnsupportedModelCapabilityError
from deeptutor.services.llm.provider_core.openai_compat_provider import OpenAICompatProvider
from deeptutor.services.llm.provider_factory import build_isolated_provider, get_runtime_provider
from deeptutor.services.llm.request_budget import ModelBudgetPrecision
from deeptutor.services.model_selection.runtime import llm_config_from_resolved, resolve_llm_config_for_selection


@contextmanager
def _mock_echo_server():
    captured: list[dict[str, Any]] = []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):  # noqa: N802
            length = int(self.headers.get("content-length") or 0)
            body = json.loads(self.rfile.read(length) or b"{}")
            captured.append({"path": self.path, "body": body})
            payload = json.dumps(
                {
                    "id": "id-1",
                    "object": "chat.completion",
                    "model": body.get("model"),
                    "choices": [
                        {
                            "index": 0,
                            "message": {"role": "assistant", "content": "ok"},
                            "finish_reason": "stop",
                        }
                    ],
                    "usage": {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15},
                }
            ).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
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


@pytest.mark.asyncio
async def test_real_model_identity_propagates_to_budget_and_usage_ledger_without_alias_bleed(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    db_path = tmp_path / "identity-usage.sqlite3"
    cfg = request_budget.BudgetConfig(enabled=True, llm_max_calls=20, global_max_calls=50)
    monkeypatch.setenv("DEEPTUTOR_HOME", str(tmp_path))
    monkeypatch.setenv("DEEPTUTOR_MODEL_RUNTIME_MODE", "offline_test")
    monkeypatch.setenv("DEEPTUTOR_MODEL_TEST_RUN_ID", "r1-id")
    monkeypatch.setattr(request_budget, "budget_path", lambda: db_path)
    monkeypatch.setattr(request_budget, "load_budget_config", lambda: cfg)

    import deeptutor.services.llm.usage_ledger as ledger_mod

    monkeypatch.setattr(ledger_mod, "ledger_path", lambda: db_path)

    with _mock_echo_server() as (url, captured):
        catalog: dict[str, Any] = deepcopy(_default_catalog())
        catalog["services"]["llm"]["active_profile_id"] = "prof-a"
        catalog["services"]["llm"]["active_model_id"] = "entry-a"
        catalog["services"]["llm"]["profiles"] = [
            {
                "id": "prof-a",
                "name": "Relay Alpha",
                "binding": "custom",
                "base_url": f"{url}/alpha/v1",
                "api_key": "sk-alpha",
                "models": [
                    {
                        "id": "entry-a",
                        "name": "My Display Alias Alpha",
                        "model": "qwen-plus",
                        "capabilities": {"vision": True, "tools": True},
                    }
                ],
            },
            {
                "id": "prof-b",
                "name": "Relay Beta",
                "binding": "custom",
                "base_url": f"{url}/beta/v1",
                "api_key": "sk-beta",
                "models": [
                    {
                        "id": "entry-b",
                        "name": "My Display Alias Beta",
                        "model": "qwen-plus",
                        "capabilities": {"vision": False, "tools": False},
                    }
                ],
            },
        ]
        svc = ModelCatalogService(tmp_path / "model_catalog.json")
        svc.save(catalog)
        import deeptutor.services.config as cfg_pkg
        import deeptutor.services.config.model_catalog as mc_mod
        import deeptutor.services.config.provider_runtime as pr_mod
        import deeptutor.services.llm.config as llm_cfg_mod

        llm_cfg_mod.clear_llm_config_cache()
        monkeypatch.setattr(cfg_pkg, "get_model_catalog_service", lambda: svc)
        monkeypatch.setattr(mc_mod, "get_model_catalog_service", lambda: svc)
        monkeypatch.setattr(pr_mod, "get_model_catalog_service", lambda: svc)
        monkeypatch.setattr(llm_cfg_mod, "get_model_catalog_service", lambda: svc)

        cfg_a = resolve_llm_config_for_selection({"profile_id": "prof-a", "model_id": "entry-a"})
        cfg_b = resolve_llm_config_for_selection({"profile_id": "prof-b", "model_id": "entry-b"})
        assert cfg_a.profile_id == "prof-a"
        assert cfg_a.catalog_entry_id == "entry-a"
        assert cfg_a.canonical_model_key == "llm:prof-a:entry-a"
        assert cfg_b.profile_id == "prof-b"
        assert cfg_b.catalog_entry_id == "entry-b"
        assert cfg_b.canonical_model_key == "llm:prof-b:entry-b"

        # Runtime provider pool MUST NOT share instances across prof-a and prof-b even for identical model="qwen-plus"
        prov_a = get_runtime_provider(cfg_a)
        prov_b = get_runtime_provider(cfg_b)
        assert prov_a is not prov_b

        # Call prof-a with image -> succeeds AND sends real vendor model_id ("qwen-plus"), NEVER display alias
        out_a = await factory.complete_with_config(
            cfg_a,
            "Explain diagram",
            messages=[
                {
                    "role": "user",
                    "content": [
                        {"type": "text", "text": "diagram"},
                        {"type": "image_url", "image_url": {"url": "data:image/png;base64,AA"}},
                    ],
                }
            ],
            required_capabilities=["image_input"],
            strict_capability_preflight=True,
        )
        assert out_a == "ok"
        assert captured[0]["body"]["model"] == "qwen-plus"

        # Call prof-b with same vendor model_id + image -> MUST be blocked by prof-b's OWN vision=False override!
        with pytest.raises(UnsupportedModelCapabilityError):
            await factory.complete_with_config(
                cfg_b,
                "Explain diagram",
                messages=[
                    {
                        "role": "user",
                        "content": [
                            {"type": "text", "text": "diagram"},
                            {"type": "image_url", "image_url": {"url": "data:image/png;base64,AA"}},
                        ],
                    }
                ],
                required_capabilities=["image_input"],
                strict_capability_preflight=True,
            )

        # Call prof-b text-only -> succeeds & attributes separately to prof-b / entry-b
        out_b = await factory.complete_with_config(cfg_b, "Hello text")
        assert out_b == "ok"

        # Legacy profile-less direct call works cleanly without fabricating profile_id
        legacy_provider = OpenAICompatProvider(
            api_key="sk-legacy",
            api_base=f"{url}/legacy/v1",
            default_model="qwen-plus",
        )
        try:
            legacy_res = await legacy_provider.chat_with_retry(
                messages=[{"role": "user", "content": "legacy"}]
            )
            assert legacy_res.content == "ok"
        finally:
            await legacy_provider.aclose()

    # Verify SQLite model_request_events and llm_calls attribution
    with sqlite3.connect(db_path) as conn:
        conn.row_factory = sqlite3.Row
        budget_rows = conn.execute(
            "SELECT model_id, profile_id, catalog_entry_id, canonical_model_key FROM model_request_events WHERE status='success' ORDER BY reserved_at"
        ).fetchall()
        call_rows = conn.execute(
            "SELECT model_id, profile_id, catalog_entry_id, canonical_model_key FROM llm_calls ORDER BY started_at"
        ).fetchall()

    assert len(budget_rows) == 3
    assert (
        budget_rows[0]["model_id"],
        budget_rows[0]["profile_id"],
        budget_rows[0]["catalog_entry_id"],
        budget_rows[0]["canonical_model_key"],
    ) == ("qwen-plus", "prof-a", "entry-a", "llm:prof-a:entry-a")
    assert (
        budget_rows[1]["model_id"],
        budget_rows[1]["profile_id"],
        budget_rows[1]["catalog_entry_id"],
        budget_rows[1]["canonical_model_key"],
    ) == ("qwen-plus", "prof-b", "entry-b", "llm:prof-b:entry-b")
    assert (
        budget_rows[2]["model_id"],
        budget_rows[2]["profile_id"],
        budget_rows[2]["catalog_entry_id"],
        budget_rows[2]["canonical_model_key"],
    ) == ("qwen-plus", "", "", "")

    assert len(call_rows) == 3
    assert call_rows[0]["profile_id"] == "prof-a"
    assert call_rows[1]["profile_id"] == "prof-b"
    assert call_rows[2]["profile_id"] == ""


@pytest.mark.asyncio
async def test_profile_scoped_capability_isolation_draft_and_real_vendor_conflict_protection(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("DEEPTUTOR_HOME", str(tmp_path))
    monkeypatch.setattr(settings_router, "_require_settings_admin", lambda: None)

    catalog: dict[str, Any] = deepcopy(_default_catalog())
    catalog["services"]["llm"]["profiles"] = [
        {
            "id": "p-alpha",
            "name": "Alpha",
            "binding": "custom",
            "base_url": "http://127.0.0.1:9100/v1",
            "api_key": "sk-1",
            "models": [
                {
                    "id": "m-a",
                    "name": "Alias A",
                    "model": "shared-vendor-model",
                    "capabilities": {"tools": True, "vision": True},
                }
            ],
        },
        {
            "id": "p-beta",
            "name": "Beta",
            "binding": "custom",
            "base_url": "http://127.0.0.1:9200/v1",
            "api_key": "sk-2",
            "models": [
                {
                    "id": "m-b",
                    "name": "Alias B",
                    "model": "shared-vendor-model",
                    "capabilities": {"tools": False, "vision": False},
                }
            ],
        },
    ]
    svc = ModelCatalogService(tmp_path / "model_catalog.json")
    svc.save(catalog)
    draft_svc = SettingsDraftService(tmp_path / "settings_draft.json")
    draft_catalog = deepcopy(catalog)
    draft_catalog["services"]["llm"]["profiles"][1]["models"][0]["capabilities"]["tools"] = True
    draft_svc.save({"catalog": draft_catalog, "extensions": {}})

    monkeypatch.setattr(settings_router, "get_model_catalog_service", lambda: svc)
    monkeypatch.setattr(settings_router, "get_settings_draft_service", lambda: draft_svc)

    # Even if legacy global catalog overrides were populated with p-alpha's overrides,
    # Settings API capability queries MUST stay profile-scoped and isolated.
    legacy_caps.set_catalog_capability_overrides([("custom", "shared-vendor-model", {"tools": True})])

    saved_a = await settings_router.resolve_model_capability_profile(
        settings_router.ModelCapabilityProfileQuery(
            binding="custom", model="shared-vendor-model", profile_id="p-alpha", service_type="llm"
        )
    )
    saved_b = await settings_router.resolve_model_capability_profile(
        settings_router.ModelCapabilityProfileQuery(
            binding="custom", model="shared-vendor-model", profile_id="p-beta", service_type="llm"
        )
    )
    assert saved_a["profile"]["capabilities"]["tool_calling"]["state"] == "supported"
    assert saved_b["profile"]["capabilities"]["tool_calling"]["state"] == "unsupported"

    # Unapplied Settings draft query reflects draft edit without mutating saved catalog
    draft_b = await settings_router.resolve_model_capability_profile(
        settings_router.ModelCapabilityProfileQuery(
            binding="custom",
            model="shared-vendor-model",
            profile_id="p-beta",
            service_type="llm",
            use_draft=True,
        )
    )
    assert draft_b["profile"]["capabilities"]["tool_calling"]["state"] == "supported"

    # Real-vendor verified UNSUPPORTED CANNOT be turned into real_vendor_verified=True / SUPPORTED by user override
    registry = ModelCapabilityRegistry()
    registry.record_evidence(
        provider_id="custom",
        model_id="shared-vendor-model",
        profile_id="p-alpha",
        evidence=CapabilityEvidence(
            capability="structured_json_output",
            state=CapabilitySupport.UNSUPPORTED,
            evidence_type=CapabilityEvidenceType.REAL_VENDOR_VERIFIED,
            source="real_vendor_400_test",
            source_url_or_version="https://vendor.example",
            checked_at="2026-12-08",
            verification_type="real_http_error",
            verification_result="rejected_unsupported",
        ),
    )
    conflict_prof = registry.resolve(
        provider_id="custom",
        model_id="shared-vendor-model",
        profile_id="p-alpha",
        raw_model={"id": "m-a", "model": "shared-vendor-model", "capabilities": {"json_output": True}},
    )
    rec = conflict_prof.capabilities["structured_json_output"]
    assert rec.state is CapabilitySupport.UNSUPPORTED
    assert rec.real_vendor_verified is False
    assert rec.conflicted is True
    ev_types = {ev.evidence_type for ev in rec.evidences}
    assert {CapabilityEvidenceType.REAL_VENDOR_VERIFIED, CapabilityEvidenceType.USER_OVERRIDE} <= ev_types


def test_honest_provider_budget_precision_matrix_and_candidate_exclusion() -> None:
    # Verified HTTPX-governed paths -> exact_network
    assert provider_budget_precision("dashscope") == ModelBudgetPrecision.EXACT_NETWORK.value
    assert provider_budget_precision("deepseek") == ModelBudgetPrecision.EXACT_NETWORK.value
    assert provider_budget_precision("openai_codex") == ModelBudgetPrecision.EXACT_NETWORK.value
    assert provider_budget_precision("custom", api_format="openai_chat") == ModelBudgetPrecision.EXACT_NETWORK.value
    assert provider_budget_precision("openai", service_type="embedding") == ModelBudgetPrecision.EXACT_NETWORK.value
    assert provider_budget_precision("cohere", service_type="embedding") == ModelBudgetPrecision.EXACT_NETWORK.value
    assert provider_budget_precision("dashscope", service_type="embedding") == ModelBudgetPrecision.EXACT_NETWORK.value

    # Opaque CLI / SDK paths -> invocation_only
    assert provider_budget_precision("anthropic") == ModelBudgetPrecision.INVOCATION_ONLY.value
    assert provider_budget_precision("claude_code") == ModelBudgetPrecision.INVOCATION_ONLY.value
    assert provider_budget_precision("github_copilot") == ModelBudgetPrecision.INVOCATION_ONLY.value
    assert provider_budget_precision("codebuddy") == ModelBudgetPrecision.INVOCATION_ONLY.value
    assert provider_budget_precision("custom", api_format="anthropic") == ModelBudgetPrecision.INVOCATION_ONLY.value
    assert provider_budget_precision("custom_openai_sdk", service_type="embedding") == ModelBudgetPrecision.INVOCATION_ONLY.value

    # Unknown providers / protocols & unverified services -> unknown (NEVER fake exact_network!)
    assert provider_budget_precision("mystery_unregistered_vendor") == ModelBudgetPrecision.UNKNOWN.value
    assert provider_budget_precision("custom", api_format="grpc_streaming") == ModelBudgetPrecision.UNKNOWN.value
    assert provider_budget_precision("mystery_emb", service_type="embedding") == ModelBudgetPrecision.UNKNOWN.value
    assert provider_budget_precision("openai", service_type="tts") == ModelBudgetPrecision.UNKNOWN.value
    assert provider_budget_precision("openai", service_type="stt") == ModelBudgetPrecision.UNKNOWN.value
    assert provider_budget_precision("openai", service_type="imagegen") == ModelBudgetPrecision.UNKNOWN.value
    assert provider_budget_precision("xai", service_type="videogen") == ModelBudgetPrecision.UNKNOWN.value
    assert provider_budget_precision("brave", service_type="search") == ModelBudgetPrecision.UNKNOWN.value

    # Candidate filter with require_exact_network_budget=True MUST exclude unknown & invocation_only
    reg = ModelCapabilityRegistry()
    profiles = [
        reg.resolve(provider_id="dashscope", model_id="qwen-plus", profile_id="p1", api_key="sk-1"),
        reg.resolve(
            provider_id="mystery_vendor",
            model_id="mystery-chat",
            profile_id="p2",
            api_key="sk-2",
            raw_model={"id": "m2", "model": "mystery-chat", "capabilities": {"tools": True}},
        ),
        reg.resolve(
            provider_id="anthropic",
            model_id="claude-sonnet-4-6",
            profile_id="p3",
            api_key="sk-3",
        ),
    ]
    res = filter_model_candidates(
        profiles,
        TaskCapabilityRequirements(tool_calling=True, require_exact_network_budget=True),
    )
    assert [c.vendor_model_id for c in res.eligible] == ["qwen-plus"]
    reasons = {c.vendor_model_id: c.exclusion_reasons for c in res.ineligible}
    assert "budget_precision_insufficient:unknown" in reasons["mystery-chat"]
    assert "budget_precision_insufficient:invocation_only" in reasons["claude-sonnet-4-6"]
