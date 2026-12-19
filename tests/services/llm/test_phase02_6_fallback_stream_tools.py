"""Phase 02.6 tests: constrained fallback/embedding guard, streaming recovery, & tool side-effect ledger (Tasks 02.6.7, 02.6.8, 02.6.9)."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest

from deeptutor.core.context import UnifiedContext
from deeptutor.core.tool_protocol import ToolResult
from deeptutor.runtime.agentic.tool_dispatch import dispatch_tool_calls
from deeptutor.runtime.stream_bus import StreamBus
from deeptutor.services.llm.config import LLMConfig
from deeptutor.services.llm.failover import Candidate
from deeptutor.services.llm.reliability.fallback_guard import (
    FallbackCandidateOrigin,
    validate_embedding_fallback,
    validate_fallback_candidate,
)
from deeptutor.services.llm.reliability.stream_guard import StreamLifecycleGuard, StreamPhase
from deeptutor.services.llm.reliability.tool_guard import (
    ToolExecutionState,
    ToolSideEffectClass,
    TurnToolExecutionLedger,
    classify_tool_side_effect,
    is_cacheable_in_global_cache,
    is_tool_retry_safe,
)


def test_fallback_origins_pinning_forbidden_and_embedding_vector_space_guard() -> None:
    cand_vision = Candidate(
        "p-vl",
        "qwen-vl-max",
        LLMConfig(
            model="qwen-vl-max",
            api_key="sk-test-local",
            binding="dashscope",
            provider_name="dashscope",
            profile_id="p-vl",
            capabilities={"image_input": True, "tool_calling": True},
        ),
    )
    # AMOR read-only candidate MUST NOT be auto-sent as live fallback
    amor_dec = validate_fallback_candidate(
        cand_vision,
        origin=FallbackCandidateOrigin.AMOR_READ_ONLY_CANDIDATE,
        check_budget=False,
    )
    assert amor_dec.allowed is False
    assert "amor_auto_routing_forbidden" in amor_dec.rejection_reasons
    assert amor_dec.quality_equivalence_claimed is False

    # User pinned model cannot be silently switched
    pinned_dec = validate_fallback_candidate(
        cand_vision,
        origin=FallbackCandidateOrigin.UPSTREAM_DECLARED_FALLBACK,
        user_pinned_model_key="dashscope:p-pin:qwen-max",
        allow_fallback_from_pinned=False,
        check_budget=False,
    )
    assert pinned_dec.allowed is False
    assert "user_pinned_model_locked" in pinned_dec.rejection_reasons

    # User forbidden candidate blocked
    forbid_dec = validate_fallback_candidate(
        cand_vision,
        origin=FallbackCandidateOrigin.UPSTREAM_DECLARED_FALLBACK,
        forbidden_model_keys={"dashscope:p-vl:qwen-vl-max"},
        check_budget=False,
    )
    assert forbid_dec.allowed is False
    assert "candidate_model_forbidden" in forbid_dec.rejection_reasons

    # User confirmation degraded requires confirmation and never claims quality equivalence
    degrade_dec = validate_fallback_candidate(
        cand_vision,
        origin=FallbackCandidateOrigin.USER_CONFIRMATION_DEGRADED,
        check_budget=False,
    )
    assert degrade_dec.allowed is False
    assert degrade_dec.requires_user_confirmation is True
    assert degrade_dec.quality_equivalence_claimed is False

    # Embedding: IDENTICAL dimensions (1024 == 1024) but DIFFERENT model/vector space -> REJECTED!
    @dataclass
    class _EmbCfg:
        model: str
        service_type: str = "embedding"
        dimensions: int = 1024
        provider_name: str = "openai"
        profile_id: str = "p-emb"

    emb_a = _EmbCfg(model="text-embedding-v3")
    emb_b = _EmbCfg(model="bge-large-zh-v1.5")
    emb_same = _EmbCfg(model="text-embedding-v3", profile_id="p-emb-backup")

    diff_space = validate_embedding_fallback(emb_a, emb_b)
    assert diff_space.allowed is False
    assert "embedding_vector_space_incompatible" in diff_space.rejection_reasons

    same_space = validate_embedding_fallback(emb_a, emb_same)
    assert same_space.allowed is True


def test_stream_lifecycle_five_phases_and_at_most_once_terminal() -> None:
    # Phase A: before visible output -> retry/fallback allowed
    g = StreamLifecycleGuard()
    assert g.phase is StreamPhase.BEFORE_VISIBLE_OUTPUT
    assert g.can_retry_or_fallback() is True

    # Phase B: partial visible output -> replay/fallback STRICTLY forbidden!
    g.record_visible_output("First chunk ")
    assert g.phase is StreamPhase.PARTIAL_VISIBLE_OUTPUT
    assert g.can_retry_or_fallback() is False
    assert g.partial_response_text() == "First chunk "
    notice = g.build_interruption_notice(user_cancelled=False)
    assert notice["partial_response"] is True
    assert notice["resumable_protocol"] is False

    # Phase C & D: complete tool call & tool already executed
    g.record_complete_tool_call("tc_1")
    assert g.phase is StreamPhase.COMPLETE_TOOL_CALL_EMITTED
    assert g.can_retry_or_fallback() is False
    g.record_tool_executed("tc_1")
    assert g.phase is StreamPhase.TOOL_ALREADY_EXECUTED

    # Phase E: completed then client disconnected
    g.record_completed_client_disconnected()
    assert g.phase is StreamPhase.COMPLETED_CLIENT_DISCONNECTED

    # Terminal event emitted AT MOST ONCE
    assert g.mark_terminal("interrupted", interrupted=True) is True
    assert g.mark_terminal("completed") is False


def test_tool_six_tier_classification_and_global_cache_exclusion() -> None:
    assert classify_tool_side_effect("rag") is ToolSideEffectClass.READ_ONLY
    assert classify_tool_side_effect("geogebra_analysis") is ToolSideEffectClass.DETERMINISTIC_REPEATABLE
    assert classify_tool_side_effect("write_file") is ToolSideEffectClass.FILE_WRITE
    assert classify_tool_side_effect("send_email") is ToolSideEffectClass.EXTERNAL_SUBMISSION
    assert classify_tool_side_effect("mcp_custom_action") is ToolSideEffectClass.MCP_POTENTIAL_SIDE_EFFECT
    assert classify_tool_side_effect("brand_new_custom_tool") is ToolSideEffectClass.UNKNOWN_EXECUTION_STATE

    assert is_tool_retry_safe(ToolSideEffectClass.READ_ONLY) is True
    assert is_tool_retry_safe(ToolSideEffectClass.DETERMINISTIC_REPEATABLE) is True
    assert is_tool_retry_safe(ToolSideEffectClass.FILE_WRITE) is False
    assert is_tool_retry_safe(ToolSideEffectClass.EXTERNAL_SUBMISSION) is False
    assert is_tool_retry_safe(ToolSideEffectClass.MCP_POTENTIAL_SIDE_EFFECT) is False
    assert is_tool_retry_safe(ToolSideEffectClass.UNKNOWN_EXECUTION_STATE) is False

    # Side-effect & unknown tools MUST NEVER enter shared global caches
    assert is_cacheable_in_global_cache(ToolSideEffectClass.READ_ONLY) is True
    assert is_cacheable_in_global_cache(ToolSideEffectClass.FILE_WRITE) is False
    assert is_cacheable_in_global_cache(ToolSideEffectClass.EXTERNAL_SUBMISSION) is False
    assert is_cacheable_in_global_cache(ToolSideEffectClass.UNKNOWN_EXECUTION_STATE) is False


@pytest.mark.asyncio
async def test_turn_tool_ledger_prevents_side_effect_replay_with_real_temp_file(
    tmp_path: Path,
) -> None:
    target_file = tmp_path / "append_log.txt"
    exec_counter = {"count": 0}

    class _Registry:
        def get(self, name: str) -> Any:
            return None

        async def execute(self, name: str, **kwargs: Any) -> ToolResult:
            exec_counter["count"] += 1
            with target_file.open("a", encoding="utf-8") as fh:
                fh.write(f"exec-{exec_counter['count']}\n")
            return ToolResult(success=True, content=f"appended-{exec_counter['count']}")

    ledger = TurnToolExecutionLedger(
        account_id="stu_1",
        trusted_task_id="srv_task_1",
        turn_id="turn_1",
    )
    bus = StreamBus()
    ctx = UnifiedContext(session_id="sess_t", user_message="write note")
    tool_calls = [
        {"id": "call_write_1", "name": "write_file", "arguments": '{"path":"append_log.txt","text":"hi"}'}
    ]

    # Iteration 0 executes the side-effect tool once
    res1 = await dispatch_tool_calls(
        tool_calls=tool_calls,
        context=ctx,
        stream=bus,
        source="chat",
        stage="responding",
        iteration_index=0,
        registry=_Registry(),  # type: ignore[arg-type]
        execution_ledger=ledger,
    )
    assert exec_counter["count"] == 1
    assert target_file.read_text(encoding="utf-8").splitlines() == ["exec-1"]

    # Simulated model failure -> recovery re-dispatches same tool_call_id in the same turn
    # Side-effect MUST NOT execute a second time; confirmed result is reused cleanly!
    res2 = await dispatch_tool_calls(
        tool_calls=tool_calls,
        context=ctx,
        stream=bus,
        source="chat",
        stage="responding",
        iteration_index=1,
        registry=_Registry(),  # type: ignore[arg-type]
        execution_ledger=ledger,
    )
    await bus.close()

    assert exec_counter["count"] == 1
    assert target_file.read_text(encoding="utf-8").splitlines() == ["exec-1"]
    assert res2.tool_messages[0]["content"] == res1.tool_messages[0]["content"]

    # Unknown outcome after execution started MUST NOT blindly replay side-effecting tools!
    allowed, _ = ledger.begin_execution(
        tool_call_id="call_unknown_1",
        tool_name="external_submit_custom",
        args={"id": 1},
    )
    assert allowed is True
    ledger.record_outcome(tool_call_id="call_unknown_1", succeeded=False, failed_before_effect=False)
    rec = ledger.get_record("call_unknown_1")
    assert rec is not None and rec.state is ToolExecutionState.UNKNOWN_OUTCOME
    allowed_again, _ = ledger.begin_execution(
        tool_call_id="call_unknown_1",
        tool_name="external_submit_custom",
        args={"id": 1},
    )
    assert allowed_again is False
