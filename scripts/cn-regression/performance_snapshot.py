#!/usr/bin/env python
"""Collect a non-destructive local performance and usage snapshot."""

from __future__ import annotations

import json
from pathlib import Path
import sqlite3
import statistics
import time

import psutil
import requests


ROOT = Path(__file__).resolve().parents[2]
OUTPUT = ROOT / "docs-cn" / "phase-01" / "performance-evidence.json"
API = "http://127.0.0.1:8001"
WEB = "http://127.0.0.1:3782"
PHASE01_USAGE_CUTOFF = 1_796_560_000
USAGE_DB = ROOT / "data" / "user" / "usage.sqlite3"


def timed_get(url: str, count: int) -> dict[str, float | int | str]:
    samples: list[float] = []
    status = None
    for _ in range(count):
        started = time.perf_counter()
        response = requests.get(url, timeout=20)
        samples.append((time.perf_counter() - started) * 1000)
        status = response.status_code
        response.raise_for_status()
    return {
        "url": url,
        "samples": count,
        "status": status,
        "average_ms": round(statistics.mean(samples), 1),
        "p95_ms": round(sorted(samples)[max(0, int(len(samples) * 0.95) - 1)], 1),
        "min_ms": round(min(samples), 1),
        "max_ms": round(max(samples), 1),
    }


def session_usage(session_id: str) -> dict | None:
    response = requests.get(f"{API}/api/sessions/{session_id}", timeout=20)
    if not response.ok:
        return None
    data = response.json()
    for message in reversed(data.get("messages", [])):
        for event in reversed(message.get("events") or []):
            if event.get("type") == "done":
                return {
                    "session_id": session_id,
                    "status": data.get("status"),
                    "usage": (event.get("metadata") or {}).get("usage_summary"),
                }
    return None


def process_memory() -> dict:
    launcher = json.loads(
        (ROOT / "data" / "user" / "runtime" / "launcher.json").read_text(encoding="utf-8")
    )
    root = psutil.Process(int(launcher["pid"]))
    processes = [root, *root.children(recursive=True)]
    rows = []
    for process in processes:
        try:
            rows.append(
                {
                    "pid": process.pid,
                    "name": process.name(),
                    "rss_mb": round(process.memory_info().rss / (1024 * 1024), 1),
                }
            )
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            continue
    return {
        "launcher_pid": launcher["pid"],
        "launcher_status": launcher.get("status"),
        "startup_seconds": round(
            max(0, float(launcher.get("ready_at") or 0) - float(launcher["started_at"])),
            2,
        )
        if launcher.get("ready_at")
        else None,
        "processes": rows,
        "total_rss_mb": round(sum(row["rss_mb"] for row in rows), 1),
    }


def llm_usage_ledger() -> dict:
    """Return sanitized usage rows from the application's local ledger."""

    connection = sqlite3.connect(f"file:{USAGE_DB.as_posix()}?mode=ro", uri=True)
    try:
        rows = connection.execute(
            """
            SELECT started_at, session_id, source, usage_json
            FROM llm_calls
            WHERE started_at >= ?
            ORDER BY started_at
            """,
            (PHASE01_USAGE_CUTOFF,),
        ).fetchall()
    finally:
        connection.close()

    totals = {
        "calls": 0,
        "prompt_tokens": 0,
        "completion_tokens": 0,
        "total_tokens": 0,
        "cache_read_input_tokens": 0,
    }
    by_session: dict[str, dict[str, int]] = {}
    by_model: dict[str, int] = {}
    first_at = None
    last_at = None
    for started_at, session_id, source, usage_json in rows:
        usage = json.loads(usage_json)
        totals["calls"] += 1
        for key in (
            "prompt_tokens",
            "completion_tokens",
            "total_tokens",
            "cache_read_input_tokens",
        ):
            totals[key] += int(usage.get(key) or 0)
        label = session_id or "(blank)"
        bucket = by_session.setdefault(
            label,
            {"calls": 0, "total_tokens": 0, "source": source or "(blank)"},
        )
        bucket["calls"] += 1
        bucket["total_tokens"] += int(usage.get("total_tokens") or 0)
        model = str(usage.get("model") or "(unknown)")
        by_model[model] = by_model.get(model, 0) + 1
        first_at = started_at if first_at is None else min(first_at, started_at)
        last_at = started_at if last_at is None else max(last_at, started_at)

    return {
        "source": "data/user/usage.sqlite3",
        "cutoff_epoch": PHASE01_USAGE_CUTOFF,
        "first_started_at": first_at,
        "last_started_at": last_at,
        "totals": totals,
        "by_model": by_model,
        "by_session": by_session,
        "blank_session_calls": totals["calls"] - sum(
            1 for _started_at, session_id, *_ in rows if session_id
        ),
        "twelve_call_limit_breached": totals["calls"] > 12,
        "note": (
            "The ledger stores no prompt text. Blank-session rows cannot be attributed "
            "more narrowly without inventing provenance."
        ),
    }


def main() -> int:
    ui_path = ROOT / "docs-cn" / "phase-01" / "ui-baseline.json"
    ui = json.loads(ui_path.read_text(encoding="utf-8")) if ui_path.exists() else None
    live_path = ROOT / "docs-cn" / "phase-01" / "live-agent-evidence.json"
    live = json.loads(live_path.read_text(encoding="utf-8")) if live_path.exists() else None
    upload_path = ROOT / "docs-cn" / "phase-01" / "web-upload-evidence.json"
    upload = json.loads(upload_path.read_text(encoding="utf-8")) if upload_path.exists() else None

    ledger = llm_usage_ledger()
    result = {
        "generatedAt": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "runtime": process_memory(),
        "api_latency": [
            timed_get(f"{API}/health/ready", 20),
            timed_get(f"{API}/api/settings", 10),
            timed_get(f"{API}/api/sessions?limit=20&offset=0", 10),
        ],
        "frontend_navigation_ms": (
            {
                item["name"]: item["navigationMs"]
                for item in ui.get("pages", [])
                if item.get("viewport", {}).get("id") == "desktop"
            }
            if ui
            else None
        ),
        "model_usage": {
            "live_agent": {
                "ttft_ms": live.get("ttft_ms"),
                "total_ms": live.get("total_ms"),
                "usage": live.get("usage_summary"),
            }
            if live
            else None,
            "phase01_rag": session_usage("unified_1796562135510_edb2acb4"),
        },
        "usage_accounting": {
            "explicit_live_agent_model_calls": (
                (live.get("usage_summary") or {}).get("total_calls") if live else None
            ),
            "explicit_phase01_rag_model_calls": (
                (session_usage("unified_1796562135510_edb2acb4") or {})
                .get("usage", {})
                .get("total_calls")
            ),
            "embedding_requests": None,
            "unexpected_offline_suite_model_activity": (
                "An earlier full-suite attempt unexpectedly reached the provider. "
                "The local ledger now records the calls but does not retain enough "
                "attribution to separate every background/test path."
            ),
            "twelve_request_budget_claim": (
                "BREACHED" if ledger["twelve_call_limit_breached"] else "WITHIN_LIMIT"
            ),
        },
        "phase01_llm_usage_ledger": ledger,
        "embedding": {
            "web_upload_project": "phase01-web-upload",
            "embedding_model": upload.get("metadata", {}).get("metadata", {}).get("embedding_model")
            if upload
            else None,
            "embedding_dimension": upload.get("metadata", {})
            .get("metadata", {})
            .get("embedding_dim")
            if upload
            else None,
            "index_created_at": upload.get("metadata", {})
            .get("statistics", {})
            .get("index_versions", [{}])[0]
            .get("created_at")
            if upload
            else None,
            "index_published_at": upload.get("metadata", {})
            .get("metadata", {})
            .get("last_indexed_at")
            if upload
            else None,
        },
        "notes": [
            "Local timings are single-machine and not a production capacity benchmark.",
            "Model prices are not included because no provider billing statement was used.",
            "The Phase 01 usage ledger contains calls from explicit acceptance, browser/agent "
            "background paths, and an earlier accidental full-suite provider attempt. The "
            "recorded count exceeds the 12-call planning limit; this evidence does not hide it.",
            "Final offline regression modes block non-loopback sockets and use placeholder "
            "provider keys. LIVE is explicit and is not run automatically.",
        ],
    }
    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    OUTPUT.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
