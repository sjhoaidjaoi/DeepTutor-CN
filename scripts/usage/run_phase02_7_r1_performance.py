"""Phase 02.7-R1: same-method scale benchmark for the usage overview query."""

from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal
import json
import os
from pathlib import Path
import platform
import statistics
import sys
import tempfile
import time
import tracemalloc

REPO_ROOT = Path(__file__).resolve().parents[2]
OUT_DIR = REPO_ROOT / "docs-cn" / "phase-02-7-r1"
BEFORE_PATH = REPO_ROOT / "docs-cn" / "phase-02-7" / "logs" / "performance-security-results.json"


def _percentile(samples: list[float], p: float) -> float:
    if not samples:
        return 0.0
    ordered = sorted(samples)
    k = (len(ordered) - 1) * (p / 100.0)
    f = int(k)
    c = min(f + 1, len(ordered) - 1)
    if f == c:
        return round(ordered[f], 3)
    return round(ordered[f] + (ordered[c] - ordered[f]) * (k - f), 3)


def _measure(fn, iterations: int) -> dict:
    latencies: list[float] = []
    tracemalloc.start()
    try:
        for _ in range(iterations):
            started = time.perf_counter()
            fn()
            latencies.append((time.perf_counter() - started) * 1000.0)
        _, peak = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()
    return {
        "iterations": iterations,
        "p50_ms": round(statistics.median(latencies), 3),
        "p95_ms": _percentile(latencies, 95.0),
        "peak_memory_mb": round(peak / (1024 * 1024), 3),
    }


def _seed(db_path: Path, user_root: Path, n_rows: int, base_ts: float):
    from deeptutor.services.llm import pricing, request_budget

    pricing.save_custom_price_rule(
        pricing.ModelPriceRule(
            rule_id="r1-perf-qwen",
            version_id="v1",
            canonical_model_key="dashscope:cn-main:qwen-plus",
            provider_id="dashscope",
            profile_id="cn-main",
            vendor_model_id="qwen-plus",
            input_price=Decimal("2"),
            output_price=Decimal("6"),
            currency="CNY",
            price_unit="per_1m_tokens",
            pricing_mode=pricing.PricingMode.FLAT,
            effective_from="2025-01-01T00:00:00Z",
        ),
        user_root=user_root,
    )
    conn = request_budget._connect(db_path)
    try:
        conn.execute("BEGIN IMMEDIATE")
        request_budget._ensure_db(conn)
        batch = []
        for idx in range(n_rows):
            rid = f"r1_perf_{n_rows}_{idx}"
            ts = base_ts - (idx % 20) * 3600.0
            prompt = 500 + (idx % 100)
            completion = 200 + (idx % 50)
            batch.append(
                (
                    rid, rid, "", ts, ts + 0.01, ts + 0.25,
                    "perf_user", "perf_user", f"sess_{idx % 10}", f"turn_{idx}", f"task_{idx % 50}",
                    "dashscope", "qwen-plus", "cn-main", "dashscope:cn-main:qwen-plus",
                    "llm", "chat", idx % 5 == 0, idx % 10 == 0, 0,
                    0, "normal", "", "exact_network", "success", 200,
                    "exact_network_sent", "provider", prompt, completion, prompt + completion,
                    0, 0, 0, ("course_qa" if idx % 2 == 0 else "coding_assist"), 0,
                )
            )
        conn.executemany(
            """INSERT INTO model_request_events (
                request_id, logical_request_id, parent_request_id, reserved_at, sent_at, finished_at,
                owner_id, user_id, session_id, turn_id, task_id,
                provider_id, model_id, profile_id, canonical_model_key, service_type, source,
                background, retry, fallback, test_mode, runtime_mode, test_run_id, budget_precision,
                status, http_status, sent_evidence, token_usage_source,
                prompt_tokens, completion_tokens, total_tokens,
                cache_read_input_tokens, cache_creation_input_tokens, reasoning_tokens,
                task_kind, attempt_index
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            batch,
        )
        conn.execute("COMMIT")
    finally:
        conn.close()


def main() -> int:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    base_ts = datetime.now(timezone.utc).timestamp()
    benchmarks = []
    with tempfile.TemporaryDirectory(prefix="p027r1_perf_") as tmp:
        home = Path(tmp)
        os.environ["DEEPTUTOR_HOME"] = str(home)
        os.environ["DEEPTUTOR_MODEL_RUNTIME_MODE"] = "offline_test"
        if str(REPO_ROOT) not in sys.path:
            sys.path.insert(0, str(REPO_ROOT))
        from deeptutor.services.llm import usage_accounting

        for n_rows, iterations in ((100, 5), (1000, 5), (10000, 3)):
            case_root = home / f"perf_{n_rows}" / "data" / "user"
            case_root.mkdir(parents=True, exist_ok=True)
            db_path = case_root / "usage.sqlite3"
            _seed(db_path, case_root, n_rows, base_ts)

            def overview():
                usage_accounting.query_usage_overview(
                    owner_id="perf_user",
                    preset="last_30d",
                    ledger_db_path=db_path,
                    user_root=case_root,
                    now_ts=base_ts,
                )

            def models():
                usage_accounting.query_usage_models(
                    owner_id="perf_user",
                    preset="last_30d",
                    ledger_db_path=db_path,
                    user_root=case_root,
                    now_ts=base_ts,
                )

            def tasks():
                usage_accounting.query_usage_tasks(
                    owner_id="perf_user",
                    preset="last_30d",
                    ledger_db_path=db_path,
                    user_root=case_root,
                    now_ts=base_ts,
                )

            def calls_page():
                usage_accounting.query_usage_calls(
                    owner_id="perf_user",
                    preset="last_30d",
                    page=1,
                    page_size=50,
                    ledger_db_path=db_path,
                    user_root=case_root,
                    now_ts=base_ts,
                )

            benchmarks.append(
                {
                    "records": n_rows,
                    "db_size_kb": round(db_path.stat().st_size / 1024, 1),
                    "overview": _measure(overview, iterations),
                    "models": _measure(models, iterations),
                    "tasks": _measure(tasks, iterations),
                    "calls_page_50": _measure(calls_page, iterations),
                }
            )
            print(f"measured {n_rows}")

    before = json.loads(BEFORE_PATH.read_text(encoding="utf-8"))
    before_map = {item["records"]: item for item in before["benchmarks"]}
    browser_counts_path = OUT_DIR / "logs" / "browser-api-counts.json"
    browser_counts = (
        json.loads(browser_counts_path.read_text(encoding="utf-8"))
        if browser_counts_path.exists()
        else None
    )
    for item in benchmarks:
        old = before_map.get(item["records"], {})
        item["before"] = {
            key: old.get(key) for key in ("overview", "models", "tasks", "calls_page_50")
        }
        for key in ("overview", "models", "tasks", "calls_page_50"):
            if old.get(key) and item[key]["p95_ms"]:
                item[f"{key}_p95_ratio"] = round(item[key]["p95_ms"] / old[key]["p95_ms"], 3)

    payload = {
        "phase": "02.7-R1",
        "method": "Same isolated SQLite seeds, Asia/Shanghai last_30d window, 5 iterations (3 for 10k), tracemalloc peak.",
        "hardware": {
            "platform": platform.platform(),
            "python_version": platform.python_version(),
            "processor": platform.processor(),
        },
        "benchmarks": benchmarks,
        "frontend": {
            "initial_load_api_calls": "3 usage endpoints (statistics + overview + trends); no pricing/alerts",
            "calls_page_change_api_calls": "1 (calls only)",
            "tab_switch_api_calls": "overview: 2, models: 1, tasks: 1, calls: 1, budget first visit: 2 (alerts + model-budget), pricing first visit: 1",
            "browser_request_counts": browser_counts,
        },
        "notes": [
            "No new indexes were required; existing started_at/reserved_at indexes and window filters are used.",
            "Frontend now loads data per active tab with 300ms debounce and AbortController cancellation.",
            "No shared statistics cache was introduced.",
        ],
    }
    output = OUT_DIR / "performance-comparison.json"
    output.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    print(output)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
