#!/usr/bin/env python
"""Explicit LIVE Agent smoke test using the running local DeepTutor."""

from __future__ import annotations

import asyncio
import json
import os
from pathlib import Path
import time

import websockets


ROOT = Path(__file__).resolve().parents[2]
OUTPUT = ROOT / "docs-cn" / "phase-01" / "live-agent-evidence.json"


async def main() -> int:
    if os.environ.get("DEEPTUTOR_RUN_LIVE") != "1":
        print("LIVE test skipped: set DEEPTUTOR_RUN_LIVE=1 explicitly.")
        return 0

    prompt = (
        "这是 Phase 01 的工具回归。请先调用 workspace_list 工具，参数 "
        "depth=1、limit=20，然后只根据工具返回结果说明当前工作区根目录的条目。"
    )
    started = time.perf_counter()
    first_content = None
    answer: list[str] = []
    trace: list[dict[str, object]] = []
    session_id = None
    turn_id = None
    terminal = None
    usage = None

    async with websockets.connect(
        "ws://127.0.0.1:8001/ws",
        open_timeout=15,
        close_timeout=5,
        max_size=16_000_000,
    ) as socket:
        await socket.send(
            json.dumps(
                {
                    "type": "start_turn",
                    "protocol_version": "2.0",
                    "content": prompt,
                    "capability": "chat",
                    "tools": ["workspace_list"],
                },
                ensure_ascii=False,
            )
        )
        while True:
            event = json.loads(await asyncio.wait_for(socket.recv(), timeout=180))
            session_id = event.get("session_id") or session_id
            turn_id = event.get("turn_id") or turn_id
            metadata = event.get("metadata") or {}
            if event.get("type") == "content":
                if first_content is None:
                    first_content = time.perf_counter()
                answer.append(str(event.get("content") or ""))
            if event.get("type") in {"tool_call", "tool_result"}:
                trace.append(
                    {
                        "type": event.get("type"),
                        "tool_name": metadata.get("tool_name") or metadata.get("name"),
                        "content": str(event.get("content") or "")[:4000],
                    }
                )
            if event.get("type") == "done":
                usage = metadata.get("usage_summary")
            if event.get("type") in {"done", "error", "protocol_error"}:
                terminal = event.get("type")
                break

    finished = time.perf_counter()
    result = {
        "mode": "LIVE",
        "session_id": session_id,
        "turn_id": turn_id,
        "terminal": terminal,
        "tool_calls": [item for item in trace if item["type"] == "tool_call"],
        "tool_results": [item for item in trace if item["type"] == "tool_result"],
        "answer": "".join(answer),
        "ttft_ms": (
            round((first_content - started) * 1000, 1) if first_content is not None else None
        ),
        "total_ms": round((finished - started) * 1000, 1),
        "usage_summary": usage,
    }
    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    OUTPUT.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(result, ensure_ascii=False, indent=2))
    ok = (
        terminal == "done"
        and any(item["tool_name"] == "workspace_list" for item in result["tool_calls"])
        and any(item["tool_name"] == "workspace_list" for item in result["tool_results"])
        and bool(result["answer"].strip())
    )
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
