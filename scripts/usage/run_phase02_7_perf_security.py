"""Phase 02.7 Task 02.7.14: Synthetic scale performance (100 / 1,000 / 10,000) & security checks."""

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
from types import SimpleNamespace as NS
import tracemalloc

from fastapi import FastAPI
from fastapi.testclient import TestClient

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from deeptutor.api.routers import settings as settings_router
from deeptutor.api.routers import usage_center
from deeptutor.multi_user import paths as mu_paths
from deeptutor.services.llm import pricing, request_budget, usage_accounting, usage_ledger


def _seed_scale_db(db_path: Path, user_root: Path, n_rows: int, base_ts: float) -> None:
    pricing.save_custom_price_rule(
        pricing.ModelPriceRule(
            rule_id="perf-qwen",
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
            rid = f"perf_req_{n_rows}_{idx}"
            ts = base_ts - (idx % 20) * 3600.0
            batch.append(
                (
                    rid,
                    rid,
                    "",
                    ts,
                    ts + 0.01,
                    ts + 0.25,
                    "perf_user",
                    "perf_user",
                    f"sess_{idx % 10}",
                    f"turn_{idx}",
                    f"task_{idx % 50}",
                    "dashscope",
                    "qwen-plus",
                    "cn-main",
                    "dashscope:cn-main:qwen-plus",
                    "llm",
                    "chat",
                    idx % 5 == 0,
                    idx % 10 == 0,
                    0,
                    0,
                    "normal",
                    "",
                    "exact_network",
                    "success",
                    200,
                    "exact_network_sent",
                    "provider",
                    500 + (idx % 100),
                    200 + (idx % 50),
                    700 + (idx % 150),
                    ("course_qa" if idx % 2 == 0 else "coding_assist"),
                    0,
                )
            )
        conn.executemany(
            """INSERT INTO model_request_events (
                request_id, logical_request_id, parent_request_id, reserved_at, sent_at, finished_at,
                owner_id, user_id, session_id, turn_id, task_id,
                provider_id, model_id, profile_id, canonical_model_key, service_type, source,
                background, retry, fallback, test_mode, runtime_mode, test_run_id, budget_precision,
                status, http_status, sent_evidence, token_usage_source,
                prompt_tokens, completion_tokens, total_tokens, task_kind, attempt_index
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            batch,
        )
        conn.execute("COMMIT")
    finally:
        conn.close()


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


def _measure_op(fn, iterations: int = 5) -> dict:
    latencies: list[float] = []
    tracemalloc.start()
    try:
        for _ in range(iterations):
            t0 = time.perf_counter()
            fn()
            latencies.append((time.perf_counter() - t0) * 1000.0)
        _, peak_bytes = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()
    return {
        "iterations": iterations,
        "p50_ms": round(statistics.median(latencies), 3),
        "p95_ms": _percentile(latencies, 95.0),
        "peak_memory_mb": round(peak_bytes / (1024 * 1024), 3),
    }


def run_security_checks(tmp_path: Path) -> dict[str, bool]:
    now_ts = datetime.now(timezone.utc).timestamp()
    root_a = tmp_path / "sec_a"
    root_b = tmp_path / "sec_b"
    db_a = root_a / "usage.sqlite3"
    db_b = root_b / "usage.sqlite3"

    usage_ledger.record_call(
        db_a,
        {
            "call_id": "sec_a_1",
            "request_id": "sec_req_a1",
            "model": "qwen-plus",
            "provider": "dashscope",
            "prompt_tokens": 100,
            "completion_tokens": 50,
            "total_tokens": 150,
            "task_kind": "=HYPERLINK(\"http://evil\",\"click\")",
            "status": "completed",
            "sent_evidence": "exact_network_sent",
            "token_usage_source": "provider",
        },
        started_at=now_ts - 60,
        session_id="sess_a",
        owner_id="sec_a",
    )
    usage_ledger.record_call(
        db_a,
        {
            "call_id": "sec_a_test",
            "request_id": "sec_req_at",
            "model": "qwen-plus",
            "provider": "dashscope",
            "prompt_tokens": 8888,
            "completion_tokens": 1111,
            "total_tokens": 9999,
            "task_kind": "test_leak",
            "status": "completed",
            "sent_evidence": "exact_network_sent",
            "token_usage_source": "test_simulated",
            "test_mode": True,
            "runtime_mode": "offline_test",
        },
        started_at=now_ts - 30,
        session_id="sess_a",
        owner_id="sec_a",
    )
    usage_ledger.record_call(
        db_b,
        {
            "call_id": "sec_b_1",
            "request_id": "sec_req_b1",
            "model": "qwen-max",
            "provider": "dashscope",
            "prompt_tokens": 7000,
            "completion_tokens": 3000,
            "total_tokens": 10000,
            "task_kind": "private_b",
            "status": "completed",
            "sent_evidence": "exact_network_sent",
            "token_usage_source": "provider",
        },
        started_at=now_ts - 40,
        session_id="sess_b_secret",
        owner_id="sec_b",
    )

    orig_u1 = usage_center.get_current_user
    orig_u2 = settings_router.get_current_user
    orig_ps = mu_paths.get_owner_path_service
    orig_bp = request_budget.budget_path
    orig_lp = usage_ledger.ledger_path
    orig_res = request_budget.reserve_request

    reserve_calls = 0

    def _spy_reserve(*args, **kwargs):
        nonlocal reserve_calls
        reserve_calls += 1
        return orig_res(*args, **kwargs)

    class _PS:
        def get_user_root(self) -> Path:
            return root_a

    try:
        usage_center.get_current_user = lambda: NS(id="sec_a", is_admin=False)
        settings_router.get_current_user = lambda: NS(id="sec_a", is_admin=False)
        mu_paths.get_owner_path_service = lambda: _PS()
        request_budget.budget_path = lambda: db_a
        usage_ledger.ledger_path = lambda: db_a
        request_budget.reserve_request = _spy_reserve

        app = FastAPI()
        app.include_router(settings_router.router, prefix="/api/settings")
        client = TestClient(app)

        r_forged = client.get("/api/settings/usage/overview", params={"preset": "last_7d", "owner_id": "sec_b"})
        r_bad_date = client.get("/api/settings/usage/calls", params={"preset": "custom", "start_date": "2026-12-15", "end_date": "2026-12-01"})
        r_big_page = client.get("/api/settings/usage/calls", params={"page_size": 5000})
        r_sqli = client.get("/api/settings/usage/calls", params={"model": "qwen-plus' UNION SELECT * FROM sqlite_master--"})
        r_csv = client.get("/api/settings/usage/export.csv", params={"preset": "last_7d"})
        csv_body = r_csv.content.decode("utf-8")

        return {
            "cross_account_isolated": "private_b" not in r_forged.text and "qwen-max" not in r_forged.text,
            "arbitrary_session_isolated": "sess_b_secret" not in r_forged.text and "sess_b_secret" not in csv_body,
            "invalid_date_rejected": r_bad_date.status_code == 400,
            "oversized_pagination_rejected": r_big_page.status_code == 422,
            "sql_injection_neutralized": r_sqli.status_code == 200 and r_sqli.json()["total"] == 0,
            "csv_formula_injection_neutralized": "'=HYPERLINK" in csv_body,
            "no_credential_leak": "sk-" not in csv_body and "Authorization" not in csv_body,
            "client_forged_scope_ignored": r_forged.status_code == 200 and r_forged.json()["counts"]["recorded_call_count"] == 1,
            "test_data_excluded_from_normal": "test_leak" not in csv_body and r_forged.json()["tokens"]["total_tokens"] == 150,
            "zero_budget_reservations_on_read": reserve_calls == 0,
        }
    finally:
        usage_center.get_current_user = orig_u1
        settings_router.get_current_user = orig_u2
        mu_paths.get_owner_path_service = orig_ps
        request_budget.budget_path = orig_bp
        usage_ledger.ledger_path = orig_lp
        request_budget.reserve_request = orig_res


def main() -> None:
    now_ts = datetime.now(timezone.utc).timestamp()
    benchmarks: list[dict] = []
    with tempfile.TemporaryDirectory(prefix="p027_perf_") as tmp:
        tmp_path = Path(tmp)
        for n_rows in (100, 1000, 10000):
            user_root = tmp_path / f"scale_{n_rows}"
            db_path = user_root / "usage.sqlite3"
            _seed_scale_db(db_path, user_root, n_rows, now_ts)
            db_kb = round(db_path.stat().st_size / 1024.0, 2)

            iters = 5 if n_rows <= 1000 else 3
            ov_m = _measure_op(
                lambda: usage_accounting.query_usage_overview(
                    owner_id="perf_user", preset="last_30d", ledger_db_path=db_path, user_root=user_root, now_ts=now_ts
                ),
                iterations=iters,
            )
            mod_m = _measure_op(
                lambda: usage_accounting.query_usage_models(
                    owner_id="perf_user", preset="last_30d", ledger_db_path=db_path, user_root=user_root, now_ts=now_ts
                ),
                iterations=iters,
            )
            task_m = _measure_op(
                lambda: usage_accounting.query_usage_tasks(
                    owner_id="perf_user", preset="last_30d", ledger_db_path=db_path, user_root=user_root, now_ts=now_ts
                ),
                iterations=iters,
            )
            calls_m = _measure_op(
                lambda: usage_accounting.query_usage_calls(
                    owner_id="perf_user", preset="last_30d", page=1, page_size=50, ledger_db_path=db_path, user_root=user_root, now_ts=now_ts
                ),
                iterations=iters,
            )
            csv_m = _measure_op(
                lambda: usage_accounting.export_usage_csv(
                    owner_id="perf_user", preset="last_30d", ledger_db_path=db_path, user_root=user_root, now_ts=now_ts
                ),
                iterations=iters,
            )
            benchmarks.append(
                {
                    "records": n_rows,
                    "db_size_kb": db_kb,
                    "overview": ov_m,
                    "models": mod_m,
                    "tasks": task_m,
                    "calls_page_50": calls_m,
                    "csv_export": csv_m,
                }
            )
        sec_checks = run_security_checks(tmp_path)

    assert all(sec_checks.values()), f"Security check failed: {sec_checks}"
    report = {
        "phase": "02.7",
        "hardware": {
            "platform": platform.platform(),
            "python_version": platform.python_version(),
            "processor": platform.processor(),
            "cpu_count": os.cpu_count(),
        },
        "benchmarks": benchmarks,
        "security_checks": sec_checks,
        "real_paid_model_calls": 0,
    }
    out_dir = REPO_ROOT / "docs-cn" / "phase-02-7"
    logs_dir = out_dir / "logs"
    logs_dir.mkdir(parents=True, exist_ok=True)
    (logs_dir / "performance-security-results.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
