"""Decimal model cost estimator & multi-currency accumulator (Task 02.7.6).

Design invariants:
- Strictly uses ``decimal.Decimal`` for every monetary operation (zero float drift).
- Never converts or sums different currencies (e.g. CNY + USD stay isolated).
- Never treats unknown price or unknown usage as 0 cost.
- Distinguishes local compute (no external API fee) from unknown/unpriced calls.
- Respects inclusive nested token accounting:
  - OpenAI/canonical ``prompt_tokens`` ALREADY includes ``cache_read_input_tokens`` and
    ``cache_creation_input_tokens``. Uncached input = max(0, prompt - cache_read - cache_write).
  - ``completion_tokens`` ALREADY includes ``reasoning_tokens`` when
    ``reasoning_pricing_rule == 'included_in_output'``.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal, ROUND_HALF_UP
from enum import Enum
from pathlib import Path
from typing import Any

from .pricing import (
    ModelPriceRule,
    PriceEvidenceStatus,
    PricingMode,
    load_custom_price_rules_readonly,
    resolve_price_rule,
    to_decimal_or_none,
)

_UNIT_DIVISORS: dict[str, Decimal] = {
    "per_1k_tokens": Decimal("1000"),
    "per_1k": Decimal("1000"),
    "per_1m_tokens": Decimal("1000000"),
    "per_1m": Decimal("1000000"),
}

COST_QUANT = Decimal("0.00000001")


class CostStatus(str, Enum):
    ESTIMATED_FROM_PROVIDER_USAGE = "ESTIMATED_FROM_PROVIDER_USAGE"
    ESTIMATED_FROM_LOCAL_USAGE = "ESTIMATED_FROM_LOCAL_USAGE"
    ESTIMATED_FROM_TEST_SIMULATED = "ESTIMATED_FROM_TEST_SIMULATED"
    ESTIMATED_PARTIAL = "ESTIMATED_PARTIAL"
    PRICE_UNKNOWN = "PRICE_UNKNOWN"
    USAGE_UNKNOWN = "USAGE_UNKNOWN"
    USAGE_INCONSISTENT = "USAGE_INCONSISTENT"
    NOT_SENT = "NOT_SENT"
    PRICING_UNSUPPORTED = "PRICING_UNSUPPORTED"
    NO_EXTERNAL_API_FEE_LOCAL_COMPUTE = "NO_EXTERNAL_API_FEE_LOCAL_COMPUTE"


def _fmt_dec(val: Decimal | None) -> str | None:
    if val is None:
        return None
    q = val.quantize(COST_QUANT, rounding=ROUND_HALF_UP).normalize()
    s = format(q, "f")
    if "." in s:
        s = s.rstrip("0").rstrip(".")
    return s or "0"


def _parse_token_value(val: Any) -> tuple[int | None, bool]:
    """Return ``(value, invalid)`` without silently clamping bad token counts.

    Missing values stay missing (``None``). Negative, fractional, non-numeric or
    non-finite values are flagged as invalid so callers can report inconsistent
    usage instead of pretending they are exact zero/normalized counts.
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
    if isinstance(val, Decimal):
        if not val.is_finite() or val < 0 or val != val.to_integral_value():
            return None, True
        return int(val), False
    if isinstance(val, str):
        text = val.strip()
        if not text:
            return None, False
        try:
            dec = Decimal(text)
        except (ValueError, ArithmeticError):
            return None, True
        if not dec.is_finite() or dec < 0 or dec != dec.to_integral_value():
            return None, True
        return int(dec), False
    return None, True


@dataclass(frozen=True, slots=True)
class CallCostEstimate:
    status: CostStatus
    total_cost: Decimal | None = None
    input_cost: Decimal | None = None
    output_cost: Decimal | None = None
    cache_read_cost: Decimal | None = None
    cache_write_cost: Decimal | None = None
    reasoning_cost: Decimal | None = None
    currency: str | None = None
    price_rule_id: str = ""
    price_version_id: str = ""
    price_source: str = ""
    price_checked_at: str = ""
    reestimated_with_current_price: bool = False
    reason: str = ""
    billable_tokens_breakdown: dict[str, int] = field(default_factory=dict)
    unknown_components: tuple[str, ...] = ()
    derivation_basis: str = ""

    @property
    def is_partial(self) -> bool:
        return self.status is CostStatus.ESTIMATED_PARTIAL

    @property
    def is_known(self) -> bool:
        return self.total_cost is not None and self.status in {
            CostStatus.ESTIMATED_FROM_PROVIDER_USAGE,
            CostStatus.ESTIMATED_FROM_LOCAL_USAGE,
            CostStatus.ESTIMATED_FROM_TEST_SIMULATED,
        }

    def to_dict(self) -> dict[str, Any]:
        return {
            "status": self.status.value,
            "is_known": self.is_known,
            "total_cost": _fmt_dec(self.total_cost),
            "input_cost": _fmt_dec(self.input_cost),
            "output_cost": _fmt_dec(self.output_cost),
            "cache_read_cost": _fmt_dec(self.cache_read_cost),
            "cache_write_cost": _fmt_dec(self.cache_write_cost),
            "reasoning_cost": _fmt_dec(self.reasoning_cost),
            "currency": self.currency,
            "price_rule_id": self.price_rule_id,
            "price_version_id": self.price_version_id,
            "price_source": self.price_source,
            "price_checked_at": self.price_checked_at,
            "reestimated_with_current_price": self.reestimated_with_current_price,
            "reason": self.reason,
            "billable_tokens_breakdown": dict(self.billable_tokens_breakdown),
            "unknown_components": list(self.unknown_components),
            "derivation_basis": self.derivation_basis,
        }


def _select_rates(
    rule: ModelPriceRule,
    prompt_tokens: int,
) -> tuple[Decimal | None, Decimal | None, Decimal | None, Decimal | None, Decimal | None, str]:
    if rule.pricing_mode is PricingMode.FLAT:
        return (
            rule.input_price,
            rule.output_price,
            rule.cache_read_price,
            rule.cache_write_price,
            rule.reasoning_price,
            "",
        )
    if rule.pricing_mode is PricingMode.TIERED_BY_INPUT_TOKENS:
        for tier in rule.tiers:
            if tier.matches(prompt_tokens):
                return (
                    tier.input_price if tier.input_price is not None else rule.input_price,
                    tier.output_price if tier.output_price is not None else rule.output_price,
                    tier.cache_read_price
                    if tier.cache_read_price is not None
                    else rule.cache_read_price,
                    tier.cache_write_price
                    if tier.cache_write_price is not None
                    else rule.cache_write_price,
                    tier.reasoning_price
                    if tier.reasoning_price is not None
                    else rule.reasoning_price,
                    "",
                )
        return None, None, None, None, None, "no_matching_price_tier"
    return None, None, None, None, None, f"unsupported_pricing_mode:{rule.pricing_mode.value}"


def estimate_call_cost(
    call: dict[str, Any],
    *,
    rule: ModelPriceRule | None = None,
    reestimated_with_current_price: bool = False,
    resolution_reason: str = "",
) -> CallCostEstimate:
    """Estimate external API cost for a single call/attempt record cleanly using Decimal.

    Usage completeness is explicit: complete input+output counts produce a full
    estimate; derivable totals are used only when the provider contract permits
    it; partial or inconsistent counts never masquerade as a full cost.
    """
    sent_evidence = str(call.get("sent_evidence") or "unknown").strip().lower()
    token_source = (
        str(call.get("token_usage_source") or call.get("usage_source") or "unknown")
        .strip()
        .lower()
    )
    status_str = str(call.get("status") or "").strip().lower()
    service_type = str(call.get("service_type") or "llm").strip().lower()

    def _price_meta() -> dict[str, Any]:
        return {
            "price_rule_id": rule.rule_id if rule else "",
            "price_version_id": rule.version_id if rule else "",
            "price_source": rule.source_type.value if rule else "",
            "price_checked_at": rule.checked_at if rule else "",
            "reestimated_with_current_price": reestimated_with_current_price,
        }

    trusted_send = sent_evidence in {"exact_network_sent", "invocation_sent"}
    # A later "rejected" status must not erase a send that provably happened
    # (trusted sent_at / exact_network_sent / invocation_sent). Billing stays
    # uncertain instead of being reclassified as NOT_SENT.
    if (
        sent_evidence == "not_sent"
        or (token_source == "not_sent" and not trusted_send)
        or (
            status_str
            in {
                "budget_rejected",
                "preflight_rejected",
                "not_sent",
                "cancelled_before_send",
                "rejected",
            }
            and not trusted_send
        )
    ):
        return CallCostEstimate(
            status=CostStatus.NOT_SENT,
            reason="request_not_sent",
            **_price_meta(),
        )

    prompt_tokens, prompt_invalid = _parse_token_value(call.get("prompt_tokens"))
    completion_tokens, completion_invalid = _parse_token_value(call.get("completion_tokens"))
    total_tokens, total_invalid = _parse_token_value(call.get("total_tokens"))
    cache_read, cache_read_invalid = _parse_token_value(call.get("cache_read_input_tokens"))
    cache_write, cache_write_invalid = _parse_token_value(call.get("cache_creation_input_tokens"))
    reasoning_tokens, reasoning_invalid = _parse_token_value(call.get("reasoning_tokens"))

    invalid_components = tuple(
        name
        for name, bad in (
            ("prompt_tokens", prompt_invalid),
            ("completion_tokens", completion_invalid),
            ("total_tokens", total_invalid),
            ("cache_read_input_tokens", cache_read_invalid),
            ("cache_creation_input_tokens", cache_write_invalid),
            ("reasoning_tokens", reasoning_invalid),
        )
        if bad
    )
    if invalid_components:
        return CallCostEstimate(
            status=CostStatus.USAGE_INCONSISTENT,
            reason="invalid_token_fields:" + ",".join(invalid_components),
            unknown_components=invalid_components,
            **_price_meta(),
        )

    if token_source not in {
        "provider",
        "provider_reported",
        "estimated",
        "local_estimated",
        "test_simulated",
        "simulated",
    }:
        return CallCostEstimate(
            status=CostStatus.USAGE_UNKNOWN,
            reason="usage_source_unknown",
            **_price_meta(),
        )

    if prompt_tokens is None and completion_tokens is None and total_tokens is None:
        return CallCostEstimate(
            status=CostStatus.USAGE_UNKNOWN,
            reason="usage_unknown",
            **_price_meta(),
        )

    def _inconsistent(reason: str) -> CallCostEstimate:
        return CallCostEstimate(
            status=CostStatus.USAGE_INCONSISTENT,
            reason=reason,
            **_price_meta(),
        )

    if (
        prompt_tokens is not None
        and completion_tokens is not None
        and total_tokens is not None
        and total_tokens != prompt_tokens + completion_tokens
    ):
        return _inconsistent("total_tokens_mismatch_prompt_plus_completion")
    if (
        prompt_tokens is not None
        and total_tokens is not None
        and completion_tokens is None
        and total_tokens < prompt_tokens
    ):
        return _inconsistent("total_tokens_smaller_than_prompt_tokens")
    if (
        completion_tokens is not None
        and total_tokens is not None
        and prompt_tokens is None
        and total_tokens < completion_tokens
    ):
        return _inconsistent("total_tokens_smaller_than_completion_tokens")
    if prompt_tokens is not None and cache_read is not None and cache_read > prompt_tokens:
        return _inconsistent("cache_read_exceeds_prompt_tokens")
    if prompt_tokens is not None and cache_write is not None and cache_write > prompt_tokens:
        return _inconsistent("cache_write_exceeds_prompt_tokens")
    if (
        prompt_tokens is not None
        and cache_read is not None
        and cache_write is not None
        and cache_read + cache_write > prompt_tokens
    ):
        return _inconsistent("cache_tokens_exceed_prompt_tokens")
    if completion_tokens is not None and reasoning_tokens is not None and reasoning_tokens > completion_tokens:
        return _inconsistent("reasoning_exceeds_completion_tokens")
    if total_tokens is not None:
        for name, value in (("cache_read", cache_read), ("cache_write", cache_write), ("reasoning", reasoning_tokens)):
            if value is not None and value > total_tokens:
                return _inconsistent(f"{name}_exceeds_total_tokens")

    if rule is None:
        return CallCostEstimate(
            status=CostStatus.PRICE_UNKNOWN,
            reason=resolution_reason or "price_unknown",
        )

    if (
        rule.evidence_status is PriceEvidenceStatus.LOCAL_NO_API_FEE
        or rule.pricing_mode is PricingMode.LOCAL_NO_API_FEE
    ):
        return CallCostEstimate(
            status=CostStatus.NO_EXTERNAL_API_FEE_LOCAL_COMPUTE,
            total_cost=Decimal("0"),
            currency=None,
            price_rule_id=rule.rule_id,
            price_version_id=rule.version_id,
            price_source=rule.source_type.value,
            price_checked_at=rule.checked_at,
            reestimated_with_current_price=reestimated_with_current_price,
            reason="local_model_no_external_api_fee_hardware_not_included",
        )

    if rule.pricing_mode in {PricingMode.UNSUPPORTED_DYNAMIC_RULE, PricingMode.UNKNOWN}:
        return CallCostEstimate(
            status=CostStatus.PRICING_UNSUPPORTED,
            currency=rule.currency,
            price_rule_id=rule.rule_id,
            price_version_id=rule.version_id,
            price_source=rule.source_type.value,
            price_checked_at=rule.checked_at,
            reestimated_with_current_price=reestimated_with_current_price,
            reason=f"pricing_mode_{rule.pricing_mode.value}",
        )

    divisor = _UNIT_DIVISORS.get((rule.price_unit or "").strip().lower())
    if divisor is None or not rule.currency:
        return CallCostEstimate(
            status=CostStatus.PRICING_UNSUPPORTED,
            currency=rule.currency,
            price_rule_id=rule.rule_id,
            price_version_id=rule.version_id,
            price_source=rule.source_type.value,
            price_checked_at=rule.checked_at,
            reason="invalid_price_unit_or_currency",
        )

    # Resolve the billable split with explicit derivation only when provider
    # accounting semantics make the derivation unambiguous.
    derived_basis = ""
    p_tok = prompt_tokens
    c_tok = completion_tokens
    if p_tok is not None and c_tok is not None:
        pass
    elif p_tok is not None and total_tokens is not None:
        c_tok = total_tokens - p_tok
        derived_basis = "completion_tokens_derived_from_total_minus_prompt"
    elif c_tok is not None and total_tokens is not None:
        p_tok = total_tokens - c_tok
        derived_basis = "prompt_tokens_derived_from_total_minus_completion"
    elif p_tok is None and c_tok is None and total_tokens == 0:
        p_tok = 0
        c_tok = 0
        derived_basis = "zero_total_tokens"

    if service_type == "embedding":
        input_tokens = p_tok if p_tok is not None else total_tokens
        if input_tokens is None:
            return CallCostEstimate(
                status=CostStatus.USAGE_UNKNOWN,
                reason="embedding_input_tokens_unknown",
                **_price_meta(),
            )
        in_rate, out_rate, cache_r_rate, cache_w_rate, reason_rate, tier_err = _select_rates(
            rule, input_tokens
        )
        if tier_err:
            return CallCostEstimate(
                status=CostStatus.PRICING_UNSUPPORTED,
                currency=rule.currency,
                reason=tier_err,
                **_price_meta(),
            )
        if in_rate is None:
            return CallCostEstimate(
                status=CostStatus.PRICE_UNKNOWN,
                currency=rule.currency,
                reason="embedding_input_price_missing",
                **_price_meta(),
            )
        in_cost = (Decimal(input_tokens) * in_rate) / divisor
        return CallCostEstimate(
            status=_cost_status_for_token_source(token_source),
            total_cost=in_cost,
            input_cost=in_cost,
            output_cost=Decimal("0"),
            cache_read_cost=Decimal("0"),
            cache_write_cost=Decimal("0"),
            reasoning_cost=Decimal("0"),
            currency=rule.currency,
            reason="embedding_input_billed",
            billable_tokens_breakdown={"embedding_input_tokens": input_tokens},
            derivation_basis=derived_basis,
            **_price_meta(),
        )

    if rule.pricing_mode is PricingMode.TIERED_BY_INPUT_TOKENS and p_tok is None:
        return CallCostEstimate(
            status=CostStatus.PRICING_UNSUPPORTED,
            currency=rule.currency,
            reason="tiered_pricing_requires_prompt_tokens",
            **_price_meta(),
        )

    in_rate, out_rate, cache_r_rate, cache_w_rate, reason_rate, tier_err = _select_rates(
        rule, p_tok or 0
    )
    if tier_err:
        return CallCostEstimate(
            status=CostStatus.PRICING_UNSUPPORTED,
            currency=rule.currency,
            reason=tier_err,
            **_price_meta(),
        )

    r_rule = (rule.reasoning_pricing_rule or "included_in_output").strip().lower()
    if r_rule == "unknown":
        return CallCostEstimate(
            status=CostStatus.PRICING_UNSUPPORTED,
            currency=rule.currency,
            reason="reasoning_pricing_rule_unknown",
            **_price_meta(),
        )

    # Total-only usage can still be fully priced when input and output share the
    # same rate and no separate cache/reasoning dimension changes the arithmetic.
    if (
        p_tok is None
        and c_tok is None
        and total_tokens is not None
        and total_tokens > 0
        and in_rate is not None
        and out_rate is not None
        and in_rate == out_rate
    ):
        cache_ambiguous = (cache_r_rate is not None and cache_r_rate != in_rate) or (
            cache_w_rate is not None and cache_w_rate != in_rate
        )
        reasoning_ambiguous = r_rule == "separate" and reason_rate != out_rate
        if not cache_ambiguous and not reasoning_ambiguous:
            total = (Decimal(total_tokens) * in_rate) / divisor
            return CallCostEstimate(
                status=_cost_status_for_token_source(token_source),
                total_cost=total,
                input_cost=None,
                output_cost=None,
                cache_read_cost=None,
                cache_write_cost=None,
                reasoning_cost=None,
                currency=rule.currency,
                reason="estimated_total_only_uniform_rate",
                billable_tokens_breakdown={"total_tokens_uniform_rate": total_tokens},
                derivation_basis="total_only_uniform_input_output_price",
                **_price_meta(),
            )

    unknown_components: list[str] = []
    input_cost: Decimal | None = None
    output_cost: Decimal | None = None
    cache_read_cost: Decimal | None = None
    cache_write_cost: Decimal | None = None
    reasoning_cost: Decimal | None = None
    bounded_cache_read: int | None = None
    bounded_cache_write: int | None = None
    uncached_input: int | None = None
    plain_output: int | None = None
    bounded_reasoning: int | None = None

    if p_tok is None:
        unknown_components.append("input_tokens")
    else:
        bounded_cache_read = cache_read if cache_read is not None else 0
        bounded_cache_write = cache_write if cache_write is not None else 0
        if bounded_cache_read > 0 and cache_r_rate is None:
            return CallCostEstimate(
                status=CostStatus.PRICING_UNSUPPORTED,
                currency=rule.currency,
                reason="cache_read_price_missing",
                **_price_meta(),
            )
        if bounded_cache_write > 0 and cache_w_rate is None:
            return CallCostEstimate(
                status=CostStatus.PRICING_UNSUPPORTED,
                currency=rule.currency,
                reason="cache_write_price_missing",
                **_price_meta(),
            )
        cache_read_unknown = (
            cache_read is None and cache_r_rate is not None and cache_r_rate != in_rate
        )
        cache_write_unknown = (
            cache_write is None and cache_w_rate is not None and cache_w_rate != in_rate
        )
        if in_rate is None and p_tok > 0:
            return CallCostEstimate(
                status=CostStatus.PRICE_UNKNOWN,
                currency=rule.currency,
                reason="missing_input_price",
                **_price_meta(),
            )
        if cache_read_unknown or cache_write_unknown:
            unknown_components.append("input_tokens")
        else:
            uncached_input = p_tok - bounded_cache_read - bounded_cache_write
            input_cost = (Decimal(uncached_input) * (in_rate or Decimal("0"))) / divisor
            cache_read_cost = (
                (Decimal(bounded_cache_read) * cache_r_rate) / divisor
                if bounded_cache_read > 0 and cache_r_rate is not None
                else Decimal("0")
            )
            cache_write_cost = (
                (Decimal(bounded_cache_write) * cache_w_rate) / divisor
                if bounded_cache_write > 0 and cache_w_rate is not None
                else Decimal("0")
            )

    if c_tok is None:
        unknown_components.append("output_tokens")
    else:
        if out_rate is None and c_tok > 0:
            return CallCostEstimate(
                status=CostStatus.PRICE_UNKNOWN,
                currency=rule.currency,
                reason="missing_output_price",
                **_price_meta(),
            )
        if r_rule == "separate":
            if reason_rate is None:
                return CallCostEstimate(
                    status=CostStatus.PRICING_UNSUPPORTED,
                    currency=rule.currency,
                    reason="separate_reasoning_price_missing",
                    **_price_meta(),
                )
            if reasoning_tokens is None and reason_rate != out_rate:
                unknown_components.append("output_tokens")
            else:
                bounded_reasoning = reasoning_tokens if reasoning_tokens is not None else 0
                plain_output = c_tok - bounded_reasoning
                output_cost = (
                    Decimal(plain_output) * (out_rate or Decimal("0"))
                ) / divisor
                reasoning_cost = (
                    (Decimal(bounded_reasoning) * reason_rate) / divisor
                    if bounded_reasoning > 0
                    else Decimal("0")
                )
        else:
            bounded_reasoning = 0
            plain_output = c_tok
            output_cost = (Decimal(c_tok) * (out_rate or Decimal("0"))) / divisor
            reasoning_cost = Decimal("0")

    breakdown: dict[str, int] = {}
    if uncached_input is not None:
        breakdown["uncached_input_tokens"] = uncached_input
    if bounded_cache_read is not None:
        breakdown["cache_read_input_tokens"] = bounded_cache_read
    if bounded_cache_write is not None:
        breakdown["cache_creation_input_tokens"] = bounded_cache_write
    if plain_output is not None:
        breakdown["output_tokens"] = plain_output
    if bounded_reasoning is not None:
        breakdown["reasoning_tokens"] = bounded_reasoning

    if unknown_components:
        unique_unknown = tuple(dict.fromkeys(unknown_components))
        return CallCostEstimate(
            status=CostStatus.ESTIMATED_PARTIAL,
            total_cost=None,
            input_cost=input_cost,
            output_cost=output_cost,
            cache_read_cost=cache_read_cost,
            cache_write_cost=cache_write_cost,
            reasoning_cost=reasoning_cost,
            currency=rule.currency,
            reason="partial_cost:" + "+".join(unique_unknown),
            billable_tokens_breakdown=breakdown,
            unknown_components=unique_unknown,
            derivation_basis=derived_basis,
            **_price_meta(),
        )

    total = (
        (input_cost or Decimal("0"))
        + (cache_read_cost or Decimal("0"))
        + (cache_write_cost or Decimal("0"))
        + (output_cost or Decimal("0"))
        + (reasoning_cost or Decimal("0"))
    )
    return CallCostEstimate(
        status=_cost_status_for_token_source(token_source),
        total_cost=total,
        input_cost=input_cost,
        output_cost=output_cost,
        cache_read_cost=cache_read_cost,
        cache_write_cost=cache_write_cost,
        reasoning_cost=reasoning_cost,
        currency=rule.currency,
        reason="estimated",
        billable_tokens_breakdown=breakdown,
        derivation_basis=derived_basis,
        **_price_meta(),
    )


def _cost_status_for_token_source(token_source: str) -> CostStatus:
    norm = (token_source or "").strip().lower()
    if norm in {"provider", "provider_reported"}:
        return CostStatus.ESTIMATED_FROM_PROVIDER_USAGE
    if norm in {"estimated", "local_estimated"}:
        return CostStatus.ESTIMATED_FROM_LOCAL_USAGE
    if norm in {"test_simulated", "simulated"}:
        return CostStatus.ESTIMATED_FROM_TEST_SIMULATED
    if norm == "not_sent":
        return CostStatus.NOT_SENT
    return CostStatus.USAGE_UNKNOWN


class CurrencyCostAccumulator:
    """Strictly separate costs by currency; never merge currencies or erase unknowns."""

    def __init__(self) -> None:
        self.by_currency: dict[str, Decimal] = {}
        self.calls_by_currency: dict[str, int] = {}
        self.known_count: int = 0
        self.unknown_count: int = 0
        self.partial_count: int = 0
        self.not_sent_count: int = 0
        self.local_compute_count: int = 0
        self.unknown_reasons: dict[str, int] = {}
        self.reestimated_count: int = 0

    def add(self, est: CallCostEstimate) -> None:
        if est.reestimated_with_current_price:
            self.reestimated_count += 1
        if est.status is CostStatus.NOT_SENT:
            self.not_sent_count += 1
            return
        if est.status is CostStatus.NO_EXTERNAL_API_FEE_LOCAL_COMPUTE:
            self.local_compute_count += 1
            return
        if est.status is CostStatus.ESTIMATED_PARTIAL:
            self.partial_count += 1
        if est.is_known and est.total_cost is not None and est.currency:
            self.known_count += 1
            self.by_currency[est.currency] = self.by_currency.get(est.currency, Decimal("0")) + est.total_cost
            self.calls_by_currency[est.currency] = self.calls_by_currency.get(est.currency, 0) + 1
            return
        self.unknown_count += 1
        reason_key = est.status.value if not est.reason else f"{est.status.value}:{est.reason}"
        self.unknown_reasons[reason_key] = self.unknown_reasons.get(reason_key, 0) + 1

    @property
    def billable_candidate_count(self) -> int:
        return self.known_count + self.unknown_count

    @property
    def coverage_ratio(self) -> float | None:
        denom = self.billable_candidate_count
        if denom == 0:
            return None
        return round(self.known_count / denom, 6)

    def to_summary(self) -> dict[str, Any]:
        return {
            "by_currency": {
                cur: _fmt_dec(amount) for cur, amount in sorted(self.by_currency.items())
            },
            "calls_by_currency": dict(sorted(self.calls_by_currency.items())),
            "known_cost_calls": self.known_count,
            "unknown_cost_calls": self.unknown_count,
            "partial_cost_calls": self.partial_count,
            "not_sent_calls": self.not_sent_count,
            "local_compute_calls": self.local_compute_count,
            "reestimated_calls": self.reestimated_count,
            "coverage_ratio": self.coverage_ratio,
            "unknown_reasons": dict(sorted(self.unknown_reasons.items())),
            "has_incomplete_coverage": self.unknown_count > 0,
        }


def estimate_turn_costs(
    calls: list[dict[str, Any]],
    *,
    user_root: Path | None = None,
    allow_reestimate_with_latest: bool = False,
) -> dict[str, Any]:
    """Compute per-call and per-currency cost summary for a single TurnUsage collector."""
    custom_rules = load_custom_price_rules_readonly(user_root)
    acc = CurrencyCostAccumulator()
    per_call: list[dict[str, Any]] = []
    for call in calls:
        res = resolve_price_rule(
            canonical_model_key=str(call.get("canonical_model_key") or ""),
            provider_id=str(call.get("provider") or ""),
            profile_id=str(call.get("profile_id") or ""),
            vendor_model_id=str(call.get("model") or ""),
            service_type=str(call.get("service_type") or "llm"),
            at_timestamp=call.get("started_at"),
            custom_rules=custom_rules,
            allow_reestimate_with_latest=allow_reestimate_with_latest,
        )
        est = estimate_call_cost(
            call,
            rule=res.rule,
            reestimated_with_current_price=res.reestimated_with_current_price,
            resolution_reason=res.reason,
        )
        acc.add(est)
        per_call.append(est.to_dict())
    return {**acc.to_summary(), "per_call": per_call}
