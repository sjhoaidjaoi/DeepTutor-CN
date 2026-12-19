"""Tool side-effect classification & turn-scoped execution guard (Task 02.6.9).

Prevents blind replay of side-effecting or unknown-state tools when a model
call fails later in a turn, while safely reusing confirmed read-only or
same-turn tool results without putting side-effect tools into global caches.
"""

from __future__ import annotations

from collections import OrderedDict
from collections.abc import Mapping
from dataclasses import dataclass
from enum import Enum
import hashlib
import json
import threading
from typing import Any


class ToolSideEffectClass(str, Enum):
    """6-tier side-effect classification for tool execution & retry safety."""

    READ_ONLY = "READ_ONLY"
    DETERMINISTIC_REPEATABLE = "DETERMINISTIC_REPEATABLE"
    FILE_WRITE = "FILE_WRITE"
    EXTERNAL_SUBMISSION = "EXTERNAL_SUBMISSION"
    MCP_POTENTIAL_SIDE_EFFECT = "MCP_POTENTIAL_SIDE_EFFECT"
    UNKNOWN_EXECUTION_STATE = "UNKNOWN_EXECUTION_STATE"


class ToolExecutionState(str, Enum):
    PENDING = "PENDING"
    RUNNING = "RUNNING"
    SUCCEEDED = "SUCCEEDED"
    FAILED_BEFORE_EFFECT = "FAILED_BEFORE_EFFECT"
    UNKNOWN_OUTCOME = "UNKNOWN_OUTCOME"


_READ_ONLY_TOOLS = frozenset(
    {
        "rag",
        "web_search",
        "paper_search",
        "zotero_search",
        "read_file",
        "read_skill",
        "memory_search",
        "notebook_read",
        "notebook_list",
        "list_files",
        "grep",
        "glob",
        "workspace_list",
        "workspace_read",
        "mastery_status",
        "mastery_overview",
        "ask_user",
    }
)

_DETERMINISTIC_REPEATABLE_TOOLS = frozenset(
    {
        "geogebra_analysis",
        "brainstorm",
        "reason",
    }
)

_FILE_WRITE_TOOLS = frozenset(
    {
        "write_file",
        "edit_file",
        "delete_file",
        "exec",
        "workspace_export",
        "workspace_write",
        "notebook_write",
        "notebook_create",
        "notebook_update",
        "notebook_delete",
        "memory_write",
        "memory_update",
        "imagegen",
        "videogen",
    }
)

_EXTERNAL_SUBMISSION_TOOLS = frozenset(
    {
        "send_email",
        "post_message",
        "partner_send",
        "git_push",
        "http_post",
        "webhook_send",
        "submit_assignment",
    }
)


def classify_tool_side_effect(
    tool_name: str,
    tool_metadata: Mapping[str, Any] | None = None,
) -> ToolSideEffectClass:
    """Classify a tool conservatively; unknown tools default to UNKNOWN_EXECUTION_STATE."""
    norm = str(tool_name or "").strip().lower()
    meta = tool_metadata if isinstance(tool_metadata, Mapping) else {}
    explicit = str(meta.get("side_effect_class") or "").strip().upper()
    if explicit:
        try:
            return ToolSideEffectClass(explicit)
        except ValueError:
            pass
    if meta.get("read_only") is True and not norm.startswith("mcp_"):
        return ToolSideEffectClass.READ_ONLY
    if norm in _READ_ONLY_TOOLS:
        return ToolSideEffectClass.READ_ONLY
    if norm in _DETERMINISTIC_REPEATABLE_TOOLS:
        return ToolSideEffectClass.DETERMINISTIC_REPEATABLE
    if norm in _FILE_WRITE_TOOLS:
        return ToolSideEffectClass.FILE_WRITE
    if norm in _EXTERNAL_SUBMISSION_TOOLS:
        return ToolSideEffectClass.EXTERNAL_SUBMISSION
    if norm.startswith("mcp_"):
        if meta.get("verified_read_only") is True:
            return ToolSideEffectClass.READ_ONLY
        return ToolSideEffectClass.MCP_POTENTIAL_SIDE_EFFECT
    return ToolSideEffectClass.UNKNOWN_EXECUTION_STATE


def is_tool_retry_safe(
    side_effect_class: ToolSideEffectClass,
    *,
    execution_started: bool = True,
) -> bool:
    """Only READ_ONLY and DETERMINISTIC_REPEATABLE are safe to retry once started."""
    if not execution_started:
        return True
    return side_effect_class in {
        ToolSideEffectClass.READ_ONLY,
        ToolSideEffectClass.DETERMINISTIC_REPEATABLE,
    }


def _args_digest(args: Any) -> str:
    try:
        serialized = json.dumps(args or {}, sort_keys=True, ensure_ascii=False, default=str)
    except Exception:
        serialized = str(args)
    return hashlib.sha256(serialized.encode("utf-8", errors="replace")).hexdigest()[:16]


@dataclass
class ToolExecutionRecord:
    account_id: str
    trusted_task_id: str
    turn_id: str
    tool_call_id: str
    tool_name: str
    args_digest: str
    side_effect_class: ToolSideEffectClass
    state: ToolExecutionState
    result_payload: dict[str, Any] | None = None


class TurnToolExecutionLedger:
    """Turn-scoped tool execution ledger preventing side-effect replay on model retry.

    Bounded at ``max_entries`` and strictly isolated by
    ``(account_id, trusted_task_id, turn_id, tool_call_id)``.
    Side-effecting tools are NEVER exported to cross-request global caches.
    """

    def __init__(
        self,
        *,
        account_id: str,
        trusted_task_id: str,
        turn_id: str,
        max_entries: int = 256,
    ) -> None:
        self.account_id = str(account_id or "").strip()
        self.trusted_task_id = str(trusted_task_id or "").strip()
        self.turn_id = str(turn_id or "").strip()
        self._max_entries = max(16, int(max_entries))
        self._lock = threading.Lock()
        self._records: OrderedDict[tuple[str, str, str, str], ToolExecutionRecord] = OrderedDict()

    def _key(self, tool_call_id: str) -> tuple[str, str, str, str]:
        return (self.account_id, self.trusted_task_id, self.turn_id, str(tool_call_id or "").strip())

    def begin_execution(
        self,
        *,
        tool_call_id: str,
        tool_name: str,
        args: Any,
        tool_metadata: Mapping[str, Any] | None = None,
    ) -> tuple[bool, ToolExecutionRecord]:
        """Check whether ``tool_call_id`` may execute; returns ``(allowed, record)``."""
        side_effect = classify_tool_side_effect(tool_name, tool_metadata)
        digest = _args_digest(args)
        key = self._key(tool_call_id)
        with self._lock:
            existing = self._records.get(key)
            if existing is not None:
                self._records.move_to_end(key)
                if existing.state in {
                    ToolExecutionState.SUCCEEDED,
                    ToolExecutionState.RUNNING,
                    ToolExecutionState.UNKNOWN_OUTCOME,
                }:
                    return False, existing
                if existing.state is ToolExecutionState.FAILED_BEFORE_EFFECT and not is_tool_retry_safe(
                    side_effect, execution_started=False
                ):
                    return False, existing
            record = ToolExecutionRecord(
                account_id=self.account_id,
                trusted_task_id=self.trusted_task_id,
                turn_id=self.turn_id,
                tool_call_id=str(tool_call_id or ""),
                tool_name=tool_name,
                args_digest=digest,
                side_effect_class=side_effect,
                state=ToolExecutionState.RUNNING,
            )
            self._records[key] = record
            while len(self._records) > self._max_entries:
                self._records.popitem(last=False)
            return True, record

    def record_outcome(
        self,
        *,
        tool_call_id: str,
        succeeded: bool,
        result_payload: dict[str, Any] | None = None,
        failed_before_effect: bool = False,
    ) -> None:
        key = self._key(tool_call_id)
        with self._lock:
            rec = self._records.get(key)
            if rec is None:
                return
            if succeeded:
                rec.state = ToolExecutionState.SUCCEEDED
                rec.result_payload = dict(result_payload) if result_payload is not None else None
            elif failed_before_effect:
                rec.state = ToolExecutionState.FAILED_BEFORE_EFFECT
            else:
                rec.state = ToolExecutionState.UNKNOWN_OUTCOME

    def lookup_reusable_result(self, tool_call_id: str) -> dict[str, Any] | None:
        """Return confirmed result ONLY within the same turn scope."""
        key = self._key(tool_call_id)
        with self._lock:
            rec = self._records.get(key)
            if rec is None or rec.state is not ToolExecutionState.SUCCEEDED:
                return None
            return dict(rec.result_payload) if rec.result_payload is not None else None

    def get_record(self, tool_call_id: str) -> ToolExecutionRecord | None:
        key = self._key(tool_call_id)
        with self._lock:
            return self._records.get(key)


def is_cacheable_in_global_cache(side_effect_class: ToolSideEffectClass) -> bool:
    """Side-effecting and unknown tools MUST NEVER enter shared result caches."""
    return side_effect_class in {
        ToolSideEffectClass.READ_ONLY,
        ToolSideEffectClass.DETERMINISTIC_REPEATABLE,
    }


__all__ = [
    "ToolExecutionRecord",
    "ToolExecutionState",
    "ToolSideEffectClass",
    "TurnToolExecutionLedger",
    "classify_tool_side_effect",
    "is_cacheable_in_global_cache",
    "is_tool_retry_safe",
]
