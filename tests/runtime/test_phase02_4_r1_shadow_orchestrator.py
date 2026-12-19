"""Phase 02.4-R1 Task 5 tests: Real ChatOrchestrator + local HTTP server shadow runtime closure."""

from __future__ import annotations

import asyncio
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import sqlite3
import threading
import time
from typing import Any

import pytest

from deeptutor.core.capability_protocol import CapabilityManifest, TurnCapability
from deeptutor.core.context import UnifiedContext
from deeptutor.core.stream import StreamEventType
from deeptutor.runtime.agentic.chain_client import build_chain_client
from deeptutor.runtime.agentic.client import LLMClientConfig
from deeptutor.runtime.orchestrator import ChatOrchestrator
from deeptutor.runtime.stream_bus import StreamBus, get_bus
from deeptutor.services.amor import (
    AMORConfig,
    BudgetSnapshot,
    DecisionMode,
    DecisionStatus,
    RoutingDecision,
    RoutingRequest,
    SufficiencyReport,
    SufficiencyStatus,
    active_shadow_task_count,
    clear_shadow_summaries,
    drain_shadow_tasks,
    get_recent_shadow_summaries,
    reset_shadow_manager_for_tests,
)
from deeptutor.services.amor import service as amor_service
from deeptutor.services.amor.simulation import _default_text_caps, _make_profile
from deeptutor.services.config import runtime_settings
from deeptutor.services.llm import request_budget
from deeptutor.services.llm.capability_registry import CapabilitySupport
from deeptutor.services.llm.config import LLMConfig, reset_scoped_llm_config, set_scoped_llm_config


@contextmanager
def _local_openai_server():
    captured: list[dict[str, Any]] = []
    lock = threading.Lock()

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):  # noqa: N802
            length = int(self.headers.get("content-length") or 0)
            body = json.loads(self.rfile.read(length) or b"{}")
            with lock:
                captured.append({"path": self.path, "body": body})
            payload = json.dumps(
                {
                    "id": "chatcmpl-shadow-test",
                    "object": "chat.completion",
                    "model": body.get("model", "local-actual-model"),
                    "choices": [
                        {
                            "index": 0,
                            "message": {"role": "assistant", "content": "local-reply-ok"},
                            "finish_reason": "stop",
                        }
                    ],
                    "usage": {"prompt_tokens": 12, "completion_tokens": 6, "total_tokens": 18},
                }
            ).encode("utf-8")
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
        yield f"http://127.0.0.1:{server.server_port}/v1", captured
    finally:
        server.shutdown()
        server.server_close()


class _RealChainCapability(TurnCapability):
    manifest = CapabilityManifest(name="chat", description="Local HTTP ChainClient capability")

    def __init__(
        self,
        base_url: str,
        model_id: str,
        session_id: str,
        *,
        profile_id: str = "",
        canonical_model_key: str = "",
    ) -> None:
        self._base_url = base_url
        self._model_id = model_id
        self._session_id = session_id
        self._profile_id = profile_id
        self._canonical_model_key = canonical_model_key

    async def run(self, context: UnifiedContext, stream: StreamBus) -> None:
        from deeptutor.services.llm.metrics import CallMeasurement

        tpl = LLMClientConfig(
            binding="openai",
            model=self._model_id,
            api_key="sk-test-local",
            base_url=self._base_url,
            profile_id=self._profile_id,
            canonical_model_key=self._canonical_model_key,
        )
        client = build_chain_client(tpl, owner_id="shadow-test-chain")
        msgs = [{"role": "user", "content": context.user_message}]
        measure = (
            CallMeasurement(
                model=self._model_id,
                provider="dashscope" if self._canonical_model_key.startswith("dashscope:") else tpl.binding,
                profile_id=self._profile_id,
                canonical_model_key=self._canonical_model_key,
                messages=msgs,
            )
            if self._canonical_model_key
            else None
        )
        resp = await client.chat.completions.create(
            model=self._model_id,
            messages=msgs,
        )
        if measure is not None:
            measure.finish(resp, status="completed")
        text = resp.choices[0].message.content
        await stream.content(str(text), source=self.name)


class _FakeCapRegistry:
    def __init__(self, cap: TurnCapability) -> None:
        self._cap = cap

    def get(self, name: str) -> TurnCapability | None:
        return self._cap if name == "chat" else None


class _FakeEventBus:
    async def publish(self, *args: Any, **kwargs: Any) -> None:
        return None


def _setup_env(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, *, shadow_enabled: bool) -> Path:
    db_path = tmp_path / "shadow-budget.sqlite3"
    cfg = request_budget.BudgetConfig(enabled=True, global_max_calls=20, llm_max_calls=20, test_run_max_calls=20)
    monkeypatch.setenv("DEEPTUTOR_HOME", str(tmp_path))
    monkeypatch.setenv("DEEPTUTOR_MODEL_RUNTIME_MODE", "offline_test")
    monkeypatch.setenv("DEEPTUTOR_MODEL_TEST_RUN_ID", "shadow-r1")
    monkeypatch.setattr(request_budget, "budget_path", lambda: db_path)
    monkeypatch.setattr(request_budget, "load_budget_config", lambda: cfg)
    monkeypatch.setattr(
        "deeptutor.runtime.orchestrator.get_event_bus",
        lambda: _FakeEventBus(),
    )
    monkeypatch.setattr(
        runtime_settings,
        "load_system_settings",
        lambda: {"amor_shadow_routing_enabled": shadow_enabled},
    )
    caps = _default_text_caps(reasoning=CapabilitySupport.SUPPORTED)
    p1 = _make_profile(provider_id="dashscope", profile_id="p-actual", model_id="local-actual-model", display_name="Actual", caps=caps)
    p2 = _make_profile(provider_id="deepseek", profile_id="p-rec", model_id="ds-shadow-rec", display_name="Recommended", caps=caps)
    monkeypatch.setattr(amor_service, "load_catalog_candidate_profiles", lambda include_unconfigured=True: [p1, p2])
    reset_shadow_manager_for_tests()
    return db_path


def _fake_recommend_from_catalog(rec_key: str):
    def _fn(
        task_input: Any,
        *,
        task_id: str | None = None,
        decision_mode: DecisionMode = DecisionMode.SHADOW_MODE,
        **kwargs: Any,
    ) -> RoutingDecision:
        return RoutingDecision(
            decision_id="shadow-rec-1",
            task_id=task_id or "shadow-task",
            algorithm_version="amor-enhanced-r1",
            atce_algorithm_version="atce-enhanced-v1.0.0",
            decision_mode=decision_mode,
            decision_status=DecisionStatus.RECOMMEND,
            recommended_model_key=rec_key,
            budget_constraints=BudgetSnapshot(is_available=True),
            sufficiency_report=SufficiencyReport(status=SufficiencyStatus.READY),
            task_assessment_summary={"complexity_level": "medium", "scenario": "course_qa"},
            uncertainty=0.2,
            production_auto_routing_allowed=False,
        )
    return _fn


def test_shadow_off_does_not_evaluate_and_executes_single_call(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    _setup_env(monkeypatch, tmp_path, shadow_enabled=False)

    async def _run() -> None:
        with _local_openai_server() as (base_url, captured):
            orch = ChatOrchestrator(capability_registry=_FakeCapRegistry(_RealChainCapability(base_url, "local-actual-model", "sess-off")))
            ctx = UnifiedContext(session_id="sess-off", user_message="解释一下二叉树中序遍历", active_capability="chat")
            events = [e async for e in orch.handle(ctx)]
            await drain_shadow_tasks(timeout=1.0)
            assert any(e.type is StreamEventType.DONE for e in events)
            assert len(captured) == 1
            assert captured[0]["body"]["model"] == "local-actual-model"
            assert get_recent_shadow_summaries() == []
            assert "amor_shadow" not in ctx.metadata

    asyncio.run(_run())


def test_shadow_on_distinguishable_identities_no_extra_http_no_budget_spend(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    db_path = _setup_env(monkeypatch, tmp_path, shadow_enabled=True)
    monkeypatch.setattr(amor_service, "recommend_from_catalog", _fake_recommend_from_catalog("deepseek:p-rec:ds-shadow-rec"))

    async def _run() -> None:
        token = set_scoped_llm_config(
            LLMConfig(
                model="local-actual-model",
                api_key="sk-test-local",
                base_url="http://127.0.0.1:9999/v1",
                provider_name="dashscope",
                profile_id="p-actual",
                canonical_model_key="dashscope:p-actual:local-actual-model",
            )
        )
        try:
            with _local_openai_server() as (base_url, captured):
                cap = _RealChainCapability(
                    base_url,
                    "local-actual-model",
                    "sess-on",
                    profile_id="p-actual",
                    canonical_model_key="dashscope:p-actual:local-actual-model",
                )
                orch = ChatOrchestrator(capability_registry=_FakeCapRegistry(cap))
                secret_prompt = "PRIVATE_STUDENT_TEXT_DO_NOT_LOG 请讲解量子力学特征值"
                ctx = UnifiedContext(session_id="sess-on", user_message=secret_prompt, active_capability="chat")
                events = [e async for e in orch.handle(ctx)]
                await drain_shadow_tasks(timeout=2.0)

                assert any(e.type is StreamEventType.DONE for e in events)
                # Actual execution remains single HTTP call with unchanged model ID
                assert len(captured) == 1
                assert captured[0]["body"]["model"] == "local-actual-model"
                # Privacy: no shadow payload in context.metadata or raw prompt text in summaries
                assert "amor_shadow" not in ctx.metadata
                summaries = get_recent_shadow_summaries()
                assert len(summaries) == 1
                s = summaries[0]
                assert s["actual_model_key"] == "dashscope:p-actual:local-actual-model"
                assert s["recommended_model_key"] == "deepseek:p-rec:ds-shadow-rec"
                assert s["actual_model_key"] != s["recommended_model_key"]
                assert s["actual_model_unchanged"] is True
                assert s["research_only"] is True
                serialized = json.dumps(summaries, ensure_ascii=False)
                assert secret_prompt not in serialized
                assert "sk-test-local" not in serialized
                # Budget DB has ONLY 1 reservation from real ChainClient call (0 from shadow)
                with sqlite3.connect(str(db_path)) as conn:
                    res_count = conn.execute("SELECT COUNT(*) FROM model_request_events").fetchone()[0]
                assert res_count == 1
                assert active_shadow_task_count() == 0
        finally:
            reset_scoped_llm_config(token)

    asyncio.run(_run())


def test_shadow_fault_isolation_and_nonblocking_on_slow_eval(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _setup_env(monkeypatch, tmp_path, shadow_enabled=True)

    # Case A: Fault inside shadow evaluation does not break orchestrator
    def _boom(*args: Any, **kwargs: Any) -> Any:
        raise RuntimeError("shadow-internal-failure sk-test-local")

    monkeypatch.setattr(amor_service, "run_shadow_evaluation", _boom)

    async def _run_fault() -> None:
        with _local_openai_server() as (base_url, captured):
            orch = ChatOrchestrator(capability_registry=_FakeCapRegistry(_RealChainCapability(base_url, "local-actual-model", "sess-fault")))
            ctx = UnifiedContext(session_id="sess-fault", user_message="测试异常处理", active_capability="chat")
            events = [e async for e in orch.handle(ctx)]
            await drain_shadow_tasks(timeout=1.0)
            assert any(e.type is StreamEventType.DONE for e in events)
            assert len(captured) == 1
            assert active_shadow_task_count() == 0

    asyncio.run(_run_fault())

    # Case B: Slow shadow evaluation gated on release event proves chat path does NOT block on shadow
    clear_shadow_summaries()
    shadow_timestamps: list[float] = []
    shadow_release = threading.Event()
    shadow_started = threading.Event()

    def _slow_eval(context: Any, *, actual_model_key: str | None = None, enabled: bool = False) -> Any:
        shadow_started.set()
        shadow_release.wait(timeout=10.0)
        shadow_timestamps.append(time.perf_counter())
        return amor_service.ShadowEvaluationResult(
            research_only=True,
            decision_id="shadow-slow-1",
            task_hash="slowhash",
            decision_status=DecisionStatus.RECOMMEND.value,
            recommended_model_key="deepseek:p-rec:ds-shadow-rec",
            actual_model_key=actual_model_key or "UNKNOWN",
            actual_model_unchanged=True,
            sufficiency_status="READY",
            complexity_level="medium",
            scenario="course_qa",
            conservative_fallback=False,
            uncertainty=0.2,
            error=None,
        )

    monkeypatch.setattr(amor_service, "run_shadow_evaluation", _slow_eval)

    async def _run_slow() -> None:
        with _local_openai_server() as (base_url, captured):
            orch = ChatOrchestrator(capability_registry=_FakeCapRegistry(_RealChainCapability(base_url, "local-actual-model", "sess-slow")))
            ctx = UnifiedContext(session_id="sess-slow", user_message="测试异步非阻塞", active_capability="chat")
            events = [e async for e in orch.handle(ctx)]
            chat_done_at = time.perf_counter()
            assert shadow_started.wait(timeout=1.0)
            # Release shadow worker ONLY AFTER critical chat turn already emitted DONE
            shadow_release.set()
            assert any(e.type is StreamEventType.DONE for e in events)
            assert len(captured) == 1
            await drain_shadow_tasks(timeout=2.0)
            assert len(shadow_timestamps) == 1
            assert chat_done_at < shadow_timestamps[0]
            assert active_shadow_task_count() == 0
            assert len(get_recent_shadow_summaries()) == 1

    asyncio.run(_run_slow())


def test_shadow_unknown_identity_and_bounded_task_cleanup(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _setup_env(monkeypatch, tmp_path, shadow_enabled=True)
    monkeypatch.setattr(amor_service, "recommend_from_catalog", _fake_recommend_from_catalog("deepseek:p-rec:ds-shadow-rec"))
    # Unresolvable scoped runtime config -> actual_model_key MUST be "UNKNOWN" (not guessed default)
    monkeypatch.setattr("deeptutor.services.llm.config.get_llm_config", lambda: (_ for _ in ()).throw(RuntimeError("no config")))

    async def _run() -> None:
        token = set_scoped_llm_config(None)
        try:
            with _local_openai_server() as (base_url, captured):
                orch = ChatOrchestrator(capability_registry=_FakeCapRegistry(_RealChainCapability(base_url, "local-actual-model", "sess-unk")))
                ctx = UnifiedContext(session_id="sess-unk", user_message="测试未知实际模型身份", active_capability="chat")
                events = [e async for e in orch.handle(ctx)]
                await drain_shadow_tasks(timeout=1.0)
                assert any(e.type is StreamEventType.DONE for e in events)
                summaries = get_recent_shadow_summaries()
                assert len(summaries) == 1
                assert summaries[0]["actual_model_key"] == "UNKNOWN"
                assert active_shadow_task_count() == 0
        finally:
            reset_scoped_llm_config(token)

    asyncio.run(_run())
