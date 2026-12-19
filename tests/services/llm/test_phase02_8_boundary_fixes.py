"""Phase 02.8.0: cross-window usage attribution and send-evidence boundary fixes."""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
import sqlite3
from types import SimpleNamespace

import pytest

from deeptutor.services.llm import (
    cost_estimator,
    metrics,
    request_budget,
    usage_accounting,
    usage_ledger,
)

# 2026-01-15T23:30:00Z and 2026-01-16T00:30:00Z (two adjacent UTC day windows).
BEFORE_MIDNIGHT = datetime(2026, 1, 15, 23, 30, tzinfo=timezone.utc).timestamp()
AFTER_MIDNIGHT = datetime(2026, 1, 16, 0, 30, tzinfo=timezone.utc).timestamp()


def _setup(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    db_path = tmp_path / "usage.sqlite3"
    monkeypatch.setenv("DEEPTUTOR_HOME", str(tmp_path))
    monkeypatch.setenv("DEEPTUTOR_MODEL_RUNTIME_MODE", "offline_test")
    monkeypatch.setenv("DEEPTUTOR_MODEL_TEST_RUN_ID", "p028-boundary")
    monkeypatch.setattr(request_budget, "budget_path", lambda: db_path)
    monkeypatch.setattr(usage_ledger, "ledger_path", lambda: db_path)
    monkeypatch.setattr(usage_accounting, "load_custom_price_rules_readonly", lambda root=None: [])
    monkeypatch.setattr(
        request_budget,
        "load_budget_config",
        lambda: request_budget.BudgetConfig(
            enabled=True,
            llm_max_calls=10,
            global_max_calls=100,
            test_mode=True,
            precision="exact_network",
        ),
    )
    return db_path


def _reserve_sent_pair(monkeypatch) -> tuple[str, str]:
    used = metrics.current_usage.set(
        metrics.TurnUsage(owner_id="acct_cross", session_id="s", turn_id="t")
    )
    try:
        with request_budget.model_call_scope(
            provider_id="synthetic",
            model_id="m1",
            profile_id="p1",
            canonical_model_key="synthetic:p1:m1",
        ):
            first = request_budget.reserve_request(precision="exact_network")
            request_budget.mark_request_sent(first.request_id)
            second = request_budget.reserve_request(precision="exact_network")
            request_budget.mark_request_sent(second.request_id)
    finally:
        metrics.current_usage.reset(used)
    return first.request_id, second.request_id


def _pin_event_time(db_path: Path, request_id: str, stamp: float) -> None:
    with sqlite3.connect(db_path) as conn:
        conn.execute(
            "UPDATE model_request_events SET reserved_at = ?, sent_at = ? WHERE request_id = ?",
            (stamp, stamp, request_id),
        )


def _record_cross_midnight_call(
    db_path: Path, *, before_id: str, after_id: str, tokens: int = 1500
) -> None:
    usage_ledger.record_call(
        db_path,
        {
            "call_id": "call-cross-midnight",
            "request_id": after_id,
            "attempt_ids": [before_id, after_id],
            "sent_request_ids": [before_id, after_id],
            "budget_precision": "exact_network",
            "prompt_tokens": 1000,
            "completion_tokens": tokens - 1000,
            "total_tokens": tokens,
            "token_usage_source": "provider",
            "status": "completed",
            "actually_sent": True,
        },
        started_at=BEFORE_MIDNIGHT,
        owner_id="acct_cross",
        request_status="completed",
    )


def _tokens(entries: list[dict]) -> int:
    return sum((e.get("total_tokens") or 0) for e in entries)


def test_cross_midnight_retry_counts_only_final_send(monkeypatch, tmp_path):
    db_path = _setup(monkeypatch, tmp_path)
    before_id, after_id = _reserve_sent_pair(monkeypatch)
    _pin_event_time(db_path, before_id, BEFORE_MIDNIGHT)
    _pin_event_time(db_path, after_id, AFTER_MIDNIGHT)
    _record_cross_midnight_call(db_path, before_id=before_id, after_id=after_id)

    day1 = usage_accounting.reconcile_account_usage(
        owner_id="acct_cross",
        start_at=BEFORE_MIDNIGHT - 3600,
        end_at=BEFORE_MIDNIGHT + 1800,
        ledger_db_path=db_path,
    )
    day2 = usage_accounting.reconcile_account_usage(
        owner_id="acct_cross",
        start_at=AFTER_MIDNIGHT - 600,
        end_at=AFTER_MIDNIGHT + 3600,
        ledger_db_path=db_path,
    )
    merged = usage_accounting.reconcile_account_usage(
        owner_id="acct_cross",
        start_at=BEFORE_MIDNIGHT - 3600,
        end_at=AFTER_MIDNIGHT + 3600,
        ledger_db_path=db_path,
    )

    # Stable carrier is the final send regardless of window membership.
    assert _tokens(day1) == 0
    assert _tokens(day2) == 1500
    assert _tokens(merged) == 1500
    assert [e["entry_id"] for e in merged if e["token_attribution"] == "primary_attempt"] == [
        after_id
    ]
    before_row = next(e for e in day1 if e["entry_id"] == before_id)
    assert before_row["token_attribution"] == "physical_only"
    assert before_row["total_tokens"] is None
    assert all(e["token_attribution"] != "logical_call" for e in merged)


def test_cross_midnight_overview_trends_and_csv_agree(monkeypatch, tmp_path):
    db_path = _setup(monkeypatch, tmp_path)
    before_id, after_id = _reserve_sent_pair(monkeypatch)
    _pin_event_time(db_path, before_id, BEFORE_MIDNIGHT)
    _pin_event_time(db_path, after_id, AFTER_MIDNIGHT)
    _record_cross_midnight_call(db_path, before_id=before_id, after_id=after_id)

    def overview(start: str, end: str) -> dict:
        return usage_accounting.query_usage_overview(
            owner_id="acct_cross",
            preset="custom",
            timezone_name="UTC",
            start_date=start,
            end_date=end,
            data_scope="all",
            ledger_db_path=db_path,
            now_ts=AFTER_MIDNIGHT + 7200,
        )

    day1 = overview("2026-01-15", "2026-01-15")
    day2 = overview("2026-01-16", "2026-01-16")
    merged = overview("2026-01-15", "2026-01-16")
    assert day1["tokens"]["total_tokens"] == 0
    assert day2["tokens"]["total_tokens"] == 1500
    assert merged["tokens"]["total_tokens"] == 1500

    trends = usage_accounting.query_usage_trends(
        owner_id="acct_cross",
        preset="custom",
        timezone_name="UTC",
        start_date="2026-01-15",
        end_date="2026-01-16",
        data_scope="all",
        ledger_db_path=db_path,
        now_ts=AFTER_MIDNIGHT + 7200,
    )
    assert sum(p["total_tokens"] for p in trends["days"]) == 1500

    csv_text, csv_rows, truncated = usage_accounting.export_usage_csv(
        owner_id="acct_cross",
        preset="custom",
        timezone_name="UTC",
        start_date="2026-01-15",
        end_date="2026-01-16",
        data_scope="all",
        ledger_db_path=db_path,
        now_ts=AFTER_MIDNIGHT + 7200,
    )
    assert truncated is False
    assert csv_rows == 2  # two physical events, one token carrier
    assert csv_text.count("1500") == 1


def test_rejected_after_send_keeps_send_evidence(monkeypatch, tmp_path):
    _setup(monkeypatch, tmp_path)
    collector = metrics.TurnUsage(owner_id="acct_a", session_id="s", turn_id="t")
    used = metrics.current_usage.set(collector)
    try:
        with request_budget.model_call_scope(
            provider_id="synthetic",
            model_id="m1",
            profile_id="p1",
            canonical_model_key="synthetic:p1:m1",
        ) as span:
            reserved = request_budget.reserve_request(precision="exact_network")
            request_budget.mark_request_sent(reserved.request_id)
            span.sent_request_ids.append(reserved.request_id)
            span.last_sent_evidence = "exact_network_sent"
            meter = metrics.CallMeasurement(
                model="m1", provider="synthetic", budget_span=span
            )
            meter.finish(status="rejected", failure_category="PROVIDER_REJECTED")
    finally:
        metrics.current_usage.reset(used)

    record = collector.calls[0]
    assert record["sent_evidence"] == "exact_network_sent"
    assert record["actually_sent"] is True
    assert record["status"] == "rejected"


def test_normalize_and_cost_keep_trusted_send_over_rejected_status():
    source = usage_accounting.normalize_token_source(
        "provider",
        sent_evidence="exact_network_sent",
        estimated=False,
        is_test_data=False,
        has_numbers=True,
        status="rejected",
    )
    assert source == "PROVIDER_REPORTED"

    estimate = cost_estimator.estimate_call_cost(
        {
            "sent_evidence": "exact_network_sent",
            "token_usage_source": "provider_reported",
            "status": "rejected",
            "prompt_tokens": 100,
            "completion_tokens": 50,
            "total_tokens": 150,
        }
    )
    assert estimate.status is not cost_estimator.CostStatus.NOT_SENT
    assert estimate.reason != "request_not_sent"

    unsent = cost_estimator.estimate_call_cost(
        {
            "sent_evidence": "not_sent",
            "token_usage_source": "not_sent",
            "status": "budget_rejected",
            "prompt_tokens": 100,
            "completion_tokens": 50,
            "total_tokens": 150,
        }
    )
    assert unsent.status is cost_estimator.CostStatus.NOT_SENT


def test_sent_at_evidence_survives_rejected_status():
    evidence = usage_accounting._normalize_sent_evidence(
        "not_sent",
        sent_at=BEFORE_MIDNIGHT,
        precision="exact_network",
        status="rejected",
    )
    assert evidence == "exact_network_sent"
    source = usage_accounting.normalize_token_source(
        "provider",
        sent_evidence=evidence,
        estimated=False,
        is_test_data=False,
        has_numbers=True,
        status="rejected",
    )
    assert source == "PROVIDER_REPORTED"


def test_illegal_token_values_are_not_silently_clamped(monkeypatch, tmp_path):
    db_path = _setup(monkeypatch, tmp_path)
    usage_ledger.record_call(
        db_path,
        {
            "call_id": "call-illegal",
            "request_id": "",
            "prompt_tokens": -5,
            "completion_tokens": 10,
            "total_tokens": 5,
            "cache_read_input_tokens": -1,
            "token_usage_source": "provider",
            "status": "completed",
        },
        started_at=BEFORE_MIDNIGHT,
        owner_id="acct_cross",
        request_status="completed",
    )
    entries = usage_accounting.reconcile_account_usage(
        owner_id="acct_cross",
        start_at=BEFORE_MIDNIGHT - 60,
        end_at=BEFORE_MIDNIGHT + 60,
        ledger_db_path=db_path,
    )
    entry = entries[0]
    assert entry["prompt_tokens"] is None
    assert entry["cache_read_input_tokens"] is None
    assert set(entry["invalid_token_fields"]) == {"prompt_tokens", "cache_read_input_tokens"}
    assert entry["cost_dict"]["status"] == "USAGE_INCONSISTENT"
    assert "invalid_token_fields" in entry["cost_dict"]["reason"]

    rows = usage_accounting.query_usage_calls(
        owner_id="acct_cross",
        preset="custom",
        timezone_name="UTC",
        start_date="2026-01-15",
        end_date="2026-01-15",
        data_scope="all",
        ledger_db_path=db_path,
        now_ts=AFTER_MIDNIGHT + 7200,
    )
    assert rows["items"][0]["invalid_token_fields"] == [
        "prompt_tokens",
        "cache_read_input_tokens",
    ]

    assert usage_accounting._int_or_none(-3) is None
    assert usage_accounting._int_or_none(2.5) is None
    assert usage_accounting._int_or_none("3.0") == 3
    assert usage_accounting._int_or_none(True) is None
