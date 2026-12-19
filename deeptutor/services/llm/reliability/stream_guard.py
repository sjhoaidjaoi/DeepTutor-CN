"""Streaming interruption protection & terminal-event guard (Task 02.6.8).

Tracks the 5 streaming lifecycle phases:
A. BEFORE_VISIBLE_OUTPUT
B. PARTIAL_VISIBLE_OUTPUT
C. COMPLETE_TOOL_CALL_EMITTED
D. TOOL_ALREADY_EXECUTED
E. COMPLETED_CLIENT_DISCONNECTED
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Any


class StreamPhase(str, Enum):
    BEFORE_VISIBLE_OUTPUT = "BEFORE_VISIBLE_OUTPUT"
    PARTIAL_VISIBLE_OUTPUT = "PARTIAL_VISIBLE_OUTPUT"
    COMPLETE_TOOL_CALL_EMITTED = "COMPLETE_TOOL_CALL_EMITTED"
    TOOL_ALREADY_EXECUTED = "TOOL_ALREADY_EXECUTED"
    COMPLETED_CLIENT_DISCONNECTED = "COMPLETED_CLIENT_DISCONNECTED"


@dataclass
class StreamLifecycleGuard:
    """State machine enforcing safe retry/fallback boundaries during streaming."""

    phase: StreamPhase = StreamPhase.BEFORE_VISIBLE_OUTPUT
    emitted_chars: int = 0
    partial_chunks: list[str] = field(default_factory=list)
    completed_tool_call_ids: list[str] = field(default_factory=list)
    executed_tool_call_ids: list[str] = field(default_factory=list)
    terminal_emitted: bool = False
    terminal_kind: str = ""
    finish_reason: str = ""
    interrupted: bool = False
    cancellation_status: str = "none"

    def record_visible_output(self, chunk: str) -> None:
        if not chunk:
            return
        self.emitted_chars += len(chunk)
        self.partial_chunks.append(chunk)
        if self.phase is StreamPhase.BEFORE_VISIBLE_OUTPUT:
            self.phase = StreamPhase.PARTIAL_VISIBLE_OUTPUT

    def record_complete_tool_call(self, tool_call_id: str) -> None:
        if tool_call_id and tool_call_id not in self.completed_tool_call_ids:
            self.completed_tool_call_ids.append(tool_call_id)
        if self.phase in {StreamPhase.BEFORE_VISIBLE_OUTPUT, StreamPhase.PARTIAL_VISIBLE_OUTPUT}:
            self.phase = StreamPhase.COMPLETE_TOOL_CALL_EMITTED

    def record_tool_executed(self, tool_call_id: str) -> None:
        if tool_call_id and tool_call_id not in self.executed_tool_call_ids:
            self.executed_tool_call_ids.append(tool_call_id)
        if self.phase is not StreamPhase.COMPLETED_CLIENT_DISCONNECTED:
            self.phase = StreamPhase.TOOL_ALREADY_EXECUTED

    def record_completed_client_disconnected(self) -> None:
        self.phase = StreamPhase.COMPLETED_CLIENT_DISCONNECTED

    def can_retry_or_fallback(self) -> bool:
        """Only pre-output failures are safe for automatic replay or fallback."""
        return self.phase is StreamPhase.BEFORE_VISIBLE_OUTPUT and self.emitted_chars == 0

    def partial_response_text(self) -> str:
        return "".join(self.partial_chunks)

    def mark_terminal(
        self,
        kind: str,
        *,
        finish_reason: str = "",
        interrupted: bool = False,
        cancellation_status: str = "none",
    ) -> bool:
        """Idempotently claim the single terminal event slot."""
        if self.terminal_emitted:
            return False
        self.terminal_emitted = True
        self.terminal_kind = kind
        self.finish_reason = finish_reason
        self.interrupted = interrupted
        self.cancellation_status = cancellation_status
        return True

    def build_interruption_notice(self, *, user_cancelled: bool = False) -> dict[str, Any]:
        """Return an honest, non-fabricated interruption summary."""
        reason = "USER_CANCELLED" if user_cancelled else "STREAM_INTERRUPTED"
        return {
            "complete": False,
            "partial_response": self.emitted_chars > 0 or bool(self.completed_tool_call_ids),
            "emitted_chars": self.emitted_chars,
            "phase": self.phase.value,
            "interruption_reason": reason,
            "resumable_protocol": False,
            "recommended_action": (
                "请求已取消，已保留已接收的部分内容。"
                if user_cancelled
                else "流式连接已中断且上游未提供断点续传协议，已保留部分输出；请确认后手动重试。"
            ),
        }


__all__ = ["StreamLifecycleGuard", "StreamPhase"]
