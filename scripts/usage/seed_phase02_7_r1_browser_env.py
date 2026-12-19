"""Seed an isolated DEEPTUTOR_HOME for Phase 02.7-R1 browser closure checks.

Only writes into the caller-supplied temporary home. No production data, no real
API keys, no paid model calls. Returns independently computed expected windows,
counts and Decimal costs for the Playwright assertions.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from decimal import Decimal
import json
import os
from pathlib import Path
import sys
from zoneinfo import ZoneInfo

REPO_ROOT = Path(__file__).resolve().parents[2]


def _seed_rows(now_ts: float, start_today: float) -> tuple[list[tuple], list[dict]]:
    rows: list[tuple] = []
    meta: list[dict] = []

    def add(
        request_id: str,
        ts: float,
        *,
        model: str = "qwen-plus",
        provider: str = "dashscope",
        profile: str = "cn-main",
        canonical: str = "dashscope:cn-main:qwen-plus",
        prompt: int | None = None,
        completion: int | None = None,
        total: int | None = None,
        cache_read: int | None = 0,
        task_kind: str = "course_qa",
        status: str = "success",
        sent_at: float | None = None,
        sent_evidence: str = "exact_network_sent",
        token_source: str = "provider",
        test_mode: int = 0,
        runtime_mode: str = "normal",
        service_type: str = "llm",
        cost_cny: Decimal | None = None,
        cost_usd: Decimal | None = None,
    ) -> None:
        actual_sent = sent_at if sent_at is not None else ts + 0.01
        rows.append(
            (
                request_id,
                request_id,
                "",
                ts,
                actual_sent if status not in {"rejected", "cancelled_before_send"} else None,
                ts + 0.5,
                LOCAL_ADMIN_ID,
                LOCAL_ADMIN_ID,
                "sess_r1",
                "turn_r1",
                "task_r1",
                provider,
                model,
                profile,
                canonical,
                service_type,
                "chat",
                0,
                0,
                0,
                test_mode,
                runtime_mode,
                "run-r1" if test_mode else "",
                "exact_network",
                status,
                200 if status == "success" else 503,
                "" if status == "success" else "PROVIDER_SERVER_ERROR",
                sent_evidence,
                token_source,
                prompt,
                completion,
                total,
                cache_read,
                0,
                0,
                task_kind,
                0,
            )
        )
        meta.append(
            {
                "id": request_id,
                "ts": ts,
                "model": model,
                "task_kind": task_kind,
                "status": status,
                "test": bool(test_mode),
                "cost_cny": cost_cny,
                "cost_usd": cost_usd,
                "not_sent": status in {"rejected", "cancelled_before_send"},
            }
        )

    # Today: priced complete, partial (total-only), local estimate, rejection, unpriced history.
    add(
        "r1_today_full",
        now_ts - 600,
        prompt=1000,
        completion=500,
        total=1500,
        cache_read=200,
        cost_cny=Decimal("0.00468"),  # 800*2/1e6 + 200*0.4/1e6 + 500*6/1e6
    )
    add("r1_today_partial", now_ts - 540, total=1000, task_kind="course_qa")
    add(
        "r1_today_local",
        now_ts - 480,
        prompt=300,
        completion=100,
        total=400,
        task_kind="coding_assist",
        token_source="local_estimated",
        cost_cny=Decimal("0.0012"),  # 300*2/1e6 + 100*6/1e6
    )
    add(
        "r1_today_not_sent",
        now_ts - 420,
        status="rejected",
        sent_evidence="not_sent",
        token_source="not_sent",
        task_kind="homework_grading",
    )
    add(
        "r1_today_hist_price",
        now_ts - 360,
        model="r1-model",
        provider="r1vendor",
        profile="r1profile",
        canonical="r1vendor:r1profile:r1-model",
        prompt=1000,
        completion=500,
        total=1500,
        task_kind="literature_review",
    )

    yesterday_noon = start_today - 12 * 3600
    add(
        "r1_yesterday_qwen",
        yesterday_noon,
        prompt=500,
        completion=200,
        total=700,
        cost_cny=Decimal("0.0022"),  # 500*2/1e6 + 200*6/1e6
    )
    add(
        "r1_yesterday_usd",
        yesterday_noon + 3600,
        model="gpt-4o-mini",
        provider="openai",
        profile="us-main",
        canonical="openai:us-main:gpt-4o-mini",
        prompt=1000,
        completion=500,
        total=1500,
        task_kind="literature_review",
        cost_usd=Decimal("0.00045"),  # 1000*0.15/1e6 + 500*0.60/1e6
    )
    add(
        "r1_8d_qwen",
        start_today - 8 * 86400 + 12 * 3600,
        prompt=100,
        completion=100,
        total=200,
        cost_cny=Decimal("0.0008"),  # 100*2/1e6 + 100*6/1e6
    )
    add(
        "r1_40d_unpriced",
        start_today - 40 * 86400 + 12 * 3600,
        model="custom-unpriced",
        provider="custom",
        profile="p-unknown",
        canonical="custom:p-unknown:custom-unpriced",
        prompt=800,
        completion=400,
        total=1200,
        task_kind="homework_grading",
    )
    add(
        "r1_test_sim",
        now_ts - 300,
        prompt=50000,
        completion=50000,
        total=100000,
        token_source="test_simulated",
        test_mode=1,
        runtime_mode="offline_test",
    )
    # Enough zero-cost rows to exercise call-detail pagination without changing
    # known spend, partial or unknown coverage.
    for index in range(22):
        add(
            f"r1_bulk_{index:02d}",
            now_ts - 240 + index * 0.01,
            prompt=0,
            completion=0,
            total=0,
            task_kind="bulk_qa",
            cost_cny=Decimal("0"),
        )
    return rows, meta


def _window_counts(meta: list[dict], start: float, end: float) -> dict:
    normal = [m for m in meta if not m["test"] and start <= m["ts"] < end]
    cny = sum((m["cost_cny"] for m in normal if m["cost_cny"] is not None), Decimal("0"))
    usd = sum((m["cost_usd"] for m in normal if m["cost_usd"] is not None), Decimal("0"))
    return {
        "recorded": len(normal),
        "cny": str(cny),
        "usd": str(usd),
        "partial": sum(1 for m in normal if m["id"] == "r1_today_partial"),
        "not_sent": sum(1 for m in normal if m["not_sent"]),
        "unknown": sum(
            1
            for m in normal
            if m["id"] in {"r1_today_partial", "r1_today_hist_price", "r1_40d_unpriced"}
        ),
    }


def seed_isolated_home(home_dir: Path) -> dict:
    global LOCAL_ADMIN_ID
    home_dir = home_dir.resolve()
    os.environ["DEEPTUTOR_HOME"] = str(home_dir)
    if str(REPO_ROOT) not in sys.path:
        sys.path.insert(0, str(REPO_ROOT))

    from deeptutor.multi_user.models import LOCAL_ADMIN_ID as admin_id
    from deeptutor.services.config.runtime_settings import (
        DEFAULT_MODEL_BUDGET_SETTINGS,
        DEFAULT_SYSTEM_SETTINGS,
    )
    from deeptutor.services.llm import pricing, request_budget, usage_accounting

    LOCAL_ADMIN_ID = admin_id
    user_root = home_dir / "data" / "user"
    settings_dir = user_root / "settings"
    settings_dir.mkdir(parents=True, exist_ok=True)

    sys_cfg = {
        **DEFAULT_SYSTEM_SETTINGS,
        "ui_language": "zh",
        "backend_port": 18028,
        "frontend_port": 13028,
    }
    (settings_dir / "system.json").write_text(
        json.dumps(sys_cfg, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    (settings_dir / "interface.json").write_text(
        json.dumps({"version": 1, "language": "zh", "response_language": "zh"}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    (settings_dir / "auth.json").write_text(json.dumps({"enabled": False}, indent=2), encoding="utf-8")
    (settings_dir / "model_budget.json").write_text(
        json.dumps(
            {**DEFAULT_MODEL_BUDGET_SETTINGS, "enabled": True, "llm_max_calls": 100, "global_max_calls": 500},
            indent=2,
        ),
        encoding="utf-8",
    )

    pricing.save_custom_price_rule(
        pricing.ModelPriceRule(
            rule_id="r1-cny-qwen",
            version_id="v1",
            canonical_model_key="dashscope:cn-main:qwen-plus",
            provider_id="dashscope",
            profile_id="cn-main",
            vendor_model_id="qwen-plus",
            input_price=Decimal("2"),
            output_price=Decimal("6"),
            cache_read_price=Decimal("0.4"),
            currency="CNY",
            price_unit="per_1m_tokens",
            pricing_mode=pricing.PricingMode.FLAT,
            effective_from="2025-01-01T00:00:00Z",
        ),
        user_root=user_root,
    )
    pricing.save_custom_price_rule(
        pricing.ModelPriceRule(
            rule_id="r1-usd-4o",
            version_id="v1",
            canonical_model_key="openai:us-main:gpt-4o-mini",
            provider_id="openai",
            profile_id="us-main",
            vendor_model_id="gpt-4o-mini",
            input_price=Decimal("0.15"),
            output_price=Decimal("0.60"),
            currency="USD",
            price_unit="per_1m_tokens",
            pricing_mode=pricing.PricingMode.FLAT,
            effective_from="2025-01-01T00:00:00Z",
        ),
        user_root=user_root,
    )
    usage_accounting.save_cost_alert_settings(
        {
            "enabled": True,
            "currency": "CNY",
            "daily_limit": "0.004",
            "monthly_limit": "1.00",
            "thresholds_percent": [50, 80, 100],
        },
        user_root=user_root,
    )

    now = datetime.now(ZoneInfo("Asia/Shanghai"))
    start_today = now.replace(hour=0, minute=0, second=0, microsecond=0)
    now_ts = now.timestamp()
    start_ts = start_today.timestamp()
    rows, meta = _seed_rows(now_ts, start_ts)

    db_path = user_root / "usage.sqlite3"
    conn = request_budget._connect(db_path)
    try:
        conn.execute("BEGIN IMMEDIATE")
        request_budget._ensure_db(conn)
        conn.executemany(
            """INSERT INTO model_request_events (
                request_id, logical_request_id, parent_request_id, reserved_at, sent_at, finished_at,
                owner_id, user_id, session_id, turn_id, task_id,
                provider_id, model_id, profile_id, canonical_model_key, service_type, source,
                background, retry, fallback, test_mode, runtime_mode, test_run_id, budget_precision,
                status, http_status, failure_category, sent_evidence, token_usage_source,
                prompt_tokens, completion_tokens, total_tokens,
                cache_read_input_tokens, cache_creation_input_tokens, reasoning_tokens,
                task_kind, attempt_index
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            rows,
        )
        conn.execute("COMMIT")
    finally:
        conn.close()

    conn = request_budget._connect(db_path)
    try:
        sent_count = int(
            conn.execute(
                "SELECT COUNT(*) FROM model_request_events "
                "WHERE (sent_at IS NOT NULL OR status = 'reserved') "
                "AND owner_id = ? AND service_type = 'llm'",
                (LOCAL_ADMIN_ID,),
            ).fetchone()[0]
        )
    finally:
        conn.close()
    # One post-browser priced insert + one allowed verification send, then the
    # next verification send must be blocked by the browser-saved limit.
    budget_limit = sent_count + 2

    start_month = start_today.replace(day=1).timestamp()
    expected = {
        "budget_limit": budget_limit,
        "today": _window_counts(meta, start_ts, now_ts + 1),
        "yesterday": _window_counts(meta, start_ts - 86400, start_ts),
        "last_7d": _window_counts(meta, start_ts - 6 * 86400, now_ts + 1),
        "last_30d": _window_counts(meta, start_ts - 29 * 86400, now_ts + 1),
        "this_month": _window_counts(meta, start_month, now_ts + 1),
        "custom_yesterday": _window_counts(meta, start_ts - 86400, start_ts),
        "qwen_last_30d": {
            **_window_counts(meta, start_ts - 29 * 86400, now_ts + 1),
            **_model_task_counts(meta, start_ts - 29 * 86400, now_ts + 1, model="qwen-plus"),
        },
        "course_qa_last_30d": _model_task_counts(
            meta, start_ts - 29 * 86400, now_ts + 1, task_kind="course_qa"
        ),
        "test_scope_today": sum(1 for m in meta if m["test"] and start_ts <= m["ts"] < now_ts + 1),
        "all_scope_today": sum(1 for m in meta if start_ts <= m["ts"] < now_ts + 1),
        "day_boundaries": {
            "today_start": start_today.strftime("%Y-%m-%d"),
            "yesterday_start": (start_today - timedelta(days=1)).strftime("%Y-%m-%d"),
            "eight_days_ago": (start_today - timedelta(days=8)).strftime("%Y-%m-%d"),
        },
    }
    return {"home_dir": str(home_dir), "expected": expected}


def _model_task_counts(
    meta: list[dict],
    start: float,
    end: float,
    *,
    model: str | None = None,
    task_kind: str | None = None,
) -> dict:
    normal = [
        m
        for m in meta
        if not m["test"]
        and start <= m["ts"] < end
        and (model is None or m["model"] == model)
        and (task_kind is None or m["task_kind"] == task_kind)
    ]
    cny = sum((m["cost_cny"] for m in normal if m["cost_cny"] is not None), Decimal("0"))
    usd = sum((m["cost_usd"] for m in normal if m["cost_usd"] is not None), Decimal("0"))
    return {
        "recorded": len(normal),
        "cny": str(cny),
        "usd": str(usd),
        "unknown": sum(
            1
            for m in normal
            if m["id"] in {"r1_today_partial", "r1_today_hist_price", "r1_40d_unpriced"}
        ),
    }


if __name__ == "__main__":
    target = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(REPO_ROOT / ".tmp_browser_home")
    info = seed_isolated_home(target)
    print(json.dumps(info, ensure_ascii=False))
