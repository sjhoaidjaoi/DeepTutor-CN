"""Phase 02.7 Tasks 02.7.3/4/7/8/11: Read-only accounting, reconciliation, alerts & CSV export tests."""

from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal
import json
from pathlib import Path
import sqlite3

import pytest

from deeptutor.services.llm import pricing, request_budget, usage_accounting, usage_ledger


def _seed_sample_ledger(db_path: Path, user_root: Path, base_ts: float) -> None:
    # 1. Logical request with 2 physical attempts: Attempt 0 failed HTTP 503 + Attempt 1 ok
    conn = request_budget._connect(db_path)
    try:
        conn.execute("BEGIN IMMEDIATE")
        request_budget._ensure_db(conn)
        conn.execute(
            """INSERT INTO model_request_events (
                request_id, logical_request_id, parent_request_id, reserved_at, sent_at, finished_at,
                owner_id, user_id, session_id, turn_id, task_id,
                provider_id, model_id, profile_id, canonical_model_key, service_type, source,
                background, retry, fallback, test_mode, runtime_mode, test_run_id, budget_precision,
                status, http_status, failure_category, sent_evidence, token_usage_source,
                task_kind, attempt_index
            ) VALUES (?, ?, '', ?, ?, ?, 'acct_a', 'acct_a', 's1', 't1', 'task1',
                      'dashscope', 'qwen-plus', 'cn-main', 'dashscope:cn-main:qwen-plus', 'llm', 'chat',
                      0, 0, 0, 0, 'normal', '', 'exact_network',
                      'failed', 503, 'PROVIDER_SERVER_ERROR', 'exact_network_sent', 'unknown',
                      'course_qa', 0)""",
            ("mreq_att0", "mreq_logical_1", base_ts, base_ts + 0.01, base_ts + 0.2),
        )
        conn.execute(
            """INSERT INTO model_request_events (
                request_id, logical_request_id, parent_request_id, reserved_at, sent_at, finished_at,
                owner_id, user_id, session_id, turn_id, task_id,
                provider_id, model_id, profile_id, canonical_model_key, service_type, source,
                background, retry, fallback, test_mode, runtime_mode, test_run_id, budget_precision,
                status, http_status, failure_category, sent_evidence, token_usage_source,
                prompt_tokens, completion_tokens, total_tokens, task_kind, attempt_index
            ) VALUES (?, ?, 'mreq_att0', ?, ?, ?, 'acct_a', 'acct_a', 's1', 't1', 'task1',
                      'dashscope', 'qwen-plus', 'cn-main', 'dashscope:cn-main:qwen-plus', 'llm', 'chat',
                      0, 1, 0, 0, 'normal', '', 'exact_network',
                      'success', 200, '', 'exact_network_sent', 'provider',
                      1000, 500, 1500, 'course_qa', 1)""",
            ("mreq_att1", "mreq_logical_1", base_ts + 1, base_ts + 1.01, base_ts + 1.5),
        )
        # 2. Embedding event settled directly in model_request_events
        conn.execute(
            """INSERT INTO model_request_events (
                request_id, logical_request_id, parent_request_id, reserved_at, sent_at, finished_at,
                owner_id, user_id, session_id, turn_id, task_id,
                provider_id, model_id, profile_id, canonical_model_key, service_type, source,
                background, retry, fallback, test_mode, runtime_mode, test_run_id, budget_precision,
                status, http_status, sent_evidence, token_usage_source,
                prompt_tokens, completion_tokens, total_tokens, task_kind, attempt_index
            ) VALUES (?, ?, '', ?, ?, ?, 'acct_a', 'acct_a', 's1', 't1', 'task1',
                      'dashscope', 'text-embedding-v3', 'cn-emb', 'dashscope:cn-emb:text-embedding-v3', 'embedding', 'kb',
                      1, 0, 0, 0, 'normal', '', 'exact_network',
                      'success', 200, 'exact_network_sent', 'provider',
                      2000, 0, 2000, 'literature_review', 0)""",
            ("mreq_emb", "mreq_emb", base_ts + 2, base_ts + 2.01, base_ts + 2.1),
        )
        # 3. Budget rejection before send
        conn.execute(
            """INSERT INTO model_request_events (
                request_id, logical_request_id, parent_request_id, reserved_at, sent_at, finished_at,
                owner_id, user_id, session_id, turn_id, task_id,
                provider_id, model_id, profile_id, canonical_model_key, service_type, source,
                background, retry, fallback, test_mode, runtime_mode, test_run_id, budget_precision,
                status, rejection_reason, budget_rejection_reason, failure_category, sent_evidence, token_usage_source,
                task_kind, attempt_index
            ) VALUES (?, ?, '', ?, NULL, ?, 'acct_a', 'acct_a', 's1', 't2', 'task2',
                      'openai', 'gpt-4o-mini', 'us-main', 'openai:us-main:gpt-4o-mini', 'llm', 'chat',
                      0, 0, 0, 0, 'normal', '', 'exact_network',
                      'rejected', 'session_budget_exhausted', 'session_budget_exhausted', 'BUDGET_EXHAUSTED', 'not_sent', 'not_sent',
                      'course_qa', 0)""",
            ("mreq_rej", "mreq_rej", base_ts + 3, base_ts + 3.01),
        )
        # 4. Normal priced USD model call
        conn.execute(
            """INSERT INTO model_request_events (
                request_id, logical_request_id, parent_request_id, reserved_at, sent_at, finished_at,
                owner_id, user_id, session_id, turn_id, task_id,
                provider_id, model_id, profile_id, canonical_model_key, service_type, source,
                background, retry, fallback, test_mode, runtime_mode, test_run_id, budget_precision,
                status, http_status, sent_evidence, token_usage_source,
                prompt_tokens, completion_tokens, total_tokens, task_kind, attempt_index
            ) VALUES (?, ?, '', ?, ?, ?, 'acct_a', 'acct_a', 's2', 't3', 'task3',
                      'openai', 'gpt-4o-mini', 'us-main', 'openai:us-main:gpt-4o-mini', 'llm', 'chat',
                      0, 0, 1, 0, 'normal', '', 'exact_network',
                      'success', 200, 'exact_network_sent', 'provider',
                      1000000, 1000000, 2000000, '=CMD|evil', 0)""",
            ("mreq_usd", "mreq_usd", base_ts + 4, base_ts + 4.01, base_ts + 4.9),
        )
        # 5. Offline test simulated row (MUST be excluded from data_scope='normal')
        conn.execute(
            """INSERT INTO model_request_events (
                request_id, logical_request_id, parent_request_id, reserved_at, sent_at, finished_at,
                owner_id, user_id, session_id, turn_id, task_id,
                provider_id, model_id, profile_id, canonical_model_key, service_type, source,
                background, retry, fallback, test_mode, runtime_mode, test_run_id, budget_precision,
                status, http_status, sent_evidence, token_usage_source,
                prompt_tokens, completion_tokens, total_tokens, task_kind, attempt_index
            ) VALUES (?, ?, '', ?, ?, ?, 'acct_a', 'acct_a', 's-test', 't-test', 'task-test',
                      'dashscope', 'qwen-plus', 'cn-main', 'dashscope:cn-main:qwen-plus', 'llm', 'test',
                      0, 0, 0, 1, 'offline_test', 'run-test', 'exact_network',
                      'success', 200, 'exact_network_sent', 'test_simulated',
                      99999, 99999, 199998, 'course_qa', 0)""",
            ("mreq_test", "mreq_test", base_ts + 5, base_ts + 5.01, base_ts + 5.2),
        )
        # 6. Foreign account B row (MUST NEVER appear for acct_a)
        conn.execute(
            """INSERT INTO model_request_events (
                request_id, logical_request_id, parent_request_id, reserved_at, sent_at, finished_at,
                owner_id, user_id, session_id, turn_id, task_id,
                provider_id, model_id, profile_id, canonical_model_key, service_type, source,
                background, retry, fallback, test_mode, runtime_mode, test_run_id, budget_precision,
                status, http_status, sent_evidence, token_usage_source,
                prompt_tokens, completion_tokens, total_tokens, task_kind, attempt_index
            ) VALUES (?, ?, '', ?, ?, ?, 'acct_b', 'acct_b', 's-b', 't-b', 'task-b',
                      'openai', 'gpt-4o-mini', 'us-main', 'openai:us-main:gpt-4o-mini', 'llm', 'chat',
                      0, 0, 0, 0, 'normal', '', 'exact_network',
                      'success', 200, 'exact_network_sent', 'provider',
                      777, 777, 1554, 'course_qa', 0)""",
            ("mreq_acct_b", "mreq_acct_b", base_ts + 6, base_ts + 6.01, base_ts + 6.2),
        )
        conn.execute("COMMIT")
    finally:
        conn.close()

    # Corresponding llm_calls row for mreq_att1 (must reconcile 1:1 without double counting)
    usage_ledger.record_call(
        db_path,
        {
            "call_id": "call_att1",
            "attempt_id": "mreq_att1",
            "request_id": "mreq_att1",
            "logical_request_id": "mreq_logical_1",
            "model": "qwen-plus",
            "provider": "dashscope",
            "profile_id": "cn-main",
            "canonical_model_key": "dashscope:cn-main:qwen-plus",
            "prompt_tokens": 1000,
            "completion_tokens": 500,
            "total_tokens": 1500,
            "sent_evidence": "exact_network_sent",
            "token_usage_source": "provider",
            "task_kind": "course_qa",
            "is_retry": True,
            "status": "completed",
        },
        started_at=base_ts + 1.0,
        session_id="s1",
        turn_id="t1",
        owner_id="acct_a",
    )

    # Custom pricing: CNY for qwen-plus, USD for gpt-4o-mini; text-embedding-v3 left unpriced!
    pricing.save_custom_price_rule(
        pricing.ModelPriceRule(
            rule_id="cny-qwen",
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
            effective_from="2026-01-01T00:00:00Z",
        ),
        user_root=user_root,
    )
    pricing.save_custom_price_rule(
        pricing.ModelPriceRule(
            rule_id="usd-4o-mini",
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
            effective_from="2026-01-01T00:00:00Z",
        ),
        user_root=user_root,
    )


def test_readonly_missing_db_creates_no_files(tmp_path: Path):
    missing_root = tmp_path / "never_created"
    missing_db = missing_root / "usage.sqlite3"
    ov = usage_accounting.query_usage_overview(
        owner_id="acct_x",
        preset="today",
        ledger_db_path=missing_db,
        user_root=missing_root,
    )
    assert ov["counts"]["recorded_call_count"] == 0
    assert not missing_root.exists()
    assert not missing_db.exists()


def test_reconciliation_scopes_currencies_alerts_and_csv(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    user_root = tmp_path / "acct_a"
    db_path = user_root / "usage.sqlite3"
    base_dt = datetime(2026, 12, 8, 17, 0, 0, tzinfo=timezone.utc)  # 2026-12-09 01:00 Asia/Shanghai
    base_ts = base_dt.timestamp()
    _seed_sample_ledger(db_path, user_root, base_ts)
    monkeypatch.setattr(request_budget, "budget_path", lambda: db_path)

    # Save soft cost alert config for acct_a
    usage_accounting.save_cost_alert_settings(
        {
            "enabled": True,
            "currency": "CNY",
            "daily_limit": "0.005",
            "monthly_limit": "0.01",
            "thresholds_percent": [50, 80, 100],
        },
        user_root=user_root,
    )

    ov_shanghai = usage_accounting.query_usage_overview(
        owner_id="acct_a",
        preset="today",
        timezone_name="Asia/Shanghai",
        data_scope="normal",
        ledger_db_path=db_path,
        user_root=user_root,
        now_ts=base_ts + 300,
    )
    counts = ov_shanghai["counts"]
    # Normal records for acct_a: att0, att1 (1 logical!), emb, rej, usd -> 4 logical, 5 recorded!
    assert counts["logical_request_count"] == 4
    assert counts["recorded_call_count"] == 5
    assert counts["exact_network_attempt_count"] == 4
    assert counts["rejected_before_send_count"] == 1
    assert counts["retry_count"] == 1
    assert counts["fallback_count"] == 1
    assert counts["successful_response_count"] == 3
    assert counts["failed_response_count"] == 1

    toks = ov_shanghai["tokens"]
    # Non-double-counted tokens: att1 (1000+500=1500) + emb (2000+0) + usd (1M+1M)
    assert toks["prompt_tokens"] == 1_003_000
    assert toks["completion_tokens"] == 1_000_500
    assert toks["total_tokens"] == 2_003_500
    assert toks["embedding_tokens"] == 2000
    assert toks["unknown_usage_request_count"] == 1  # att0 failed-after-send

    # Multi-currency never summed: CNY = (1000*2 + 500*6)/1e6 = 0.005; USD = 0.15 + 0.60 = 0.75
    assert ov_shanghai["estimated_costs_by_currency"] == {"CNY": "0.005", "USD": "0.75"}
    assert ov_shanghai["cost_coverage"]["known_cost_calls"] == 2
    assert ov_shanghai["cost_coverage"]["unknown_cost_calls"] == 2  # att0 (usage unknown) + emb (price unsupported)
    assert ov_shanghai["cost_coverage"]["not_sent_calls"] == 1
    assert ov_shanghai["cost_coverage"]["has_incomplete_coverage"] is True

    # Soft cost alert triggered (0.005 >= 100% of daily 0.005) AND marked non-hard + incomplete coverage warning
    alerts = ov_shanghai["cost_alerts"]
    assert alerts["is_soft_alert"] is True
    assert alerts["is_hard_limit"] is False
    assert alerts["incomplete_coverage_warning"] is True
    assert len(alerts["triggered_alerts"]) >= 1
    assert alerts["triggered_alerts"][0]["highest_threshold_percent"] == 100

    # Cross-timezone check: UTC date is 2026-12-08, Asia/Shanghai is 2026-12-09
    ov_utc_dec9 = usage_accounting.query_usage_overview(
        owner_id="acct_a",
        preset="today",
        timezone_name="UTC",
        data_scope="normal",
        ledger_db_path=db_path,
        user_root=user_root,
        now_ts=base_ts + 300,  # 2026-12-08 17:05 UTC -> today UTC is Dec 8, same
    )
    assert ov_utc_dec9["window"]["start_date"] == "2026-12-08"
    assert ov_shanghai["window"]["start_date"] == "2026-12-09"

    # data_scope='test' includes ONLY mreq_test (99999+99999)
    ov_test = usage_accounting.query_usage_overview(
        owner_id="acct_a",
        preset="today",
        timezone_name="Asia/Shanghai",
        data_scope="test",
        ledger_db_path=db_path,
        user_root=user_root,
        now_ts=base_ts + 300,
    )
    assert ov_test["counts"]["recorded_call_count"] == 1
    assert ov_test["tokens"]["total_tokens"] == 199_998

    # CSV export includes UTF-8 BOM, sanitizes '=CMD|evil' -> "'=CMD|evil", and excludes test & acct_b
    csv_text, exported_n, truncated = usage_accounting.export_usage_csv(
        owner_id="acct_a",
        preset="today",
        timezone_name="Asia/Shanghai",
        data_scope="normal",
        ledger_db_path=db_path,
        user_root=user_root,
        now_ts=base_ts + 300,
    )
    assert csv_text.startswith("\ufeff")
    assert exported_n == 5
    assert truncated is False
    assert "'=CMD|evil" in csv_text
    assert "acct_b" not in csv_text
    assert "199998" not in csv_text
    # Truncation flag when max_rows cap hit
    _, capped_n, was_trunc = usage_accounting.export_usage_csv(
        owner_id="acct_a",
        preset="today",
        timezone_name="Asia/Shanghai",
        data_scope="normal",
        max_rows=2,
        ledger_db_path=db_path,
        user_root=user_root,
        now_ts=base_ts + 300,
    )
    assert capped_n == 2
    assert was_trunc is True
