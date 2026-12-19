"""Phase 02.7-R1 Task 3: legacy owner isolation and test-data separation."""

from __future__ import annotations

from decimal import Decimal
from pathlib import Path
import sqlite3

import pytest

from deeptutor.services.llm import usage_accounting, usage_ledger
from deeptutor.services.llm.pricing import (
    ModelPriceRule,
    PriceEvidenceStatus,
    PriceSourceType,
    PricingMode,
    load_custom_price_rules_readonly,
    save_custom_price_rule,
)


def _record(
    db_path: Path,
    *,
    call_id: str,
    owner_id: str,
    started_at: float,
    prompt: int = 1000,
    completion: int = 500,
    runtime_mode: str = "normal",
    test_mode: bool = False,
    token_usage_source: str = "provider",
):
    usage_ledger.record_call(
        db_path,
        {
            "call_id": call_id,
            "request_id": f"req-{call_id}",
            "attempt_id": f"req-{call_id}",
            "prompt_tokens": prompt,
            "completion_tokens": completion,
            "total_tokens": prompt + completion,
            "model": "m1",
            "provider": "synthetic",
            "profile_id": "p1",
            "runtime_mode": runtime_mode,
            "test_mode": test_mode,
            "token_usage_source": token_usage_source,
            "status": "completed",
            "sent_evidence": "exact_network_sent",
            "actually_sent": True,
        },
        started_at=started_at,
        owner_id=owner_id,
        request_status="completed",
    )


def _reconcile(db_path: Path, owner_id: str, *, t: float = 1_700_000_000.0):
    return usage_accounting.reconcile_account_usage(
        owner_id=owner_id,
        start_at=t - 60,
        end_at=t + 60,
        ledger_db_path=db_path,
    )


def test_shared_database_empty_owner_rows_are_not_returned_to_every_account(
    monkeypatch, tmp_path
):
    db_path = tmp_path / "shared.sqlite3"
    other_ledger = tmp_path / "current_account" / "usage.sqlite3"
    monkeypatch.setattr(usage_ledger, "ledger_path", lambda: other_ledger)
    t = 1_700_000_000.0
    _record(db_path, call_id="a1", owner_id="acct_a", started_at=t)
    _record(db_path, call_id="b1", owner_id="acct_b", started_at=t)
    _record(db_path, call_id="legacy", owner_id="", started_at=t)

    entries_a = _reconcile(db_path, "acct_a")
    entries_b = _reconcile(db_path, "acct_b")
    assert {e["call_id"] for e in entries_a} == {"a1"}
    assert {e["call_id"] for e in entries_b} == {"b1"}


def test_account_scoped_ledger_keeps_legacy_unowned_rows(monkeypatch, tmp_path):
    db_path = tmp_path / "usage.sqlite3"
    monkeypatch.setattr(usage_ledger, "ledger_path", lambda: db_path)
    t = 1_700_000_000.0
    _record(db_path, call_id="a1", owner_id="acct_a", started_at=t)
    _record(db_path, call_id="legacy", owner_id="", started_at=t)

    entries = _reconcile(db_path, "acct_a")
    assert {e["call_id"] for e in entries} == {"a1", "legacy"}
    legacy = next(e for e in entries if e["call_id"] == "legacy")
    assert legacy["owner_id_source"] == "legacy_unowned"
    assert legacy["total_tokens"] == 1500


def test_null_owner_is_treated_as_unowned_and_excluded_in_shared_db(monkeypatch, tmp_path):
    db_path = tmp_path / "shared.sqlite3"
    monkeypatch.setattr(usage_ledger, "ledger_path", lambda: tmp_path / "other.sqlite3")
    t = 1_700_000_000.0
    _record(db_path, call_id="null-owner", owner_id="", started_at=t)
    with sqlite3.connect(db_path) as conn:
        conn.execute("UPDATE llm_calls SET owner_id = NULL WHERE call_id = 'null-owner'")
    assert _reconcile(db_path, "acct_a") == []
    assert _reconcile(db_path, "acct_b") == []


def test_test_snapshot_stays_test_after_recovery():
    t = 1_700_000_000.0
    history = [
        {
            "owner_id": "acct_a",
            "created_at": t,
            "session_id": "sess-test",
            "runtime_mode": "offline_test",
            "test_mode": True,
            "summaries": [
                {
                    "call_details": [
                        {
                            "call_id": "legacy-test-call",
                            "prompt_tokens": 1000,
                            "completion_tokens": 500,
                            "total_tokens": 1500,
                            "runtime_mode": "offline_test",
                            "test_mode": True,
                            "token_usage_source": "test_simulated",
                            "status": "completed",
                        }
                    ]
                }
            ],
        }
    ]
    entries = usage_accounting.reconcile_account_usage(
        owner_id="acct_a",
        start_at=t - 60,
        end_at=t + 60,
        session_history=history,
    )
    assert len(entries) == 1
    assert entries[0]["is_test_data"] is True
    assert entries[0]["runtime_mode"] == "offline_test"
    assert entries[0]["token_usage_source"] == "TEST_SIMULATED"
    assert usage_accounting.filter_entries(entries, data_scope="normal") == []
    assert len(usage_accounting.filter_entries(entries, data_scope="test")) == 1


def test_cross_account_session_snapshot_is_excluded():
    t = 1_700_000_000.0
    history = [
        {
            "owner_id": "acct_b",
            "created_at": t,
            "summaries": [
                {
                    "call_details": [
                        {
                            "call_id": "b-call",
                            "prompt_tokens": 10,
                            "completion_tokens": 5,
                            "total_tokens": 15,
                            "token_usage_source": "provider",
                        }
                    ]
                }
            ],
        }
    ]
    entries = usage_accounting.reconcile_account_usage(
        owner_id="acct_a",
        start_at=t - 60,
        end_at=t + 60,
        session_history=history,
    )
    assert entries == []


def test_unknown_test_provenance_is_not_forced_to_normal_in_ledger_rows(monkeypatch, tmp_path):
    db_path = tmp_path / "usage.sqlite3"
    monkeypatch.setattr(usage_ledger, "ledger_path", lambda: db_path)
    t = 1_700_000_000.0
    _record(
        db_path,
        call_id="test-ledger",
        owner_id="acct_a",
        started_at=t,
        runtime_mode="offline_test",
        test_mode=True,
        token_usage_source="test_simulated",
    )
    entries = _reconcile(db_path, "acct_a")
    assert entries[0]["is_test_data"] is True
    assert entries[0]["token_usage_source"] == "TEST_SIMULATED"
    assert usage_accounting.filter_entries(entries, data_scope="normal") == []


def test_price_rules_are_scoped_to_the_account_root(tmp_path):
    root_a = tmp_path / "acct_a"
    root_b = tmp_path / "acct_b"
    rule = ModelPriceRule(
        rule_id="rule-a",
        version_id="v1",
        canonical_model_key="synthetic:p1:m1",
        provider_id="synthetic",
        vendor_model_id="m1",
        input_price=Decimal("2"),
        output_price=Decimal("6"),
        price_unit="per_1m_tokens",
        currency="CNY",
        pricing_mode=PricingMode.FLAT,
        source_type=PriceSourceType.USER_CUSTOM,
        evidence_status=PriceEvidenceStatus.USER_CONFIGURED,
    )
    save_custom_price_rule(rule, user_root=root_a)
    assert len(load_custom_price_rules_readonly(root_a)) == 1
    assert load_custom_price_rules_readonly(root_b) == []


def test_csv_export_and_statistics_share_the_same_scope(monkeypatch, tmp_path):
    db_path = tmp_path / "usage.sqlite3"
    monkeypatch.setattr(usage_ledger, "ledger_path", lambda: db_path)
    t = 1_700_000_000.0
    _record(db_path, call_id="normal", owner_id="acct_a", started_at=t)
    _record(
        db_path,
        call_id="test",
        owner_id="acct_a",
        started_at=t,
        runtime_mode="offline_test",
        test_mode=True,
        token_usage_source="test_simulated",
    )
    monkeypatch.setenv("TZ", "Asia/Shanghai")
    csv_text, rows, truncated = usage_accounting.export_usage_csv(
        owner_id="acct_a",
        preset="custom",
        start_date="2023-11-15",
        end_date="2023-11-15",
        data_scope="normal",
        ledger_db_path=db_path,
        user_root=tmp_path,
        now_ts=t,
    )
    assert truncated is False
    assert rows == 1
    assert "normal" in csv_text
    assert "test" not in csv_text.split("\n", 1)[1]
