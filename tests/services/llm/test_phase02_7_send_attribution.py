"""Phase 02.7 Task 02.7.2: Send-evidence attribution & ledger integrity tests."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace as NS

import pytest

from deeptutor.runtime.agentic.chain_client import build_chain_client
from deeptutor.runtime.agentic.client import LLMClientConfig
from deeptutor.services.llm import metrics, request_budget, usage_ledger
from deeptutor.services.llm.provider_core.openai_compat_provider import OpenAICompatProvider
from deeptutor.services.llm.reliability.retry_policy import BackoffPolicy
from deeptutor.services.provider_registry import find_by_name
from scripts.reliability.fault_injection_server import FaultAction, FaultInjectionServer


def _setup_isolated_budget(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    *,
    llm_max_calls: int | None = None,
    session_max_calls: int | None = None,
    global_max_calls: int | None = 100,
    precision: str = "exact_network",
) -> Path:
    db_path = tmp_path / "usage.sqlite3"
    monkeypatch.setenv("DEEPTUTOR_HOME", str(tmp_path))
    monkeypatch.setenv("DEEPTUTOR_MODEL_RUNTIME_MODE", "offline_test")
    monkeypatch.setenv("DEEPTUTOR_MODEL_TEST_RUN_ID", "p027-attr")
    monkeypatch.setattr(request_budget, "budget_path", lambda: db_path)
    monkeypatch.setattr(usage_ledger, "ledger_path", lambda: db_path)
    monkeypatch.setattr(
        request_budget,
        "load_budget_config",
        lambda: request_budget.BudgetConfig(
            enabled=True,
            llm_max_calls=llm_max_calls,
            session_max_calls=session_max_calls,
            global_max_calls=global_max_calls,
            test_mode=True,
            precision=precision,
        ),
    )
    return db_path


def test_second_call_in_turn_without_send_evidence_does_not_inherit_from_first(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
):
    """Counterexample fix: Call #1 sent cannot taint Call #2 with unknown evidence."""
    _setup_isolated_budget(monkeypatch, tmp_path)
    collector = metrics.TurnUsage(session_id="sess-1", turn_id="turn-1", owner_id="acct-a")
    token = metrics.current_usage.set(collector)
    try:
        span_sent = NS(
            last_request_id="",
            sent_request_ids=[],
            attempt_ids=[],
            last_sent_evidence="unknown",
            last_failure_category="",
            last_http_status=None,
            last_budget_rejection_reason="",
            context=NS(
                profile_id="prof-a",
                catalog_entry_id="cat-1",
                canonical_model_key="openai:prof-a:m1",
                service_type="llm",
                logical_request_id="mreq_sent_1",
                parent_request_id="",
                correlation_id="corr-1",
                task_kind="general_qa",
                attempt_index=0,
                retry=False,
                fallback=False,
                budget_precision="exact_network",
                runtime_mode="offline_test",
                test_mode=True,
                test_run_id="run-1",
            ),
        )
        m1 = metrics.CallMeasurement(model="m1", provider="openai", budget_span=span_sent)
        span_sent.attempt_ids.append("mreq_sent_1")
        span_sent.sent_request_ids.append("mreq_sent_1")
        span_sent.last_request_id = "mreq_sent_1"
        span_sent.last_sent_evidence = "exact_network_sent"
        span_sent.last_http_status = 200
        m1.finish(NS(usage={"prompt_tokens": 12, "completion_tokens": 6}))

        # Call #2 in the exact same TurnUsage has NO budget_span / send evidence at all.
        m2 = metrics.CallMeasurement(model="m1", provider="openai", budget_span=None)
        m2.finish(NS(usage={"prompt_tokens": 8, "completion_tokens": 4}))
    finally:
        metrics.current_usage.reset(token)

    assert len(collector.calls) == 2
    assert collector.calls[0]["sent_evidence"] == "exact_network_sent"
    assert collector.calls[0]["actually_sent"] is True
    assert collector.calls[1]["sent_evidence"] == "unknown"
    assert collector.calls[1]["actually_sent"] is False
    summary = collector.summary()
    assert summary is not None
    assert summary["sent_calls"] == 1
    assert summary["unknown_send_calls"] == 1


def test_reused_span_does_not_leak_prior_send_into_subsequent_measurement(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
):
    """Call #2 sharing a span object must not claim Call #1's sent_request_ids."""
    _setup_isolated_budget(monkeypatch, tmp_path)
    collector = metrics.TurnUsage(session_id="sess-2", turn_id="turn-2", owner_id="acct-a")
    token = metrics.current_usage.set(collector)
    try:
        span = request_budget.RequestSpan(
            context=request_budget.ModelCallContext(
                request_id="logical-1",
                logical_request_id="logical-1",
                provider_id="openai",
                model_id="m1",
                canonical_model_key="openai:p1:m1",
                budget_precision="exact_network",
            ),
        )
        m1 = metrics.CallMeasurement(model="m1", provider="openai", budget_span=span)
        span.attempt_ids.append("mreq_1")
        span.sent_request_ids.append("mreq_1")
        span.last_request_id = "mreq_1"
        span.last_sent_evidence = "exact_network_sent"
        m1.finish(NS(usage={"prompt_tokens": 20, "completion_tokens": 10}))

        # Measure a second logical/synthetic step where span did NOT receive any new attempt
        m2 = metrics.CallMeasurement(model="m1", provider="openai", budget_span=span)
        m2.finish(status="failed", failure_category="CONNECTION_FAILED")
    finally:
        metrics.current_usage.reset(token)

    assert collector.calls[0]["sent_evidence"] == "exact_network_sent"
    assert collector.calls[0]["actually_sent"] is True
    assert collector.calls[1]["sent_evidence"] == "unknown"
    assert collector.calls[1]["actually_sent"] is False
    assert collector.calls[1]["request_id"] == ""
    assert collector.calls[1]["token_usage_source"] == "unknown"


@pytest.mark.asyncio
async def test_multiple_network_attempts_and_ledger_no_silent_drop(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
):
    """One logical request with HTTP 500 + retry HTTP 200 records 2 network sends and preserves ledger rows."""
    db_path = _setup_isolated_budget(monkeypatch, tmp_path, llm_max_calls=5)
    collector = metrics.TurnUsage(session_id="sess-retry", turn_id="turn-retry", owner_id="admin")
    token = metrics.current_usage.set(collector)
    try:
        async with FaultInjectionServer() as server:
            server.enqueue_actions(
                "qwen-plus",
                [
                    FaultAction(kind="http_503"),
                    FaultAction(
                        kind="ok",
                        content="ok",
                        usage={"prompt_tokens": 30, "completion_tokens": 15, "total_tokens": 45},
                    ),
                ],
            )
            provider = OpenAICompatProvider(
                api_key="sk-test-local",
                api_base=server.base_url,
                default_model="qwen-plus",
                spec=find_by_name("dashscope"),
                provider_name="dashscope",
                configure_env=False,
            )
            try:
                with request_budget.model_call_scope(
                    provider_id="dashscope",
                    model_id="qwen-plus",
                    profile_id="prof-1",
                    canonical_model_key="dashscope:prof-1:qwen-plus",
                ):
                    resp = await provider.chat_with_retry(
                        messages=[{"role": "user", "content": "hi"}],
                        model="qwen-plus",
                        retry_delays=(0.001, 0.001),
                    )
                assert resp.content == "ok"
                assert server.request_count() == 2
            finally:
                await provider.aclose()

            # Directly test usage_ledger when two distinct call_ids arrive with same request_id
            usage_ledger.record_call(
                db_path,
                {"call_id": "call-dup-1", "request_id": "req-shared", "model": "qwen-plus", "provider": "dashscope", "prompt_tokens": 5, "completion_tokens": 5, "total_tokens": 10},
                started_at=1000.0,
                owner_id="admin",
            )
            usage_ledger.record_call(
                db_path,
                {"call_id": "call-dup-2", "request_id": "req-shared", "model": "qwen-plus", "provider": "dashscope", "prompt_tokens": 7, "completion_tokens": 8, "total_tokens": 15},
                started_at=1001.0,
                owner_id="admin",
            )
            rows = usage_ledger.usage_records(0, 9999999999, path=db_path)
            call_ids = {r["summaries"][0]["call_details"][0]["call_id"] for r in rows}
            assert "call-dup-1" in call_ids
            assert "call-dup-2" in call_ids
    finally:
        metrics.current_usage.reset(token)

    events = request_budget.request_records(0, 9999999999, path=db_path)
    sent_events = [e for e in events if e.get("sent_at") is not None]
    assert len(sent_events) == 2
    assert len(collector.calls) == 2
    assert collector.calls[0]["sent_evidence"] == "exact_network_sent"
    assert collector.calls[0]["status"] == "failed"
    assert collector.calls[1]["sent_evidence"] == "exact_network_sent"
    assert collector.calls[1]["status"] == "completed"
    assert collector.calls[1]["is_retry"] is True


@pytest.mark.asyncio
async def test_budget_rejection_and_capability_rejection_stay_not_sent(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
):
    db_path = _setup_isolated_budget(monkeypatch, tmp_path, llm_max_calls=0)
    collector = metrics.TurnUsage(session_id="sess-rej", turn_id="turn-rej", owner_id="admin")
    token = metrics.current_usage.set(collector)
    try:
        async with FaultInjectionServer() as server:
            provider = OpenAICompatProvider(
                api_key="sk-test-local",
                api_base=server.base_url,
                default_model="qwen-plus",
                spec=find_by_name("dashscope"),
                provider_name="dashscope",
                configure_env=False,
            )
            try:
                with pytest.raises(request_budget.ModelBudgetExceeded):
                    await metrics.measure_provider_call(
                        provider.chat,
                        provider="dashscope",
                        model="qwen-plus",
                        messages=[{"role": "user", "content": "hi"}],
                    )
                assert server.request_count() == 0
            finally:
                await provider.aclose()
    finally:
        metrics.current_usage.reset(token)

    events = request_budget.request_records(0, 9999999999, path=db_path)
    assert len(events) == 1
    assert events[0]["sent_at"] is None
    assert events[0]["sent_evidence"] == "not_sent"
    assert events[0]["token_usage_source"] == "not_sent"
    assert events[0]["failure_category"] == "BUDGET_EXHAUSTED"

    # Preflight capability rejection via ChainClient consumes 0 HTTP requests
    async with FaultInjectionServer() as server:
        cfg_bad = LLMClientConfig(
            binding="dashscope",
            model="qwen-plus",
            api_key="sk-test-local",
            base_url=server.base_url,
            required_capabilities=("image_input",),
            strict_capability_preflight=True,
        )
        c_bad = build_chain_client(cfg_bad, owner_id="stu_b")
        try:
            with pytest.raises(Exception):
                await c_bad.chat.completions.create(
                    model="qwen-plus",
                    messages=[{"role": "user", "content": "hi"}],
                )
            assert server.request_count() == 0
        finally:
            await c_bad.close()

    # Explicit preflight_rejected in CallMeasurement
    c2 = metrics.TurnUsage(session_id="sess-cap", turn_id="turn-cap", owner_id="admin")
    tok2 = metrics.current_usage.set(c2)
    try:
        m = metrics.CallMeasurement(model="qwen-plus", provider="dashscope")
        m.finish(status="preflight_rejected", failure_category="CAPABILITY_REJECTED")
    finally:
        metrics.current_usage.reset(tok2)
    assert c2.calls[0]["sent_evidence"] == "not_sent"
    assert c2.calls[0]["token_usage_source"] == "not_sent"
    assert c2.calls[0]["actually_sent"] is False


def test_failed_after_send_user_cancel_profiles_accounts_and_mixed_precision(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
):
    """Covers failed-after-send, cancel before/after send, profile isolation, mixed precision."""
    _setup_isolated_budget(monkeypatch, tmp_path)
    collector = metrics.TurnUsage(session_id="sess-mix", turn_id="turn-mix", owner_id="acct-1")
    token = metrics.current_usage.set(collector)
    try:
        # 1. Failed after send -> unknown token source, NOT 0 reported
        span_fail = request_budget.RequestSpan(
            context=request_budget.ModelCallContext(
                request_id="req-fail-send",
                logical_request_id="req-fail-send",
                provider_id="dashscope",
                model_id="qwen-plus",
                profile_id="prof-cn",
                canonical_model_key="dashscope:prof-cn:qwen-plus",
                task_kind="coding_assist",
                correlation_id="corr-a",
                budget_precision="exact_network",
            )
        )
        m_fail = metrics.CallMeasurement(
            model="qwen-plus",
            provider="dashscope",
            profile_id="prof-cn",
            canonical_model_key="dashscope:prof-cn:qwen-plus",
            configured_model_key="dashscope:prof-cn:qwen-plus",
            budget_span=span_fail,
        )
        span_fail.attempt_ids.append("req-fail-send")
        span_fail.sent_request_ids.append("req-fail-send")
        span_fail.last_request_id = "req-fail-send"
        span_fail.last_sent_evidence = "exact_network_sent"
        span_fail.last_http_status = 500
        m_fail.finish(status="failed", failure_category="PROVIDER_SERVER_ERROR")

        # 2. User cancelled before send
        m_cancel_before = metrics.CallMeasurement(model="qwen-plus", provider="dashscope", profile_id="prof-us")
        m_cancel_before.finish(status="cancelled_before_send", failure_category="USER_CANCELLED", cancellation_status="cancelled_before_send")

        # 3. User cancelled after send (invocation_only)
        span_ca = request_budget.RequestSpan(
            context=request_budget.ModelCallContext(
                request_id="req-cancel-after",
                logical_request_id="req-cancel-after",
                provider_id="dashscope",
                model_id="qwen-plus",
                profile_id="prof-us",
                canonical_model_key="dashscope:prof-us:qwen-plus",
                task_kind="coding_assist",
                correlation_id="corr-a",
                fallback=True,
                budget_precision="invocation_only",
            )
        )
        m_cancel_after = metrics.CallMeasurement(
            model="qwen-plus",
            provider="dashscope",
            profile_id="prof-us",
            budget_span=span_ca,
        )
        span_ca.attempt_ids.append("req-cancel-after")
        span_ca.sent_request_ids.append("req-cancel-after")
        span_ca.last_request_id = "req-cancel-after"
        span_ca.last_sent_evidence = "invocation_sent"
        m_cancel_after.finish(status="cancelled_after_send", failure_category="USER_CANCELLED", cancellation_status="cancelled_after_send")
    finally:
        metrics.current_usage.reset(token)

    r_fail, r_cb, r_ca = collector.calls
    assert r_fail["sent_evidence"] == "exact_network_sent"
    assert r_fail["token_usage_source"] == "unknown"
    assert r_fail["profile_id"] == "prof-cn"

    assert r_cb["sent_evidence"] == "not_sent"
    assert r_cb["token_usage_source"] == "not_sent"
    assert r_cb["actually_sent"] is False
    assert r_cb["profile_id"] == "prof-us"

    assert r_ca["sent_evidence"] == "invocation_sent"
    assert r_ca["actually_sent"] is True
    assert r_ca["budget_precision"] == "invocation_only"
    assert r_ca["is_fallback"] is True
    assert r_ca["token_usage_source"] == "unknown"

    summary = collector.summary()
    assert summary is not None
    assert summary["sent_calls"] == 2
    assert summary["not_sent_calls"] == 1
    assert summary["fallback_calls"] == 1
