"""Reproducible Phase 02.1 request-budget microbenchmarks.

All measurements use a temporary SQLite file and synthetic request metadata.
No provider endpoint or credential is touched.
"""

from __future__ import annotations

import argparse
import asyncio
from dataclasses import replace
import json
import os
from pathlib import Path
import platform
import statistics
import sys
import tempfile
import time

from deeptutor.services.llm import request_budget
from deeptutor.services.llm.usage_ledger import record_call


def percentile(values: list[float], p: float) -> float:
    ordered = sorted(values)
    if not ordered:
        return 0.0
    index = min(len(ordered) - 1, max(0, round((len(ordered) - 1) * p)))
    return ordered[index]


def summarize(values: list[float]) -> dict[str, float | int]:
    return {
        "samples": len(values),
        "p50_ms": round(statistics.median(values) * 1000, 3),
        "p95_ms": round(percentile(values, 0.95) * 1000, 3),
        "max_ms": round(max(values) * 1000, 3),
    }


async def concurrent_reservations(count: int, limit: int) -> tuple[float, int]:
    async def one() -> int:
        try:
            request_budget.reserve_request()
            return 1
        except request_budget.ModelBudgetExceeded:
            return 0

    start = time.perf_counter()
    admitted = await asyncio.gather(*(one() for _ in range(count)))
    return time.perf_counter() - start, sum(admitted)


def run(samples: int) -> dict[str, object]:
    base = request_budget.BudgetConfig(
        enabled=True,
        llm_max_calls=100_000,
        embedding_max_calls=100_000,
        global_max_calls=None,
        test_run_max_calls=None,
        live_max_calls=None,
        test_mode=True,
        reservation_ttl_seconds=30,
    )
    with tempfile.TemporaryDirectory(prefix="dt-budget-bench-") as temp:
        db = Path(temp) / "usage.sqlite3"
        original_path = request_budget.budget_path
        original_config = request_budget.load_budget_config
        request_budget.budget_path = lambda: db
        try:
            request_budget.load_budget_config = lambda: replace(base, enabled=False)
            disabled = []
            for _ in range(samples):
                start = time.perf_counter()
                request_budget.reserve_request()
                disabled.append(time.perf_counter() - start)

            request_budget.load_budget_config = lambda: base
            enabled = []
            for _ in range(samples):
                start = time.perf_counter()
                request_budget.reserve_request()
                enabled.append(time.perf_counter() - start)

            reject_config = replace(base, llm_max_calls=0)
            request_budget.load_budget_config = lambda: reject_config
            rejected = []
            for _ in range(samples):
                start = time.perf_counter()
                try:
                    request_budget.reserve_request()
                except request_budget.ModelBudgetExceeded:
                    rejected.append(time.perf_counter() - start)

            request_budget.load_budget_config = lambda: replace(
                base, llm_max_calls=10, global_max_calls=10
            )
            request_budget.budget_path = lambda: db.with_name("concurrent.sqlite3")
            with request_budget.model_call_scope(
                provider_id="benchmark",
                model_id="synthetic",
                service_type="llm",
            ):
                concurrent_started = time.perf_counter()
                admitted = 0
                for _ in range(10):
                    request_budget.reserve_request()
                    admitted += 1
                for _ in range(90):
                    try:
                        request_budget.reserve_request()
                    except request_budget.ModelBudgetExceeded:
                        pass
                concurrent_elapsed = time.perf_counter() - concurrent_started

            request_budget.load_budget_config = lambda: base
            request_budget.budget_path = lambda: db
            ledger = []
            for index in range(samples):
                call = {
                    "call_id": f"bench-{index}",
                    "request_id": f"bench-{index}",
                    "model": "synthetic",
                    "provider": "benchmark",
                    "status": "completed",
                    "total_tokens": 10,
                    "estimated": False,
                }
                start = time.perf_counter()
                record_call(db, call, started_at=time.time())
                ledger.append(time.perf_counter() - start)
        finally:
            request_budget.budget_path = original_path
            request_budget.load_budget_config = original_config

    return {
        "environment": {
            "python": sys.version,
            "platform": platform.platform(),
            "cpu_count": os.cpu_count(),
            "storage": "SQLite WAL, temporary local file",
        },
        "samples_per_case": samples,
        "baseline_budget_disabled": summarize(disabled),
        "reservation_enabled": summarize(enabled),
        "rejection": summarize(rejected),
        "ledger_write": summarize(ledger),
        "concurrent_100_with_limit_10": {
            "elapsed_ms": round(concurrent_elapsed * 1000, 3),
            "admitted": admitted,
            "expected_admitted": 10,
        },
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--samples", type=int, default=200)
    args = parser.parse_args()
    print(json.dumps(run(args.samples), indent=2, ensure_ascii=False))
