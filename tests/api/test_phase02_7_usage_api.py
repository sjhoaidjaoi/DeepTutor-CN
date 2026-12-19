"""Phase 02.7 Tasks 02.7.7/8/11/14: Usage Center REST API & security isolation tests."""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace as NS

from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest

from deeptutor.api.routers import settings as settings_router
from deeptutor.api.routers import usage_center
from deeptutor.multi_user import paths as mu_paths
from deeptutor.services.llm import pricing, request_budget, usage_ledger


def _make_client() -> TestClient:
    app = FastAPI()
    app.include_router(settings_router.router, prefix="/api/settings")
    return TestClient(app)


def _seed_user_row(db_path: Path, *, owner_id: str, model: str, tokens: int, task_kind: str, ts: float) -> None:
    usage_ledger.record_call(
        db_path,
        {
            "call_id": f"call_{owner_id}_{int(ts)}_{tokens}",
            "request_id": f"req_{owner_id}_{int(ts)}_{tokens}",
            "logical_request_id": f"req_{owner_id}_{int(ts)}_{tokens}",
            "provider": "dashscope",
            "profile_id": "prof-cn",
            "model": model,
            "canonical_model_key": f"dashscope:prof-cn:{model}",
            "prompt_tokens": tokens,
            "completion_tokens": 100,
            "total_tokens": tokens + 100,
            "sent_evidence": "exact_network_sent",
            "token_usage_source": "provider",
            "task_kind": task_kind,
            "status": "completed",
        },
        started_at=ts,
        session_id=f"sess_{owner_id}",
        turn_id=f"turn_{owner_id}",
        owner_id=owner_id,
    )


def test_usage_api_endpoints_account_isolation_and_security(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
):
    now_ts = datetime.now(timezone.utc).timestamp()
    root_a = tmp_path / "users" / "acct_a"
    root_b = tmp_path / "users" / "acct_b"
    db_a = root_a / "usage.sqlite3"
    db_b = root_b / "usage.sqlite3"
    _seed_user_row(db_a, owner_id="acct_a", model="qwen-plus", tokens=1000, task_kind="=SUM(1,1)", ts=now_ts - 60)
    _seed_user_row(db_b, owner_id="acct_b", model="qwen-max", tokens=9999, task_kind="secret_task", ts=now_ts - 30)

    active_user = {"user": NS(id="acct_a", is_admin=False)}
    monkeypatch.setattr(usage_center, "get_current_user", lambda: active_user["user"])
    monkeypatch.setattr(settings_router, "get_current_user", lambda: active_user["user"])

    class _FakePathSvc:
        def get_user_root(self) -> Path:
            return root_a if active_user["user"].id == "acct_a" else root_b

    monkeypatch.setattr(mu_paths, "get_owner_path_service", lambda: _FakePathSvc())
    monkeypatch.setattr(request_budget, "budget_path", lambda: db_a if active_user["user"].id == "acct_a" else db_b)
    monkeypatch.setattr(usage_ledger, "ledger_path", lambda: db_a if active_user["user"].id == "acct_a" else db_b)

    # Spy: zero reserve_request calls allowed from usage endpoints!
    reserve_count = 0
    orig_reserve = request_budget.reserve_request

    def _spy_reserve(*args, **kwargs):
        nonlocal reserve_count
        reserve_count += 1
        return orig_reserve(*args, **kwargs)

    monkeypatch.setattr(request_budget, "reserve_request", _spy_reserve)

    client = _make_client()

    # 1. Pricing PUT/GET for acct_a
    r_put_price = client.put(
        "/api/settings/usage/pricing",
        json={
            "canonical_model_key": "dashscope:prof-cn:qwen-plus",
            "provider_id": "dashscope",
            "profile_id": "prof-cn",
            "vendor_model_id": "qwen-plus",
            "service_type": "llm",
            "input_price": "2.0",
            "output_price": "6.0",
            "price_unit": "per_1m_tokens",
            "currency": "CNY",
            "pricing_mode": "flat",
            "effective_from": "2026-01-01T00:00:00Z",
        },
    )
    assert r_put_price.status_code == 200
    assert len(r_put_price.json()["custom_rules"]) == 1

    # 2. Overview even if attacker tries passing ?owner_id=acct_b MUST only see acct_a
    r_ov = client.get("/api/settings/usage/overview", params={"preset": "last_7d", "owner_id": "acct_b"})
    assert r_ov.status_code == 200
    ov = r_ov.json()
    assert ov["counts"]["recorded_call_count"] == 1
    assert ov["tokens"]["total_tokens"] == 1100
    # 1000*2 + 100*6 = 2600 / 1e6 = 0.0026 CNY
    assert ov["estimated_costs_by_currency"] == {"CNY": "0.0026"}

    # 3. Trends / Models / Tasks / Calls pagination
    assert client.get("/api/settings/usage/trends", params={"preset": "last_7d"}).status_code == 200
    r_mods = client.get("/api/settings/usage/models", params={"preset": "last_7d"})
    assert r_mods.status_code == 200
    assert [m["model"] for m in r_mods.json()["models"]] == ["qwen-plus"]

    r_tasks = client.get("/api/settings/usage/tasks", params={"preset": "last_7d"})
    assert r_tasks.status_code == 200
    assert len(r_tasks.json()["tasks"]) == 1

    r_calls = client.get("/api/settings/usage/calls", params={"preset": "last_7d", "page": 1, "page_size": 10})
    assert r_calls.status_code == 200
    assert r_calls.json()["total"] == 1
    assert r_calls.json()["items"][0]["model"] == "qwen-plus"

    # 4. CSV export sanitizes '=SUM(1,1)' and contains zero acct_b data
    r_csv = client.get("/api/settings/usage/export.csv", params={"preset": "last_7d"})
    assert r_csv.status_code == 200
    csv_body = r_csv.content.decode("utf-8")
    assert csv_body.startswith("\ufeff")
    assert "'=SUM(1,1)" in csv_body
    assert "qwen-max" not in csv_body
    assert "secret_task" not in csv_body

    # 5. Soft cost alerts can be saved by non-admin user; hard model-budget remains admin-only (403)
    r_alert_get = client.get("/api/settings/usage/alerts")
    assert r_alert_get.status_code == 200
    assert r_alert_get.json()["can_edit_request_budget"] is False
    r_alert_put = client.put(
        "/api/settings/usage/alerts",
        json={"enabled": True, "currency": "CNY", "daily_limit": "0.002", "thresholds_percent": [50, 80, 100]},
    )
    assert r_alert_put.status_code == 200
    assert r_alert_put.json()["alerts"]["is_hard_limit"] is False
    assert len(r_alert_put.json()["alerts"]["triggered_alerts"]) == 1

    assert client.get("/api/settings/model-budget").status_code == 403

    # 6. Account B switch proves strict isolation
    active_user["user"] = NS(id="acct_b", is_admin=True)
    r_ov_b = client.get("/api/settings/usage/overview", params={"preset": "last_7d"})
    assert r_ov_b.status_code == 200
    assert r_ov_b.json()["tokens"]["total_tokens"] == 10099

    # 7. Security input validation: SQLi string, invalid timezone, invalid date range, oversized page_size
    assert client.get("/api/settings/usage/calls", params={"timezone": "Invalid/Zone"}).status_code == 400
    assert client.get("/api/settings/usage/calls", params={"preset": "custom", "start_date": "2026-12-10", "end_date": "2026-12-01"}).status_code == 400
    assert client.get("/api/settings/usage/calls", params={"page_size": 5000}).status_code == 422
    r_sqli = client.get("/api/settings/usage/calls", params={"model": "qwen-plus' OR '1'='1"})
    assert r_sqli.status_code == 200
    assert r_sqli.json()["total"] == 0

    assert reserve_count == 0
