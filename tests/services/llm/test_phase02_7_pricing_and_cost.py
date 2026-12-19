"""Phase 02.7 Tasks 02.7.5 & 02.7.6: Pricing registry & Decimal cost estimator tests."""

from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path

from deeptutor.services.llm.cost_estimator import (
    CostStatus,
    CurrencyCostAccumulator,
    estimate_call_cost,
)
from deeptutor.services.llm.pricing import (
    ModelPriceRule,
    PriceEvidenceStatus,
    PriceSourceType,
    PriceTier,
    PricingMode,
    list_pricing_catalog,
    load_custom_price_rules_readonly,
    resolve_price_rule,
    save_custom_price_rule,
)


def test_decimal_precision_and_unit_conversions():
    rule_1k = ModelPriceRule(
        rule_id="u-1k",
        version_id="v1",
        provider_id="dashscope",
        vendor_model_id="qwen-plus",
        input_price=Decimal("0.004"),
        output_price=Decimal("0.012"),
        price_unit="per_1k_tokens",
        currency="CNY",
        pricing_mode=PricingMode.FLAT,
        source_type=PriceSourceType.USER_CUSTOM,
        evidence_status=PriceEvidenceStatus.USER_CONFIGURED,
    )
    est = estimate_call_cost(
        {
            "sent_evidence": "exact_network_sent",
            "token_usage_source": "provider",
            "prompt_tokens": 1500,
            "completion_tokens": 500,
            "total_tokens": 2000,
        },
        rule=rule_1k,
    )
    # 1.5 * 0.004 + 0.5 * 0.012 = 0.006 + 0.006 = 0.012
    assert est.status is CostStatus.ESTIMATED_FROM_PROVIDER_USAGE
    assert est.total_cost == Decimal("0.012")
    assert est.currency == "CNY"

    rule_1m = ModelPriceRule(
        rule_id="u-1m",
        version_id="v1",
        provider_id="openai",
        vendor_model_id="gpt-4o-mini",
        input_price=Decimal("0.15"),
        output_price=Decimal("0.60"),
        price_unit="per_1m_tokens",
        currency="USD",
        pricing_mode=PricingMode.FLAT,
        source_type=PriceSourceType.USER_CUSTOM,
        evidence_status=PriceEvidenceStatus.USER_CONFIGURED,
    )
    est2 = estimate_call_cost(
        {
            "sent_evidence": "exact_network_sent",
            "token_usage_source": "provider",
            "prompt_tokens": 100_000,
            "completion_tokens": 250_000,
            "total_tokens": 350_000,
        },
        rule=rule_1m,
    )
    # 0.1 * 0.15 + 0.25 * 0.60 = 0.015 + 0.15 = 0.165
    assert est2.total_cost == Decimal("0.165")
    assert est2.currency == "USD"


def test_no_double_counting_for_cache_or_reasoning_and_tiered_and_embedding():
    rule = ModelPriceRule(
        rule_id="cache-reason",
        version_id="v1",
        provider_id="deepseek",
        vendor_model_id="deepseek-reasoner",
        input_price=Decimal("2"),
        output_price=Decimal("8"),
        cache_read_price=Decimal("0.2"),
        cache_write_price=Decimal("2.5"),
        reasoning_pricing_rule="included_in_output",
        price_unit="per_1m_tokens",
        currency="CNY",
        pricing_mode=PricingMode.FLAT,
        source_type=PriceSourceType.USER_CUSTOM,
        evidence_status=PriceEvidenceStatus.USER_CONFIGURED,
    )
    # prompt=1000 includes cache_read=400 and cache_write=100 -> uncached=500
    # completion=600 includes reasoning=250 -> NOT billed twice!
    est = estimate_call_cost(
        {
            "sent_evidence": "exact_network_sent",
            "token_usage_source": "provider",
            "prompt_tokens": 1000,
            "completion_tokens": 600,
            "total_tokens": 1600,
            "cache_read_input_tokens": 400,
            "cache_creation_input_tokens": 100,
            "reasoning_tokens": 250,
        },
        rule=rule,
    )
    expected = (
        Decimal("500") * Decimal("2")
        + Decimal("400") * Decimal("0.2")
        + Decimal("100") * Decimal("2.5")
        + Decimal("600") * Decimal("8")
    ) / Decimal("1000000")
    assert est.total_cost == expected
    assert est.billable_tokens_breakdown["uncached_input_tokens"] == 500

    # Tiered pricing rule
    tiered = ModelPriceRule(
        rule_id="tiered-qwen",
        version_id="v1",
        provider_id="dashscope",
        vendor_model_id="qwen-plus",
        price_unit="per_1m_tokens",
        currency="CNY",
        pricing_mode=PricingMode.TIERED_BY_INPUT_TOKENS,
        tiers=(
            PriceTier(min_input_tokens=0, max_input_tokens=32000, input_price=Decimal("0.8"), output_price=Decimal("2")),
            PriceTier(min_input_tokens=32001, max_input_tokens=128000, input_price=Decimal("1.2"), output_price=Decimal("6")),
        ),
        source_type=PriceSourceType.USER_CUSTOM,
        evidence_status=PriceEvidenceStatus.USER_CONFIGURED,
    )
    est_tier = estimate_call_cost(
        {
            "sent_evidence": "exact_network_sent",
            "token_usage_source": "provider",
            "prompt_tokens": 50000,
            "completion_tokens": 1000,
            "total_tokens": 51000,
        },
        rule=tiered,
    )
    assert est_tier.total_cost == (Decimal("50000") * Decimal("1.2") + Decimal("1000") * Decimal("6")) / Decimal("1000000")

    # Embedding billed only on input tokens
    emb_rule = ModelPriceRule(
        rule_id="emb",
        version_id="v1",
        provider_id="dashscope",
        vendor_model_id="text-embedding-v3",
        service_type="embedding",
        input_price=Decimal("0.5"),
        price_unit="per_1m_tokens",
        currency="CNY",
        pricing_mode=PricingMode.FLAT,
        source_type=PriceSourceType.USER_CUSTOM,
        evidence_status=PriceEvidenceStatus.USER_CONFIGURED,
    )
    est_emb = estimate_call_cost(
        {
            "service_type": "embedding",
            "sent_evidence": "exact_network_sent",
            "token_usage_source": "provider",
            "prompt_tokens": 20000,
            "completion_tokens": 0,
            "total_tokens": 20000,
        },
        rule=emb_rule,
    )
    assert est_emb.total_cost == Decimal("0.01")


def test_unknown_not_free_local_compute_and_multicurrency_isolation(tmp_path: Path):
    # Official dynamic rule without custom rate -> PRICING_UNSUPPORTED (never 0)
    res_ds = resolve_price_rule(provider_id="deepseek", vendor_model_id="deepseek-chat", custom_rules=[])
    est_ds = estimate_call_cost(
        {"sent_evidence": "exact_network_sent", "token_usage_source": "provider", "prompt_tokens": 100, "completion_tokens": 50},
        rule=res_ds.rule,
    )
    assert est_ds.status is CostStatus.PRICING_UNSUPPORTED
    assert est_ds.total_cost is None

    # Unknown usage -> USAGE_UNKNOWN (never 0)
    est_u = estimate_call_cost({"sent_evidence": "exact_network_sent", "token_usage_source": "unknown"})
    assert est_u.status is CostStatus.USAGE_UNKNOWN
    assert est_u.total_cost is None

    # Local compute -> NO_EXTERNAL_API_FEE_LOCAL_COMPUTE (explicitly distinguished)
    res_local = resolve_price_rule(provider_id="ollama", vendor_model_id="qwen2.5:7b", custom_rules=[])
    est_local = estimate_call_cost(
        {"sent_evidence": "exact_network_sent", "token_usage_source": "provider", "prompt_tokens": 100, "completion_tokens": 50},
        rule=res_local.rule,
    )
    assert est_local.status is CostStatus.NO_EXTERNAL_API_FEE_LOCAL_COMPUTE
    assert est_local.currency is None

    # Currency isolation: CNY & USD stay separate, unknown tracked honestly
    acc = CurrencyCostAccumulator()
    acc.add(
        CallCostEstimate_cny := estimate_call_cost(
            {"sent_evidence": "exact_network_sent", "token_usage_source": "provider", "prompt_tokens": 1_000_000, "completion_tokens": 0},
            rule=ModelPriceRule(
                rule_id="cny", version_id="1", provider_id="p", vendor_model_id="m",
                input_price=Decimal("2"), output_price=Decimal("4"), currency="CNY",
                pricing_mode=PricingMode.FLAT, source_type=PriceSourceType.USER_CUSTOM,
                evidence_status=PriceEvidenceStatus.USER_CONFIGURED,
            ),
        )
    )
    acc.add(
        estimate_call_cost(
            {"sent_evidence": "exact_network_sent", "token_usage_source": "provider", "prompt_tokens": 1_000_000, "completion_tokens": 0},
            rule=ModelPriceRule(
                rule_id="usd", version_id="1", provider_id="p", vendor_model_id="m2",
                input_price=Decimal("1.5"), output_price=Decimal("3"), currency="USD",
                pricing_mode=PricingMode.FLAT, source_type=PriceSourceType.USER_CUSTOM,
                evidence_status=PriceEvidenceStatus.USER_CONFIGURED,
            ),
        )
    )
    acc.add(est_u)
    acc.add(est_local)
    summary = acc.to_summary()
    assert summary["by_currency"] == {"CNY": "2", "USD": "1.5"}
    assert summary["known_cost_calls"] == 2
    assert summary["unknown_cost_calls"] == 1
    assert summary["local_compute_calls"] == 1
    assert summary["has_incomplete_coverage"] is True
    assert CallCostEstimate_cny.is_known


def test_historical_price_versioning_and_readonly_load(tmp_path: Path):
    user_root = tmp_path / "acct_a"
    # Read-only load on missing path must NOT create files or directories
    assert load_custom_price_rules_readonly(user_root) == []
    assert not user_root.exists()

    t1 = datetime(2026, 12, 1, 0, 0, tzinfo=timezone.utc)
    t2 = datetime(2026, 12, 5, 0, 0, tzinfo=timezone.utc)
    save_custom_price_rule(
        ModelPriceRule(
            rule_id="custom-m1",
            version_id="v1",
            canonical_model_key="dashscope:p1:qwen-plus",
            provider_id="dashscope",
            profile_id="p1",
            vendor_model_id="qwen-plus",
            input_price=Decimal("1.0"),
            output_price=Decimal("2.0"),
            currency="CNY",
            pricing_mode=PricingMode.FLAT,
            effective_from="2026-12-03T00:00:00Z",
        ),
        user_root=user_root,
    )
    save_custom_price_rule(
        ModelPriceRule(
            rule_id="custom-m1",
            version_id="v2",
            canonical_model_key="dashscope:p1:qwen-plus",
            provider_id="dashscope",
            profile_id="p1",
            vendor_model_id="qwen-plus",
            input_price=Decimal("3.0"),
            output_price=Decimal("6.0"),
            currency="CNY",
            pricing_mode=PricingMode.FLAT,
            effective_from="2026-12-06T00:00:00Z",
        ),
        user_root=user_root,
    )
    rules = load_custom_price_rules_readonly(user_root)
    assert len(rules) == 2

    # Call before v1 effective date -> does NOT retroactively apply v1/v2 by default
    res_before = resolve_price_rule(
        canonical_model_key="dashscope:p1:qwen-plus",
        provider_id="dashscope",
        profile_id="p1",
        vendor_model_id="qwen-plus",
        at_timestamp=t1.timestamp(),
        custom_rules=rules,
        allow_reestimate_with_latest=False,
    )
    assert res_before.rule is None
    assert res_before.reason == "historical_price_snapshot_missing"

    # Explicit opt-in re-estimation marks flag
    res_reest = resolve_price_rule(
        canonical_model_key="dashscope:p1:qwen-plus",
        provider_id="dashscope",
        profile_id="p1",
        vendor_model_id="qwen-plus",
        at_timestamp=t1.timestamp(),
        custom_rules=rules,
        allow_reestimate_with_latest=True,
    )
    assert res_reest.rule is not None and res_reest.rule.version_id == "v2"
    assert res_reest.reestimated_with_current_price is True

    # Call at Dec 5 resolves v1 (NOT v2)
    res_mid = resolve_price_rule(
        canonical_model_key="dashscope:p1:qwen-plus",
        provider_id="dashscope",
        profile_id="p1",
        vendor_model_id="qwen-plus",
        at_timestamp=t2.timestamp(),
        custom_rules=rules,
    )
    assert res_mid.rule is not None and res_mid.rule.version_id == "v1"
    assert res_mid.rule.input_price == Decimal("1.0")
    cat = list_pricing_catalog(user_root=user_root)
    assert len(cat["official_rules"]) >= 8
    assert len(cat["custom_rules"]) == 2
