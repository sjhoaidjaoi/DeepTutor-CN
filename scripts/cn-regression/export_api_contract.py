#!/usr/bin/env python
"""Export a compact, versioned API contract summary for future clients."""

from __future__ import annotations

import json
from pathlib import Path

import requests


ROOT = Path(__file__).resolve().parents[2]
OUTPUT = ROOT / "docs-cn" / "phase-01" / "api-contract-summary.json"
PROTOCOL_SCHEMA = ROOT / "web" / "contracts" / "schema" / "turn-protocol.json"

CATEGORIES = {
    "auth": ("/api/auth",),
    "sessions": ("/api/sessions",),
    "files": ("/files/", "/api/files", "/api/file-library"),
    "knowledge": ("/api/knowledge-bases",),
    "settings_models": ("/api/settings",),
    "workspace": ("/api/workspace", "/api/settings/workspace", "/files/workspace-items"),
    "tasks_calendar": ("/api/task-board", "/api/calendar"),
    "capabilities_tools": ("/api/capabilities", "/api/tools", "/api/modules"),
    "learning": (
        "/api/mastery-paths",
        "/api/notebooks",
        "/api/practice",
        "/api/reading",
    ),
}


def category_for(path: str) -> str:
    for category, prefixes in CATEGORIES.items():
        if any(path == prefix or path.startswith(prefix) for prefix in prefixes):
            return category
    return "other"


def main() -> int:
    response = requests.get("http://127.0.0.1:8001/openapi.json", timeout=30)
    response.raise_for_status()
    openapi = response.json()
    operations = []
    category_counts: dict[str, int] = {}
    for route, methods in openapi.get("paths", {}).items():
        for method, operation in methods.items():
            if method.lower() not in {"get", "post", "put", "patch", "delete"}:
                continue
            category = category_for(route)
            category_counts[category] = category_counts.get(category, 0) + 1
            operations.append(
                {
                    "method": method.upper(),
                    "path": route,
                    "operation_id": operation.get("operationId"),
                    "category": category,
                }
            )

    protocol = json.loads(PROTOCOL_SCHEMA.read_text(encoding="utf-8"))
    definitions = protocol.get("$defs", {})
    preferred = (
        "StartTurnCommand",
        "SubscribeTurnCommand",
        "SubscribeSessionCommand",
        "ResumeTurnCommand",
        "UnsubscribeCommand",
        "CancelTurnCommand",
        "RegenerateCommand",
        "SubmitUserReplyCommand",
        "UserInputCommand",
        "CheckActiveTurnCommand",
        "PingCommand",
    )
    stream_event_type = definitions.get("StreamEventType", {})
    event_types = stream_event_type.get("enum", [])
    summary = {
        "openapi": {
            "title": openapi.get("info", {}).get("title"),
            "version": openapi.get("info", {}).get("version"),
            "path_count": len(openapi.get("paths", {})),
            "operation_count": len(operations),
            "category_counts": category_counts,
            "operations": operations,
        },
        "websocket": {
            "endpoints": [
                "/ws",
                "/ws/books",
                "/ws/knowledge-bases/{kb_name}/progress",
                "/ws/mastery-paths",
                "/ws/{partner_id}",
                "/ws/{group_id}",
                "/ws/mimic",
                "/ws/generate",
                "/questions/judge",
            ],
            "protocol_version": "2.0",
            "client_commands": [name for name in preferred if name in definitions],
            "stream_event_types": event_types,
            "authentication": "Same-origin session cookie when auth is enabled; disabled by default in this local development runtime.",
            "reconnect": "The unified /ws client supports durable turn/session replay through seq cursors and subscribe_turn/subscribe_session.",
            "cancellation": "cancel_turn requires a turn_id and command_id and returns command_ack.",
        },
        "mobile_notes": {
            "auth": "Use the existing auth status/login/device-handshake endpoints; do not embed provider credentials.",
            "session_api": "List and load sessions through /api/sessions.",
            "upload": "Use the canonical knowledge-base upload proxy route with multipart form data.",
            "agent": "Use WebSocket /ws with protocol_version 2.0 and immutable command IDs.",
            "files": "Use returned attachment/file URLs and preserve workspace query scope.",
            "limitations": [
                "Android client is not implemented in Phase 01.",
                "WebSocket events are not fully represented by OpenAPI and must use the generated turn protocol schema.",
            ],
        },
    }
    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    OUTPUT.write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(
        json.dumps(
            {
                "output": str(OUTPUT),
                "paths": summary["openapi"]["path_count"],
                "operations": summary["openapi"]["operation_count"],
                "categories": category_counts,
                "commands": len(summary["websocket"]["client_commands"]),
                "events": len(event_types),
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
