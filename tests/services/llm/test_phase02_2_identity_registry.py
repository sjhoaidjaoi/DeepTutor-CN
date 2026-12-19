"""Suite A: Unified model identity & domestic provider registry tests (Phase 02.2)."""

from __future__ import annotations

from copy import deepcopy
from pathlib import Path
from typing import Any

from deeptutor.services.config.model_catalog import (
    ModelCatalogService,
    _default_catalog,
)
from deeptutor.services.llm.catalog_discovery import merge_discovered_models_into_profile
from deeptutor.services.llm.model_registry import (
    DOMESTIC_PROVIDER_PROFILES,
    ModelOrigin,
    ModelStatus,
    build_model_identity,
    get_domestic_provider_meta,
    provider_budget_precision,
    resolve_catalog_identities,
    resolve_model_identity_for_usage,
)
from deeptutor.services.llm.request_budget import ModelBudgetPrecision


def test_domestic_provider_inventory_covers_p0_and_p1() -> None:
    for pid in ("dashscope", "deepseek", "custom"):
        meta = get_domestic_provider_meta(pid)
        assert meta is not None
        assert meta.tier == "P0"
        assert meta.domestic_cn is True

    for pid in ("zhipu", "moonshot", "volcengine", "minimax"):
        meta = get_domestic_provider_meta(pid)
        assert meta is not None
        assert meta.tier == "P1"

    assert set(DOMESTIC_PROVIDER_PROFILES) >= {
        "dashscope",
        "deepseek",
        "custom",
        "zhipu",
        "moonshot",
        "volcengine",
        "minimax",
        "siliconflow",
        "stepfun",
        "xiaomi_mimo",
        "qianfan",
    }
    assert provider_budget_precision("dashscope") == ModelBudgetPrecision.EXACT_NETWORK.value
    assert provider_budget_precision("deepseek") == ModelBudgetPrecision.EXACT_NETWORK.value
    assert (
        provider_budget_precision("custom", api_format="openai_chat")
        == ModelBudgetPrecision.EXACT_NETWORK.value
    )
    assert (
        provider_budget_precision("custom", api_format="anthropic")
        == ModelBudgetPrecision.INVOCATION_ONLY.value
    )
    assert provider_budget_precision("claude_code") == ModelBudgetPrecision.INVOCATION_ONLY.value


def test_same_model_name_across_providers_and_profiles_stays_distinct() -> None:
    catalog: dict[str, Any] = deepcopy(_default_catalog())
    catalog["services"]["llm"]["profiles"] = [
        {
            "id": "ds-official",
            "name": "DeepSeek Direct",
            "binding": "deepseek",
            "base_url": "https://api.deepseek.com",
            "api_key": "sk-direct",
            "models": [
                {"id": "ds-r1", "name": "Direct Reasoner", "model": "deepseek-reasoner"},
            ],
        },
        {
            "id": "sf-relay",
            "name": "SiliconFlow Relay",
            "binding": "siliconflow",
            "base_url": "https://api.siliconflow.cn/v1",
            "api_key": "sk-sf",
            "models": [
                {
                    "id": "sf-r1",
                    "name": "SF Reasoner Alias",
                    "model": "deepseek-ai/DeepSeek-R1",
                    "vendor_model_id": "deepseek-reasoner",
                    "aliases": ["r1-fast"],
                },
            ],
        },
        {
            "id": "ds-backup",
            "name": "DeepSeek Backup Account",
            "binding": "deepseek",
            "base_url": "https://api.deepseek.com",
            "api_key": "sk-backup",
            "models": [
                {"id": "ds-r1-b2", "name": "Backup Reasoner", "model": "deepseek-reasoner"},
            ],
        },
    ]

    identities = resolve_catalog_identities(catalog, service="llm")
    assert len(identities) == 3
    keys = {item.canonical_key for item in identities}
    assert len(keys) == 3
    assert keys == {"llm:ds-official:ds-r1", "llm:sf-relay:sf-r1", "llm:ds-backup:ds-r1-b2"}

    # Usage attribution scoped by profile_id must resolve aliases back to real vendor_model_id
    sf_resolved = resolve_model_identity_for_usage(
        catalog, profile_id="sf-relay", model_or_alias="r1-fast", service="llm"
    )
    assert sf_resolved is not None
    assert sf_resolved.provider_id == "siliconflow"
    assert sf_resolved.vendor_model_id == "deepseek-reasoner"

    # Ambiguous vendor_model_id across multiple profiles without profile_id refuses to guess
    assert (
        resolve_model_identity_for_usage(
            catalog, profile_id=None, model_or_alias="deepseek-reasoner", service="llm"
        )
        is None
    )


def test_custom_model_legacy_catalog_persistence_and_non_destructive_refresh(
    tmp_path: Path,
) -> None:
    catalog_file = tmp_path / "model_catalog.json"
    svc = ModelCatalogService(catalog_file)
    legacy_payload = deepcopy(_default_catalog())
    legacy_payload["services"]["llm"]["active_profile_id"] = "qwen-prof"
    legacy_payload["services"]["llm"]["active_model_id"] = "custom-entry"
    legacy_payload["services"]["llm"]["profiles"] = [
        {
            "id": "qwen-prof",
            "name": "Bailian",
            "binding": "dashscope",
            "base_url": "https://dashscope.aliyuncs.com/compatible-mode/v1",
            "api_key": "sk-dummy",
            "models": [
                {
                    "id": "custom-entry",
                    "name": "My Qwen Plus",
                    "model": "qwen-plus",
                    "capabilities": {"tools": True, "vision": False},
                    "context_window": "131072",
                },
                {
                    "id": "old-discovered",
                    "name": "old-discovered",
                    "model": "qwen-old-preview",
                    "origin": "discovered",
                    "discovered": True,
                },
            ],
        }
    ]
    svc.save(legacy_payload)
    reloaded = svc.load()

    identities = resolve_catalog_identities(reloaded, service="llm")
    by_entry = {item.catalog_entry_id: item for item in identities}
    assert by_entry["custom-entry"].origin == ModelOrigin.OFFICIAL_REGISTERED
    assert by_entry["custom-entry"].status == ModelStatus.ACTIVE
    assert by_entry["custom-entry"].vendor_model_id == "qwen-plus"

    # Non-destructive merge: adds new discovered model, deduplicates existing, keeps custom & overrides,
    # and marks missing previously discovered models as unavailable instead of deleting them.
    merged_profile = merge_discovered_models_into_profile(
        reloaded["services"]["llm"]["profiles"][0],
        ["qwen-plus", "qwen-max", "qwen-max"],
    )
    model_map = {item["model"]: item for item in merged_profile["models"]}
    assert list(model_map) == ["qwen-plus", "qwen-old-preview", "qwen-max"]
    assert model_map["qwen-plus"]["name"] == "My Qwen Plus"
    assert model_map["qwen-plus"]["capabilities"] == {"tools": True, "vision": False}
    assert model_map["qwen-plus"]["context_window"] == "131072"
    assert model_map["qwen-old-preview"]["status"] == ModelStatus.UNAVAILABLE.value
    assert model_map["qwen-max"]["origin"] == ModelOrigin.DISCOVERED.value

    custom_id = build_model_identity(
        provider_id="custom",
        profile_id="relay-1",
        service_type="llm",
        raw_model={"id": "entry-x", "name": "University Model", "model": "campus-llama-70b"},
    )
    assert custom_id.origin == ModelOrigin.USER_CUSTOM
    assert custom_id.vendor_model_id == "campus-llama-70b"
