"""Read-only decisions. The caller cannot select the server's budget scope."""

from dataclasses import replace
from decimal import Decimal
import sqlite3

from deeptutor.services.llm import request_budget
from deeptutor.services.llm.cost_estimator import estimate_call_cost
from deeptutor.services.llm.pricing import resolve_price_rule

from .schema import BudgetAvailabilityStatus, BudgetSnapshot, DecisionMode, UserPreference


class ProductionAutoRoutingDisabledError(PermissionError):
    pass


def enforce_production_auto_routing_gate(*, decision_mode, requested_auto_routing=False):
    if requested_auto_routing or decision_mode not in tuple(DecisionMode):
        raise ProductionAutoRoutingDisabledError(
            "Only read-only and shadow recommendations are allowed"
        )


def read_budget(service_type, task_id, trusted_task_id):
    context = request_budget.build_model_call_context(service_type=service_type)
    trusted = context.task_id or trusted_task_id or None
    mode = (
        "trusted_server_task"
        if trusted
        else ("untrusted_client_context" if task_id else "hypothetical_standalone")
    )
    context = replace(context, task_id=trusted or "")
    try:
        status = request_budget.budget_status_readonly(context=context)
    except (OSError, sqlite3.Error, request_budget.ModelBudgetError):
        return (
            mode,
            trusted,
            BudgetSnapshot(
                is_available=False,
                availability_status=BudgetAvailabilityStatus.UNKNOWN,
                unknown_scopes=["budget_store"],
            ),
        )
    scopes = {
        k: v
        for k, v in status["scopes"].items()
        if v["enforced"] and (k not in ("llm", "embedding") or k == service_type)
    }
    unknown = [k for k, v in scopes.items() if v["context_missing"]]
    exhausted = [k for k, v in scopes.items() if v["exhausted"]]
    if status["mode_blocked"]:
        exhausted.append("runtime_mode")
    state = BudgetAvailabilityStatus.AVAILABLE
    if exhausted:
        state = BudgetAvailabilityStatus.EXHAUSTED
    elif unknown:
        state = BudgetAvailabilityStatus.UNKNOWN
    return (
        mode,
        trusted,
        BudgetSnapshot(
            is_available=state == BudgetAvailabilityStatus.AVAILABLE,
            availability_status=state,
            unknown_scopes=unknown,
            exhausted_scopes=exhausted,
        ),
    )


def _estimate(candidate, service_type, input_tokens, output_tokens):
    price = resolve_price_rule(
        canonical_model_key=candidate.canonical_key,
        provider_id=candidate.provider_id,
        profile_id=candidate.profile_id,
        vendor_model_id=candidate.vendor_model_id,
        service_type=service_type,
    )
    return estimate_call_cost(
        {
            "service_type": service_type,
            "token_usage_source": "local_estimated",
            "prompt_tokens": input_tokens,
            "completion_tokens": output_tokens,
        },
        rule=price.rule,
    )


def rank_candidates(eligible, request, assessment, constraints):
    """Preserve catalog order on ties. Never compare different currencies or invent scores."""
    candidates = [
        c
        for c in eligible
        if c.canonical_key not in request.forbidden_model_keys
        and (not request.user_pinned_model_key or request.user_pinned_model_key == c.canonical_key)
    ]
    if not candidates:
        return [], ["no_eligible_model"]
    if request.min_quality_floor or request.required_eval_protocol:
        return [], ["quality_evidence_unavailable"]
    if request.preference == UserPreference.COST_SAVING or request.max_estimated_cost is not None:
        service = assessment.candidate_filter_requirements["service_type"]
        output_tokens = 0 if service == "embedding" else constraints.max_response_tokens or 1024
        estimates = [
            (
                c.canonical_key,
                _estimate(c, service, assessment.estimated_input_tokens, output_tokens),
            )
            for c in candidates
        ]
        priced = [
            (key, e)
            for key, e in estimates
            if e.is_known and e.currency and e.total_cost is not None
        ]
        currency = (request.max_estimated_cost_currency or "").upper()
        if currency:
            priced = [(key, e) for key, e in priced if e.currency.upper() == currency]
        if len({e.currency for _, e in priced}) != 1:
            return [], ["comparable_price_unavailable"]
        if request.max_estimated_cost is not None:
            priced = [
                (key, e)
                for key, e in priced
                if e.total_cost <= Decimal(str(request.max_estimated_cost))
            ]
        return [key for key, _ in sorted(priced, key=lambda pair: pair[1].total_cost)], [
            "estimated_cost_order",
            f"estimated_output_tokens={output_tokens}",
        ]
    reasons = ["eligible_catalog_order"]
    if request.preference in (UserPreference.QUALITY_FIRST, UserPreference.LATENCY_FIRST):
        reasons.append("no_comparable_benchmark")
    return [c.canonical_key for c in candidates], reasons
