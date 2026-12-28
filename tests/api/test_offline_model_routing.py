"""Exercise the public settings routes against a throwaway catalog."""

import json

from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest

from deeptutor.api.routers import settings
from deeptutor.services.config.model_catalog import ModelCatalogService, _default_catalog
from deeptutor.services.llm import catalog_profiles, request_budget


@pytest.fixture()
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("DEEPTUTOR_HOME", str(tmp_path))
    monkeypatch.setenv("DEEPTUTOR_MODEL_RUNTIME_MODE", "offline_test")
    monkeypatch.setattr(settings, "_require_settings_admin", lambda: None)
    monkeypatch.setattr(
        request_budget, "load_budget_config", lambda: request_budget.BudgetConfig(enabled=False)
    )
    path = tmp_path / "catalog.json"
    catalog = _default_catalog()
    catalog["services"]["llm"]["profiles"] = [
        {
            "id": pid,
            "name": pid,
            "binding": "dashscope",
            "base_url": "http://127.0.0.1:1/v1",
            "api_key": "private-fixture-key",
            "models": [{"id": "m1", "model": "qwen-plus", "name": "Qwen"}],
        }
        for pid in ("first", "second")
    ]
    service = ModelCatalogService(path)
    service.save(catalog)
    before = path.read_bytes()
    for module in (settings, catalog_profiles):
        monkeypatch.setattr(module, "get_model_catalog_service", lambda: service)
    app = FastAPI()
    app.include_router(settings.router, prefix="/api/settings")
    with TestClient(app) as http:
        yield http
    assert path.read_bytes() == before
    assert not request_budget.budget_path().exists()


def test_preview_matches_recommendation_and_keeps_profiles_separate(client):
    message = "私密课堂提问：请证明柯西不等式并给出推导。"
    payload = {"task_text": message}
    preview = client.post(
        "/api/settings/task-complexity/evaluate",
        json={**payload, "include_candidate_preview": True},
    )
    assert preview.status_code == 200
    assert preview.json()["scenario"] == "math_reasoning"
    keys = [item["canonical_key"] for item in preview.json()["candidate_preview"]["eligible"]]
    assert len(set(keys)) == 2
    rec = client.post(
        "/api/settings/model-routing/recommend", json={**payload, "forbidden_model_keys": [keys[0]]}
    )
    assert rec.json()["recommended_model_key"] == keys[1]
    assert rec.json()["fallback_model_keys"] == []
    explain = client.post(
        "/api/settings/model-routing/explain", json={**payload, "user_pinned_model_key": keys[1]}
    )
    assert explain.json()["recommended_model_key"] == keys[1]
    for response in (preview, rec, explain):
        serialized = json.dumps(response.json(), ensure_ascii=False)
        assert "private-fixture-key" not in serialized
        assert message not in serialized


@pytest.mark.parametrize(
    "options", [{"enable_auto_routing": True}, {"decision_mode": "production"}]
)
def test_no_automatic_routing(client, options):
    assert (
        client.post(
            "/api/settings/model-routing/recommend", json={"task_text": "test", **options}
        ).status_code
        == 403
    )


@pytest.mark.parametrize(
    "options",
    [
        {"user_pinned_model_key": "missing"},
        {"min_quality_floor": 0.95},
        {"max_estimated_cost": 1.0, "max_estimated_cost_currency": "INVALID"},
        {"attachments": [{"file_type": "image", "parsed_status": "unparsed"}]},
        {"constraints": {"explicit_tools": ["missing"]}},
    ],
)
def test_no_recommendation_when_constraints_cannot_be_met(client, options):
    result = client.post(
        "/api/settings/model-routing/recommend", json={"task_text": "test", **options}
    ).json()
    assert result["recommended_model_key"] is None
    assert result["decision_status"] != "RECOMMEND"
    assert result["production_auto_routing_allowed"] is False


def test_preview_preserves_missing_and_legacy_catalogs(tmp_path):
    path = tmp_path / "catalog.json"
    catalog = ModelCatalogService(path)
    catalog_profiles.resolve_catalog_profiles_for_filter(
        service_type="llm",
        use_draft=False,
        catalog_svc=catalog,
    )
    assert not path.exists()
    for content in ('{"services": {}}', "{invalid"):
        path.write_text(content, encoding="utf-8")
        catalog_profiles.resolve_catalog_profiles_for_filter(
            service_type="llm",
            use_draft=False,
            catalog_svc=catalog,
        )
        assert path.read_text(encoding="utf-8") == content
