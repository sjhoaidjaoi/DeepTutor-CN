"""Phase 02.7 Usage, Cost Estimation & Model Invocation Management Center API Router.

Strictly read-only query paths (SQLite ``?mode=ro``); zero paid external model calls;
server-side ``get_current_user().id`` owner isolation; backward-compatible extension
under ``/api/settings/usage/*`` alongside legacy ``GET /api/settings/usage``.
"""

from __future__ import annotations

import asyncio
from typing import Any, Literal, Optional

from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import Response
from pydantic import BaseModel, Field

from deeptutor.multi_user.context import get_current_user
from deeptutor.services.llm.pricing import (
    ModelPriceRule,
    PriceTier,
    PricingMode,
    list_pricing_catalog,
    save_custom_price_rule,
    to_decimal_or_none,
)
from deeptutor.services.llm.request_budget import budget_status_readonly
from deeptutor.services.llm.usage_accounting import (
    evaluate_cost_alerts,
    export_usage_csv,
    query_usage_calls,
    query_usage_models,
    query_usage_overview,
    query_usage_tasks,
    query_usage_trends,
    save_cost_alert_settings,
)

usage_router = APIRouter(prefix="/usage")


# ---------------------------------------------------------------------------
# Typed OpenAPI / Pydantic Schemas (Web & future Android contract ready)
# ---------------------------------------------------------------------------


class UsageWindowInfo(BaseModel):
    preset: Optional[str] = None
    timezone: str
    start_date: str
    end_date: str
    start_ts: Optional[float] = None
    end_ts_exclusive: Optional[float] = None


class UsageCountsSummary(BaseModel):
    logical_request_count: int = 0
    recorded_call_count: int = 0
    exact_network_attempt_count: int = 0
    invocation_only_count: int = 0
    unknown_send_count: int = 0
    successful_response_count: int = 0
    failed_response_count: int = 0
    rejected_before_send_count: int = 0
    retry_count: int = 0
    fallback_count: int = 0


class TokenSourceBucket(BaseModel):
    count: int = 0
    prompt_tokens: int = 0
    completion_tokens: int = 0
    total_tokens: int = 0


class UsageTokensSummary(BaseModel):
    prompt_tokens: int = 0
    completion_tokens: int = 0
    total_tokens: int = 0
    cache_read_input_tokens: int = 0
    cache_creation_input_tokens: int = 0
    reasoning_tokens: int = 0
    embedding_tokens: int = 0
    unknown_usage_request_count: int = 0
    by_source: dict[str, TokenSourceBucket] = Field(default_factory=dict)


class CostCoverageSummary(BaseModel):
    known_cost_calls: int = 0
    unknown_cost_calls: int = 0
    partial_cost_calls: int = 0
    not_sent_calls: int = 0
    local_compute_calls: int = 0
    reestimated_calls: int = 0
    coverage_ratio: Optional[float] = None
    has_incomplete_coverage: bool = False
    unknown_reasons: dict[str, int] = Field(default_factory=dict)
    calls_by_currency: dict[str, int] = Field(default_factory=dict)


class CostAlertRuleSettings(BaseModel):
    enabled: bool = False
    currency: str = "CNY"
    daily_limit: Optional[str] = None
    monthly_limit: Optional[str] = None
    thresholds_percent: list[int] = Field(default_factory=lambda: [50, 80, 100])


class TriggeredCostAlert(BaseModel):
    period: str
    currency: str
    estimated_spent: str
    alert_limit: str
    percent_reached: float
    highest_threshold_percent: int
    unknown_cost_calls: int = 0
    incomplete_coverage_warning: bool = False
    is_soft_alert: bool = True
    is_hard_limit: bool = False


class UsageAlertsEvaluation(BaseModel):
    settings: CostAlertRuleSettings
    daily_estimated_spent: str = "0"
    monthly_estimated_spent: str = "0"
    daily_unknown_cost_calls: int = 0
    monthly_unknown_cost_calls: int = 0
    incomplete_coverage_warning: bool = False
    triggered_alerts: list[TriggeredCostAlert] = Field(default_factory=list)
    is_soft_alert: bool = True
    is_hard_limit: bool = False
    notice: str = ""


class UsageOverviewResponse(BaseModel):
    window: UsageWindowInfo
    data_scope: str
    counts: UsageCountsSummary
    tokens: UsageTokensSummary
    estimated_costs_by_currency: dict[str, str] = Field(default_factory=dict)
    cost_coverage: CostCoverageSummary
    disclaimer: str
    budget_status: dict[str, Any] = Field(default_factory=dict)
    cost_alerts: UsageAlertsEvaluation


class UsageTrendPoint(BaseModel):
    date: str
    prompt_tokens: int = 0
    completion_tokens: int = 0
    total_tokens: int = 0
    recorded_call_count: int = 0
    exact_network_attempt_count: int = 0
    retry_count: int = 0
    failed_response_count: int = 0
    estimated_costs_by_currency: dict[str, str] = Field(default_factory=dict)
    unknown_cost_calls: int = 0


class UsageTrendsResponse(BaseModel):
    window: UsageWindowInfo
    data_scope: str
    days: list[UsageTrendPoint] = Field(default_factory=list)


class UsageModelBreakdownItem(UsageCountsSummary):
    provider: str = ""
    profile_id: str = ""
    model: str = ""
    canonical_model_key: str = ""
    service_type: str = "llm"
    prompt_tokens: int = 0
    completion_tokens: int = 0
    total_tokens: int = 0
    cache_read_input_tokens: int = 0
    cache_creation_input_tokens: int = 0
    reasoning_tokens: int = 0
    embedding_tokens: int = 0
    unknown_usage_request_count: int = 0
    estimated_costs_by_currency: dict[str, str] = Field(default_factory=dict)
    cost_coverage: CostCoverageSummary


class UsageModelsResponse(BaseModel):
    window: UsageWindowInfo
    models: list[UsageModelBreakdownItem] = Field(default_factory=list)


class UsageTaskBreakdownItem(UsageCountsSummary):
    task_kind: str = "unspecified"
    background: bool = False
    prompt_tokens: int = 0
    completion_tokens: int = 0
    total_tokens: int = 0
    cache_read_input_tokens: int = 0
    cache_creation_input_tokens: int = 0
    reasoning_tokens: int = 0
    embedding_tokens: int = 0
    unknown_usage_request_count: int = 0
    estimated_costs_by_currency: dict[str, str] = Field(default_factory=dict)
    cost_coverage: CostCoverageSummary


class UsageTasksResponse(BaseModel):
    window: UsageWindowInfo
    tasks: list[UsageTaskBreakdownItem] = Field(default_factory=list)


class UsageCallCostDetail(BaseModel):
    status: str
    is_known: bool = False
    total_cost: Optional[str] = None
    input_cost: Optional[str] = None
    output_cost: Optional[str] = None
    cache_read_cost: Optional[str] = None
    cache_write_cost: Optional[str] = None
    reasoning_cost: Optional[str] = None
    currency: Optional[str] = None
    price_rule_id: str = ""
    price_version_id: str = ""
    price_source: str = ""
    price_checked_at: str = ""
    reestimated_with_current_price: bool = False
    reason: str = ""
    billable_tokens_breakdown: dict[str, int] = Field(default_factory=dict)


class UsageCallRecord(BaseModel):
    entry_id: str
    source_origin: str
    call_id: str = ""
    request_id: str = ""
    logical_request_id: str = ""
    parent_request_id: str = ""
    attempt_id: str = ""
    attempt_index: int = 0
    timestamp: float
    timestamp_iso: str
    session_id: str = ""
    turn_id: str = ""
    task_id: str = ""
    task_kind: str = "unspecified"
    background: bool = False
    provider: str = ""
    profile_id: str = ""
    model: str = ""
    canonical_model_key: str = ""
    configured_model_key: str = ""
    service_type: str = "llm"
    status: str = ""
    response_status: str = ""
    http_status: Optional[int] = None
    failure_category: str = ""
    budget_rejection_reason: str = ""
    sent_evidence: str = "unknown"
    actually_sent: bool = False
    budget_precision: str = "unknown"
    is_retry: bool = False
    is_fallback: bool = False
    is_test_data: bool = False
    runtime_mode: str = "normal"
    owner_id_source: str = ""
    token_attribution: str = ""
    token_usage_source: str = "UNKNOWN"
    prompt_tokens: Optional[int] = None
    completion_tokens: Optional[int] = None
    total_tokens: Optional[int] = None
    cache_read_input_tokens: Optional[int] = None
    cache_creation_input_tokens: Optional[int] = None
    reasoning_tokens: Optional[int] = None
    duration_seconds: Optional[float] = None
    partial_response: bool = False
    cancellation_status: str = "none"
    cost: UsageCallCostDetail


class UsageCallsResponse(BaseModel):
    window: UsageWindowInfo
    total: int = 0
    page: int = 1
    page_size: int = 20
    has_more: bool = False
    items: list[UsageCallRecord] = Field(default_factory=list)


class PriceTierPayload(BaseModel):
    min_input_tokens: int = Field(default=0, ge=0)
    max_input_tokens: Optional[int] = Field(default=None, ge=0)
    input_price: Optional[str] = None
    output_price: Optional[str] = None
    cache_read_price: Optional[str] = None
    cache_write_price: Optional[str] = None
    reasoning_price: Optional[str] = None


class CustomPriceRuleRequest(BaseModel):
    canonical_model_key: str = Field(default="", max_length=200)
    provider_id: str = Field(default="", max_length=80)
    profile_id: str = Field(default="", max_length=80)
    vendor_model_id: str = Field(..., min_length=1, max_length=160)
    service_type: Literal["llm", "embedding"] = "llm"
    input_price: str = Field(..., min_length=1, max_length=32)
    output_price: Optional[str] = Field(default=None, max_length=32)
    cache_read_price: Optional[str] = Field(default=None, max_length=32)
    cache_write_price: Optional[str] = Field(default=None, max_length=32)
    reasoning_price: Optional[str] = Field(default=None, max_length=32)
    reasoning_pricing_rule: Literal["included_in_output", "separate", "unknown"] = "included_in_output"
    price_unit: Literal["per_1k_tokens", "per_1m_tokens"] = "per_1m_tokens"
    currency: str = Field(default="CNY", min_length=1, max_length=12)
    pricing_mode: Literal["flat", "tiered_by_input_tokens"] = "flat"
    tiers: list[PriceTierPayload] = Field(default_factory=list)
    effective_from: Optional[str] = Field(default=None, max_length=64)
    notes: str = Field(default="", max_length=300)


class UsagePriceRuleView(BaseModel):
    rule_id: str
    version_id: str
    canonical_model_key: str = ""
    vendor_model_id: str = ""
    provider_id: str = ""
    profile_id: str = ""
    service_type: str = "llm"
    input_price: Optional[str] = None
    output_price: Optional[str] = None
    cache_read_price: Optional[str] = None
    cache_write_price: Optional[str] = None
    reasoning_price: Optional[str] = None
    reasoning_pricing_rule: str = "included_in_output"
    price_unit: str = "per_1m_tokens"
    currency: Optional[str] = None
    pricing_mode: str = "unknown"
    tiers: list[PriceTierPayload] = Field(default_factory=list)
    effective_from: str = ""
    checked_at: str = ""
    source_type: str = "unknown"
    source_ref: str = ""
    evidence_status: str = "unknown"
    is_user_override: bool = False
    notes: str = ""


class UsagePricingResponse(BaseModel):
    official_rules: list[UsagePriceRuleView] = Field(default_factory=list)
    custom_rules: list[UsagePriceRuleView] = Field(default_factory=list)
    notes: dict[str, str] = Field(default_factory=dict)


class UsageAlertsUpdateRequest(BaseModel):
    enabled: bool = False
    currency: str = Field(default="CNY", min_length=1, max_length=12)
    daily_limit: Optional[str] = Field(default=None, max_length=32)
    monthly_limit: Optional[str] = Field(default=None, max_length=32)
    thresholds_percent: list[int] = Field(default_factory=lambda: [50, 80, 100])


class UsageAlertsPageResponse(BaseModel):
    alerts: UsageAlertsEvaluation
    budget_status: dict[str, Any] = Field(default_factory=dict)
    can_edit_request_budget: bool = False


def _current_owner_id() -> str:
    user = get_current_user()
    return str(user.id or "admin")


def _run_or_400(fn: Any, /, *args: Any, **kwargs: Any) -> Any:
    try:
        return fn(*args, **kwargs)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@usage_router.get("/overview", response_model=UsageOverviewResponse)
async def get_usage_overview(
    preset: str = Query("last_30d", max_length=32),
    timezone: str = Query("Asia/Shanghai", max_length=100),
    start_date: Optional[str] = Query(None, max_length=20),
    end_date: Optional[str] = Query(None, max_length=20),
    data_scope: str = Query("normal", max_length=16),
    provider: Optional[str] = Query(None, max_length=80),
    model: Optional[str] = Query(None, max_length=160),
    service_type: Optional[str] = Query(None, max_length=32),
    task_kind: Optional[str] = Query(None, max_length=80),
    status: Optional[str] = Query(None, max_length=40),
    background: Optional[bool] = Query(None),
    allow_reestimate_with_latest: bool = Query(False),
) -> UsageOverviewResponse:
    owner_id = _current_owner_id()
    data = await asyncio.to_thread(
        _run_or_400,
        query_usage_overview,
        owner_id=owner_id,
        preset=preset,
        timezone_name=timezone,
        start_date=start_date,
        end_date=end_date,
        data_scope=data_scope,
        provider=provider,
        model=model,
        service_type=service_type,
        task_kind=task_kind,
        status=status,
        background=background,
        allow_reestimate_with_latest=allow_reestimate_with_latest,
    )
    return UsageOverviewResponse(**data)


@usage_router.get("/trends", response_model=UsageTrendsResponse)
async def get_usage_trends(
    preset: str = Query("last_30d", max_length=32),
    timezone: str = Query("Asia/Shanghai", max_length=100),
    start_date: Optional[str] = Query(None, max_length=20),
    end_date: Optional[str] = Query(None, max_length=20),
    data_scope: str = Query("normal", max_length=16),
    provider: Optional[str] = Query(None, max_length=80),
    model: Optional[str] = Query(None, max_length=160),
    service_type: Optional[str] = Query(None, max_length=32),
    task_kind: Optional[str] = Query(None, max_length=80),
    status: Optional[str] = Query(None, max_length=40),
    background: Optional[bool] = Query(None),
    allow_reestimate_with_latest: bool = Query(False),
) -> UsageTrendsResponse:
    owner_id = _current_owner_id()
    data = await asyncio.to_thread(
        _run_or_400,
        query_usage_trends,
        owner_id=owner_id,
        preset=preset,
        timezone_name=timezone,
        start_date=start_date,
        end_date=end_date,
        data_scope=data_scope,
        provider=provider,
        model=model,
        service_type=service_type,
        task_kind=task_kind,
        status=status,
        background=background,
        allow_reestimate_with_latest=allow_reestimate_with_latest,
    )
    return UsageTrendsResponse(**data)


@usage_router.get("/models", response_model=UsageModelsResponse)
async def get_usage_models(
    preset: str = Query("last_30d", max_length=32),
    timezone: str = Query("Asia/Shanghai", max_length=100),
    start_date: Optional[str] = Query(None, max_length=20),
    end_date: Optional[str] = Query(None, max_length=20),
    data_scope: str = Query("normal", max_length=16),
    provider: Optional[str] = Query(None, max_length=80),
    model: Optional[str] = Query(None, max_length=160),
    service_type: Optional[str] = Query(None, max_length=32),
    task_kind: Optional[str] = Query(None, max_length=80),
    background: Optional[bool] = Query(None),
    allow_reestimate_with_latest: bool = Query(False),
) -> UsageModelsResponse:
    owner_id = _current_owner_id()
    data = await asyncio.to_thread(
        _run_or_400,
        query_usage_models,
        owner_id=owner_id,
        preset=preset,
        timezone_name=timezone,
        start_date=start_date,
        end_date=end_date,
        data_scope=data_scope,
        provider=provider,
        model=model,
        service_type=service_type,
        task_kind=task_kind,
        background=background,
        allow_reestimate_with_latest=allow_reestimate_with_latest,
    )
    return UsageModelsResponse(**data)


@usage_router.get("/tasks", response_model=UsageTasksResponse)
async def get_usage_tasks(
    preset: str = Query("last_30d", max_length=32),
    timezone: str = Query("Asia/Shanghai", max_length=100),
    start_date: Optional[str] = Query(None, max_length=20),
    end_date: Optional[str] = Query(None, max_length=20),
    data_scope: str = Query("normal", max_length=16),
    provider: Optional[str] = Query(None, max_length=80),
    model: Optional[str] = Query(None, max_length=160),
    service_type: Optional[str] = Query(None, max_length=32),
    task_kind: Optional[str] = Query(None, max_length=80),
    background: Optional[bool] = Query(None),
    allow_reestimate_with_latest: bool = Query(False),
) -> UsageTasksResponse:
    owner_id = _current_owner_id()
    data = await asyncio.to_thread(
        _run_or_400,
        query_usage_tasks,
        owner_id=owner_id,
        preset=preset,
        timezone_name=timezone,
        start_date=start_date,
        end_date=end_date,
        data_scope=data_scope,
        provider=provider,
        model=model,
        service_type=service_type,
        task_kind=task_kind,
        background=background,
        allow_reestimate_with_latest=allow_reestimate_with_latest,
    )
    return UsageTasksResponse(**data)


@usage_router.get("/calls", response_model=UsageCallsResponse)
async def get_usage_calls(
    preset: str = Query("last_30d", max_length=32),
    timezone: str = Query("Asia/Shanghai", max_length=100),
    start_date: Optional[str] = Query(None, max_length=20),
    end_date: Optional[str] = Query(None, max_length=20),
    data_scope: str = Query("normal", max_length=16),
    provider: Optional[str] = Query(None, max_length=80),
    model: Optional[str] = Query(None, max_length=160),
    service_type: Optional[str] = Query(None, max_length=32),
    task_kind: Optional[str] = Query(None, max_length=80),
    status: Optional[str] = Query(None, max_length=40),
    background: Optional[bool] = Query(None),
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=200),
    allow_reestimate_with_latest: bool = Query(False),
) -> UsageCallsResponse:
    owner_id = _current_owner_id()
    data = await asyncio.to_thread(
        _run_or_400,
        query_usage_calls,
        owner_id=owner_id,
        preset=preset,
        timezone_name=timezone,
        start_date=start_date,
        end_date=end_date,
        data_scope=data_scope,
        provider=provider,
        model=model,
        service_type=service_type,
        task_kind=task_kind,
        status=status,
        background=background,
        page=page,
        page_size=page_size,
        allow_reestimate_with_latest=allow_reestimate_with_latest,
    )
    return UsageCallsResponse(**data)


@usage_router.get("/export.csv")
async def export_usage_csv_endpoint(
    preset: str = Query("last_30d", max_length=32),
    timezone: str = Query("Asia/Shanghai", max_length=100),
    start_date: Optional[str] = Query(None, max_length=20),
    end_date: Optional[str] = Query(None, max_length=20),
    data_scope: str = Query("normal", max_length=16),
    provider: Optional[str] = Query(None, max_length=80),
    model: Optional[str] = Query(None, max_length=160),
    service_type: Optional[str] = Query(None, max_length=32),
    task_kind: Optional[str] = Query(None, max_length=80),
    status: Optional[str] = Query(None, max_length=40),
    background: Optional[bool] = Query(None),
    allow_reestimate_with_latest: bool = Query(False),
    max_rows: int = Query(10_000, ge=1, le=10_000),
) -> Response:
    owner_id = _current_owner_id()
    csv_text, count, truncated = await asyncio.to_thread(
        _run_or_400,
        export_usage_csv,
        owner_id=owner_id,
        preset=preset,
        timezone_name=timezone,
        start_date=start_date,
        end_date=end_date,
        data_scope=data_scope,
        provider=provider,
        model=model,
        service_type=service_type,
        task_kind=task_kind,
        status=status,
        background=background,
        allow_reestimate_with_latest=allow_reestimate_with_latest,
        max_rows=max_rows,
    )
    return Response(
        content=csv_text.encode("utf-8"),
        media_type="text/csv; charset=utf-8",
        headers={
            "Content-Disposition": 'attachment; filename="deeptutor-usage-export.csv"',
            "X-Export-Row-Count": str(count),
            "X-Export-Truncated": "true" if truncated else "false",
        },
    )


@usage_router.get("/pricing", response_model=UsagePricingResponse)
async def get_usage_pricing() -> UsagePricingResponse:
    _ = _current_owner_id()
    data = await asyncio.to_thread(list_pricing_catalog)
    return UsagePricingResponse(**data)


@usage_router.put("/pricing", response_model=UsagePricingResponse)
async def save_usage_custom_pricing(payload: CustomPriceRuleRequest) -> UsagePricingResponse:
    _ = _current_owner_id()
    in_p = to_decimal_or_none(payload.input_price)
    if in_p is None:
        raise HTTPException(status_code=400, detail="input_price must be a non-negative decimal.")
    out_p = to_decimal_or_none(payload.output_price)
    if payload.output_price is not None and out_p is None:
        raise HTTPException(status_code=400, detail="output_price must be a non-negative decimal.")
    cr_p = to_decimal_or_none(payload.cache_read_price)
    cw_p = to_decimal_or_none(payload.cache_write_price)
    rs_p = to_decimal_or_none(payload.reasoning_price)
    if payload.effective_from:
        from deeptutor.services.llm.pricing import parse_iso_timestamp

        try:
            parse_iso_timestamp(payload.effective_from)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail="effective_from must be valid ISO-8601.") from exc
    tiers = tuple(
        PriceTier(
            min_input_tokens=t.min_input_tokens,
            max_input_tokens=t.max_input_tokens,
            input_price=to_decimal_or_none(t.input_price),
            output_price=to_decimal_or_none(t.output_price),
            cache_read_price=to_decimal_or_none(t.cache_read_price),
            cache_write_price=to_decimal_or_none(t.cache_write_price),
            reasoning_price=to_decimal_or_none(t.reasoning_price),
        )
        for t in payload.tiers
    )
    rule = ModelPriceRule(
        rule_id="",
        version_id="",
        canonical_model_key=payload.canonical_model_key,
        vendor_model_id=payload.vendor_model_id,
        provider_id=payload.provider_id,
        profile_id=payload.profile_id,
        service_type=payload.service_type,
        input_price=in_p,
        output_price=out_p,
        cache_read_price=cr_p,
        cache_write_price=cw_p,
        reasoning_price=rs_p,
        reasoning_pricing_rule=payload.reasoning_pricing_rule,
        price_unit=payload.price_unit,
        currency=payload.currency,
        pricing_mode=PricingMode(payload.pricing_mode),
        tiers=tiers,
        effective_from=payload.effective_from or "",
        notes=payload.notes,
    )
    await asyncio.to_thread(save_custom_price_rule, rule)
    data = await asyncio.to_thread(list_pricing_catalog)
    return UsagePricingResponse(**data)


@usage_router.get("/alerts", response_model=UsageAlertsPageResponse)
async def get_usage_alerts(
    timezone: str = Query("Asia/Shanghai", max_length=100),
) -> UsageAlertsPageResponse:
    user = get_current_user()
    owner_id = str(user.id or "admin")
    alerts = await asyncio.to_thread(
        _run_or_400,
        evaluate_cost_alerts,
        owner_id=owner_id,
        timezone_name=timezone,
    )
    bstat = await asyncio.to_thread(budget_status_readonly)
    return UsageAlertsPageResponse(
        alerts=UsageAlertsEvaluation(**alerts),
        budget_status=bstat,
        can_edit_request_budget=bool(user.is_admin),
    )


@usage_router.put("/alerts", response_model=UsageAlertsPageResponse)
async def update_usage_alerts(
    payload: UsageAlertsUpdateRequest,
    timezone: str = Query("Asia/Shanghai", max_length=100),
) -> UsageAlertsPageResponse:
    user = get_current_user()
    owner_id = str(user.id or "admin")
    await asyncio.to_thread(
        _run_or_400,
        save_cost_alert_settings,
        payload.model_dump(),
    )
    alerts = await asyncio.to_thread(
        _run_or_400,
        evaluate_cost_alerts,
        owner_id=owner_id,
        timezone_name=timezone,
    )
    bstat = await asyncio.to_thread(budget_status_readonly)
    return UsageAlertsPageResponse(
        alerts=UsageAlertsEvaluation(**alerts),
        budget_status=bstat,
        can_edit_request_budget=bool(user.is_admin),
    )
