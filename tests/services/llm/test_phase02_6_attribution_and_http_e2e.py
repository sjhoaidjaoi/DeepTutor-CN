"""Phase 02.6 tests: trusted correlation attribution, Phase 02.7 usage contract & real 127.0.0.1 HTTP E2E (Tasks 02.6.10, 02.6.11, 02.6.12)."""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

import pytest

from deeptutor.core.context import UnifiedContext
from deeptutor.runtime.agentic.chain_client import build_chain_client
from deeptutor.runtime.agentic.client import LLMClientConfig
from deeptutor.runtime.orchestrator import ChatOrchestrator
from deeptutor.services.amor.schema import ActualModelAttribution
from deeptutor.services.amor.service import (
    ShadowExecutionManager,
    resolve_actual_model_attribution,
)
from deeptutor.services.embedding.adapters.base import EmbeddingRequest
from deeptutor.services.embedding.adapters.openai_compatible import (
    OpenAICompatibleEmbeddingAdapter,
)
from deeptutor.services.llm import request_budget
from deeptutor.services.llm.config import LLMConfig
from deeptutor.services.llm.exceptions import LLMProviderTransportError
from deeptutor.services.llm.failover import REGISTRY, Candidate
from deeptutor.services.llm.metrics import TurnUsage, current_usage
from deeptutor.services.llm.provider_core.openai_compat_provider import OpenAICompatProvider
from deeptutor.services.model_selection.tasks import TaskKind, task_llm_scope
from deeptutor.services.provider_registry import find_by_name
from scripts.reliability.fault_injection_server import FaultAction, FaultInjectionServer


@pytest.mark.asyncio
async def test_shadow_correlation_isolation_identical_text_and_slow_shadow() -> None:
    mgr = ShadowExecutionManager(max_concurrent=4, max_pending=32, default_timeout_seconds=1.0)
    try:
        # 1. Two accounts, identical prompt
        ctx_a = UnifiedContext(
            session_id="shared-sess",
            user_message="解释一下拉格朗日中值定理",
            metadata={"turn_id": "t1", "owner_id": "acct-alpha"},
        )
        ctx_b = UnifiedContext(
            session_id="shared-sess",
            user_message="解释一下拉格朗日中值定理",
            metadata={"turn_id": "t1", "owner_id": "acct-beta"},
        )
        mgr.schedule(ctx_a, correlation_id="corr-alpha-1", account_id="acct-alpha")
        mgr.schedule(ctx_b, correlation_id="corr-beta-1", account_id="acct-beta")

        # 2. Same account, two sessions, identical prompt
        ctx_a_s2 = UnifiedContext(
            session_id="sess-2",
            user_message="解释一下拉格朗日中值定理",
            metadata={"turn_id": "t1", "owner_id": "acct-alpha"},
        )
        mgr.schedule(ctx_a_s2, correlation_id="corr-alpha-s2", account_id="acct-alpha")

        # 3. Same session, repeated turn with identical prompt
        ctx_a_t2 = UnifiedContext(
            session_id="shared-sess",
            user_message="解释一下拉格朗日中值定理",
            metadata={"turn_id": "t2", "owner_id": "acct-alpha"},
        )
        mgr.schedule(ctx_a_t2, correlation_id="corr-alpha-t2", account_id="acct-alpha")

        # 4. Slow shadow finishes AFTER live completes and reconciles
        async def _slow_eval(*args: Any, **kwargs: Any) -> dict[str, Any]:
            await asyncio.sleep(0.08)
            return {
                "recommended_model_key": "openai:p2:m2",
                "actual_model_key": "UNKNOWN",
                "correlation_id": kwargs.get("correlation_id"),
            }

        mgr._runner = _slow_eval
        ctx_slow = UnifiedContext(
            session_id="sess-slow",
            user_message="慢影子对账测试",
            metadata={"turn_id": "t-slow", "owner_id": "acct-gamma"},
        )
        mgr.schedule(ctx_slow, correlation_id="corr-slow-1", account_id="acct-gamma")

        # Reconcile ONLY acct-alpha + corr-alpha-1 and acct-gamma + corr-slow-1
        tu_alpha = TurnUsage(session_id="shared-sess", turn_id="t1", owner_id="acct-alpha", correlation_id="corr-alpha-1")
        tu_alpha.calls.append(
            {
                "provider": "openai",
                "profile_id": "p1",
                "model": "m1",
                "canonical_model_key": "openai:p1:m1",
                "status": "completed",
                "sent_evidence": "exact_network_sent",
                "actually_sent": True,
            }
        )
        mgr.reconcile_actual_model("corr-alpha-1", account_id="acct-alpha", turn_usage=tu_alpha)

        # Cross-account reconcile attempt using corr-beta-1 under acct-alpha MUST have no effect!
        mgr.reconcile_actual_model("corr-beta-1", account_id="acct-alpha", turn_usage=tu_alpha)

        tu_slow = TurnUsage(session_id="sess-slow", turn_id="t-slow", owner_id="acct-gamma", correlation_id="corr-slow-1")
        tu_slow.calls.append(
            {
                "provider": "openai",
                "profile_id": "fb",
                "model": "m-fb",
                "canonical_model_key": "openai:fb:m-fb",
                "status": "completed",
                "fallback": True,
                "sent_evidence": "exact_network_sent",
                "actually_sent": True,
            }
        )
        # Reconcile before slow eval completes; wait for drain; both must preserve exact attribution
        mgr.reconcile_actual_model("corr-slow-1", account_id="acct-gamma", turn_usage=tu_slow)
        await mgr.drain(timeout=2.0)

        by_corr = {row["correlation_id"]: row for row in mgr.recent_summaries()}
        assert by_corr["corr-alpha-1"]["actual_model_key"] == "openai:p1:m1"
        assert by_corr["corr-beta-1"]["actual_model_key"] == "UNKNOWN"
        assert by_corr["corr-alpha-s2"]["actual_model_key"] == "UNKNOWN"
        assert by_corr["corr-alpha-t2"]["actual_model_key"] == "UNKNOWN"
        assert by_corr["corr-slow-1"]["actual_model_key"] == "openai:fb:m-fb"
    finally:
        await mgr.shutdown(timeout=1.0)


def test_resolve_actual_model_attribution_requires_positive_send_evidence() -> None:
    # Unsent budget rejection -> UNKNOWN
    tu_budget = TurnUsage(session_id="s-b", turn_id="t-b")
    tu_budget.calls.append(
        {
            "provider": "openai",
            "model": "m1",
            "canonical_model_key": "openai:p1:m1",
            "status": "budget_exceeded",
            "sent_evidence": "none",
            "actually_sent": False,
        }
    )
    attr_budget = resolve_actual_model_attribution(
        turn_usage=tu_budget,
        recommended_model_key="openai:p1:m1",
    )
    assert isinstance(attr_budget, ActualModelAttribution)
    assert attr_budget.actual_sent_model_key == "UNKNOWN"

    # Record without positive send evidence MUST NOT assume sent
    tu_no_ev = TurnUsage(session_id="s-ne", turn_id="t-ne")
    tu_no_ev.calls.append(
        {
            "provider": "openai",
            "model": "m1",
            "canonical_model_key": "openai:p1:m1",
            "status": "mystery_status",
            "sent_evidence": "none",
        }
    )
    attr_no_ev = resolve_actual_model_attribution(
        turn_usage=tu_no_ev,
        recommended_model_key="openai:p1:m1",
        require_strict_send_evidence=True,
    )
    assert attr_no_ev.actual_sent_model_key == "UNKNOWN"

    # Explicit positive send evidence + fallback
    tu_fb = TurnUsage(session_id="s-fb", turn_id="t-fb")
    tu_fb.calls.extend(
        [
            {
                "provider": "openai",
                "profile_id": "p1",
                "model": "m1",
                "canonical_model_key": "openai:p1:m1",
                "status": "error",
                "sent_evidence": "exact_network_sent",
                "actually_sent": True,
            },
            {
                "provider": "openai",
                "profile_id": "p2",
                "model": "m2",
                "canonical_model_key": "openai:p2:m2",
                "status": "completed",
                "fallback": True,
                "sent_evidence": "exact_network_sent",
                "actually_sent": True,
            },
        ]
    )
    attr_fb = resolve_actual_model_attribution(
        turn_usage=tu_fb,
        recommended_model_key="openai:p1:m1",
        require_strict_send_evidence=True,
    )
    assert attr_fb.actual_sent_model_key == "openai:p2:m2"


@pytest.mark.asyncio
async def test_orchestrator_client_task_id_cannot_spoof_server_correlation() -> None:
    observed_corr_ids: list[str] = []

    class _StubCap:
        async def run(self, context: UnifiedContext, stream: Any) -> None:
            usage = current_usage.get()
            if usage is not None:
                observed_corr_ids.append(usage.correlation_id)

    class _StubReg:
        def resolve(self, cap_id: str) -> Any:
            return _StubCap()

        def get(self, cap_id: str) -> Any:
            return _StubCap()

    orch = ChatOrchestrator(capability_registry=_StubReg())
    spoof_ctx_1 = UnifiedContext(
        session_id="s1",
        user_message="hi",
        metadata={"client_task_id": "spoof-id", "correlation_id": "client-spoof", "trusted_task_id": "client-spoof"},
    )
    spoof_ctx_2 = UnifiedContext(
        session_id="s1",
        user_message="hi",
        metadata={"client_task_id": "spoof-id", "correlation_id": "client-spoof", "trusted_task_id": "client-spoof"},
    )
    async for _ in orch.handle(spoof_ctx_1):
        pass
    async for _ in orch.handle(spoof_ctx_2):
        pass
    assert len(observed_corr_ids) == 2
    assert observed_corr_ids[0] and observed_corr_ids[0] != "client-spoof"
    assert observed_corr_ids[1] and observed_corr_ids[1] != "client-spoof"
    assert observed_corr_ids[0] != observed_corr_ids[1]


@pytest.mark.asyncio
async def test_usage_contract_and_real_127_http_adapters(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    db_path = tmp_path / "e2e-budget.sqlite3"
    monkeypatch.setenv("DEEPTUTOR_HOME", str(tmp_path))
    monkeypatch.setenv("DEEPTUTOR_MODEL_RUNTIME_MODE", "offline_test")
    monkeypatch.setenv("DEEPTUTOR_MODEL_TEST_RUN_ID", "p026-e2e")
    monkeypatch.setattr(
        request_budget,
        "budget_path",
        lambda: db_path,
    )
    monkeypatch.setattr(
        request_budget,
        "load_budget_config",
        lambda: request_budget.BudgetConfig(enabled=True, task_max_calls=10, global_max_calls=50, test_run_max_calls=50),
    )
    REGISTRY.reset()

    async with FaultInjectionServer() as server:
        # 1. OpenAI chat: 429 Retry-After -> 200 recovery + Phase 02.7 usage contract
        server.enqueue_actions(
            "m-chat",
            [
                FaultAction(kind="rate_limit_429", headers={"Retry-After": "0.01"}),
                FaultAction(kind="ok", content="Recovered chat output"),
            ],
        )
        turn_usage = TurnUsage(
            session_id="s-e2e",
            turn_id="turn-e2e",
            task_id="task-e2e",
            owner_id="stu_e2e",
            correlation_id="corr-e2e-1",
            task_kind="",
        )
        tok = current_usage.set(turn_usage)
        provider = OpenAICompatProvider(
            api_key="sk-test-local",
            api_base=server.base_url,
            default_model="m-chat",
            spec=find_by_name("openai"),
            provider_name="openai",
            profile_id="prof-chat",
            canonical_model_key="openai:prof-chat:m-chat",
            configure_env=False,
        )
        try:
            with task_llm_scope(TaskKind.CHAT_STARTERS), request_budget.model_call_scope(
                provider_id="openai", model_id="m-chat"
            ):
                resp = await provider.chat_with_retry(
                    messages=[{"role": "user", "content": "hi"}],
                    model="m-chat",
                    retry_delays=(0.005, 0.005),
                )
            assert resp.content == "Recovered chat output"
            assert server.request_count(model="m-chat") == 2
            assert len(turn_usage.calls) >= 1
            last_call = turn_usage.calls[-1]
            for key in (
                "request_id",
                "attempt_id",
                "task_kind",
                "canonical_model_key",
                "attempt_index",
                "is_retry",
                "is_fallback",
                "sent_evidence",
                "token_usage_source",
                "total_elapsed",
                "partial_response",
                "cancellation_status",
            ):
                assert key in last_call, f"Missing usage contract key {key}"
            assert last_call["task_kind"] == "chat_starters"
            assert last_call["sent_evidence"] in {"exact_network_sent", "unknown"}

            # 2. Stream interruption preserves partial response & does NOT duplicate
            server.enqueue_actions(
                "m-stream",
                [FaultAction(kind="stream_drop_after_partial_output", partial_chunks=["Hello ", "World"])],
            )
            chunks: list[str] = []

            async def _on_chunk(c: str) -> None:
                chunks.append(c)

            resp_s = await provider.chat_stream_with_retry(
                messages=[{"role": "user", "content": "stream"}],
                model="m-stream",
                on_content_delta=_on_chunk,
                retry_delays=(0.005,),
            )
            assert resp_s.finish_reason == "error"
            assert "".join(chunks) == "Hello World"
            assert server.request_count(model="m-stream") == 1
        finally:
            await provider.aclose()
            current_usage.reset(tok)

        # 3. ChainClient fallback over real 127.0.0.1 HTTP
        server.enqueue_actions("m-prim", [FaultAction(kind="http_503")])
        server.enqueue_actions("m-back", [FaultAction(kind="ok", content="Backup worked")])
        p_cfg = LLMClientConfig(binding="openai", model="m-prim", api_key="sk-test-local", base_url=server.base_url, profile_id="p1")
        b_cfg = LLMClientConfig(binding="openai", model="m-back", api_key="sk-test-local", base_url=server.base_url, profile_id="p2")
        cc = build_chain_client(
            p_cfg,
            owner_id="stu_e2e",
            candidates=[Candidate("p1", "m-prim", p_cfg), Candidate("p2", "m-back", b_cfg)],  # type: ignore[arg-type]
        )
        try:
            with pytest.raises(Exception) as exc_info:
                await cc.chat.completions.create(model="m-prim", messages=[{"role": "user", "content": "hi"}])
            cc.record_failure(exc_info.value)  # type: ignore[arg-type]
            assert cc.advance() is not None
            r_back = await cc.chat.completions.create(model="m-back", messages=[{"role": "user", "content": "hi"}])
            assert r_back.choices[0].message.content == "Backup worked"
        finally:
            await cc.close()

        # 4. Embedding adapter: 429 quota fails fast (1 request, NOT 8!)
        server.reset_state()
        server.enqueue_actions("m-emb", [FaultAction(kind="quota_429")] * 5)
        emb = OpenAICompatibleEmbeddingAdapter(
            {"api_key": "sk-test-local", "base_url": f"{server.base_url}/embeddings", "model": "m-emb", "request_timeout": 2.0}
        )
        tok_emb = current_usage.set(TurnUsage(session_id="s-emb", turn_id="t-emb", task_id="task-emb", owner_id="stu_e2e"))
        try:
            with request_budget.model_call_scope(
                provider_id="openai", model_id="m-emb", service_type="embedding"
            ):
                with pytest.raises(Exception):
                    await emb.embed(EmbeddingRequest(texts=["test"], model="m-emb"))
        finally:
            current_usage.reset(tok_emb)
        assert server.request_count(model="m-emb") == 1
