"""Phase 02.7-R1 boundary experiments: independent inputs, expectations, and outputs.

Each experiment records the actual input, an independently computed expectation
(Decimal literals / explicit rules, never derived by the code under test), the
observed output, whether they match, and the failure reason when they do not.
"""

from __future__ import annotations

from contextlib import contextmanager
from decimal import Decimal
import json
import os
from pathlib import Path
import sqlite3
import sys
import tempfile
from types import SimpleNamespace
from unittest.mock import patch

REPO_ROOT = Path(__file__).resolve().parents[2]
OUT_PATH = REPO_ROOT / "docs-cn" / "phase-02-7-r1" / "boundary-experiment-results.json"
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from deeptutor.services.llm import (  # noqa: E402
    metrics,
    request_budget,
    usage_accounting,
    usage_ledger,
)
from deeptutor.services.llm.cost_estimator import (  # noqa: E402
    CurrencyCostAccumulator,
    estimate_call_cost,
)
from deeptutor.services.llm.pricing import (  # noqa: E402
    ModelPriceRule,
    PriceEvidenceStatus,
    PriceSourceType,
    PricingMode,
    load_custom_price_rules_readonly,
    save_custom_price_rule,
)

RESULTS: list[dict] = []


def _dec(value) -> str | None:
    return None if value is None else format(Decimal(value), "f")


def _record(
    group: str,
    name: str,
    input_obj: dict,
    expected: dict,
    actual: dict,
) -> None:
    mismatch = {k: (expected[k], actual.get(k)) for k in expected if expected[k] != actual.get(k)}
    RESULTS.append(
        {
            "group": group,
            "name": name,
            "input": input_obj,
            "expected": expected,
            "actual": actual,
            "match": not mismatch,
            "reason": "" if not mismatch else f"expected/actual differ: {mismatch}",
        }
    )


# ---------------------------------------------------------------------------
# Task 1: partial / unknown token accounting
# ---------------------------------------------------------------------------

def _rule(
    *,
    input_price: str = "2",
    output_price: str = "6",
    cache_read_price: str | None = None,
    cache_write_price: str | None = None,
    reasoning_price: str | None = None,
    reasoning_rule: str = "included_in_output",
) -> ModelPriceRule:
    return ModelPriceRule(
        rule_id="r1-boundary-rule",
        version_id="v1",
        provider_id="synthetic",
        vendor_model_id="synthetic-llm",
        input_price=Decimal(input_price),
        output_price=Decimal(output_price),
        cache_read_price=Decimal(cache_read_price) if cache_read_price is not None else None,
        cache_write_price=Decimal(cache_write_price) if cache_write_price is not None else None,
        reasoning_price=Decimal(reasoning_price) if reasoning_price is not None else None,
        reasoning_pricing_rule=reasoning_rule,
        price_unit="per_1m_tokens",
        currency="CNY",
        pricing_mode=PricingMode.FLAT,
        source_type=PriceSourceType.USER_CUSTOM,
        evidence_status=PriceEvidenceStatus.USER_CONFIGURED,
    )


def _call(**overrides):
    base = {
        "sent_evidence": "exact_network_sent",
        "token_usage_source": "provider",
        "status": "completed",
    }
    base.update(overrides)
    return base


def _est_actual(est) -> dict:
    return {
        "status": est.status.value,
        "total_cost": _dec(est.total_cost),
        "input_cost": _dec(est.input_cost),
        "output_cost": _dec(est.output_cost),
        "unknown_components": list(est.unknown_components),
        "derivation_basis": est.derivation_basis,
    }


def run_partial_token_experiments() -> None:
    group = "partial_token_cost"

    est = estimate_call_cost(_call(total_tokens=1000), rule=_rule())
    _record(
        group,
        "total_only_different_prices_not_full",
        {"total_tokens": 1000, "input_price": "2/1M", "output_price": "6/1M"},
        {
            "status": "ESTIMATED_PARTIAL",
            "total_cost": None,
            "input_cost": None,
            "output_cost": None,
            "unknown_components": ["input_tokens", "output_tokens"],
            "derivation_basis": "",
            "not_equal_to_naive_0002": True,
        },
        {
            **_est_actual(est),
            "not_equal_to_naive_0002": est.total_cost != Decimal("0.002"),
        },
    )

    est = estimate_call_cost(_call(prompt_tokens=1000), rule=_rule())
    _record(
        group,
        "prompt_only_keeps_output_unknown",
        {"prompt_tokens": 1000, "prices": "2/6"},
        {
            "status": "ESTIMATED_PARTIAL",
            "total_cost": None,
            "input_cost": "0.002",
            "output_cost": None,
            "unknown_components": ["output_tokens"],
        },
        _est_actual(est),
    )

    est = estimate_call_cost(_call(completion_tokens=500), rule=_rule())
    _record(
        group,
        "completion_only_keeps_input_unknown",
        {"completion_tokens": 500, "prices": "2/6"},
        {
            "status": "ESTIMATED_PARTIAL",
            "total_cost": None,
            "input_cost": None,
            "output_cost": "0.003",
            "unknown_components": ["input_tokens"],
        },
        _est_actual(est),
    )

    est = estimate_call_cost(_call(total_tokens=1000, prompt_tokens=400), rule=_rule())
    _record(
        group,
        "total_plus_prompt_derives_completion",
        {"total_tokens": 1000, "prompt_tokens": 400, "prices": "2/6"},
        {
            "status": "ESTIMATED_FROM_PROVIDER_USAGE",
            "total_cost": "0.0044",  # 400*2/1M + 600*6/1M
            "derivation_basis": "completion_tokens_derived_from_total_minus_prompt",
        },
        _est_actual(est),
    )

    est = estimate_call_cost(_call(total_tokens=1000, completion_tokens=300), rule=_rule())
    _record(
        group,
        "total_plus_completion_derives_prompt",
        {"total_tokens": 1000, "completion_tokens": 300, "prices": "2/6"},
        {
            "status": "ESTIMATED_FROM_PROVIDER_USAGE",
            "total_cost": "0.0032",  # 700*2/1M + 300*6/1M
            "derivation_basis": "prompt_tokens_derived_from_total_minus_completion",
        },
        _est_actual(est),
    )

    est = estimate_call_cost(_call(total_tokens=1000), rule=_rule(input_price="2", output_price="2"))
    _record(
        group,
        "equal_prices_total_only_can_be_fully_priced",
        {"total_tokens": 1000, "prices": "2/2"},
        {
            "status": "ESTIMATED_FROM_PROVIDER_USAGE",
            "total_cost": "0.002",
            "derivation_basis": "total_only_uniform_input_output_price",
        },
        _est_actual(est),
    )

    est = estimate_call_cost(
        _call(prompt_tokens=1000, completion_tokens=500, total_tokens=1500), rule=_rule()
    )
    _record(
        group,
        "complete_tokens_keep_decimal_result",
        {"prompt_tokens": 1000, "completion_tokens": 500, "total_tokens": 1500},
        {"status": "ESTIMATED_FROM_PROVIDER_USAGE", "total_cost": "0.005"},
        _est_actual(est),
    )

    est = estimate_call_cost(
        _call(prompt_tokens=1000, completion_tokens=500, total_tokens=1400), rule=_rule()
    )
    _record(
        group,
        "inconsistent_total_not_silently_clamped",
        {"prompt_tokens": 1000, "completion_tokens": 500, "total_tokens": 1400},
        {"status": "USAGE_INCONSISTENT", "total_cost": None, "reason_contains": "total_tokens_mismatch"},
        {**_est_actual(est), "reason_contains": "total_tokens_mismatch" if "total_tokens_mismatch" in est.reason else est.reason},
    )

    est = estimate_call_cost(
        _call(prompt_tokens=1000, completion_tokens=0, total_tokens=1000, cache_read_input_tokens=1200),
        rule=_rule(cache_read_price="0.4"),
    )
    _record(
        group,
        "cache_tokens_exceeding_prompt_inconsistent",
        {"prompt_tokens": 1000, "cache_read_input_tokens": 1200},
        {"status": "USAGE_INCONSISTENT", "total_cost": None},
        _est_actual(est),
    )

    est = estimate_call_cost(
        _call(prompt_tokens=1000, completion_tokens=500, total_tokens=1500, reasoning_tokens=600),
        rule=_rule(reasoning_rule="separate", reasoning_price="6"),
    )
    _record(
        group,
        "reasoning_tokens_exceeding_completion_inconsistent",
        {"completion_tokens": 500, "reasoning_tokens": 600},
        {"status": "USAGE_INCONSISTENT", "total_cost": None},
        _est_actual(est),
    )

    est = estimate_call_cost(_call(prompt_tokens=-1, total_tokens=1000), rule=_rule())
    _record(
        group,
        "negative_token_field_inconsistent",
        {"prompt_tokens": -1, "total_tokens": 1000},
        {"status": "USAGE_INCONSISTENT", "total_cost": None},
        _est_actual(est),
    )

    est = estimate_call_cost(
        _call(token_usage_source="local_estimated", prompt_tokens=1000, completion_tokens=0, total_tokens=1000),
        rule=_rule(),
    )
    _record(
        group,
        "local_estimated_is_not_provider_reported",
        {"token_usage_source": "local_estimated", "prompt_tokens": 1000},
        {"status": "ESTIMATED_FROM_LOCAL_USAGE", "total_cost": "0.002"},
        _est_actual(est),
    )

    est = estimate_call_cost(
        _call(token_usage_source="unknown", prompt_tokens=1000, completion_tokens=500, total_tokens=1500),
        rule=_rule(),
    )
    _record(
        group,
        "unknown_source_stays_unknown",
        {"token_usage_source": "unknown", "tokens": 1500},
        {"status": "USAGE_UNKNOWN", "total_cost": None},
        _est_actual(est),
    )

    est = estimate_call_cost(_call(service_type="embedding", total_tokens=2000), rule=_rule())
    _record(
        group,
        "embedding_total_only_billed_as_input",
        {"service_type": "embedding", "total_tokens": 2000},
        {"status": "ESTIMATED_FROM_PROVIDER_USAGE", "total_cost": "0.004", "embedding_input_tokens": 2000},
        {
            **_est_actual(est),
            "embedding_input_tokens": est.billable_tokens_breakdown.get("embedding_input_tokens"),
        },
    )

    est = estimate_call_cost(
        _call(prompt_tokens=1000, completion_tokens=0, total_tokens=1000),
        rule=_rule(cache_read_price="0.4"),
    )
    _record(
        group,
        "unknown_cache_dimension_prevents_full_input_cost",
        {"prompt_tokens": 1000, "cache_read_price": "0.4", "cache_read_input_tokens": None},
        {"status": "ESTIMATED_PARTIAL", "input_cost": None, "unknown_components": ["input_tokens"]},
        _est_actual(est),
    )

    acc = CurrencyCostAccumulator()
    acc.add(
        estimate_call_cost(
            _call(prompt_tokens=1000, completion_tokens=500, total_tokens=1500), rule=_rule()
        )
    )
    acc.add(estimate_call_cost(_call(total_tokens=1000), rule=_rule()))
    summary = acc.to_summary()
    _record(
        group,
        "partial_usage_reduces_overview_coverage",
        {"calls": ["complete 1000/500", "total_only 1000"]},
        {
            "known_cost_calls": 1,
            "unknown_cost_calls": 1,
            "partial_cost_calls": 1,
            "coverage_ratio": 0.5,
            "has_incomplete_coverage": True,
        },
        {
            "known_cost_calls": summary["known_cost_calls"],
            "unknown_cost_calls": summary["unknown_cost_calls"],
            "partial_cost_calls": summary["partial_cost_calls"],
            "coverage_ratio": summary["coverage_ratio"],
            "has_incomplete_coverage": summary["has_incomplete_coverage"],
        },
    )


# ---------------------------------------------------------------------------
# Task 2: send evidence and attempt reconciliation
# ---------------------------------------------------------------------------

@contextmanager
def _env(tmp: Path, db_path: Path, *, llm_max_calls: int = 1):
    env = {
        "DEEPTUTOR_HOME": str(tmp),
        "DEEPTUTOR_MODEL_RUNTIME_MODE": "offline_test",
        "DEEPTUTOR_MODEL_TEST_RUN_ID": "r1-boundary",
    }
    with (
        patch.dict(os.environ, env),
        patch.object(request_budget, "budget_path", lambda: db_path),
        patch.object(usage_ledger, "ledger_path", lambda: db_path),
        patch.object(usage_accounting, "load_custom_price_rules_readonly", lambda root=None: []),
        patch.object(
            request_budget,
            "load_budget_config",
            lambda: request_budget.BudgetConfig(
                enabled=True,
                llm_max_calls=llm_max_calls,
                global_max_calls=100,
                test_mode=True,
                precision="exact_network",
            ),
        ),
    ):
        yield


def _send_one(owner_id: str = "acct_a") -> tuple[str, str, float]:
    collector = metrics.TurnUsage(owner_id=owner_id, session_id="sess-boundary", turn_id="turn-boundary")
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
            try:
                request_budget.reserve_request(precision="exact_network")
            except request_budget.ModelBudgetExceeded:
                pass
    finally:
        metrics.current_usage.reset(usage_token)
    events = request_budget.request_records(0, 9_999_999_999)
    send_event = next(e for e in events if e.get("sent_at") is not None)
    reject_event = next(e for e in events if e.get("status") == "rejected")
    return str(send_event["request_id"]), str(reject_event["request_id"]), float(send_event["reserved_at"])


def _record_call(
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
    profile_id: str = "p1",
) -> None:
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
            "model": "m1",
            "provider": "synthetic",
            "profile_id": profile_id,
        },
        started_at=started_at,
        owner_id=owner_id,
        request_status=status,
    )


def _reconcile(db_path: Path, started: float, owner_id: str = "acct_a"):
    return usage_accounting.reconcile_account_usage(
        owner_id=owner_id,
        start_at=started - 60,
        end_at=started + 60,
        ledger_db_path=db_path,
    )


def run_send_attribution_experiments(base: Path) -> None:
    group = "send_evidence_and_attempts"

    # 1. first send + second rejected attempt: rejected must not inherit tokens.
    tmp = Path(tempfile.mkdtemp(prefix="send1_", dir=base))
    db = tmp / "usage.sqlite3"
    with _env(tmp, db):
        send_id, reject_id, started = _send_one()
        _record_call(
            db,
            call_id="call-1",
            request_id=reject_id,
            attempt_ids=[send_id, reject_id],
            sent_ids=[send_id],
            started_at=started,
        )
        entries = _reconcile(db, started)
        by_id = {e["entry_id"]: e for e in entries}
        _record(
            group,
            "rejected_attempt_does_not_inherit_send_tokens",
            {
                "sent_request_ids": [send_id],
                "attempt_ids": [send_id, reject_id],
                "request_id": reject_id,
                "call_tokens": 1500,
            },
            {
                "send_entry_tokens": 1500,
                "send_entry_attribution": "primary_attempt",
                "reject_entry_tokens": None,
                "reject_entry_attribution": "physical_only",
                "reject_sent_evidence": "not_sent",
                "sum_tokens": 1500,
            },
            {
                "send_entry_tokens": by_id[send_id]["total_tokens"],
                "send_entry_attribution": by_id[send_id]["token_attribution"],
                "reject_entry_tokens": by_id[reject_id]["total_tokens"],
                "reject_entry_attribution": by_id[reject_id]["token_attribution"],
                "reject_sent_evidence": by_id[reject_id]["sent_evidence"],
                "sum_tokens": sum((e.get("total_tokens") or 0) for e in entries),
            },
        )

    # 2. unknown precision + sent_at must not become exact_network_sent.
    tmp = Path(tempfile.mkdtemp(prefix="unknown_precision_", dir=base))
    db = tmp / "usage.sqlite3"
    with _env(tmp, db):
        send_id, _, started = _send_one()
        with sqlite3.connect(db) as conn:
            conn.execute(
                "UPDATE model_request_events SET budget_precision='unknown', sent_evidence='' "
                "WHERE request_id = ?",
                (send_id,),
            )
        _record_call(
            db,
            call_id="call-unknown-precision",
            request_id=send_id,
            attempt_ids=[send_id],
            sent_ids=[],
            started_at=started,
            token_usage_source="unknown",
            status="completed",
        )
        carrier = next(e for e in _reconcile(db, started) if e["entry_id"] == send_id)
        _record(
            group,
            "unknown_precision_sent_at_is_not_exact_network",
            {"budget_precision": "unknown", "sent_at": "present", "sent_evidence": ""},
            {"sent_evidence": "unknown", "actually_sent": False},
            {"sent_evidence": carrier["sent_evidence"], "actually_sent": carrier["actually_sent"]},
        )

    # 3/4. sent then failed / cancelled keeps the send fact and unknown cost.
    for status, label in (("failed", "failed"), ("cancelled", "cancelled")):
        tmp = Path(tempfile.mkdtemp(prefix=f"after_send_{status}_", dir=base))
        db = tmp / "usage.sqlite3"
        with _env(tmp, db):
            send_id, _, started = _send_one()
            with sqlite3.connect(db) as conn:
                conn.execute(
                    "UPDATE model_request_events SET status=?, sent_evidence='' WHERE request_id=?",
                    (status, send_id),
                )
            _record_call(
                db,
                call_id=f"call-{status}-after-send",
                request_id=send_id,
                attempt_ids=[send_id],
                sent_ids=[send_id],
                started_at=started,
                token_usage_source="unknown",
                status=status,
            )
            entry = _reconcile(db, started)[0]
            _record(
                group,
                f"{label}_after_send_keeps_send_fact",
                {"status": status, "sent_at": "present", "token_usage_source": "unknown"},
                {
                    "sent_evidence": "exact_network_sent",
                    "actually_sent": True,
                    "cost_status": "USAGE_UNKNOWN",
                },
                {
                    "sent_evidence": entry["sent_evidence"],
                    "actually_sent": entry["actually_sent"],
                    "cost_status": entry["cost_dict"]["status"],
                },
            )

    # 5. duplicate measurement of the same physical attempt counts once.
    tmp = Path(tempfile.mkdtemp(prefix="dup_", dir=base))
    db = tmp / "usage.sqlite3"
    with _env(tmp, db):
        send_id, _, started = _send_one()
        for call_id in ("call-dup-a", "call-dup-b"):
            _record_call(
                db,
                call_id=call_id,
                request_id=send_id,
                attempt_ids=[send_id],
                sent_ids=[send_id],
                started_at=started,
                status="completed",
            )
        entries = _reconcile(db, started)
        _record(
            group,
            "duplicate_measurement_counts_once",
            {"physical_attempt": send_id, "duplicate_call_rows": 2, "tokens_each": 1500},
            {"sum_tokens": 1500, "primary_attempt_entries": 1},
            {
                "sum_tokens": sum((e.get("total_tokens") or 0) for e in entries),
                "primary_attempt_entries": sum(
                    1 for e in entries if e.get("token_attribution") == "primary_attempt"
                ),
            },
        )

    # 6. real retries: last successful send owns the logical tokens, once.
    tmp = Path(tempfile.mkdtemp(prefix="retries_", dir=base))
    db = tmp / "usage.sqlite3"
    with _env(tmp, db, llm_max_calls=5):
        collector = metrics.TurnUsage(owner_id="acct_a", session_id="sess-r", turn_id="turn-r")
        token = metrics.current_usage.set(collector)
        sent = []
        try:
            with request_budget.model_call_scope(
                provider_id="synthetic", model_id="m1", profile_id="p1",
                canonical_model_key="synthetic:p1:m1",
            ) as span:
                for _ in range(2):
                    res = request_budget.reserve_request(precision="exact_network")
                    request_budget.mark_request_sent(res.request_id)
                    span.sent_request_ids.append(res.request_id)
                    sent.append(res.request_id)
                span.last_sent_evidence = "exact_network_sent"
                started = float(request_budget.request_records(0, 9_999_999_999)[0]["reserved_at"])
        finally:
            metrics.current_usage.reset(token)
        _record_call(
            db,
            call_id="call-retries",
            request_id=sent[-1],
            attempt_ids=sent,
            sent_ids=sent,
            started_at=started,
            status="completed",
        )
        entries = _reconcile(db, started)
        carriers = [e for e in entries if e.get("token_attribution") == "primary_attempt"]
        _record(
            group,
            "real_retries_keep_independent_events_single_carrier",
            {"attempt_ids": sent, "sent_request_ids": sent, "call_tokens": 1500},
            {
                "physical_sent_entries": 2,
                "primary_attempt_entries": 1,
                "carrier_entry_id": sent[-1],
                "sum_tokens": 1500,
            },
            {
                "physical_sent_entries": sum(
                    1 for e in entries if e["sent_evidence"] == "exact_network_sent"
                ),
                "primary_attempt_entries": len(carriers),
                "carrier_entry_id": carriers[0]["entry_id"] if carriers else None,
                "sum_tokens": sum((e.get("total_tokens") or 0) for e in entries),
            },
        )

    # 7. window boundary: call row starts before the window, send event inside.
    tmp = Path(tempfile.mkdtemp(prefix="boundary_", dir=base))
    db = tmp / "usage.sqlite3"
    with _env(tmp, db):
        send_id, _, started = _send_one()
        _record_call(
            db,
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
            ledger_db_path=db,
        )
        carrier = next((e for e in entries if e["entry_id"] == send_id), None)
        _record(
            group,
            "window_boundary_event_linked_once",
            {"ledger_started_at": started - 30, "window_start": started - 10, "send_inside_window": True},
            {"carrier_tokens": 1500, "sum_tokens": 1500},
            {
                "carrier_tokens": None if carrier is None else carrier["total_tokens"],
                "sum_tokens": sum((e.get("total_tokens") or 0) for e in entries),
            },
        )

    # 8. same model name, different profiles remain separate entries.
    tmp = Path(tempfile.mkdtemp(prefix="profiles_", dir=base))
    db = tmp / "usage.sqlite3"
    with _env(tmp, db):
        t = 1_700_000_000.0
        _record_call(
            db, call_id="call-p1", request_id="", attempt_ids=[], sent_ids=[],
            started_at=t, status="completed", profile_id="p1",
        )
        _record_call(
            db, call_id="call-p2", request_id="", attempt_ids=[], sent_ids=[],
            started_at=t, status="completed", profile_id="p2",
        )
        entries = _reconcile(db, t)
        _record(
            group,
            "same_model_different_profile_not_merged",
            {"model": "m1", "profiles": ["p1", "p2"], "tokens_each": 1500},
            {"entry_count": 2, "sum_tokens": 3000, "call_ids": ["call-p1", "call-p2"]},
            {
                "entry_count": len(entries),
                "sum_tokens": sum((e.get("total_tokens") or 0) for e in entries),
                "call_ids": sorted(e["call_id"] for e in entries),
            },
        )

    # 9. uncorrelated legacy call without any association id stays logical.
    tmp = Path(tempfile.mkdtemp(prefix="uncorrelated_", dir=base))
    db = tmp / "usage.sqlite3"
    with _env(tmp, db):
        t = 1_700_000_000.0
        _record_call(
            db, call_id="call-legacy", request_id="", attempt_ids=[], sent_ids=[],
            started_at=t, status="completed",
        )
        entries = _reconcile(db, t)
        _record(
            group,
            "uncorrelated_legacy_call_kept_as_logical",
            {"call_id": "call-legacy", "request_id": "", "attempt_ids": []},
            {"entry_count": 1, "attribution": "logical_call", "tokens": 1500},
            {
                "entry_count": len(entries),
                "attribution": entries[0]["token_attribution"] if entries else None,
                "tokens": entries[0]["total_tokens"] if entries else None,
            },
        )

    # 10. concurrent CallMeasurements in one shared span keep their own ids.
    tmp = Path(tempfile.mkdtemp(prefix="concurrent_", dir=base))
    db = tmp / "usage.sqlite3"
    with _env(tmp, db, llm_max_calls=10):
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
        _record(
            group,
            "concurrent_measurements_no_cross_attribution",
            {"shared_span": "logical-concurrent", "concurrent_calls": 2},
            {
                "distinct_request_ids": True,
                "call1_tokens": 15,
                "call2_tokens": 30,
                "call1_request_is_r1": True,
                "call2_request_is_r2": True,
            },
            {
                "distinct_request_ids": r1.request_id != r2.request_id,
                "call1_tokens": collector.calls[0]["total_tokens"],
                "call2_tokens": collector.calls[1]["total_tokens"],
                "call1_request_is_r1": collector.calls[0]["request_id"] == r1.request_id,
                "call2_request_is_r2": collector.calls[1]["request_id"] == r2.request_id,
            },
        )


# ---------------------------------------------------------------------------
# Task 3: legacy owner isolation and test-data separation
# ---------------------------------------------------------------------------

def _ledger_record(
    db_path: Path,
    *,
    call_id: str,
    owner_id: str,
    started_at: float,
    runtime_mode: str = "normal",
    test_mode: bool = False,
    token_usage_source: str = "provider",
) -> None:
    usage_ledger.record_call(
        db_path,
        {
            "call_id": call_id,
            "request_id": f"req-{call_id}",
            "attempt_id": f"req-{call_id}",
            "prompt_tokens": 1000,
            "completion_tokens": 500,
            "total_tokens": 1500,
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


def run_legacy_isolation_experiments(base: Path) -> None:
    group = "legacy_owner_and_test_isolation"

    # 1/2. shared database: explicit owners isolated, unowned excluded.
    tmp = Path(tempfile.mkdtemp(prefix="legacy_shared_", dir=base))
    db = tmp / "shared.sqlite3"
    with patch.object(usage_ledger, "ledger_path", lambda: tmp / "current_account" / "usage.sqlite3"):
        t = 1_700_000_000.0
        _ledger_record(db, call_id="a1", owner_id="acct_a", started_at=t)
        _ledger_record(db, call_id="b1", owner_id="acct_b", started_at=t)
        _ledger_record(db, call_id="legacy", owner_id="", started_at=t)
        a_calls = sorted(e["call_id"] for e in _reconcile(db, t, "acct_a"))
        b_calls = sorted(e["call_id"] for e in _reconcile(db, t, "acct_b"))
        _record(
            group,
            "shared_db_owner_isolation_and_unowned_exclusion",
            {"rows": ["a1:acct_a", "b1:acct_b", "legacy:<empty>"], "shared_db": True},
            {"account_a_calls": ["a1"], "account_b_calls": ["b1"], "unowned_returned": False},
            {
                "account_a_calls": a_calls,
                "account_b_calls": b_calls,
                "unowned_returned": "legacy" in a_calls or "legacy" in b_calls,
            },
        )

    # 3. account-owned ledger directory keeps trusted legacy unowned rows.
    tmp = Path(tempfile.mkdtemp(prefix="legacy_owned_", dir=base))
    db = tmp / "usage.sqlite3"
    with patch.object(usage_ledger, "ledger_path", lambda: db):
        t = 1_700_000_000.0
        _ledger_record(db, call_id="a1", owner_id="acct_a", started_at=t)
        _ledger_record(db, call_id="legacy", owner_id="", started_at=t)
        entries = _reconcile(db, t, "acct_a")
        legacy = next(e for e in entries if e["call_id"] == "legacy")
        _record(
            group,
            "account_scoped_ledger_keeps_legacy_unowned",
            {"ledger": "account-owned", "rows": ["a1:acct_a", "legacy:<empty>"]},
            {"call_ids": ["a1", "legacy"], "legacy_owner_source": "legacy_unowned", "legacy_tokens": 1500},
            {
                "call_ids": sorted(e["call_id"] for e in entries),
                "legacy_owner_source": legacy["owner_id_source"],
                "legacy_tokens": legacy["total_tokens"],
            },
        )

    # 4. NULL owner in a shared DB is excluded for every account.
    tmp = Path(tempfile.mkdtemp(prefix="legacy_null_", dir=base))
    db = tmp / "shared.sqlite3"
    with patch.object(usage_ledger, "ledger_path", lambda: tmp / "other.sqlite3"):
        t = 1_700_000_000.0
        _ledger_record(db, call_id="null-owner", owner_id="", started_at=t)
        with sqlite3.connect(db) as conn:
            conn.execute("UPDATE llm_calls SET owner_id=NULL WHERE call_id='null-owner'")
        _record(
            group,
            "null_owner_shared_db_excluded",
            {"owner_id": None, "shared_db": True, "queried_accounts": ["acct_a", "acct_b"]},
            {"acct_a_entries": 0, "acct_b_entries": 0},
            {
                "acct_a_entries": len(_reconcile(db, t, "acct_a")),
                "acct_b_entries": len(_reconcile(db, t, "acct_b")),
            },
        )

    # 5. legacy session snapshot keeps test provenance.
    t = 1_700_000_000.0
    history = [
        {
            "owner_id": "acct_a",
            "created_at": t,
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
        owner_id="acct_a", start_at=t - 60, end_at=t + 60, session_history=history
    )
    normal = usage_accounting.filter_entries(entries, data_scope="normal")
    test = usage_accounting.filter_entries(entries, data_scope="test")
    _record(
        group,
        "legacy_test_snapshot_not_counted_as_normal",
        {"runtime_mode": "offline_test", "test_mode": True, "token_usage_source": "test_simulated"},
        {
            "is_test_data": True,
            "runtime_mode": "offline_test",
            "token_usage_source": "TEST_SIMULATED",
            "normal_entries": 0,
            "test_entries": 1,
        },
        {
            "is_test_data": entries[0]["is_test_data"] if entries else None,
            "runtime_mode": entries[0]["runtime_mode"] if entries else None,
            "token_usage_source": entries[0]["token_usage_source"] if entries else None,
            "normal_entries": len(normal),
            "test_entries": len(test),
        },
    )

    # 6. cross-account session snapshot excluded.
    history_b = [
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
    entries_b = usage_accounting.reconcile_account_usage(
        owner_id="acct_a", start_at=t - 60, end_at=t + 60, session_history=history_b
    )
    _record(
        group,
        "cross_account_session_snapshot_excluded",
        {"snapshot_owner": "acct_b", "queried_owner": "acct_a"},
        {"entries": 0},
        {"entries": len(entries_b)},
    )

    # 7. per-account price configuration isolation.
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
    root_a = base / "prices_a"
    root_b = base / "prices_b"
    root_a.mkdir(parents=True, exist_ok=True)
    root_b.mkdir(parents=True, exist_ok=True)
    save_custom_price_rule(rule, user_root=root_a)
    _record(
        group,
        "per_account_price_configuration_isolated",
        {"account_a_rules": 1, "account_b_rules": 0},
        {"account_a_rules": 1, "account_b_rules": 0},
        {
            "account_a_rules": len(load_custom_price_rules_readonly(root_a)),
            "account_b_rules": len(load_custom_price_rules_readonly(root_b)),
        },
    )

    # 8. CSV export and statistics use the same scope and exclude test rows.
    tmp = Path(tempfile.mkdtemp(prefix="legacy_csv_", dir=base))
    db = tmp / "usage.sqlite3"
    with patch.object(usage_ledger, "ledger_path", lambda: db):
        _ledger_record(db, call_id="normal", owner_id="acct_a", started_at=t)
        _ledger_record(
            db, call_id="test", owner_id="acct_a", started_at=t,
            runtime_mode="offline_test", test_mode=True, token_usage_source="test_simulated",
        )
        csv_text, rows, truncated = usage_accounting.export_usage_csv(
            owner_id="acct_a",
            preset="custom",
            start_date="2023-11-15",
            end_date="2023-11-15",
            data_scope="normal",
            ledger_db_path=db,
            user_root=tmp,
            now_ts=t,
        )
        overview = usage_accounting.query_usage_overview(
            owner_id="acct_a",
            preset="custom",
            start_date="2023-11-15",
            end_date="2023-11-15",
            ledger_db_path=db,
            user_root=tmp,
            now_ts=t,
        )
        body = csv_text.split("\n", 1)[1]
        _record(
            group,
            "csv_and_statistics_scope_consistent",
            {"rows": ["normal", "test"], "data_scope": "normal"},
            {
                "csv_rows": 1,
                "csv_contains_test_call": False,
                "overview_recorded_calls": 1,
                "truncated": False,
            },
            {
                "csv_rows": rows,
                "csv_contains_test_call": "test" in body,
                "overview_recorded_calls": overview["counts"]["recorded_call_count"],
                "truncated": truncated,
            },
        )


def main() -> int:
    base = Path(tempfile.mkdtemp(prefix="p027r1_boundary_"))
    os.environ["DEEPTUTOR_HOME"] = str(base)
    os.environ["DEEPTUTOR_MODEL_RUNTIME_MODE"] = "offline_test"
    run_partial_token_experiments()
    run_send_attribution_experiments(base)
    run_legacy_isolation_experiments(base)

    passed = sum(1 for r in RESULTS if r["match"])
    payload = {
        "phase": "02.7-R1",
        "generated_at": __import__("datetime").datetime.now(
            __import__("datetime").timezone.utc
        ).isoformat(),
        "method": "Direct calls with isolated temp SQLite ledgers; expectations computed independently (Decimal literals / explicit rules).",
        "experiments": RESULTS,
        "summary": {
            "total": len(RESULTS),
            "passed": passed,
            "failed": len(RESULTS) - passed,
            "by_group": {
                g: {
                    "total": sum(1 for r in RESULTS if r["group"] == g),
                    "passed": sum(1 for r in RESULTS if r["group"] == g and r["match"]),
                }
                for g in sorted({r["group"] for r in RESULTS})
            },
        },
        "real_paid_model_calls": 0,
    }
    OUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    OUT_PATH.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(payload["summary"], ensure_ascii=False))
    print(OUT_PATH)
    return 0 if payload["summary"]["failed"] == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
