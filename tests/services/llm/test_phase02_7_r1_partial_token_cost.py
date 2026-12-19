"""Phase 02.7-R1 Task 1: partial/unknown token accounting and source semantics.

Every expected amount below is computed independently with Decimal literals;
the estimator under test is never used to derive its own expected answer.
"""

from __future__ import annotations

from decimal import Decimal

from deeptutor.services.llm.cost_estimator import (
    CostStatus,
    CurrencyCostAccumulator,
    estimate_call_cost,
)
from deeptutor.services.llm.pricing import (
    ModelPriceRule,
    PriceEvidenceStatus,
    PriceSourceType,
    PricingMode,
)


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
        rule_id="r1-rule",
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


def test_total_tokens_only_with_different_prices_is_partial_not_zero():
    est = estimate_call_cost(_call(total_tokens=1000), rule=_rule())
    assert est.status is CostStatus.ESTIMATED_PARTIAL
    assert est.total_cost is None
    assert est.input_cost is None
    assert est.output_cost is None
    assert set(est.unknown_components) == {"input_tokens", "output_tokens"}


def test_total_tokens_only_with_equal_prices_can_be_fully_priced():
    est = estimate_call_cost(
        _call(total_tokens=1000),
        rule=_rule(input_price="2", output_price="2"),
    )
    # 1000 * 2 / 1_000_000 = 0.002
    assert est.status is CostStatus.ESTIMATED_FROM_PROVIDER_USAGE
    assert est.total_cost == Decimal("0.002")
    assert est.derivation_basis == "total_only_uniform_input_output_price"


def test_prompt_only_keeps_input_cost_and_output_unknown():
    est = estimate_call_cost(_call(prompt_tokens=1000), rule=_rule())
    # 1000 * 2 / 1_000_000 = 0.002
    assert est.status is CostStatus.ESTIMATED_PARTIAL
    assert est.total_cost is None
    assert est.input_cost == Decimal("0.002")
    assert est.output_cost is None
    assert est.unknown_components == ("output_tokens",)


def test_completion_only_keeps_output_cost_and_input_unknown():
    est = estimate_call_cost(_call(completion_tokens=500), rule=_rule())
    # 500 * 6 / 1_000_000 = 0.003
    assert est.status is CostStatus.ESTIMATED_PARTIAL
    assert est.total_cost is None
    assert est.input_cost is None
    assert est.output_cost == Decimal("0.003")
    assert est.unknown_components == ("input_tokens",)


def test_total_plus_prompt_derives_completion():
    est = estimate_call_cost(
        _call(total_tokens=1000, prompt_tokens=400),
        rule=_rule(),
    )
    # 400*2/1e6 + 600*6/1e6 = 0.0008 + 0.0036 = 0.0044
    assert est.status is CostStatus.ESTIMATED_FROM_PROVIDER_USAGE
    assert est.total_cost == Decimal("0.0044")
    assert est.derivation_basis == "completion_tokens_derived_from_total_minus_prompt"


def test_total_plus_completion_derives_prompt():
    est = estimate_call_cost(
        _call(total_tokens=1000, completion_tokens=300),
        rule=_rule(),
    )
    # 700*2/1e6 + 300*6/1e6 = 0.0014 + 0.0018 = 0.0032
    assert est.status is CostStatus.ESTIMATED_FROM_PROVIDER_USAGE
    assert est.total_cost == Decimal("0.0032")
    assert est.derivation_basis == "prompt_tokens_derived_from_total_minus_completion"


def test_complete_input_output_tokens_keep_existing_decimal_result():
    est = estimate_call_cost(
        _call(prompt_tokens=1000, completion_tokens=500, total_tokens=1500),
        rule=_rule(),
    )
    # 1000*2/1e6 + 500*6/1e6 = 0.002 + 0.003 = 0.005
    assert est.status is CostStatus.ESTIMATED_FROM_PROVIDER_USAGE
    assert est.total_cost == Decimal("0.005")


def test_inconsistent_total_is_not_silently_normalized():
    est = estimate_call_cost(
        _call(prompt_tokens=1000, completion_tokens=500, total_tokens=1400),
        rule=_rule(),
    )
    assert est.status is CostStatus.USAGE_INCONSISTENT
    assert est.total_cost is None
    assert "total_tokens_mismatch" in est.reason


def test_cache_tokens_exceeding_prompt_are_inconsistent():
    est = estimate_call_cost(
        _call(prompt_tokens=1000, completion_tokens=0, total_tokens=1000, cache_read_input_tokens=1200),
        rule=_rule(cache_read_price="0.4"),
    )
    assert est.status is CostStatus.USAGE_INCONSISTENT
    assert est.total_cost is None


def test_reasoning_tokens_exceeding_completion_are_inconsistent():
    est = estimate_call_cost(
        _call(prompt_tokens=1000, completion_tokens=500, total_tokens=1500, reasoning_tokens=600),
        rule=_rule(reasoning_rule="separate", reasoning_price="6"),
    )
    assert est.status is CostStatus.USAGE_INCONSISTENT
    assert est.total_cost is None


def test_negative_token_field_is_inconsistent():
    est = estimate_call_cost(_call(prompt_tokens=-1, total_tokens=1000), rule=_rule())
    assert est.status is CostStatus.USAGE_INCONSISTENT
    assert "invalid_token_fields" in est.reason


def test_local_estimated_source_is_not_provider_reported():
    est = estimate_call_cost(
        _call(token_usage_source="local_estimated", prompt_tokens=1000, completion_tokens=0, total_tokens=1000),
        rule=_rule(),
    )
    assert est.status is CostStatus.ESTIMATED_FROM_LOCAL_USAGE
    assert est.total_cost == Decimal("0.002")


def test_unknown_source_stays_unknown_even_with_numbers():
    est = estimate_call_cost(
        _call(token_usage_source="unknown", prompt_tokens=1000, completion_tokens=500, total_tokens=1500),
        rule=_rule(),
    )
    assert est.status is CostStatus.USAGE_UNKNOWN
    assert est.total_cost is None


def test_embedding_total_only_is_billed_as_input():
    est = estimate_call_cost(
        _call(service_type="embedding", total_tokens=2000),
        rule=_rule(),
    )
    # Embeddings bill input only: 2000 * 2 / 1_000_000 = 0.004
    assert est.status is CostStatus.ESTIMATED_FROM_PROVIDER_USAGE
    assert est.total_cost == Decimal("0.004")
    assert est.billable_tokens_breakdown["embedding_input_tokens"] == 2000


def test_unknown_cache_dimension_prevents_full_input_cost():
    est = estimate_call_cost(
        _call(prompt_tokens=1000, completion_tokens=0, total_tokens=1000),
        rule=_rule(cache_read_price="0.4"),
    )
    assert est.status is CostStatus.ESTIMATED_PARTIAL
    assert est.input_cost is None
    assert est.unknown_components == ("input_tokens",)


def test_known_cache_tokens_compute_full_input_partition():
    est = estimate_call_cost(
        _call(
            prompt_tokens=1000,
            completion_tokens=0,
            total_tokens=1000,
            cache_read_input_tokens=400,
        ),
        rule=_rule(cache_read_price="0.4"),
    )
    # 600*2/1e6 + 400*0.4/1e6 = 0.0012 + 0.00016 = 0.00136
    assert est.status is CostStatus.ESTIMATED_FROM_PROVIDER_USAGE
    assert est.total_cost == Decimal("0.00136")
    assert est.billable_tokens_breakdown["cache_read_input_tokens"] == 400


def test_partial_usage_reduces_overview_coverage():
    acc = CurrencyCostAccumulator()
    acc.add(
        estimate_call_cost(
            _call(prompt_tokens=1000, completion_tokens=500, total_tokens=1500),
            rule=_rule(),
        )
    )
    acc.add(estimate_call_cost(_call(total_tokens=1000), rule=_rule()))
    summary = acc.to_summary()
    assert summary["known_cost_calls"] == 1
    assert summary["unknown_cost_calls"] == 1
    assert summary["partial_cost_calls"] == 1
    assert summary["coverage_ratio"] == 0.5
    assert summary["has_incomplete_coverage"] is True


def test_not_sent_stays_distinct_from_unknown_usage():
    est = estimate_call_cost(
        _call(sent_evidence="not_sent", status="budget_rejected", prompt_tokens=None),
        rule=_rule(),
    )
    assert est.status is CostStatus.NOT_SENT
    assert est.total_cost is None
