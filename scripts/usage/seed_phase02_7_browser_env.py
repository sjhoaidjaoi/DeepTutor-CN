"""Seed an isolated DEEPTUTOR_HOME for Phase 02.7 real browser Playwright acceptance.

Writes ONLY into the caller-specified temporary home directory (never touches
production data/ or real API keys) and prints the seeded session_id.
"""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
from decimal import Decimal
import json
import os
from pathlib import Path
import sys
import uuid

REPO_ROOT = Path(__file__).resolve().parents[2]


async def seed_isolated_home(home_dir: Path) -> dict[str, str]:
    home_dir = home_dir.resolve()
    os.environ["DEEPTUTOR_HOME"] = str(home_dir)
    if str(REPO_ROOT) not in sys.path:
        sys.path.insert(0, str(REPO_ROOT))

    from deeptutor.multi_user.models import LOCAL_ADMIN_ID
    from deeptutor.services.config.runtime_settings import (
        DEFAULT_MODEL_BUDGET_SETTINGS,
        DEFAULT_SYSTEM_SETTINGS,
        get_runtime_settings_service,
    )
    from deeptutor.services.llm import pricing, request_budget, usage_accounting, usage_ledger
    from deeptutor.services.session.sqlite_store import SQLiteSessionStore

    user_root = home_dir / "data" / "user"
    settings_dir = user_root / "settings"
    settings_dir.mkdir(parents=True, exist_ok=True)

    # Configure isolated settings (ui_language='zh' for Chinese acceptance, zero real keys)
    sys_cfg = {
        **DEFAULT_SYSTEM_SETTINGS,
        "ui_language": "zh",
        "backend_port": 18027,
        "frontend_port": 13027,
    }
    (settings_dir / "system.json").write_text(
        json.dumps(sys_cfg, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    (settings_dir / "interface.json").write_text(
        json.dumps({"version": 1, "language": "zh", "response_language": "zh"}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    (settings_dir / "auth.json").write_text(
        json.dumps({"enabled": False}, indent=2), encoding="utf-8"
    )
    (settings_dir / "model_budget.json").write_text(
        json.dumps(
            {**DEFAULT_MODEL_BUDGET_SETTINGS, "enabled": True, "llm_max_calls": 100, "global_max_calls": 500},
            indent=2,
        ),
        encoding="utf-8",
    )

    # Custom pricing rules (qwen-plus CNY, gpt-4o-mini USD, text-embedding-v3 CNY; custom-unpriced omitted!)
    pricing.save_custom_price_rule(
        pricing.ModelPriceRule(
            rule_id="br-cny-qwen",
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
            rule_id="br-usd-4o",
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
    pricing.save_custom_price_rule(
        pricing.ModelPriceRule(
            rule_id="br-cny-emb",
            version_id="v1",
            canonical_model_key="dashscope:cn-emb:text-embedding-v3",
            provider_id="dashscope",
            profile_id="cn-emb",
            vendor_model_id="text-embedding-v3",
            service_type="embedding",
            input_price=Decimal("0.5"),
            currency="CNY",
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
            "daily_limit": "0.01",
            "monthly_limit": "1.00",
            "thresholds_percent": [50, 80, 100],
        },
        user_root=user_root,
    )

    db_path = user_root / "usage.sqlite3"
    now_dt = datetime.now(timezone.utc)
    now_ts = now_dt.timestamp()

    conn = request_budget._connect(db_path)
    try:
        conn.execute("BEGIN IMMEDIATE")
        request_budget._ensure_db(conn)
        rows = [
            # Multi-day normal CNY calls + retry + fallback + embedding + USD + unpriced unknown + test row
            ("br_req_1", "br_log_1", "", now_ts - 86400 * 2, now_ts - 86400 * 2 + 0.01, now_ts - 86400 * 2 + 0.5, LOCAL_ADMIN_ID, LOCAL_ADMIN_ID, "sess_demo", "t0", "task0", "dashscope", "qwen-plus", "cn-main", "dashscope:cn-main:qwen-plus", "llm", "chat", 0, 0, 0, 0, "normal", "", "exact_network", "success", 200, "", "exact_network_sent", "provider", 2000, 1000, 3000, 400, 0, 120, "course_qa", 0),
            ("br_req_2", "br_log_2", "", now_ts - 86400, now_ts - 86400 + 0.01, now_ts - 86400 + 0.4, LOCAL_ADMIN_ID, LOCAL_ADMIN_ID, "sess_demo", "t1", "task1", "dashscope", "qwen-plus", "cn-main", "dashscope:cn-main:qwen-plus", "llm", "chat", 0, 0, 0, 0, "normal", "", "exact_network", "failed", 503, "PROVIDER_SERVER_ERROR", "exact_network_sent", "unknown", None, None, None, None, None, None, "coding_assist", 0),
            ("br_req_3", "br_log_2", "br_req_2", now_ts - 86400 + 1, now_ts - 86400 + 1.01, now_ts - 86400 + 1.5, LOCAL_ADMIN_ID, LOCAL_ADMIN_ID, "sess_demo", "t1", "task1", "dashscope", "qwen-plus", "cn-main", "dashscope:cn-main:qwen-plus", "llm", "chat", 0, 1, 0, 0, "normal", "", "exact_network", "success", 200, "", "exact_network_sent", "provider", 1500, 500, 2000, 300, 0, 50, "coding_assist", 1),
            ("br_req_4", "br_log_3", "", now_ts - 3600, now_ts - 3599.9, now_ts - 3599.1, LOCAL_ADMIN_ID, LOCAL_ADMIN_ID, "sess_demo", "t2", "task2", "openai", "gpt-4o-mini", "us-main", "openai:us-main:gpt-4o-mini", "llm", "chat", 0, 0, 1, 0, "normal", "", "exact_network", "success", 200, "", "exact_network_sent", "provider", 100000, 50000, 150000, 0, 0, 0, "literature_review", 0),
            ("br_req_5", "br_log_4", "", now_ts - 1800, now_ts - 1799.9, now_ts - 1799.7, LOCAL_ADMIN_ID, LOCAL_ADMIN_ID, "sess_demo", "t3", "task3", "dashscope", "text-embedding-v3", "cn-emb", "dashscope:cn-emb:text-embedding-v3", "embedding", "kb", 1, 0, 0, 0, "normal", "", "exact_network", "success", 200, "", "exact_network_sent", "provider", 4000, 0, 4000, 0, 0, 0, "literature_review", 0),
            ("br_req_6", "br_log_5", "", now_ts - 900, now_ts - 899.9, now_ts - 899.5, LOCAL_ADMIN_ID, LOCAL_ADMIN_ID, "sess_demo", "t4", "task4", "custom", "custom-unpriced", "p-unknown", "custom:p-unknown:custom-unpriced", "llm", "chat", 0, 0, 0, 0, "normal", "", "exact_network", "success", 200, "", "exact_network_sent", "provider", 800, 400, 1200, 0, 0, 0, "homework_grading", 0),
            # 18 more lightweight rows across task_kind so pagination (>20 rows) is testable in Call Details
            *[
                (f"br_pag_{i}", f"br_log_p_{i}", "", now_ts - 600 - i * 10, now_ts - 600 - i * 10 + 0.01, now_ts - 600 - i * 10 + 0.2, LOCAL_ADMIN_ID, LOCAL_ADMIN_ID, "sess_demo", f"tp{i}", f"taskp{i}", "dashscope", "qwen-plus", "cn-main", "dashscope:cn-main:qwen-plus", "llm", "chat", 0, 0, 0, 0, "normal", "", "exact_network", "success", 200, "", "exact_network_sent", "provider", 500, 500, 1000, 0, 0, 0, "course_qa", 0)
                for i in range(18)
            ],
            # Simulated test row (MUST remain excluded from Normal scope)
            ("br_test_sim", "br_log_test", "", now_ts - 120, now_ts - 119.9, now_ts - 119.5, LOCAL_ADMIN_ID, LOCAL_ADMIN_ID, "sess_test", "t_sim", "task_sim", "dashscope", "qwen-plus", "cn-main", "dashscope:cn-main:qwen-plus", "llm", "test", 0, 0, 0, 1, "offline_test", "run-browser", "exact_network", "success", 200, "", "test_simulated", "test_simulated", 50000, 50000, 100000, 0, 0, 0, "course_qa", 0),
        ]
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

    # Seed chat session with multi-call usage_summary for UsageFooter browser check
    store = SQLiteSessionStore(user_root / "chat_history.db")
    sess = await store.create_session(title="Phase 02.7 用量测试会话", session_id="sess_browser_demo")
    await store.add_message(sess["id"], "user", "请简要解释牛顿-莱布尼茨公式。")
    turn_usage_summary = {
        "prompt_tokens": 1500,
        "completion_tokens": 500,
        "total_tokens": 2000,
        "cache_read_input_tokens": 300,
        "cache_creation_input_tokens": 0,
        "reasoning_tokens": 50,
        "duration_seconds": 1.25,
        "total_calls": 2,
        "sent_calls": 2,
        "retry_calls": 1,
        "fallback_calls": 1,
        "cache_reported_calls": 1,
        "cache_input_tokens": 1500,
        "cache_hit_rate": 0.2,
        "ttft_seconds": 0.42,
        "ttft_calls": 1,
        "generation_seconds": 0.83,
        "timed_completion_tokens": 500,
        "tokens_per_second": 602.4,
        "estimated_calls": 0,
        "estimated_cost_summary": {
            "by_currency": {"CNY": "0.00552"},
            "known_cost_calls": 1,
            "unknown_cost_calls": 1,
            "per_call": [
                {"status": "USAGE_UNKNOWN", "is_known": False, "total_cost": None, "currency": None},
                {"status": "ESTIMATED_FROM_PROVIDER_USAGE", "is_known": True, "total_cost": "0.00552", "currency": "CNY"},
            ],
        },
        "call_details": [
            {
                "call_id": "turn_c1",
                "model": "qwen-plus",
                "provider": "dashscope",
                "canonical_model_key": "dashscope:cn-main:qwen-plus",
                "status": "failed",
                "is_retry": False,
                "is_fallback": False,
                "token_usage_source": "unknown",
            },
            {
                "call_id": "turn_c2",
                "model": "qwen-plus",
                "provider": "dashscope",
                "canonical_model_key": "dashscope:cn-main:qwen-plus",
                "prompt_tokens": 1500,
                "completion_tokens": 500,
                "total_tokens": 2000,
                "cache_read_input_tokens": 300,
                "status": "completed",
                "is_retry": True,
                "is_fallback": True,
                "token_usage_source": "provider",
            },
        ],
    }
    await store.add_message(
        sess["id"],
        "assistant",
        "牛顿-莱布尼茨公式将定积分与原函数联系起来，说明连续函数在闭区间上的定积分等于其原函数在端点处之差。",
        events=[{"type": "done", "metadata": {"usage_summary": turn_usage_summary}}],
    )
    return {"session_id": sess["id"], "home_dir": str(home_dir)}


if __name__ == "__main__":
    target = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(REPO_ROOT / ".tmp_browser_home")
    info = asyncio.run(seed_isolated_home(target))
    print(json.dumps(info, ensure_ascii=False))
