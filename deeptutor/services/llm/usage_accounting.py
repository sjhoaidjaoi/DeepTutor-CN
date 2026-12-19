"""Unified strictly read-only usage accounting, reconciliation & export (Tasks 02.7.3-02.7.11).

Design guarantees:
- All database and pricing queries are strictly read-only (SQLite ``?mode=ro``):
  never create DB files, run DDL migrations, reserve budget, or call models.
- Server-side ``owner_id`` isolation: cross-account rows are always filtered out.
- Reconciles ``llm_calls``, ``model_request_events``, and legacy session snapshots
  strictly by trusted identifiers (``request_id``, ``attempt_id``, ``call_id``),
  never by prompt hash, model name, or timestamp proximity.
- Keeps logical request count vs physical network attempt count vs invocation-only
  count distinct, preserves multi-currency separation, and isolates test/simulated
  records out of normal accounting by default.
"""

from __future__ import annotations

from contextlib import closing
import csv
from dataclasses import dataclass
from datetime import date, datetime, time as dt_time, timedelta, timezone
from decimal import Decimal
import io
import json
import os
from pathlib import Path
import sqlite3
import time
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from .cost_estimator import (
    CallCostEstimate,
    CostStatus,
    CurrencyCostAccumulator,
    estimate_call_cost,
    _fmt_dec,
)
from .pricing import (
    load_custom_price_rules_readonly,
    resolve_price_rule,
    to_decimal_or_none,
)
from .request_budget import budget_status_readonly, request_records_readonly

MAX_CUSTOM_RANGE_DAYS = 366
MAX_CSV_EXPORT_ROWS = 10_000
VALID_DATA_SCOPES = frozenset({"normal", "test", "all"})
VALID_PRESETS = frozenset({"today", "yesterday", "last_7d", "last_30d", "this_month", "custom"})
_FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r")


def _parse_bool(val: Any) -> bool:
    if isinstance(val, bool):
        return val
    if isinstance(val, (int, float)):
        return bool(val)
    return str(val or "").strip().lower() in {"1", "true", "yes", "on"}


def _token_value(val: Any) -> tuple[int | None, bool]:
    """Return ``(value, invalid)`` without silently clamping illegal token data.

    Statistics entry points must not rewrite negative or fractional token counts
    into a legitimate ``0`` via ``max(0, int(value))``: that would fabricate
    billable usage. Missing stays missing; illegal values are dropped *and*
    flagged so the cost layer can report ``USAGE_INCONSISTENT``.
    """
    if val is None:
        return None, False
    if isinstance(val, bool):
        return None, True
    if isinstance(val, int):
        return (val, False) if val >= 0 else (None, True)
    if isinstance(val, float):
        if not val.is_integer() or val < 0:
            return None, True
        return int(val), False
    text = str(val).strip()
    if not text:
        return None, False
    try:
        dec = Decimal(text)
    except (ValueError, ArithmeticError):
        return None, True
    if not dec.is_finite() or dec < 0 or dec != dec.to_integral_value():
        return None, True
    return int(dec), False


def _int_or_none(val: Any) -> int | None:
    return _token_value(val)[0]


def _invalid_token_fields(mapping: dict[str, Any]) -> list[str]:
    fields = (
        "prompt_tokens",
        "completion_tokens",
        "total_tokens",
        "cache_read_input_tokens",
        "cache_creation_input_tokens",
        "reasoning_tokens",
    )
    return [name for name in fields if _token_value(mapping.get(name))[1]]


def _float_or_none(val: Any) -> float | None:
    if val is None or isinstance(val, bool):
        return None
    try:
        v = float(val)
        return v if v >= 0 else None
    except (TypeError, ValueError):
        return None


def sanitize_csv_cell(value: Any) -> str:
    """Prevent spreadsheet CSV formula injection (=, +, -, @, tab, CR)."""
    if value is None:
        return ""
    text = str(value).replace("\x00", "")
    stripped = text.lstrip(" ")
    if text.startswith(_FORMULA_PREFIXES) or stripped.startswith(_FORMULA_PREFIXES):
        return f"'{text}"
    return text


def normalize_token_source(
    raw_source: str | None,
    *,
    sent_evidence: str,
    estimated: bool | None,
    is_test_data: bool,
    has_numbers: bool,
    status: str,
) -> str:
    """Map raw usage source into the five canonical Task 02.7.4 categories.

    Trusted send evidence (``exact_network_sent`` / ``invocation_sent``) wins
    over a later ``rejected``/``failed`` status: a provider-side rejection after
    the request left the machine does not retroactively prove "not sent".
    """
    s = (raw_source or "").strip().lower()
    st = (status or "").strip().lower()
    trusted_send = sent_evidence in {"exact_network_sent", "invocation_sent"}
    if (s == "not_sent" and not trusted_send) or sent_evidence == "not_sent":
        return "NOT_SENT"
    if st in {
        "budget_rejected",
        "preflight_rejected",
        "not_sent",
        "cancelled_before_send",
        "rejected",
    } and not trusted_send:
        return "NOT_SENT"
    if s in {"test_simulated", "simulated"} or (is_test_data and s in {"provider", "provider_reported"}):
        return "TEST_SIMULATED"
    if s in {"provider", "provider_reported"} and has_numbers and not estimated:
        return "PROVIDER_REPORTED"
    if s in {"estimated", "local_estimated"} and has_numbers:
        return "LOCAL_ESTIMATED"
    # Explicit unknown must stay unknown; only legacy records with no source
    # field may fall back to the estimated flag.
    if s in {"unknown", "usage_unknown"}:
        return "UNKNOWN"
    if s and s not in {"provider", "provider_reported", "estimated", "local_estimated"}:
        return "UNKNOWN"
    if has_numbers and estimated is False:
        return "TEST_SIMULATED" if is_test_data else "PROVIDER_REPORTED"
    if has_numbers and estimated is True:
        return "LOCAL_ESTIMATED"
    return "UNKNOWN"


def resolve_time_window(
    *,
    preset: str = "last_30d",
    timezone_name: str = "Asia/Shanghai",
    start_date: str | None = None,
    end_date: str | None = None,
    now_ts: float | None = None,
) -> tuple[float, float, ZoneInfo, str, str]:
    """Resolve half-open ``[start_ts, end_ts)`` in the requested IANA timezone."""
    try:
        zone = ZoneInfo(timezone_name or "UTC")
    except (ZoneInfoNotFoundError, ValueError) as exc:
        raise ValueError(f"Invalid timezone: {timezone_name!r}") from exc

    norm_preset = (preset or "last_30d").strip().lower()
    if norm_preset not in VALID_PRESETS:
        raise ValueError(f"Invalid preset: {preset!r}")

    now_dt = datetime.fromtimestamp(time.time() if now_ts is None else now_ts, tz=zone)
    today_date = now_dt.date()

    if norm_preset == "today":
        s_date = today_date
        e_date_incl = today_date
    elif norm_preset == "yesterday":
        s_date = today_date - timedelta(days=1)
        e_date_incl = s_date
    elif norm_preset == "last_7d":
        s_date = today_date - timedelta(days=6)
        e_date_incl = today_date
    elif norm_preset == "last_30d":
        s_date = today_date - timedelta(days=29)
        e_date_incl = today_date
    elif norm_preset == "this_month":
        s_date = today_date.replace(day=1)
        e_date_incl = today_date
    else:
        if not start_date or not end_date:
            raise ValueError("Custom date range requires start_date and end_date.")
        try:
            s_date = date.fromisoformat(start_date.strip())
            e_date_incl = date.fromisoformat(end_date.strip())
        except ValueError as exc:
            raise ValueError("Dates must follow YYYY-MM-DD format.") from exc
        if s_date > e_date_incl:
            raise ValueError("start_date must be <= end_date.")
        if (e_date_incl - s_date).days + 1 > MAX_CUSTOM_RANGE_DAYS:
            raise ValueError(f"Date range cannot exceed {MAX_CUSTOM_RANGE_DAYS} days.")

    start_dt = datetime.combine(s_date, dt_time.min, tzinfo=zone)
    end_dt_excl = datetime.combine(e_date_incl + timedelta(days=1), dt_time.min, tzinfo=zone)
    return (
        start_dt.timestamp(),
        end_dt_excl.timestamp(),
        zone,
        s_date.isoformat(),
        e_date_incl.isoformat(),
    )


def _read_llm_calls_readonly(
    db_path: Path,
    start_at: float,
    end_at: float,
    *,
    owner_id: str,
    include_unowned_legacy: bool = True,
) -> list[dict[str, Any]]:
    if not db_path.exists():
        return []
    with closing(sqlite3.connect(f"{db_path.as_uri()}?mode=ro", uri=True, timeout=5)) as conn:
        conn.row_factory = sqlite3.Row
        has_table = conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='llm_calls'"
        ).fetchone()
        if not has_table:
            return []
        cols = {str(r[1]) for r in conn.execute("PRAGMA table_info(llm_calls)").fetchall()}
        sel = [
            "call_id",
            "started_at",
            "session_id",
            "turn_id",
            "source",
            "usage_json",
        ]
        for opt in (
            "request_id",
            "owner_id",
            "task_id",
            "provider_id",
            "model_id",
            "profile_id",
            "catalog_entry_id",
            "canonical_model_key",
            "service_type",
            "request_status",
        ):
            if opt in cols:
                sel.append(opt)
        rows = conn.execute(
            f"SELECT {', '.join(sel)} FROM llm_calls "  # nosec B608 - fixed allowlisted column names
            "WHERE started_at >= ? AND started_at < ? "
            "ORDER BY started_at, call_id",
            (start_at, end_at),
        ).fetchall()
        out: list[dict[str, Any]] = []
        for row in rows:
            d = dict(row)
            row_owner = str(d.get("owner_id") or "")
            if row_owner and row_owner != owner_id:
                continue
            if not row_owner and not include_unowned_legacy:
                continue
            d["_owner_source"] = "ledger_owner" if row_owner else "legacy_unowned"
            try:
                usage = json.loads(d.pop("usage_json") or "{}")
            except json.JSONDecodeError:
                usage = {}
            if not isinstance(usage, dict):
                usage = {}
            out.append({**d, "usage": usage})
        return out


def _read_llm_calls_by_request_ids_readonly(
    db_path: Path,
    request_ids: set[str],
    *,
    owner_id: str,
    include_unowned_legacy: bool,
) -> list[dict[str, Any]]:
    """Load ledger rows whose final request_id is referenced by a window event.

    This keeps send events at a window boundary attached to their logical call
    without widening the ledger scan to the whole database.
    """
    if not request_ids or not db_path.exists():
        return []
    ids = sorted(rid for rid in request_ids if rid)
    if not ids:
        return []
    with closing(sqlite3.connect(f"{db_path.as_uri()}?mode=ro", uri=True, timeout=5)) as conn:
        conn.row_factory = sqlite3.Row
        has_table = conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='llm_calls'"
        ).fetchone()
        if not has_table:
            return []
        cols = {str(r[1]) for r in conn.execute("PRAGMA table_info(llm_calls)").fetchall()}
        sel = ["call_id", "started_at", "session_id", "turn_id", "source", "usage_json"]
        for opt in (
            "request_id",
            "owner_id",
            "task_id",
            "provider_id",
            "model_id",
            "profile_id",
            "catalog_entry_id",
            "canonical_model_key",
            "service_type",
            "request_status",
        ):
            if opt in cols:
                sel.append(opt)
        out: list[dict[str, Any]] = []
        seen_call_ids: set[str] = set()
        columns = ", ".join(sel)
        for offset in range(0, len(ids), 400):
            chunk = ids[offset : offset + 400]
            placeholders = ",".join("?" for _ in chunk)
            rows = conn.execute(
                f"SELECT {columns} FROM llm_calls "  # nosec B608 - fixed allowlisted column names
                f"WHERE request_id IN ({placeholders}) "
                "ORDER BY started_at, call_id",
                chunk,
            ).fetchall()
            for row in rows:
                d = dict(row)
                call_id = str(d.get("call_id") or "")
                if not call_id or call_id in seen_call_ids:
                    continue
                row_owner = str(d.get("owner_id") or "")
                if row_owner and row_owner != owner_id:
                    continue
                if not row_owner and not include_unowned_legacy:
                    continue
                d["_owner_source"] = "ledger_owner" if row_owner else "legacy_unowned"
                try:
                    usage = json.loads(d.pop("usage_json") or "{}")
                except json.JSONDecodeError:
                    usage = {}
                if not isinstance(usage, dict):
                    usage = {}
                out.append({**d, "usage": usage})
                seen_call_ids.add(call_id)
        return out


def _normalized_path(value: Path) -> str:
    """Cheap path identity for read-only ledger comparison (no filesystem resolve)."""
    return os.path.normcase(os.path.abspath(os.fspath(value)))


def _is_trusted_account_ledger(
    db_path: Path,
    *,
    ledger_db_path: Path | None,
) -> bool:
    """Legacy unowned rows are trusted only in this account's own ledger file."""
    from .usage_ledger import ledger_path

    try:
        return _normalized_path(db_path) == _normalized_path(ledger_path())
    except OSError:
        return ledger_db_path is None


def _normalize_sent_evidence(raw_ev: str | None, *, sent_at: Any, precision: str, status: str) -> str:
    ev = (raw_ev or "").strip().lower()
    st = (status or "").strip().lower()
    p = (precision or "").strip().lower()
    rejected_states = {
        "budget_rejected",
        "preflight_rejected",
        "not_sent",
        "cancelled_before_send",
        "rejected",
    }
    # Explicit send evidence from the current request event is authoritative and
    # survives later rejection/cancellation states.
    if ev in {"exact_network_sent", "invocation_sent"}:
        return ev
    if ev == "not_sent" and sent_at is None:
        return "not_sent"
    if st in rejected_states and sent_at is None:
        return "not_sent"
    if sent_at is not None:
        # sent_at only proves a trusted local send attempt; the precision decides
        # whether it is an exact network send. Unknown precision never upgrades.
        if p == "exact_network":
            return "exact_network_sent"
        if p == "invocation_only":
            return "invocation_sent"
        return "unknown"
    return "unknown"


def _row_is_test_data(
    *,
    test_mode: Any,
    runtime_mode: str | None,
    token_usage_source: str | None,
) -> bool:
    if _parse_bool(test_mode):
        return True
    rm = (runtime_mode or "").strip().lower()
    if rm in {"offline_test", "live_test"}:
        return True
    if (token_usage_source or "").strip().lower() in {"test_simulated", "simulated"}:
        return True
    return False


def _derive_canonical_model(
    *,
    canonical_model_key: str,
    provider_id: str,
    profile_id: str,
    model_id: str,
) -> str:
    if canonical_model_key:
        return canonical_model_key
    p = (provider_id or "").strip().lower()
    prof = (profile_id or "").strip()
    m = (model_id or "").strip()
    if p and prof and m:
        return f"{p}:{prof}:{m}"
    if p and m:
        return f"{p}:{m}"
    return m or "unknown"


def reconcile_account_usage(
    *,
    owner_id: str,
    start_at: float,
    end_at: float,
    ledger_db_path: Path | None = None,
    session_history: list[dict[str, Any]] | None = None,
    user_root: Path | None = None,
    allow_reestimate_with_latest: bool = False,
) -> list[dict[str, Any]]:
    """Reconcile ``llm_calls``, ``model_request_events``, and legacy session snapshots strictly read-only."""
    from .usage_ledger import ledger_path

    db_path = ledger_db_path or ledger_path()
    include_unowned_legacy = _is_trusted_account_ledger(db_path, ledger_db_path=ledger_db_path)
    calls_rows = _read_llm_calls_readonly(
        db_path,
        start_at,
        end_at,
        owner_id=owner_id,
        include_unowned_legacy=include_unowned_legacy,
    )
    events_rows = request_records_readonly(
        start_at,
        end_at,
        path=db_path,
        owner_id=owner_id,
        include_unowned_legacy=include_unowned_legacy,
    )

    # Map attempt/request IDs -> llm_calls entry without merging unrelated records
    calls_by_attempt: dict[str, dict[str, Any]] = {}
    calls_by_id: dict[str, dict[str, Any]] = {}

    def _index_call(crow: dict[str, Any]) -> None:
        usage = crow["usage"]
        cid = str(crow["call_id"])
        calls_by_id[cid] = crow
        req_candidates = []
        u_req = str(usage.get("request_id") or "")
        if u_req:
            req_candidates.append(u_req)
        u_att = str(usage.get("attempt_id") or "")
        if u_att and u_att != cid:
            req_candidates.append(u_att)
        for aid in usage.get("attempt_ids") or ():
            if aid:
                req_candidates.append(str(aid))
        for sid in usage.get("sent_request_ids") or ():
            if sid:
                req_candidates.append(str(sid))
        row_req = str(crow.get("request_id") or "")
        if row_req and row_req != cid and "::call:" not in row_req:
            req_candidates.append(row_req)
        for key in req_candidates:
            calls_by_attempt.setdefault(key, crow)

    for crow in calls_rows:
        _index_call(crow)

    # A send event can fall inside the window while the logical call started just
    # outside it (or vice versa). Load only referenced ledger rows that are not
    # already attached to a window call, so the common path does not rescan the
    # ledger and midnight boundaries are neither lost nor double counted.
    event_request_ids = {
        str(ev.get("request_id") or "") for ev in events_rows if ev.get("request_id")
    }
    missing_request_ids = event_request_ids - set(calls_by_attempt)
    if missing_request_ids:
        loaded_call_ids = set(calls_by_id)
        for row in _read_llm_calls_by_request_ids_readonly(
            db_path,
            missing_request_ids,
            owner_id=owner_id,
            include_unowned_legacy=include_unowned_legacy,
        ):
            if str(row["call_id"]) not in loaded_call_ids:
                calls_rows.append(row)
                loaded_call_ids.add(str(row["call_id"]))
                _index_call(row)
    custom_rules = load_custom_price_rules_readonly(user_root)

    entries: list[dict[str, Any]] = []
    matched_call_ids: set[str] = set()
    seen_call_ids: set[str] = set()
    matched_event_ids: set[str] = set()

    event_ids = {str(ev.get("request_id") or "") for ev in events_rows if ev.get("request_id")}
    event_status = {
        str(ev.get("request_id") or ""): str(ev.get("status") or "").strip().lower()
        for ev in events_rows
        if ev.get("request_id")
    }
    event_has_send = {
        str(ev.get("request_id") or ""): ev.get("sent_at") is not None
        for ev in events_rows
        if ev.get("request_id")
    }
    rejected_states = {
        "budget_rejected",
        "preflight_rejected",
        "not_sent",
        "cancelled_before_send",
        "rejected",
    }

    def _carrier_for_call(usage: dict[str, Any]) -> str | None:
        """Pick one physical event to own the logical call's token usage.

        The carrier is chosen from the ledger record alone, never from whichever
        events happen to fall inside the queried window. ``sent_request_ids`` are
        appended in send order, so the final send is the stable carrier; this is
        also what the merged two-day window reports. A retried call whose sends
        straddle midnight is therefore counted exactly once (on the final send's
        day) instead of once per day window.
        """
        sent_ids = [str(x) for x in (usage.get("sent_request_ids") or ()) if x]
        if sent_ids:
            return sent_ids[-1]
        attempt_ids = [str(x) for x in (usage.get("attempt_ids") or ()) if x]
        request_id = str(usage.get("request_id") or "")
        attempt_id = str(usage.get("attempt_id") or "")
        candidates = []
        if request_id:
            candidates.append(request_id)
        if attempt_id and attempt_id not in candidates:
            candidates.append(attempt_id)
        for aid in reversed(attempt_ids):
            if aid not in candidates:
                candidates.append(aid)
        return candidates[0] if candidates else None

    carrier_by_call = {
        str(crow["call_id"]): _carrier_for_call(crow["usage"]) for crow in calls_rows
    }

    # 1. Process physical / governed request events (authoritative send evidence)
    for ev in events_rows:
        ev_req_id = str(ev.get("request_id") or "")
        if not ev_req_id:
            continue
        matched_event_ids.add(ev_req_id)
        linked_call = calls_by_attempt.get(ev_req_id)
        call_id = str(linked_call["call_id"]) if linked_call is not None else ""
        is_token_carrier = bool(call_id) and carrier_by_call.get(call_id) == ev_req_id
        if is_token_carrier:
            # The stable carrier may be a send whose later status is "rejected".
            # Trusted send evidence (sent_at / explicit send flag) keeps the
            # token row; a pre-send rejection never owns tokens.
            trusted_event_send = (
                ev.get("sent_at") is not None
                or str(ev.get("sent_evidence") or "").strip().lower()
                in {"exact_network_sent", "invocation_sent"}
                or str((linked_call["usage"].get("sent_evidence") or "")).strip().lower()
                in {"exact_network_sent", "invocation_sent"}
            )
            is_token_carrier = trusted_event_send or (
                event_status.get(ev_req_id) not in rejected_states
            )
        usage_dict: dict[str, Any] = {}
        if linked_call is not None:
            seen_call_ids.add(call_id)
            if is_token_carrier:
                usage_dict = linked_call["usage"]
                matched_call_ids.add(call_id)

        precision = str(ev.get("budget_precision") or usage_dict.get("budget_precision") or "unknown")
        raw_status = str(ev.get("status") or usage_dict.get("status") or "unknown")
        sent_ev = _normalize_sent_evidence(
            ev.get("sent_evidence") or usage_dict.get("sent_evidence"),
            sent_at=ev.get("sent_at"),
            precision=precision,
            status=raw_status,
        )
        runtime_mode = str(ev.get("runtime_mode") or usage_dict.get("runtime_mode") or "normal")
        event_src = str(ev.get("token_usage_source") or ev.get("usage_source") or "")
        usage_src = str(
            usage_dict.get("token_usage_source") or usage_dict.get("usage_source") or ""
        )
        # The carrier's logical CallMeasurement source is authoritative even when
        # the physical event row only has the transport-level placeholder.
        raw_src = (usage_src or event_src) if is_token_carrier else event_src
        is_test = _row_is_test_data(
            test_mode=ev.get("test_mode") or usage_dict.get("test_mode"),
            runtime_mode=runtime_mode,
            token_usage_source=raw_src,
        )

        # Pick token numbers cleanly (never sum ev + usage_dict). A physical
        # event that is not the chosen carrier must not inherit call-level usage.
        ev_has_provider = any(ev.get(k) is not None for k in ("prompt_tokens", "completion_tokens", "total_tokens"))
        ev_has_est = any(ev.get(k) is not None for k in ("estimated_prompt_tokens", "estimated_completion_tokens", "estimated_total_tokens"))
        if ev_has_provider:
            p_tok = _int_or_none(ev.get("prompt_tokens"))
            c_tok = _int_or_none(ev.get("completion_tokens"))
            t_tok = _int_or_none(ev.get("total_tokens"))
            raw_est_flag: bool | None = False
        elif (
            is_token_carrier
            and usage_dict
            and any(usage_dict.get(k) is not None for k in ("prompt_tokens", "completion_tokens", "total_tokens"))
            and raw_src != "unknown"
        ):
            p_tok = _int_or_none(usage_dict.get("prompt_tokens"))
            c_tok = _int_or_none(usage_dict.get("completion_tokens"))
            t_tok = _int_or_none(usage_dict.get("total_tokens"))
            raw_est_flag = bool(usage_dict.get("estimated", False))
        elif ev_has_est:
            p_tok = _int_or_none(ev.get("estimated_prompt_tokens"))
            c_tok = _int_or_none(ev.get("estimated_completion_tokens"))
            t_tok = _int_or_none(ev.get("estimated_total_tokens"))
            raw_est_flag = True
        else:
            p_tok = c_tok = t_tok = None
            raw_est_flag = None

        has_nums = (p_tok is not None or c_tok is not None or t_tok is not None) and (
            raw_status not in {"failed", "interrupted", "cancelled", "cancelled_before_send", "cancelled_after_send", "rejected"}
            or ev_has_provider
            or (raw_src in {"provider", "test_simulated"})
        )
        if not has_nums:
            p_tok = c_tok = t_tok = None

        token_source = normalize_token_source(
            raw_src,
            sent_evidence=sent_ev,
            estimated=raw_est_flag,
            is_test_data=is_test,
            has_numbers=has_nums,
            status=raw_status,
        )

        provider = str(ev.get("provider_id") or usage_dict.get("provider") or "")
        model = str(ev.get("model_id") or usage_dict.get("model") or "")
        profile_id = str(ev.get("profile_id") or usage_dict.get("profile_id") or "")
        service_type = str(ev.get("service_type") or usage_dict.get("service_type") or "llm").lower()
        canonical = _derive_canonical_model(
            canonical_model_key=str(ev.get("canonical_model_key") or usage_dict.get("canonical_model_key") or ""),
            provider_id=provider,
            profile_id=profile_id,
            model_id=model,
        )
        ts = float(ev.get("reserved_at") or (linked_call["started_at"] if linked_call else 0.0) or 0.0)

        entry = {
            "entry_id": ev_req_id,
            "source_origin": "reconciled" if is_token_carrier else ("request_event" if linked_call else "request_event"),
            "call_id": call_id,
            "token_attribution": (
                "primary_attempt" if is_token_carrier else ("physical_only" if linked_call else "physical_event")
            ),
            "request_id": ev_req_id,
            "logical_request_id": str(ev.get("logical_request_id") or ev_req_id),
            "parent_request_id": str(ev.get("parent_request_id") or ""),
            "attempt_id": ev_req_id,
            "attempt_index": int(ev.get("attempt_index") or usage_dict.get("attempt_index") or 0),
            "timestamp": ts,
            "owner_id": str(ev.get("owner_id") or owner_id),
            "owner_id_source": (
                "event_owner" if ev.get("owner_id") else ("legacy_event_unowned" if include_unowned_legacy else "account_scope")
            ),
            "session_id": str(ev.get("session_id") or (linked_call["session_id"] if linked_call else "") or ""),
            "turn_id": str(ev.get("turn_id") or (linked_call["turn_id"] if linked_call else "") or ""),
            "task_id": str(ev.get("task_id") or (linked_call.get("task_id") if linked_call else "") or ""),
            "correlation_id": str(ev.get("correlation_id") or usage_dict.get("correlation_id") or ""),
            "source": str(ev.get("source") or (linked_call["source"] if linked_call else "") or ""),
            "task_kind": str(ev.get("task_kind") or usage_dict.get("task_kind") or "unspecified"),
            "background": _parse_bool(ev.get("background") if ev.get("background") is not None else usage_dict.get("background")),
            "provider": provider,
            "profile_id": profile_id,
            "model": model,
            "canonical_model_key": canonical,
            "configured_model_key": str(usage_dict.get("configured_model_key") or ""),
            "service_type": service_type,
            "status": raw_status,
            "response_status": str(ev.get("response_status") or usage_dict.get("response_status") or raw_status),
            "http_status": ev.get("http_status"),
            "failure_category": str(ev.get("failure_category") or usage_dict.get("failure_category") or ""),
            "budget_rejection_reason": str(ev.get("budget_rejection_reason") or ev.get("rejection_reason") or usage_dict.get("budget_rejection_reason") or ""),
            "sent_evidence": sent_ev,
            "actually_sent": sent_ev in {"exact_network_sent", "invocation_sent"},
            "sent_at": ev.get("sent_at"),
            "budget_precision": precision,
            "is_retry": _parse_bool(ev.get("retry") or usage_dict.get("is_retry")),
            "is_fallback": _parse_bool(ev.get("fallback") or usage_dict.get("is_fallback")),
            "is_test_data": is_test,
            "runtime_mode": runtime_mode,
            "token_usage_source": token_source,
            "prompt_tokens": p_tok,
            "completion_tokens": c_tok,
            "total_tokens": (p_tok + c_tok) if (t_tok is None and p_tok is not None and c_tok is not None) else t_tok,
            "cache_read_input_tokens": _int_or_none(ev.get("cache_read_input_tokens") if ev.get("cache_read_input_tokens") is not None else usage_dict.get("cache_read_input_tokens")),
            "cache_creation_input_tokens": _int_or_none(ev.get("cache_creation_input_tokens") if ev.get("cache_creation_input_tokens") is not None else usage_dict.get("cache_creation_input_tokens")),
            "reasoning_tokens": _int_or_none(ev.get("reasoning_tokens") if ev.get("reasoning_tokens") is not None else usage_dict.get("reasoning_tokens")),
            "invalid_token_fields": _invalid_token_fields({**usage_dict, **ev}),
            "duration_seconds": _float_or_none(ev.get("total_elapsed") or ev.get("duration_seconds") or usage_dict.get("total_elapsed") or usage_dict.get("duration_seconds")),
            "partial_response": _parse_bool(ev.get("partial_response") or usage_dict.get("partial_response")),
            "cancellation_status": str(ev.get("cancellation_status") or usage_dict.get("cancellation_status") or "none"),
        }
        entries.append(entry)

    # 2. Add ledger calls without any request_event match (e.g. budget disabled or legacy)
    for crow in calls_rows:
        cid = str(crow["call_id"])
        seen_call_ids.add(cid)
        if cid in matched_call_ids:
            continue
        usage_dict = crow["usage"]
        sent_list = [str(x) for x in (usage_dict.get("sent_request_ids") or ()) if x]
        if sent_list:
            # Monotonic cross-window rule: a logical call with recorded sends is
            # rendered exactly once, through its stable carrier event (the final
            # send). When that event belongs to another day window we deliberately
            # do not resurrect the tokens here as a logical row, otherwise the
            # same full token usage would be counted on both sides of midnight.
            continue
        linked_ids = {str(usage_dict.get("request_id") or "")}
        linked_ids.update(str(x) for x in (usage_dict.get("attempt_ids") or ()) if x)
        linked_ids.discard("")
        if linked_ids and any(eid in matched_event_ids for eid in linked_ids):
            # Event-linked call already represented by physical rows in this
            # window (possibly as a non-carrier attempt): do not add call-level
            # tokens a second time.
            continue
        precision = str(usage_dict.get("budget_precision") or "unknown")
        raw_status = str(crow.get("request_status") or usage_dict.get("status") or "completed")
        sent_ev = _normalize_sent_evidence(
            usage_dict.get("sent_evidence"),
            sent_at=None,
            precision=precision,
            status=raw_status,
        )
        runtime_mode = str(usage_dict.get("runtime_mode") or "normal")
        raw_src = str(usage_dict.get("token_usage_source") or usage_dict.get("usage_source") or "")
        is_test = _row_is_test_data(
            test_mode=usage_dict.get("test_mode"),
            runtime_mode=runtime_mode,
            token_usage_source=raw_src,
        )
        p_tok = _int_or_none(usage_dict.get("prompt_tokens"))
        c_tok = _int_or_none(usage_dict.get("completion_tokens"))
        t_tok = _int_or_none(usage_dict.get("total_tokens"))
        has_nums = (p_tok is not None or c_tok is not None or t_tok is not None) and raw_src != "unknown"
        if not has_nums:
            p_tok = c_tok = t_tok = None
        token_source = normalize_token_source(
            raw_src,
            sent_evidence=sent_ev,
            estimated=usage_dict.get("estimated"),
            is_test_data=is_test,
            has_numbers=has_nums,
            status=raw_status,
        )
        provider = str(crow.get("provider_id") or usage_dict.get("provider") or "")
        model = str(crow.get("model_id") or usage_dict.get("model") or "")
        profile_id = str(crow.get("profile_id") or usage_dict.get("profile_id") or "")
        service_type = str(crow.get("service_type") or usage_dict.get("service_type") or "llm").lower()
        canonical = _derive_canonical_model(
            canonical_model_key=str(crow.get("canonical_model_key") or usage_dict.get("canonical_model_key") or ""),
            provider_id=provider,
            profile_id=profile_id,
            model_id=model,
        )
        req_id = str(usage_dict.get("request_id") or "")
        entries.append(
            {
                "entry_id": cid,
                "source_origin": "usage_ledger",
                "call_id": cid,
                "token_attribution": "logical_call",
                "request_id": req_id,
                "logical_request_id": str(usage_dict.get("logical_request_id") or req_id or cid),
                "parent_request_id": str(usage_dict.get("parent_request_id") or ""),
                "attempt_id": str(usage_dict.get("attempt_id") or cid),
                "attempt_index": int(usage_dict.get("attempt_index") or 0),
                "timestamp": float(crow.get("started_at") or 0.0),
                "owner_id": str(crow.get("owner_id") or owner_id),
                "owner_id_source": str(
                    crow.get("_owner_source")
                    or ("ledger_owner" if crow.get("owner_id") else "legacy_unowned")
                ),
                "session_id": str(crow.get("session_id") or ""),
                "turn_id": str(crow.get("turn_id") or ""),
                "task_id": str(crow.get("task_id") or ""),
                "correlation_id": str(usage_dict.get("correlation_id") or ""),
                "source": str(crow.get("source") or ""),
                "task_kind": str(usage_dict.get("task_kind") or "unspecified"),
                "background": _parse_bool(usage_dict.get("background")),
                "provider": provider,
                "profile_id": profile_id,
                "model": model,
                "canonical_model_key": canonical,
                "configured_model_key": str(usage_dict.get("configured_model_key") or ""),
                "service_type": service_type,
                "status": raw_status,
                "response_status": str(usage_dict.get("response_status") or raw_status),
                "http_status": None,
                "failure_category": str(usage_dict.get("failure_category") or ""),
                "budget_rejection_reason": str(usage_dict.get("budget_rejection_reason") or ""),
                "sent_evidence": sent_ev,
                "actually_sent": sent_ev in {"exact_network_sent", "invocation_sent"},
                "sent_at": None,
                "budget_precision": precision,
                "is_retry": _parse_bool(usage_dict.get("is_retry")),
                "is_fallback": _parse_bool(usage_dict.get("is_fallback") or usage_dict.get("fallback")),
                "is_test_data": is_test,
                "runtime_mode": runtime_mode,
                "token_usage_source": token_source,
                "prompt_tokens": p_tok,
                "completion_tokens": c_tok,
                "total_tokens": (p_tok + c_tok) if (t_tok is None and p_tok is not None and c_tok is not None) else t_tok,
                "cache_read_input_tokens": _int_or_none(usage_dict.get("cache_read_input_tokens")),
                "cache_creation_input_tokens": _int_or_none(usage_dict.get("cache_creation_input_tokens")),
                "reasoning_tokens": _int_or_none(usage_dict.get("reasoning_tokens")),
                "invalid_token_fields": _invalid_token_fields(usage_dict),
                "duration_seconds": _float_or_none(usage_dict.get("total_elapsed") or usage_dict.get("duration_seconds")),
                "partial_response": _parse_bool(usage_dict.get("partial_response")),
                "cancellation_status": str(usage_dict.get("cancellation_status") or "none"),
            }
        )

    # 3. Optional legacy session snapshot recovery without double-counting ledger calls
    if session_history:
        for h_idx, rec in enumerate(session_history):
            stamp = _float_or_none(rec.get("created_at"))
            if stamp is None or not (start_at <= stamp < end_at):
                continue
            rec_owner = str(rec.get("owner_id") or "")
            if rec_owner and rec_owner != owner_id:
                continue
            for s_idx, summary in enumerate(rec.get("summaries") or ()):
                if not isinstance(summary, dict):
                    continue
                details = summary.get("call_details")
                if isinstance(details, list) and details:
                    for d_idx, call in enumerate(details):
                        if not isinstance(call, dict):
                            continue
                        cid = str(call.get("call_id") or "")
                        if cid and cid in seen_call_ids:
                            continue
                        if cid:
                            seen_call_ids.add(cid)
                        p_tok = _int_or_none(call.get("prompt_tokens"))
                        c_tok = _int_or_none(call.get("completion_tokens"))
                        t_tok = _int_or_none(call.get("total_tokens"))
                        has_nums = p_tok is not None or c_tok is not None or t_tok is not None
                        raw_status = str(call.get("status") or "completed")
                        raw_src = str(
                            call.get("token_usage_source")
                            or call.get("usage_source")
                            or rec.get("token_usage_source")
                            or ""
                        )
                        runtime_mode = str(
                            call.get("runtime_mode") or rec.get("runtime_mode") or "normal"
                        )
                        is_test = _row_is_test_data(
                            test_mode=(
                                call.get("test_mode")
                                if call.get("test_mode") is not None
                                else rec.get("test_mode")
                            ),
                            runtime_mode=runtime_mode,
                            token_usage_source=raw_src,
                        )
                        token_source = normalize_token_source(
                            raw_src,
                            sent_evidence="unknown",
                            estimated=call.get("estimated"),
                            is_test_data=is_test,
                            has_numbers=has_nums,
                            status=raw_status,
                        )
                        provider = str(call.get("provider") or "")
                        model = str(call.get("model") or "")
                        profile_id = str(call.get("profile_id") or "")
                        entries.append(
                            {
                                "entry_id": cid or f"legacy:{h_idx}:{s_idx}:{d_idx}",
                                "source_origin": "legacy_snapshot",
                                "call_id": cid,
                                "token_attribution": "logical_call",
                                "request_id": "",
                                "logical_request_id": cid or f"legacy:{h_idx}:{s_idx}:{d_idx}",
                                "parent_request_id": "",
                                "attempt_id": cid or f"legacy:{h_idx}:{s_idx}:{d_idx}",
                                "attempt_index": 0,
                                "timestamp": stamp,
                                "owner_id": owner_id,
                                "owner_id_source": (
                                    "session_owner" if rec_owner else "legacy_session_snapshot"
                                ),
                                "session_id": str(rec.get("session_id") or ""),
                                "turn_id": str(rec.get("turn_id") or ""),
                                "task_id": "",
                                "correlation_id": "",
                                "source": str(rec.get("source") or ""),
                                "task_kind": str(call.get("task_kind") or "unspecified"),
                                "background": _parse_bool(call.get("background")),
                                "provider": provider,
                                "profile_id": profile_id,
                                "model": model,
                                "canonical_model_key": _derive_canonical_model(
                                    canonical_model_key="",
                                    provider_id=provider,
                                    profile_id=profile_id,
                                    model_id=model,
                                ),
                                "configured_model_key": "",
                                "service_type": str(call.get("service_type") or "llm").lower(),
                                "status": raw_status,
                                "response_status": raw_status,
                                "http_status": None,
                                "failure_category": str(call.get("failure_category") or ""),
                                "budget_rejection_reason": "",
                                "sent_evidence": "unknown",
                                "actually_sent": False,
                                "sent_at": None,
                                "budget_precision": "unknown",
                                "is_retry": _parse_bool(call.get("is_retry")),
                                "is_fallback": _parse_bool(call.get("is_fallback")),
                                "is_test_data": is_test,
                                "runtime_mode": runtime_mode if runtime_mode else (
                                    "offline_test" if is_test else "normal"
                                ),
                                "token_usage_source": token_source,
                                "prompt_tokens": p_tok,
                                "completion_tokens": c_tok,
                                "total_tokens": t_tok,
                                "cache_read_input_tokens": _int_or_none(call.get("cache_read_input_tokens")),
                                "cache_creation_input_tokens": _int_or_none(call.get("cache_creation_input_tokens")),
                                "reasoning_tokens": _int_or_none(call.get("reasoning_tokens")),
                                "invalid_token_fields": _invalid_token_fields(call),
                                "duration_seconds": _float_or_none(call.get("duration_seconds")),
                                "partial_response": False,
                                "cancellation_status": "none",
                            }
                        )

    # 4. Attach historical price & Decimal cost estimation to every entry
    for entry in entries:
        if entry.get("invalid_token_fields"):
            # Illegal token data was dropped, never clamped to zero. Keep the
            # call visible but explicitly inconsistent for cost purposes.
            inconsistent = CallCostEstimate(
                status=CostStatus.USAGE_INCONSISTENT,
                reason="invalid_token_fields:" + ",".join(entry["invalid_token_fields"]),
                unknown_components=tuple(entry["invalid_token_fields"]),
            )
            entry["cost_estimate"] = inconsistent
            entry["cost_dict"] = inconsistent.to_dict()
            continue
        res = resolve_price_rule(
            canonical_model_key=entry["canonical_model_key"],
            provider_id=entry["provider"],
            profile_id=entry["profile_id"],
            vendor_model_id=entry["model"],
            service_type=entry["service_type"],
            at_timestamp=entry["timestamp"],
            custom_rules=custom_rules,
            allow_reestimate_with_latest=allow_reestimate_with_latest,
        )
        est = estimate_call_cost(
            {
                "sent_evidence": entry["sent_evidence"],
                "token_usage_source": entry["token_usage_source"],
                "status": entry["status"],
                "service_type": entry["service_type"],
                "prompt_tokens": entry["prompt_tokens"],
                "completion_tokens": entry["completion_tokens"],
                "total_tokens": entry["total_tokens"],
                "cache_read_input_tokens": entry["cache_read_input_tokens"],
                "cache_creation_input_tokens": entry["cache_creation_input_tokens"],
                "reasoning_tokens": entry["reasoning_tokens"],
            },
            rule=res.rule,
            reestimated_with_current_price=res.reestimated_with_current_price,
            resolution_reason=res.reason,
        )
        entry["cost_estimate"] = est
        entry["cost_dict"] = est.to_dict()

    entries.sort(key=lambda e: (e["timestamp"], e["entry_id"]))
    return entries


def filter_entries(
    entries: list[dict[str, Any]],
    *,
    data_scope: str = "normal",
    provider: str | None = None,
    model: str | None = None,
    service_type: str | None = None,
    task_kind: str | None = None,
    status: str | None = None,
    background: bool | None = None,
) -> list[dict[str, Any]]:
    norm_scope = (data_scope or "normal").strip().lower()
    if norm_scope not in VALID_DATA_SCOPES:
        raise ValueError(f"Invalid data_scope: {data_scope!r}")
    out: list[dict[str, Any]] = []
    for e in entries:
        if norm_scope == "normal" and e["is_test_data"]:
            continue
        if norm_scope == "test" and not e["is_test_data"]:
            continue
        if provider and e["provider"].lower() != provider.strip().lower():
            continue
        if model:
            m_q = model.strip()
            if e["model"] != m_q and e["canonical_model_key"] != m_q:
                continue
        if service_type and e["service_type"] != service_type.strip().lower():
            continue
        if task_kind and e["task_kind"] != task_kind.strip():
            continue
        if status and e["status"] != status.strip().lower():
            continue
        if background is not None and bool(e["background"]) != bool(background):
            continue
        out.append(e)
    return out


def _is_rejected_before_send(entry: dict[str, Any]) -> bool:
    st = entry["status"]
    return entry["sent_evidence"] == "not_sent" and st in {
        "rejected",
        "budget_rejected",
        "preflight_rejected",
        "not_sent",
        "cancelled_before_send",
        "blocked",
    }


def _is_successful(entry: dict[str, Any]) -> bool:
    return entry["status"] in {"completed", "success", "usage_unknown", "usage_estimated"}


def _is_failed(entry: dict[str, Any]) -> bool:
    return entry["status"] in {"failed", "interrupted", "cancelled", "cancelled_after_send"}


def summarize_entries(entries: list[dict[str, Any]]) -> dict[str, Any]:
    logical_ids = {e["logical_request_id"] or e["entry_id"] for e in entries}
    exact_net = sum(1 for e in entries if e["sent_evidence"] == "exact_network_sent")
    inv_only = sum(1 for e in entries if e["sent_evidence"] == "invocation_sent")
    unknown_send = sum(1 for e in entries if e["sent_evidence"] == "unknown")
    succ = sum(1 for e in entries if _is_successful(e))
    fail = sum(1 for e in entries if _is_failed(e))
    rej = sum(1 for e in entries if _is_rejected_before_send(e))
    retries = sum(1 for e in entries if e["is_retry"])
    fallbacks = sum(1 for e in entries if e["is_fallback"])

    prompt_t = completion_t = total_t = cache_r = cache_w = reason_t = embed_t = 0
    unknown_usage_reqs = 0
    tokens_by_source: dict[str, dict[str, int]] = {
        k: {"count": 0, "prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0}
        for k in ("PROVIDER_REPORTED", "LOCAL_ESTIMATED", "UNKNOWN", "NOT_SENT", "TEST_SIMULATED")
    }
    cost_acc = CurrencyCostAccumulator()

    for e in entries:
        src_bucket = e["token_usage_source"]
        if src_bucket not in tokens_by_source:
            src_bucket = "UNKNOWN"
        tokens_by_source[src_bucket]["count"] += 1
        p = e["prompt_tokens"] or 0
        c = e["completion_tokens"] or 0
        t = e["total_tokens"] if e["total_tokens"] is not None else (p + c)
        if src_bucket in {"PROVIDER_REPORTED", "LOCAL_ESTIMATED", "TEST_SIMULATED"}:
            prompt_t += p
            completion_t += c
            total_t += t
            cache_r += e["cache_read_input_tokens"] or 0
            cache_w += e["cache_creation_input_tokens"] or 0
            reason_t += e["reasoning_tokens"] or 0
            if e["service_type"] == "embedding":
                embed_t += p or t
            tokens_by_source[src_bucket]["prompt_tokens"] += p
            tokens_by_source[src_bucket]["completion_tokens"] += c
            tokens_by_source[src_bucket]["total_tokens"] += t
        elif src_bucket == "UNKNOWN":
            unknown_usage_reqs += 1
        cost_acc.add(e["cost_estimate"])

    cost_summary = cost_acc.to_summary()
    return {
        "counts": {
            "logical_request_count": len(logical_ids),
            "recorded_call_count": len(entries),
            "exact_network_attempt_count": exact_net,
            "invocation_only_count": inv_only,
            "unknown_send_count": unknown_send,
            "successful_response_count": succ,
            "failed_response_count": fail,
            "rejected_before_send_count": rej,
            "retry_count": retries,
            "fallback_count": fallbacks,
        },
        "tokens": {
            "prompt_tokens": prompt_t,
            "completion_tokens": completion_t,
            "total_tokens": total_t,
            "cache_read_input_tokens": cache_r,
            "cache_creation_input_tokens": cache_w,
            "reasoning_tokens": reason_t,
            "embedding_tokens": embed_t,
            "unknown_usage_request_count": unknown_usage_reqs,
            "by_source": tokens_by_source,
        },
        "estimated_costs_by_currency": cost_summary["by_currency"],
        "cost_coverage": {
            "known_cost_calls": cost_summary["known_cost_calls"],
            "unknown_cost_calls": cost_summary["unknown_cost_calls"],
            "partial_cost_calls": cost_summary.get("partial_cost_calls", 0),
            "not_sent_calls": cost_summary["not_sent_calls"],
            "local_compute_calls": cost_summary["local_compute_calls"],
            "reestimated_calls": cost_summary["reestimated_calls"],
            "coverage_ratio": cost_summary["coverage_ratio"],
            "has_incomplete_coverage": cost_summary["has_incomplete_coverage"],
            "unknown_reasons": cost_summary["unknown_reasons"],
            "calls_by_currency": cost_summary["calls_by_currency"],
        },
        "disclaimer": (
            "本页面所有费用均为基于配置单价与统计 Token 计算的“预计费用”，仅包含已知价格部分，"
            "不构成供应商真实账单或实时扣费凭证。"
        ),
    }


def alert_file_path(user_root: Path | None = None) -> Path:
    if user_root is not None:
        return user_root / "cost_alerts.json"
    from deeptutor.multi_user.paths import get_owner_path_service

    return get_owner_path_service().get_user_root() / "cost_alerts.json"


DEFAULT_COST_ALERT_SETTINGS: dict[str, Any] = {
    "enabled": False,
    "currency": "CNY",
    "daily_limit": None,
    "monthly_limit": None,
    "thresholds_percent": [50, 80, 100],
}


def load_cost_alert_settings_readonly(user_root: Path | None = None) -> dict[str, Any]:
    path = alert_file_path(user_root)
    if not path.exists():
        return dict(DEFAULT_COST_ALERT_SETTINGS)
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError, ValueError):
        return dict(DEFAULT_COST_ALERT_SETTINGS)
    if not isinstance(raw, dict):
        return dict(DEFAULT_COST_ALERT_SETTINGS)
    thresholds = sorted(
        {
            int(v)
            for v in (raw.get("thresholds_percent") or [50, 80, 100])
            if isinstance(v, (int, float)) and 1 <= int(v) <= 1000
        }
    ) or [50, 80, 100]
    daily = to_decimal_or_none(raw.get("daily_limit"))
    monthly = to_decimal_or_none(raw.get("monthly_limit"))
    return {
        "enabled": bool(raw.get("enabled", False)),
        "currency": str(raw.get("currency") or "CNY").strip().upper() or "CNY",
        "daily_limit": _fmt_dec(daily),
        "monthly_limit": _fmt_dec(monthly),
        "thresholds_percent": thresholds,
    }


def save_cost_alert_settings(
    payload: dict[str, Any],
    *,
    user_root: Path | None = None,
) -> dict[str, Any]:
    from deeptutor.utils.secret_files import ensure_private_directory, ensure_private_file

    currency = str(payload.get("currency") or "CNY").strip().upper()
    if not currency or len(currency) > 12:
        raise ValueError("currency must be a non-empty code up to 12 characters.")
    daily = to_decimal_or_none(payload.get("daily_limit"))
    if payload.get("daily_limit") is not None and daily is None:
        raise ValueError("daily_limit must be null or a non-negative number.")
    monthly = to_decimal_or_none(payload.get("monthly_limit"))
    if payload.get("monthly_limit") is not None and monthly is None:
        raise ValueError("monthly_limit must be null or a non-negative number.")
    raw_th = payload.get("thresholds_percent")
    if raw_th is None:
        thresholds = [50, 80, 100]
    else:
        thresholds = sorted({int(v) for v in raw_th if 1 <= int(v) <= 1000})
        if not thresholds:
            raise ValueError("thresholds_percent must include values between 1 and 1000.")
    clean = {
        "enabled": bool(payload.get("enabled", False)),
        "currency": currency,
        "daily_limit": _fmt_dec(daily),
        "monthly_limit": _fmt_dec(monthly),
        "thresholds_percent": thresholds,
    }
    path = alert_file_path(user_root)
    ensure_private_directory(path.parent)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(clean, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, path)
    ensure_private_file(path)
    return clean


def evaluate_cost_alerts(
    *,
    owner_id: str,
    timezone_name: str = "Asia/Shanghai",
    ledger_db_path: Path | None = None,
    user_root: Path | None = None,
    now_ts: float | None = None,
    precomputed_entries: list[dict[str, Any]] | None = None,
    precomputed_start_at: float | None = None,
    precomputed_end_at: float | None = None,
) -> dict[str, Any]:
    cfg = load_cost_alert_settings_readonly(user_root)
    d_start, d_end, _, _, _ = resolve_time_window(
        preset="today", timezone_name=timezone_name, now_ts=now_ts
    )
    m_start, m_end, _, _, _ = resolve_time_window(
        preset="this_month", timezone_name=timezone_name, now_ts=now_ts
    )
    # Reuse the overview's already reconciled entries only when its window fully
    # covers this month; otherwise the month window must be reconciled separately.
    can_reuse = (
        precomputed_entries is not None
        and precomputed_start_at is not None
        and precomputed_end_at is not None
        and precomputed_start_at <= m_start
        and precomputed_end_at >= m_end
    )
    if can_reuse:
        month_entries = [
            e
            for e in filter_entries(precomputed_entries, data_scope="normal")
            if m_start <= e["timestamp"] < m_end
        ]
    else:
        month_entries = filter_entries(
            reconcile_account_usage(
                owner_id=owner_id,
                start_at=m_start,
                end_at=m_end,
                ledger_db_path=ledger_db_path,
                user_root=user_root,
            ),
            data_scope="normal",
        )
    day_entries = [e for e in month_entries if d_start <= e["timestamp"] < d_end]
    day_sum = summarize_entries(day_entries)
    month_sum = summarize_entries(month_entries)

    currency = cfg["currency"]
    day_spent = to_decimal_or_none(day_sum["estimated_costs_by_currency"].get(currency)) or Decimal("0")
    month_spent = to_decimal_or_none(month_sum["estimated_costs_by_currency"].get(currency)) or Decimal("0")

    alerts: list[dict[str, Any]] = []
    if cfg["enabled"]:
        for period, spent, limit_raw, summary_obj in (
            ("daily", day_spent, cfg["daily_limit"], day_sum),
            ("monthly", month_spent, cfg["monthly_limit"], month_sum),
        ):
            limit_dec = to_decimal_or_none(limit_raw)
            if limit_dec is None or limit_dec <= Decimal("0"):
                continue
            pct = float((spent / limit_dec) * Decimal("100"))
            hit = [th for th in cfg["thresholds_percent"] if pct >= th]
            if hit:
                alerts.append(
                    {
                        "period": period,
                        "currency": currency,
                        "estimated_spent": _fmt_dec(spent),
                        "alert_limit": _fmt_dec(limit_dec),
                        "percent_reached": round(pct, 2),
                        "highest_threshold_percent": max(hit),
                        "unknown_cost_calls": summary_obj["cost_coverage"]["unknown_cost_calls"],
                        "incomplete_coverage_warning": summary_obj["cost_coverage"]["has_incomplete_coverage"],
                        "is_soft_alert": True,
                        "is_hard_limit": False,
                    }
                )

    return {
        "settings": cfg,
        "daily_estimated_spent": _fmt_dec(day_spent),
        "monthly_estimated_spent": _fmt_dec(month_spent),
        "daily_unknown_cost_calls": day_sum["cost_coverage"]["unknown_cost_calls"],
        "monthly_unknown_cost_calls": month_sum["cost_coverage"]["unknown_cost_calls"],
        "incomplete_coverage_warning": month_sum["cost_coverage"]["has_incomplete_coverage"],
        "triggered_alerts": alerts,
        "is_soft_alert": True,
        "is_hard_limit": False,
        "notice": "请求次数预算是可执行硬约束；费用提醒仅基于已知部分预计费用，不作金额硬拦截且不保证全部实际费用未超额。",
    }


def query_usage_overview(
    *,
    owner_id: str,
    preset: str = "last_30d",
    timezone_name: str = "Asia/Shanghai",
    start_date: str | None = None,
    end_date: str | None = None,
    data_scope: str = "normal",
    provider: str | None = None,
    model: str | None = None,
    service_type: str | None = None,
    task_kind: str | None = None,
    status: str | None = None,
    background: bool | None = None,
    allow_reestimate_with_latest: bool = False,
    ledger_db_path: Path | None = None,
    user_root: Path | None = None,
    now_ts: float | None = None,
) -> dict[str, Any]:
    s_ts, e_ts, _, s_str, e_str = resolve_time_window(
        preset=preset,
        timezone_name=timezone_name,
        start_date=start_date,
        end_date=end_date,
        now_ts=now_ts,
    )
    raw_entries = reconcile_account_usage(
        owner_id=owner_id,
        start_at=s_ts,
        end_at=e_ts,
        ledger_db_path=ledger_db_path,
        user_root=user_root,
        allow_reestimate_with_latest=allow_reestimate_with_latest,
    )
    entries = filter_entries(
        raw_entries,
        data_scope=data_scope,
        provider=provider,
        model=model,
        service_type=service_type,
        task_kind=task_kind,
        status=status,
        background=background,
    )
    summary = summarize_entries(entries)
    return {
        "window": {
            "preset": preset,
            "timezone": timezone_name,
            "start_date": s_str,
            "end_date": e_str,
            "start_ts": s_ts,
            "end_ts_exclusive": e_ts,
        },
        "data_scope": data_scope,
        **summary,
        "budget_status": budget_status_readonly(),
        "cost_alerts": evaluate_cost_alerts(
            owner_id=owner_id,
            timezone_name=timezone_name,
            ledger_db_path=ledger_db_path,
            user_root=user_root,
            now_ts=now_ts,
            precomputed_entries=(
                raw_entries if not allow_reestimate_with_latest else None
            ),
            precomputed_start_at=s_ts,
            precomputed_end_at=e_ts,
        ),
    }


def query_usage_trends(
    *,
    owner_id: str,
    preset: str = "last_30d",
    timezone_name: str = "Asia/Shanghai",
    start_date: str | None = None,
    end_date: str | None = None,
    data_scope: str = "normal",
    provider: str | None = None,
    model: str | None = None,
    service_type: str | None = None,
    task_kind: str | None = None,
    status: str | None = None,
    background: bool | None = None,
    allow_reestimate_with_latest: bool = False,
    ledger_db_path: Path | None = None,
    user_root: Path | None = None,
    now_ts: float | None = None,
) -> dict[str, Any]:
    s_ts, e_ts, zone, s_str, e_str = resolve_time_window(
        preset=preset,
        timezone_name=timezone_name,
        start_date=start_date,
        end_date=end_date,
        now_ts=now_ts,
    )
    entries = filter_entries(
        reconcile_account_usage(
            owner_id=owner_id,
            start_at=s_ts,
            end_at=e_ts,
            ledger_db_path=ledger_db_path,
            user_root=user_root,
            allow_reestimate_with_latest=allow_reestimate_with_latest,
        ),
        data_scope=data_scope,
        provider=provider,
        model=model,
        service_type=service_type,
        task_kind=task_kind,
        status=status,
        background=background,
    )
    by_day: dict[str, list[dict[str, Any]]] = {}
    cur_d = date.fromisoformat(s_str)
    end_d = date.fromisoformat(e_str)
    while cur_d <= end_d:
        by_day[cur_d.isoformat()] = []
        cur_d += timedelta(days=1)
    for e in entries:
        d_key = datetime.fromtimestamp(e["timestamp"], tz=zone).date().isoformat()
        if d_key in by_day:
            by_day[d_key].append(e)

    days_out: list[dict[str, Any]] = []
    for d_key, bucket in by_day.items():
        day_sum = summarize_entries(bucket)
        days_out.append(
            {
                "date": d_key,
                "prompt_tokens": day_sum["tokens"]["prompt_tokens"],
                "completion_tokens": day_sum["tokens"]["completion_tokens"],
                "total_tokens": day_sum["tokens"]["total_tokens"],
                "recorded_call_count": day_sum["counts"]["recorded_call_count"],
                "exact_network_attempt_count": day_sum["counts"]["exact_network_attempt_count"],
                "retry_count": day_sum["counts"]["retry_count"],
                "failed_response_count": day_sum["counts"]["failed_response_count"],
                "estimated_costs_by_currency": day_sum["estimated_costs_by_currency"],
                "unknown_cost_calls": day_sum["cost_coverage"]["unknown_cost_calls"],
            }
        )
    return {
        "window": {"start_date": s_str, "end_date": e_str, "timezone": timezone_name},
        "data_scope": data_scope,
        "days": days_out,
    }


def query_usage_models(
    *,
    owner_id: str,
    preset: str = "last_30d",
    timezone_name: str = "Asia/Shanghai",
    start_date: str | None = None,
    end_date: str | None = None,
    data_scope: str = "normal",
    provider: str | None = None,
    model: str | None = None,
    service_type: str | None = None,
    task_kind: str | None = None,
    background: bool | None = None,
    allow_reestimate_with_latest: bool = False,
    ledger_db_path: Path | None = None,
    user_root: Path | None = None,
    now_ts: float | None = None,
) -> dict[str, Any]:
    s_ts, e_ts, _, s_str, e_str = resolve_time_window(
        preset=preset, timezone_name=timezone_name, start_date=start_date, end_date=end_date, now_ts=now_ts
    )
    entries = filter_entries(
        reconcile_account_usage(
            owner_id=owner_id,
            start_at=s_ts,
            end_at=e_ts,
            ledger_db_path=ledger_db_path,
            user_root=user_root,
            allow_reestimate_with_latest=allow_reestimate_with_latest,
        ),
        data_scope=data_scope,
        provider=provider,
        model=model,
        service_type=service_type,
        task_kind=task_kind,
        background=background,
    )
    grouped: dict[tuple[str, str, str, str, str], list[dict[str, Any]]] = {}
    for e in entries:
        key = (
            e["provider"],
            e["profile_id"],
            e["model"],
            e["canonical_model_key"],
            e["service_type"],
        )
        grouped.setdefault(key, []).append(e)

    items: list[dict[str, Any]] = []
    for (prov, prof, mod, ckey, stype), bucket in grouped.items():
        s = summarize_entries(bucket)
        items.append(
            {
                "provider": prov,
                "profile_id": prof,
                "model": mod,
                "canonical_model_key": ckey,
                "service_type": stype,
                **s["counts"],
                **s["tokens"],
                "estimated_costs_by_currency": s["estimated_costs_by_currency"],
                "cost_coverage": s["cost_coverage"],
            }
        )
    items.sort(key=lambda r: (r["total_tokens"], r["recorded_call_count"]), reverse=True)
    return {"window": {"start_date": s_str, "end_date": e_str, "timezone": timezone_name}, "models": items}


def query_usage_tasks(
    *,
    owner_id: str,
    preset: str = "last_30d",
    timezone_name: str = "Asia/Shanghai",
    start_date: str | None = None,
    end_date: str | None = None,
    data_scope: str = "normal",
    provider: str | None = None,
    model: str | None = None,
    service_type: str | None = None,
    task_kind: str | None = None,
    background: bool | None = None,
    allow_reestimate_with_latest: bool = False,
    ledger_db_path: Path | None = None,
    user_root: Path | None = None,
    now_ts: float | None = None,
) -> dict[str, Any]:
    s_ts, e_ts, _, s_str, e_str = resolve_time_window(
        preset=preset, timezone_name=timezone_name, start_date=start_date, end_date=end_date, now_ts=now_ts
    )
    entries = filter_entries(
        reconcile_account_usage(
            owner_id=owner_id,
            start_at=s_ts,
            end_at=e_ts,
            ledger_db_path=ledger_db_path,
            user_root=user_root,
            allow_reestimate_with_latest=allow_reestimate_with_latest,
        ),
        data_scope=data_scope,
        provider=provider,
        model=model,
        service_type=service_type,
        task_kind=task_kind,
        background=background,
    )
    grouped: dict[tuple[str, bool], list[dict[str, Any]]] = {}
    for e in entries:
        key = (e["task_kind"] or "unspecified", bool(e["background"]))
        grouped.setdefault(key, []).append(e)

    items: list[dict[str, Any]] = []
    for (tk, bg), bucket in grouped.items():
        s = summarize_entries(bucket)
        items.append(
            {
                "task_kind": tk,
                "background": bg,
                **s["counts"],
                **s["tokens"],
                "estimated_costs_by_currency": s["estimated_costs_by_currency"],
                "cost_coverage": s["cost_coverage"],
            }
        )
    items.sort(key=lambda r: (r["recorded_call_count"], r["total_tokens"]), reverse=True)
    return {"window": {"start_date": s_str, "end_date": e_str, "timezone": timezone_name}, "tasks": items}


def query_usage_calls(
    *,
    owner_id: str,
    preset: str = "last_30d",
    timezone_name: str = "Asia/Shanghai",
    start_date: str | None = None,
    end_date: str | None = None,
    data_scope: str = "normal",
    provider: str | None = None,
    model: str | None = None,
    service_type: str | None = None,
    task_kind: str | None = None,
    status: str | None = None,
    background: bool | None = None,
    page: int = 1,
    page_size: int = 20,
    allow_reestimate_with_latest: bool = False,
    ledger_db_path: Path | None = None,
    user_root: Path | None = None,
    now_ts: float | None = None,
) -> dict[str, Any]:
    if page < 1:
        raise ValueError("page must be >= 1.")
    if page_size < 1 or page_size > 200:
        raise ValueError("page_size must be between 1 and 200.")
    s_ts, e_ts, _, s_str, e_str = resolve_time_window(
        preset=preset, timezone_name=timezone_name, start_date=start_date, end_date=end_date, now_ts=now_ts
    )
    entries = filter_entries(
        reconcile_account_usage(
            owner_id=owner_id,
            start_at=s_ts,
            end_at=e_ts,
            ledger_db_path=ledger_db_path,
            user_root=user_root,
            allow_reestimate_with_latest=allow_reestimate_with_latest,
        ),
        data_scope=data_scope,
        provider=provider,
        model=model,
        service_type=service_type,
        task_kind=task_kind,
        status=status,
        background=background,
    )
    entries.sort(key=lambda e: (e["timestamp"], e["entry_id"]), reverse=True)
    total = len(entries)
    start_idx = (page - 1) * page_size
    slice_entries = entries[start_idx : start_idx + page_size]
    serialized = [_serialize_call_row(e) for e in slice_entries]
    return {
        "window": {"start_date": s_str, "end_date": e_str, "timezone": timezone_name},
        "total": total,
        "page": page,
        "page_size": page_size,
        "has_more": (start_idx + page_size) < total,
        "items": serialized,
    }


def _serialize_call_row(entry: dict[str, Any]) -> dict[str, Any]:
    return {
        "entry_id": entry["entry_id"],
        "source_origin": entry["source_origin"],
        "call_id": entry["call_id"],
        "request_id": entry["request_id"],
        "logical_request_id": entry["logical_request_id"],
        "parent_request_id": entry["parent_request_id"],
        "attempt_id": entry["attempt_id"],
        "attempt_index": entry["attempt_index"],
        "timestamp": entry["timestamp"],
        "timestamp_iso": datetime.fromtimestamp(entry["timestamp"], tz=timezone.utc)
        .isoformat()
        .replace("+00:00", "Z"),
        "session_id": entry["session_id"],
        "turn_id": entry["turn_id"],
        "task_id": entry["task_id"],
        "task_kind": entry["task_kind"],
        "background": entry["background"],
        "provider": entry["provider"],
        "profile_id": entry["profile_id"],
        "model": entry["model"],
        "canonical_model_key": entry["canonical_model_key"],
        "configured_model_key": entry["configured_model_key"],
        "service_type": entry["service_type"],
        "status": entry["status"],
        "response_status": entry["response_status"],
        "http_status": entry["http_status"],
        "failure_category": entry["failure_category"],
        "budget_rejection_reason": entry["budget_rejection_reason"],
        "sent_evidence": entry["sent_evidence"],
        "actually_sent": entry["actually_sent"],
        "budget_precision": entry["budget_precision"],
        "is_retry": entry["is_retry"],
        "is_fallback": entry["is_fallback"],
        "is_test_data": entry["is_test_data"],
        "invalid_token_fields": entry.get("invalid_token_fields", []),
        "runtime_mode": entry["runtime_mode"],
        "owner_id_source": entry.get("owner_id_source", ""),
        "token_attribution": entry.get("token_attribution", ""),
        "token_usage_source": entry["token_usage_source"],
        "prompt_tokens": entry["prompt_tokens"],
        "completion_tokens": entry["completion_tokens"],
        "total_tokens": entry["total_tokens"],
        "cache_read_input_tokens": entry["cache_read_input_tokens"],
        "cache_creation_input_tokens": entry["cache_creation_input_tokens"],
        "reasoning_tokens": entry["reasoning_tokens"],
        "duration_seconds": entry["duration_seconds"],
        "partial_response": entry["partial_response"],
        "cancellation_status": entry["cancellation_status"],
        "cost": entry["cost_dict"],
    }


def export_usage_csv(
    *,
    owner_id: str,
    preset: str = "last_30d",
    timezone_name: str = "Asia/Shanghai",
    start_date: str | None = None,
    end_date: str | None = None,
    data_scope: str = "normal",
    provider: str | None = None,
    model: str | None = None,
    service_type: str | None = None,
    task_kind: str | None = None,
    status: str | None = None,
    background: bool | None = None,
    allow_reestimate_with_latest: bool = False,
    max_rows: int = MAX_CSV_EXPORT_ROWS,
    ledger_db_path: Path | None = None,
    user_root: Path | None = None,
    now_ts: float | None = None,
) -> tuple[str, int, bool]:
    """Export sanitized UTF-8 BOM CSV with units, provenance, and zero secrets/prompts."""
    if max_rows < 1 or max_rows > MAX_CSV_EXPORT_ROWS:
        raise ValueError(f"max_rows must be between 1 and {MAX_CSV_EXPORT_ROWS}.")
    s_ts, e_ts, zone, _, _ = resolve_time_window(
        preset=preset, timezone_name=timezone_name, start_date=start_date, end_date=end_date, now_ts=now_ts
    )
    entries = filter_entries(
        reconcile_account_usage(
            owner_id=owner_id,
            start_at=s_ts,
            end_at=e_ts,
            ledger_db_path=ledger_db_path,
            user_root=user_root,
            allow_reestimate_with_latest=allow_reestimate_with_latest,
        ),
        data_scope=data_scope,
        provider=provider,
        model=model,
        service_type=service_type,
        task_kind=task_kind,
        status=status,
        background=background,
    )
    entries.sort(key=lambda e: (e["timestamp"], e["entry_id"]), reverse=True)
    truncated = len(entries) > max_rows
    sliced = entries[:max_rows]

    buf = io.StringIO()
    buf.write("\ufeff")
    writer = csv.writer(buf)
    writer.writerow(
        [
            "调用时间(本地)",
            "调用ID(entry_id)",
            "逻辑请求ID(logical_request_id)",
            "Provider",
            "Profile",
            "实际模型(canonical_model_key)",
            "服务类型(service_type)",
            "任务类型(task_kind)",
            "后台调用(background)",
            "状态(status)",
            "发送证据(sent_evidence)",
            "是否重试(is_retry)",
            "是否降级(is_fallback)",
            "数据范围(runtime_mode)",
            "Token来源(token_usage_source)",
            "输入Token(tokens)",
            "输出Token(tokens)",
            "总Token(tokens)",
            "缓存读取Token(tokens)",
            "推理Token(tokens)",
            "耗时(seconds)",
            "预计费用金额(currency_amount)",
            "币种(currency)",
            "费用估算状态(cost_status)",
            "价格规则版本(price_version_id)",
            "故障分类(failure_category)",
        ]
    )
    for e in sliced:
        c = e["cost_dict"]
        local_time = datetime.fromtimestamp(e["timestamp"], tz=zone).strftime("%Y-%m-%d %H:%M:%S")
        row = [
            local_time,
            e["entry_id"],
            e["logical_request_id"],
            e["provider"],
            e["profile_id"],
            e["canonical_model_key"],
            e["service_type"],
            e["task_kind"],
            "true" if e["background"] else "false",
            e["status"],
            e["sent_evidence"],
            "true" if e["is_retry"] else "false",
            "true" if e["is_fallback"] else "false",
            "test_data" if e["is_test_data"] else e["runtime_mode"],
            e["token_usage_source"],
            "UNKNOWN" if e["prompt_tokens"] is None else e["prompt_tokens"],
            "UNKNOWN" if e["completion_tokens"] is None else e["completion_tokens"],
            "UNKNOWN" if e["total_tokens"] is None else e["total_tokens"],
            "" if e["cache_read_input_tokens"] is None else e["cache_read_input_tokens"],
            "" if e["reasoning_tokens"] is None else e["reasoning_tokens"],
            "" if e["duration_seconds"] is None else round(e["duration_seconds"], 4),
            "UNKNOWN" if c["total_cost"] is None else c["total_cost"],
            c["currency"] or "",
            c["status"],
            c["price_version_id"],
            e["failure_category"],
        ]
        writer.writerow([sanitize_csv_cell(cell) for cell in row])
    return buf.getvalue(), len(sliced), truncated
