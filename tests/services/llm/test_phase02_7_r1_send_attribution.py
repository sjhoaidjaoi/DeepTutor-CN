"""Phase 02.7-R1 Task 2: send-evidence precision and attempt attribution."""

from __future__ import annotations

from pathlib import Path
import sqlite3
from types import SimpleNamespace

import pytest

from deeptutor.services.llm import metrics, request_budget, usage_accounting, usage_ledger


def _setup(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    *,
    llm_max_calls: int | None = 1,
) -> Path:
    db_path = tmp_path / "usage.sqlite3"
    monkeypatch.setenv("DEEPTUTOR_HOME", str(tmp_path))
    monkeypatch.setenv("DEEPTUTOR_MODEL_RUNTIME_MODE", "offline_test")
    monkeypatch.setenv("DEEPTUTOR_MODEL_TEST_RUN_ID", "r1-attr")
    monkeypatch.setattr(request_budget, "budget_path", lambda: db_path)
    monkeypatch.setattr(usage_ledger, "ledger_path", lambda: db_path)
    monkeypatch.setattr(usage_accounting, "load_custom_price_rules_readonly", lambda root=None: [])
    monkeypatch.setattr(
        request_budget,
        "load_budget_config",
        lambda: request_budget.BudgetConfig(
            enabled=True,
            llm_max_calls=llm_max_calls,
            global_max_calls=100,
            test_mode=True,
            precision="exact_network",
        ),
    )
    return db_path


def _send_one(monkeypatch, owner_id: str = "acct_a") -> tuple[str, str, float]:
    collector = metrics.TurnUsage(owner_id=owner_id, session_id="sess-attr", turn_id="turn-attr")
    usage_token = metrics.current_usage.set(collector)
    try:
        with request_budget.model_call_scope(
            provider_id="synthetic",
            model_id="m1",
            profile_id="p1",
            canonical_model_key="synthetic:p1:m1",
        ) as span:
            first = request_budget.reserve_request(precision="exact_network")
            request_budget.mark_request_sent(first.request_id)
            span.sent_request_ids.append(first.request_id)
            span.last_sent_evidence = "exact_network_sent"
            with pytest.raises(request_budget.ModelBudgetExceeded):
                request_budget.reserve_request(precision="exact_network")
    finally:
        metrics.current_usage.reset(usage_token)
    events = request_budget.request_records(0, 9_999_999_999)
    send_event = next(e for e in events if e.get("sent_at") is not None)
    reject_event = next(e for e in events if e.get("status") == "rejected")
    return str(send_event["request_id"]), str(reject_event["request_id"]), float(send_event["reserved_at"])


def _record_spanned_call(
    db_path: Path,
    *,
    call_id: str,
    request_id: str,
    attempt_ids: list[str],
    sent_ids: list[str],
    started_at: float,
    owner_id: str = "acct_a",
    tokens: int = 1500,
    token_usage_source: str = "provider",
    status: str = "rejected",
):
    usage_ledger.record_call(
        db_path,
        {
            "call_id": call_id,
            "request_id": request_id,
            "attempt_ids": attempt_ids,
            "sent_request_ids": sent_ids,
            "budget_precision": "exact_network",
            "prompt_tokens": 1000,
            "completion_tokens": 500,
            "total_tokens": tokens,
            "token_usage_source": token_usage_source,
            "status": status,
            "actually_sent": bool(sent_ids),
        },
        started_at=started_at,
        owner_id=owner_id,
        request_status=status,
    )


def test_rejected_attempt_does_not_inherit_previous_send_tokens(monkeypatch, tmp_path):
    db_path = _setup(monkeypatch, tmp_path)
    send_id, reject_id, started = _send_one(monkeypatch)
    _record_spanned_call(
        db_path,
        call_id="call-1",
        request_id=reject_id,
        attempt_ids=[send_id, reject_id],
        sent_ids=[send_id],
        started_at=started,
    )
    entries = usage_accounting.reconcile_account_usage(
        owner_id="acct_a",
        start_at=started - 60,
        end_at=started + 60,
        ledger_db_path=db_path,
    )
    by_id = {e["entry_id"]: e for e in entries}
    assert by_id[send_id]["token_attribution"] == "primary_attempt"
    assert by_id[send_id]["total_tokens"] == 1500
    assert by_id[reject_id]["token_attribution"] == "physical_only"
    assert by_id[reject_id]["total_tokens"] is None
    assert by_id[reject_id]["prompt_tokens"] is None
    assert by_id[reject_id]["sent_evidence"] == "not_sent"
    assert sum((e.get("total_tokens") or 0) for e in entries) == 1500


def test_unknown_budget_precision_with_sent_at_is_not_exact_network(monkeypatch, tmp_path):
    db_path = _setup(monkeypatch, tmp_path)
    send_id, _, started = _send_one(monkeypatch)
    with sqlite3.connect(db_path) as conn:
        conn.execute(
            "UPDATE model_request_events SET budget_precision = 'unknown', sent_evidence = '' "
            "WHERE request_id = ?",
            (send_id,),
        )
    _record_spanned_call(
        db_path,
        call_id="call-unknown-precision",
        request_id=send_id,
        attempt_ids=[send_id],
        sent_ids=[],
        started_at=started,
        token_usage_source="unknown",
        status="completed",
    )
    entries = usage_accounting.reconcile_account_usage(
        owner_id="acct_a",
        start_at=started - 60,
        end_at=started + 60,
        ledger_db_path=db_path,
    )
    carrier = next(e for e in entries if e["entry_id"] == send_id)
    assert carrier["budget_precision"] == "unknown"
    assert carrier["sent_evidence"] == "unknown"
    assert carrier["actually_sent"] is False


def test_invocation_only_precision_remains_separate(monkeypatch, tmp_path):
    db_path = _setup(monkeypatch, tmp_path)
    send_id, _, started = _send_one(monkeypatch)
    with sqlite3.connect(db_path) as conn:
        conn.execute(
            "UPDATE model_request_events SET budget_precision = 'invocation_only', "
            "sent_evidence = '' WHERE request_id = ?",
            (send_id,),
        )
    _record_spanned_call(
        db_path,
        call_id="call-invocation",
        request_id=send_id,
        attempt_ids=[send_id],
        sent_ids=[send_id],
        started_at=started,
        status="completed",
    )
    entries = usage_accounting.reconcile_account_usage(
        owner_id="acct_a",
        start_at=started - 60,
        end_at=started + 60,
        ledger_db_path=db_path,
    )
    carrier = next(e for e in entries if e["entry_id"] == send_id)
    assert carrier["sent_evidence"] == "invocation_sent"
    assert carrier["actually_sent"] is True
    assert carrier["budget_precision"] == "invocation_only"


def test_sent_then_failed_keeps_send_fact_and_unknown_cost(monkeypatch, tmp_path):
    db_path = _setup(monkeypatch, tmp_path)
    send_id, _, started = _send_one(monkeypatch)
    with sqlite3.connect(db_path) as conn:
        conn.execute(
            "UPDATE model_request_events SET status = 'failed', failure_category = 'TIMEOUT', "
            "sent_evidence = '' WHERE request_id = ?",
            (send_id,),
        )
    _record_spanned_call(
        db_path,
        call_id="call-failed-after-send",
        request_id=send_id,
        attempt_ids=[send_id],
        sent_ids=[send_id],
        started_at=started,
        token_usage_source="unknown",
        status="failed",
    )
    entries = usage_accounting.reconcile_account_usage(
        owner_id="acct_a",
        start_at=started - 60,
        end_at=started + 60,
        ledger_db_path=db_path,
    )
    assert entries[0]["sent_evidence"] == "exact_network_sent"
    assert entries[0]["actually_sent"] is True
    assert entries[0]["token_usage_source"] == "UNKNOWN"
    assert entries[0]["cost_dict"]["status"] == "USAGE_UNKNOWN"


def test_cancelled_after_send_does_not_erase_send_fact(monkeypatch, tmp_path):
    db_path = _setup(monkeypatch, tmp_path)
    send_id, _, started = _send_one(monkeypatch)
    with sqlite3.connect(db_path) as conn:
        conn.execute(
            "UPDATE model_request_events SET status = 'cancelled', sent_evidence = '' "
            "WHERE request_id = ?",
            (send_id,),
        )
    _record_spanned_call(
        db_path,
        call_id="call-cancelled-after-send",
        request_id=send_id,
        attempt_ids=[send_id],
        sent_ids=[send_id],
        started_at=started,
        token_usage_source="unknown",
        status="cancelled",
    )
    entries = usage_accounting.reconcile_account_usage(
        owner_id="acct_a",
        start_at=started - 60,
        end_at=started + 60,
        ledger_db_path=db_path,
    )
    assert entries[0]["sent_evidence"] == "exact_network_sent"
    assert entries[0]["actually_sent"] is True


def test_concurrent_measurements_in_one_span_keep_their_own_request_ids(monkeypatch, tmp_path):
    _setup(monkeypatch, tmp_path, llm_max_calls=10)
    collector = metrics.TurnUsage(session_id="sess-c", turn_id="turn-c", owner_id="acct_a")
    usage_token = metrics.current_usage.set(collector)
    span = request_budget.RequestSpan(
        context=request_budget.ModelCallContext(
            request_id="logical-concurrent",
            logical_request_id="logical-concurrent",
            provider_id="synthetic",
            model_id="m1",
            budget_precision="exact_network",
        )
    )
    try:
        m1 = metrics.CallMeasurement(model="m1", provider="synthetic", budget_span=span)
        m2 = metrics.CallMeasurement(model="m1", provider="synthetic", budget_span=span)

        token1 = request_budget.bind_measurement_meter(m1)
        try:
            r1 = request_budget.reserve_request(precision="exact_network")
            request_budget.mark_request_sent(r1.request_id)
            request_budget._note_measurement_request(r1.request_id, sent=True)
        finally:
            request_budget.reset_measurement_meter(token1)

        token2 = request_budget.bind_measurement_meter(m2)
        try:
            r2 = request_budget.reserve_request(precision="exact_network")
            request_budget.mark_request_sent(r2.request_id)
            request_budget._note_measurement_request(r2.request_id, sent=True)
        finally:
            request_budget.reset_measurement_meter(token2)

        m1.finish(SimpleNamespace(usage={"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15}))
        m2.finish(SimpleNamespace(usage={"prompt_tokens": 20, "completion_tokens": 10, "total_tokens": 30}))
    finally:
        metrics.current_usage.reset(usage_token)
    assert collector.calls[0]["request_id"] == r1.request_id
    assert collector.calls[1]["request_id"] == r2.request_id
    assert r1.request_id != r2.request_id


def test_window_boundary_event_uses_referenced_ledger_row_once(monkeypatch, tmp_path):
    db_path = _setup(monkeypatch, tmp_path)
    send_id, _, started = _send_one(monkeypatch)
    # Ledger call starts just before the query window; the send event is inside.
    _record_spanned_call(
        db_path,
        call_id="call-boundary",
        request_id=send_id,
        attempt_ids=[send_id],
        sent_ids=[send_id],
        started_at=started - 30,
        status="completed",
    )
    entries = usage_accounting.reconcile_account_usage(
        owner_id="acct_a",
        start_at=started - 10,
        end_at=started + 60,
        ledger_db_path=db_path,
    )
    carrier = next(e for e in entries if e["entry_id"] == send_id)
    assert carrier["total_tokens"] == 1500
    assert carrier["token_attribution"] == "primary_attempt"
    assert sum((e.get("total_tokens") or 0) for e in entries) == 1500


def test_duplicate_measurement_for_same_attempt_is_counted_once(monkeypatch, tmp_path):
    db_path = _setup(monkeypatch, tmp_path)
    send_id, _, started = _send_one(monkeypatch)
    for call_id in ("call-dup-a", "call-dup-b"):
        _record_spanned_call(
            db_path,
            call_id=call_id,
            request_id=send_id,
            attempt_ids=[send_id],
            sent_ids=[send_id],
            started_at=started,
            status="completed",
        )
    entries = usage_accounting.reconcile_account_usage(
        owner_id="acct_a",
        start_at=started - 60,
        end_at=started + 60,
        ledger_db_path=db_path,
    )
    assert sum((e.get("total_tokens") or 0) for e in entries) == 1500
    assert sum(1 for e in entries if e.get("token_attribution") == "primary_attempt") == 1


def test_uncorrelated_legacy_call_keeps_logical_tokens(monkeypatch, tmp_path):
    db_path = _setup(monkeypatch, tmp_path)
    started = 1_700_000_000.0
    _record_spanned_call(
        db_path,
        call_id="call-legacy",
        request_id="",
        attempt_ids=[],
        sent_ids=[],
        started_at=started,
        token_usage_source="provider",
        status="completed",
    )
    entries = usage_accounting.reconcile_account_usage(
        owner_id="acct_a",
        start_at=started - 60,
        end_at=started + 60,
        ledger_db_path=db_path,
    )
    assert len(entries) == 1
    assert entries[0]["token_attribution"] == "logical_call"
    assert entries[0]["total_tokens"] == 1500

def test_shared_span_sequential_measurements_do_not_cross_attribute(monkeypatch, tmp_path):
    _setup(monkeypatch, tmp_path, llm_max_calls=10)
    collector = metrics.TurnUsage(session_id="sess-s", turn_id="turn-s", owner_id="acct_a")
    usage_token = metrics.current_usage.set(collector)
    span = request_budget.RequestSpan(
        context=request_budget.ModelCallContext(
            request_id="logical-sequential",
            logical_request_id="logical-sequential",
            provider_id="synthetic",
            model_id="m1",
            budget_precision="exact_network",
        )
    )
    try:
        m1 = metrics.CallMeasurement(model="m1", provider="synthetic", budget_span=span)
        r1 = request_budget.reserve_request(span=span, meter=m1, precision="exact_network")
        request_budget.mark_request_sent(r1.request_id)
        meter_token = request_budget.bind_measurement_meter(m1)
        try:
            request_budget._note_measurement_request(r1.request_id, sent=True)
        finally:
            request_budget.reset_measurement_meter(meter_token)
        m1.finish(SimpleNamespace(usage={"prompt_tokens": 5, "completion_tokens": 5, "total_tokens": 10}))

        m2 = metrics.CallMeasurement(model="m1", provider="synthetic", budget_span=span)
        r2 = request_budget.reserve_request(span=span, meter=m2, precision="exact_network")
        request_budget.mark_request_sent(r2.request_id)
        meter_token = request_budget.bind_measurement_meter(m2)
        try:
            request_budget._note_measurement_request(r2.request_id, sent=True)
        finally:
            request_budget.reset_measurement_meter(meter_token)
        m2.finish(SimpleNamespace(usage={"prompt_tokens": 7, "completion_tokens": 3, "total_tokens": 10}))
    finally:
        metrics.current_usage.reset(usage_token)

    assert collector.calls[0]["request_id"] == r1.request_id
    assert collector.calls[1]["request_id"] == r2.request_id
