"""Phase 02.5 Task 02.5.3 tests: Trusted task budget scopes & actual model attribution."""

from __future__ import annotations

from pathlib import Path

from fastapi import HTTPException
import pytest

from deeptutor.api.routers import settings as settings_router
from deeptutor.services.amor import (
    BudgetAvailabilityStatus,
    DecisionStatus,
    recommend_from_catalog,
    resolve_actual_model_attribution,
)
from deeptutor.services.llm import request_budget
from deeptutor.services.llm.config import LLMConfig, reset_scoped_llm_config, set_scoped_llm_config
from deeptutor.services.llm.metrics import TurnUsage, current_usage
from deeptutor.services.llm.request_budget import ModelCallContext


def _seed_budget(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, *, exhaust_task_id: str | None = None) -> Path:
    db_path = tmp_path / "trusted-budget.sqlite3"
    cfg = request_budget.BudgetConfig(
        enabled=True,
        global_max_calls=50,
        llm_max_calls=50,
        task_max_calls=1,
        test_run_max_calls=50,
    )
    monkeypatch.setenv("DEEPTUTOR_HOME", str(tmp_path))
    monkeypatch.setenv("DEEPTUTOR_MODEL_RUNTIME_MODE", "offline_test")
    monkeypatch.setenv("DEEPTUTOR_MODEL_TEST_RUN_ID", "p025-trusted")
    monkeypatch.setattr(request_budget, "budget_path", lambda: db_path)
    monkeypatch.setattr(request_budget, "load_budget_config", lambda: cfg)
    if exhaust_task_id:
        ctx = ModelCallContext(
            request_id="req-exhaust-1",
            service_type="llm",
            task_id=exhaust_task_id,
            session_id="sess-trusted",
            test_run_id="p025-trusted",
            runtime_mode="offline_test",
        )
        request_budget.reserve_request(context=ctx)
    return db_path


def test_client_forged_task_id_never_overrides_trusted_task_budget_scope(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    db_path = _seed_budget(monkeypatch, tmp_path, exhaust_task_id="server-real-task-1")
    before_bytes = db_path.read_bytes()

    # 1. Untrusted client-supplied task_id (even pretending to be an unused task) CANNOT check or spoof task quota
    dec_client = recommend_from_catalog(
        "请证明柯西不等式并给出高维向量形式。",
        task_id="client-forged-empty-task",
    )
    assert dec_client.budget_scope_mode == "untrusted_client_context"
    assert dec_client.trusted_task_id is None
    assert dec_client.budget_scope_id is None
    assert dec_client.budget_constraints.availability_status is BudgetAvailabilityStatus.UNKNOWN
    assert "task" in dec_client.budget_constraints.unknown_scopes
    assert dec_client.decision_status is DecisionStatus.BUDGET_STATUS_UNKNOWN
    assert dec_client.recommended_model_key is None

    # 2. Standalone recommendation (no task_id) is explicitly hypothetical_standalone & fails closed on enforced task scope
    dec_standalone = recommend_from_catalog("请讲解傅里叶级数的收敛定理。")
    assert dec_standalone.budget_scope_mode == "hypothetical_standalone"
    assert dec_standalone.recommendation_id.startswith("rec-")
    assert dec_standalone.trusted_task_id is None

    # 3. Trusted server task context via TurnUsage accurately detects exhausted server task budget without writing DB
    tu = TurnUsage(session_id="sess-trusted", turn_id="turn-1", task_id="server-real-task-1")
    tok = current_usage.set(tu)
    try:
        dec_trusted = recommend_from_catalog("请讲解傅里叶级数的收敛定理。")
        assert dec_trusted.budget_scope_mode == "trusted_server_task"
        assert dec_trusted.trusted_task_id == "server-real-task-1"
        assert dec_trusted.budget_scope_id == "server-real-task-1"
        assert dec_trusted.budget_constraints.availability_status is BudgetAvailabilityStatus.EXHAUSTED
        assert dec_trusted.decision_status is DecisionStatus.BUDGET_UNAVAILABLE
    finally:
        current_usage.reset(tok)

    # Zero reservations or DB writes during recommendations
    assert db_path.read_bytes() == before_bytes


def test_http_api_cannot_spoof_trusted_task_budget(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    _seed_budget(monkeypatch, tmp_path, exhaust_task_id="server-real-task-1")
    monkeypatch.setattr(settings_router, "_require_settings_admin", lambda: None)

    import asyncio

    async def _call() -> None:
        res = await settings_router.explain_model_routing_endpoint(
            settings_router.ModelRoutingRecommendQuery(
                task_id="spoofed-empty-id",
                task_text="请分析红黑树的旋转保持黑高度不变性质。",
            )
        )
        assert res["budget_scope_mode"] == "untrusted_client_context"
        assert res["budget_scope_id"] is None
        assert res["recommendation_id"].startswith("rec-")

    asyncio.run(_call())


def test_actual_model_attribution_handles_task_kind_fallback_and_unknown(monkeypatch: pytest.MonkeyPatch) -> None:
    # 1. Completely unresolvable runtime config and no TurnUsage -> "UNKNOWN"
    monkeypatch.setattr(
        "deeptutor.services.llm.config.get_llm_config",
        lambda: (_ for _ in ()).throw(RuntimeError("no runtime config")),
    )
    attr_unk = resolve_actual_model_attribution(recommended_model_key="deepseek:p1:ds-r1")
    assert attr_unk.configured_model_key == "UNKNOWN"
    assert attr_unk.actual_sent_model_key == "UNKNOWN"
    assert attr_unk.attribution_source == "unknown"
    monkeypatch.undo()

    # 2. Configured chat model vs TaskKind / fallback actual send recorded in TurnUsage
    tok_cfg = set_scoped_llm_config(
        LLMConfig(
            model="qwen-max",
            api_key="sk-test-local",
            base_url="http://127.0.0.1:9999/v1",
            provider_name="dashscope",
            profile_id="p-chat",
            canonical_model_key="dashscope:p-chat:qwen-max",
        )
    )
    tu = TurnUsage(session_id="s-attr", turn_id="t-attr", task_id="task-attr")
    tu.calls.append(
        {
            "provider": "deepseek",
            "profile_id": "p-fb",
            "model": "deepseek-chat",
            "canonical_model_key": "deepseek:p-fb:deepseek-chat",
            "fallback": True,
            "task_kind": "session_title",
        }
    )
    tok_usage = current_usage.set(tu)
    try:
        attr_send = resolve_actual_model_attribution(recommended_model_key="zhipu:p-z:glm-4-plus")
        assert attr_send.configured_model_key == "dashscope:p-chat:qwen-max"
        assert attr_send.actual_sent_model_key == "deepseek:p-fb:deepseek-chat"
        assert attr_send.recommended_model_key == "zhipu:p-z:glm-4-plus"
        assert attr_send.fallback_used is True
        assert attr_send.task_kind == "session_title"
        assert attr_send.attribution_source == "turn_usage_actual_send"
    finally:
        current_usage.reset(tok_usage)
        reset_scoped_llm_config(tok_cfg)
