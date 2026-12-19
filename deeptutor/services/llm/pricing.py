"""Model pricing provenance registry & versioned per-account price store (Task 02.7.5).

Design invariants:
- Never fabricate unverified vendor pricing: unknown or unverified dynamic
  schedules stay ``None`` / ``unverified_dynamic`` / ``UNKNOWN``.
- Monetary amounts use ``decimal.Decimal`` (never IEEE-754 float accumulation).
- Official pricing and user custom pricing stay strictly separated.
- Historical price updates append timestamped versions instead of rewriting
  historical cost facts retroactively.
- Read-only queries never create files or mutate account directories.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from enum import Enum
import json
import os
from pathlib import Path
import time
from typing import Any
import uuid


class PriceSourceType(str, Enum):
    OFFICIAL_DOC = "official_doc"
    USER_CUSTOM = "user_custom"
    CATALOG_METADATA = "catalog_metadata"
    LOCAL_COMPUTE = "local_compute"
    UNKNOWN = "unknown"


class PriceEvidenceStatus(str, Enum):
    VERIFIED_OFFICIAL = "verified_official"
    USER_CONFIGURED = "user_configured"
    UNVERIFIED_DYNAMIC = "unverified_dynamic"
    LOCAL_NO_API_FEE = "local_no_api_fee"
    UNKNOWN = "unknown"


class PricingMode(str, Enum):
    FLAT = "flat"
    TIERED_BY_INPUT_TOKENS = "tiered_by_input_tokens"
    UNSUPPORTED_DYNAMIC_RULE = "unsupported_dynamic_rule"
    LOCAL_NO_API_FEE = "local_no_api_fee"
    UNKNOWN = "unknown"


def to_decimal_or_none(value: Any) -> Decimal | None:
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, Decimal):
        return value if value.is_finite() and value >= Decimal("0") else None
    text = str(value).strip()
    if not text:
        return None
    try:
        dec = Decimal(text)
    except (InvalidOperation, ValueError):
        return None
    if not dec.is_finite() or dec < Decimal("0"):
        return None
    return dec


def _dec_str(value: Decimal | None) -> str | None:
    if value is None:
        return None
    normalized = value.normalize()
    s = format(normalized, "f")
    if "." in s:
        s = s.rstrip("0").rstrip(".")
    return s or "0"


def parse_iso_timestamp(value: str | None) -> float:
    if not value:
        return 0.0
    text = str(value).strip()
    if not text:
        return 0.0
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    dt = datetime.fromisoformat(text)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.timestamp()


def utc_iso(ts: float | None = None) -> str:
    dt = datetime.fromtimestamp(time.time() if ts is None else ts, tz=timezone.utc)
    return dt.replace(microsecond=0).isoformat().replace("+00:00", "Z")


@dataclass(frozen=True, slots=True)
class PriceTier:
    """Tiered rate matched by single-call input token count."""

    min_input_tokens: int = 0
    max_input_tokens: int | None = None
    input_price: Decimal | None = None
    output_price: Decimal | None = None
    cache_read_price: Decimal | None = None
    cache_write_price: Decimal | None = None
    reasoning_price: Decimal | None = None

    def matches(self, input_tokens: int) -> bool:
        if input_tokens < self.min_input_tokens:
            return False
        if self.max_input_tokens is not None and input_tokens > self.max_input_tokens:
            return False
        return True

    def to_dict(self) -> dict[str, Any]:
        return {
            "min_input_tokens": self.min_input_tokens,
            "max_input_tokens": self.max_input_tokens,
            "input_price": _dec_str(self.input_price),
            "output_price": _dec_str(self.output_price),
            "cache_read_price": _dec_str(self.cache_read_price),
            "cache_write_price": _dec_str(self.cache_write_price),
            "reasoning_price": _dec_str(self.reasoning_price),
        }

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> "PriceTier":
        return cls(
            min_input_tokens=max(0, int(raw.get("min_input_tokens") or 0)),
            max_input_tokens=(
                int(raw["max_input_tokens"])
                if raw.get("max_input_tokens") is not None
                else None
            ),
            input_price=to_decimal_or_none(raw.get("input_price")),
            output_price=to_decimal_or_none(raw.get("output_price")),
            cache_read_price=to_decimal_or_none(raw.get("cache_read_price")),
            cache_write_price=to_decimal_or_none(raw.get("cache_write_price")),
            reasoning_price=to_decimal_or_none(raw.get("reasoning_price")),
        )


@dataclass(frozen=True, slots=True)
class ModelPriceRule:
    """Versioned pricing specification with explicit provenance and scope."""

    rule_id: str
    version_id: str
    canonical_model_key: str = ""
    vendor_model_id: str = ""
    provider_id: str = ""
    profile_id: str = ""
    service_type: str = "llm"
    input_price: Decimal | None = None
    output_price: Decimal | None = None
    cache_read_price: Decimal | None = None
    cache_write_price: Decimal | None = None
    reasoning_price: Decimal | None = None
    reasoning_pricing_rule: str = "included_in_output"
    price_unit: str = "per_1m_tokens"
    currency: str | None = None
    pricing_mode: PricingMode = PricingMode.UNKNOWN
    tiers: tuple[PriceTier, ...] = ()
    effective_from: str = "1970-01-01T00:00:00Z"
    checked_at: str = "2026-12-09"
    source_type: PriceSourceType = PriceSourceType.UNKNOWN
    source_ref: str = ""
    evidence_status: PriceEvidenceStatus = PriceEvidenceStatus.UNKNOWN
    notes: str = ""

    @property
    def is_user_override(self) -> bool:
        return self.source_type is PriceSourceType.USER_CUSTOM

    @property
    def effective_timestamp(self) -> float:
        return parse_iso_timestamp(self.effective_from)

    def to_dict(self) -> dict[str, Any]:
        return {
            "rule_id": self.rule_id,
            "version_id": self.version_id,
            "canonical_model_key": self.canonical_model_key,
            "vendor_model_id": self.vendor_model_id,
            "provider_id": self.provider_id,
            "profile_id": self.profile_id,
            "service_type": self.service_type,
            "input_price": _dec_str(self.input_price),
            "output_price": _dec_str(self.output_price),
            "cache_read_price": _dec_str(self.cache_read_price),
            "cache_write_price": _dec_str(self.cache_write_price),
            "reasoning_price": _dec_str(self.reasoning_price),
            "reasoning_pricing_rule": self.reasoning_pricing_rule,
            "price_unit": self.price_unit,
            "currency": self.currency,
            "pricing_mode": self.pricing_mode.value,
            "tiers": [t.to_dict() for t in self.tiers],
            "effective_from": self.effective_from,
            "checked_at": self.checked_at,
            "source_type": self.source_type.value,
            "source_ref": self.source_ref,
            "evidence_status": self.evidence_status.value,
            "is_user_override": self.is_user_override,
            "notes": self.notes,
        }

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> "ModelPriceRule":
        tiers_raw = raw.get("tiers") or ()
        tiers = tuple(PriceTier.from_dict(t) for t in tiers_raw if isinstance(t, dict))
        raw_mode = str(raw.get("pricing_mode") or "flat").strip().lower()
        try:
            mode = PricingMode(raw_mode)
        except ValueError:
            mode = PricingMode.UNKNOWN
        raw_src = str(raw.get("source_type") or PriceSourceType.USER_CUSTOM.value).strip().lower()
        try:
            src_type = PriceSourceType(raw_src)
        except ValueError:
            src_type = PriceSourceType.UNKNOWN
        raw_ev = str(raw.get("evidence_status") or PriceEvidenceStatus.USER_CONFIGURED.value).strip().lower()
        try:
            ev_status = PriceEvidenceStatus(raw_ev)
        except ValueError:
            ev_status = PriceEvidenceStatus.UNKNOWN
        currency = str(raw.get("currency") or "").strip().upper() or None
        return cls(
            rule_id=str(raw.get("rule_id") or f"rule_{uuid.uuid4().hex[:12]}"),
            version_id=str(raw.get("version_id") or f"v_{uuid.uuid4().hex[:10]}"),
            canonical_model_key=str(raw.get("canonical_model_key") or "").strip(),
            vendor_model_id=str(raw.get("vendor_model_id") or "").strip(),
            provider_id=str(raw.get("provider_id") or "").strip().lower(),
            profile_id=str(raw.get("profile_id") or "").strip(),
            service_type=str(raw.get("service_type") or "llm").strip().lower(),
            input_price=to_decimal_or_none(raw.get("input_price")),
            output_price=to_decimal_or_none(raw.get("output_price")),
            cache_read_price=to_decimal_or_none(raw.get("cache_read_price")),
            cache_write_price=to_decimal_or_none(raw.get("cache_write_price")),
            reasoning_price=to_decimal_or_none(raw.get("reasoning_price")),
            reasoning_pricing_rule=str(raw.get("reasoning_pricing_rule") or "included_in_output").strip(),
            price_unit=str(raw.get("price_unit") or "per_1m_tokens").strip().lower(),
            currency=currency,
            pricing_mode=mode,
            tiers=tiers,
            effective_from=str(raw.get("effective_from") or utc_iso()),
            checked_at=str(raw.get("checked_at") or "2026-12-09"),
            source_type=src_type,
            source_ref=str(raw.get("source_ref") or ""),
            evidence_status=ev_status,
            notes=str(raw.get("notes") or ""),
        )


# Official provenance catalog for P0 providers (DashScope, DeepSeek, Ollama/local).
# Dynamic schedules (Peak/Off-Peak/Holiday UTC+8, multi-region tiered billing, etc.)
# stay explicitly UNVERIFIED_DYNAMIC / None so the system never fabricates fixed prices.
OFFICIAL_BUILTIN_PRICE_CATALOG: tuple[ModelPriceRule, ...] = (
    ModelPriceRule(
        rule_id="official:dashscope:qwen-plus",
        version_id="2026-12-09",
        canonical_model_key="",
        vendor_model_id="qwen-plus",
        provider_id="dashscope",
        service_type="llm",
        currency="CNY",
        price_unit="per_1m_tokens",
        pricing_mode=PricingMode.UNSUPPORTED_DYNAMIC_RULE,
        checked_at="2026-12-09",
        source_type=PriceSourceType.OFFICIAL_DOC,
        source_ref="https://help.aliyun.com/zh/model-studio/models",
        evidence_status=PriceEvidenceStatus.UNVERIFIED_DYNAMIC,
        notes="阿里云百炼 qwen-plus 按输入上下文长度与地域/快照阶梯计价；离线未绑定具体控制台阶梯合同，请以用户自定义价格明确配置当前单价。",
    ),
    ModelPriceRule(
        rule_id="official:dashscope:qwen-max",
        version_id="2026-12-09",
        canonical_model_key="",
        vendor_model_id="qwen-max",
        provider_id="dashscope",
        service_type="llm",
        currency="CNY",
        price_unit="per_1m_tokens",
        pricing_mode=PricingMode.UNSUPPORTED_DYNAMIC_RULE,
        checked_at="2026-12-09",
        source_type=PriceSourceType.OFFICIAL_DOC,
        source_ref="https://help.aliyun.com/zh/model-studio/models",
        evidence_status=PriceEvidenceStatus.UNVERIFIED_DYNAMIC,
        notes="阿里云百炼 qwen-max 采用输入长度阶梯与地域定价，需显式配置自定义单价或合同快照。",
    ),
    ModelPriceRule(
        rule_id="official:dashscope:qwen-turbo",
        version_id="2026-12-09",
        canonical_model_key="",
        vendor_model_id="qwen-turbo",
        provider_id="dashscope",
        service_type="llm",
        currency="CNY",
        price_unit="per_1m_tokens",
        pricing_mode=PricingMode.UNSUPPORTED_DYNAMIC_RULE,
        checked_at="2026-12-09",
        source_type=PriceSourceType.OFFICIAL_DOC,
        source_ref="https://help.aliyun.com/zh/model-studio/models",
        evidence_status=PriceEvidenceStatus.UNVERIFIED_DYNAMIC,
        notes="阿里云百炼 qwen-turbo 存在批次与地域调价及资源包抵扣规则，默认保留未核验态，支持用户自定义价格覆盖。",
    ),
    ModelPriceRule(
        rule_id="official:dashscope:qwen3.5-plus",
        version_id="2026-12-09",
        canonical_model_key="",
        vendor_model_id="qwen3.5-plus",
        provider_id="dashscope",
        service_type="llm",
        currency="CNY",
        price_unit="per_1m_tokens",
        pricing_mode=PricingMode.UNSUPPORTED_DYNAMIC_RULE,
        checked_at="2026-12-09",
        source_type=PriceSourceType.OFFICIAL_DOC,
        source_ref="https://help.aliyun.com/zh/model-studio/models",
        evidence_status=PriceEvidenceStatus.UNVERIFIED_DYNAMIC,
        notes="阿里云百炼 qwen3.5-plus 混合思考模式存在上下文分段定价，支持用户自定义单价规则。",
    ),
    ModelPriceRule(
        rule_id="official:dashscope:text-embedding-v3",
        version_id="2026-12-09",
        canonical_model_key="",
        vendor_model_id="text-embedding-v3",
        provider_id="dashscope",
        service_type="embedding",
        currency="CNY",
        price_unit="per_1m_tokens",
        pricing_mode=PricingMode.UNSUPPORTED_DYNAMIC_RULE,
        checked_at="2026-12-09",
        source_type=PriceSourceType.OFFICIAL_DOC,
        source_ref="https://help.aliyun.com/zh/model-studio/developer-reference/text-embedding-synchronous-api",
        evidence_status=PriceEvidenceStatus.UNVERIFIED_DYNAMIC,
        notes="DashScope text-embedding-v3 仅按输入 Token 计费，地域与免费额度因账户而异；未编造固定价，支持用户配置。",
    ),
    ModelPriceRule(
        rule_id="official:dashscope:text-embedding-v4",
        version_id="2026-12-09",
        canonical_model_key="",
        vendor_model_id="text-embedding-v4",
        provider_id="dashscope",
        service_type="embedding",
        currency="CNY",
        price_unit="per_1m_tokens",
        pricing_mode=PricingMode.UNSUPPORTED_DYNAMIC_RULE,
        checked_at="2026-12-09",
        source_type=PriceSourceType.OFFICIAL_DOC,
        source_ref="https://help.aliyun.com/zh/model-studio/developer-reference/text-embedding-synchronous-api",
        evidence_status=PriceEvidenceStatus.UNVERIFIED_DYNAMIC,
        notes="DashScope text-embedding-v4 仅按输入 Token 计费，支持用户自定义价格覆盖。",
    ),
    ModelPriceRule(
        rule_id="official:deepseek:deepseek-chat",
        version_id="2026-12-09",
        canonical_model_key="",
        vendor_model_id="deepseek-chat",
        provider_id="deepseek",
        service_type="llm",
        currency="CNY",
        price_unit="per_1m_tokens",
        pricing_mode=PricingMode.UNSUPPORTED_DYNAMIC_RULE,
        reasoning_pricing_rule="included_in_output",
        checked_at="2026-12-09",
        source_type=PriceSourceType.OFFICIAL_DOC,
        source_ref="https://api-docs.deepseek.com/quick_start/pricing",
        evidence_status=PriceEvidenceStatus.UNVERIFIED_DYNAMIC,
        notes="DeepSeek 官方按北京时间高峰/非高峰时段（含法定节假日免高峰）及缓存命中/未命中差异计费；离线未绑定真实法定节假日表与时点账单，默认不猜价，可配置用户自定义费率。",
    ),
    ModelPriceRule(
        rule_id="official:deepseek:deepseek-reasoner",
        version_id="2026-12-09",
        canonical_model_key="",
        vendor_model_id="deepseek-reasoner",
        provider_id="deepseek",
        service_type="llm",
        currency="CNY",
        price_unit="per_1m_tokens",
        pricing_mode=PricingMode.UNSUPPORTED_DYNAMIC_RULE,
        reasoning_pricing_rule="included_in_output",
        checked_at="2026-12-09",
        source_type=PriceSourceType.OFFICIAL_DOC,
        source_ref="https://api-docs.deepseek.com/quick_start/pricing",
        evidence_status=PriceEvidenceStatus.UNVERIFIED_DYNAMIC,
        notes="DeepSeek 推理模型区分高峰/非高峰及缓存命中单价，推理 Token 已包含在输出计费中；请按需配置自定义费率。",
    ),
    ModelPriceRule(
        rule_id="local:ollama:local-compute",
        version_id="2026-12-09",
        canonical_model_key="",
        vendor_model_id="*",
        provider_id="ollama",
        service_type="llm",
        input_price=Decimal("0"),
        output_price=Decimal("0"),
        cache_read_price=Decimal("0"),
        cache_write_price=Decimal("0"),
        currency=None,
        price_unit="per_1m_tokens",
        pricing_mode=PricingMode.LOCAL_NO_API_FEE,
        checked_at="2026-12-09",
        source_type=PriceSourceType.LOCAL_COMPUTE,
        source_ref="local://compute",
        evidence_status=PriceEvidenceStatus.LOCAL_NO_API_FEE,
        notes="本地模型无外部商业 API 费用，但仍消耗本地 GPU/CPU、内存与电力算力成本，不应误解为零硬件成本。",
    ),
)


def pricing_file_path(user_root: Path | None = None) -> Path:
    if user_root is not None:
        return user_root / "model_pricing.json"
    from deeptutor.multi_user.paths import get_owner_path_service

    return get_owner_path_service().get_user_root() / "model_pricing.json"


def load_custom_price_rules_readonly(user_root: Path | None = None) -> list[ModelPriceRule]:
    """Read versioned custom price rules without creating directories or files."""
    path = pricing_file_path(user_root)
    if not path.exists():
        return []
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError, ValueError):
        return []
    items = raw.get("rules") if isinstance(raw, dict) else (raw if isinstance(raw, list) else [])
    out: list[ModelPriceRule] = []
    for item in items:
        if isinstance(item, dict):
            out.append(ModelPriceRule.from_dict(item))
    return out


def save_custom_price_rule(
    rule: ModelPriceRule,
    *,
    user_root: Path | None = None,
) -> ModelPriceRule:
    """Append a new immutable versioned custom price rule for the current account.

    Historical rules are NEVER overwritten; setting ``effective_from`` later than
    old calls keeps historical estimates unaffected unless explicit re-estimation is requested.
    """
    from deeptutor.utils.secret_files import ensure_private_directory, ensure_private_file

    path = pricing_file_path(user_root)
    ensure_private_directory(path.parent)
    existing = load_custom_price_rules_readonly(user_root)
    normalized = ModelPriceRule(
        rule_id=rule.rule_id or f"custom_{uuid.uuid4().hex[:12]}",
        version_id=rule.version_id or f"v_{int(time.time())}_{uuid.uuid4().hex[:6]}",
        canonical_model_key=rule.canonical_model_key,
        vendor_model_id=rule.vendor_model_id,
        provider_id=rule.provider_id.lower().strip(),
        profile_id=rule.profile_id.strip(),
        service_type=(rule.service_type or "llm").lower().strip(),
        input_price=rule.input_price,
        output_price=rule.output_price,
        cache_read_price=rule.cache_read_price,
        cache_write_price=rule.cache_write_price,
        reasoning_price=rule.reasoning_price,
        reasoning_pricing_rule=rule.reasoning_pricing_rule or "included_in_output",
        price_unit=rule.price_unit or "per_1m_tokens",
        currency=(rule.currency or "").strip().upper() or None,
        pricing_mode=rule.pricing_mode if rule.pricing_mode != PricingMode.UNKNOWN else PricingMode.FLAT,
        tiers=rule.tiers,
        effective_from=rule.effective_from or utc_iso(),
        checked_at=rule.checked_at or utc_iso()[:10],
        source_type=PriceSourceType.USER_CUSTOM,
        source_ref=rule.source_ref or "user_configured",
        evidence_status=PriceEvidenceStatus.USER_CONFIGURED,
        notes=rule.notes,
    )
    updated = [r.to_dict() for r in existing]
    updated.append(normalized.to_dict())
    payload = {"version": 1, "rules": updated}
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, path)
    ensure_private_file(path)
    return normalized


def _rule_specificity(
    rule: ModelPriceRule,
    *,
    canonical_model_key: str,
    provider_id: str,
    profile_id: str,
    vendor_model_id: str,
    service_type: str,
) -> int:
    """Return >0 match rank or 0 when rule does not match this target."""
    if rule.service_type and service_type and rule.service_type != service_type:
        return 0
    if rule.canonical_model_key:
        if canonical_model_key and rule.canonical_model_key == canonical_model_key:
            return 4
        return 0
    if rule.provider_id and rule.provider_id != provider_id.lower().strip():
        return 0
    if rule.profile_id:
        if rule.profile_id != profile_id:
            return 0
    if rule.vendor_model_id == "*":
        return 2 if rule.provider_id else 1
    if not rule.vendor_model_id or rule.vendor_model_id != vendor_model_id:
        return 0
    if rule.profile_id:
        return 3
    return 2 if rule.provider_id else 1


@dataclass(frozen=True, slots=True)
class PriceResolution:
    rule: ModelPriceRule | None
    reestimated_with_current_price: bool = False
    reason: str = ""


def resolve_price_rule(
    *,
    canonical_model_key: str = "",
    provider_id: str = "",
    profile_id: str = "",
    vendor_model_id: str = "",
    service_type: str = "llm",
    at_timestamp: float | None = None,
    custom_rules: list[ModelPriceRule] | tuple[ModelPriceRule, ...] | None = None,
    catalog_rules: list[ModelPriceRule] | tuple[ModelPriceRule, ...] | None = None,
    allow_reestimate_with_latest: bool = False,
) -> PriceResolution:
    """Resolve authoritative price rule at ``at_timestamp`` with provenance priority."""
    eff_ts = time.time() if at_timestamp is None else float(at_timestamp)
    p_norm = (provider_id or "").strip().lower()
    m_norm = (vendor_model_id or "").strip()
    prof_norm = (profile_id or "").strip()
    st_norm = (service_type or "llm").strip().lower()
    ck_norm = (canonical_model_key or "").strip()

    user_list = list(custom_rules) if custom_rules is not None else []
    user_matches: list[tuple[int, float, int, ModelPriceRule]] = []
    future_user_matches: list[tuple[int, float, int, ModelPriceRule]] = []
    for idx, rule in enumerate(user_list):
        rank = _rule_specificity(
            rule,
            canonical_model_key=ck_norm,
            provider_id=p_norm,
            profile_id=prof_norm,
            vendor_model_id=m_norm,
            service_type=st_norm,
        )
        if rank <= 0:
            continue
        rule_ts = rule.effective_timestamp
        if rule_ts <= eff_ts + 1e-6:
            user_matches.append((rank, rule_ts, idx, rule))
        else:
            future_user_matches.append((rank, rule_ts, idx, rule))

    if user_matches:
        user_matches.sort(key=lambda item: (item[0], item[1], item[2]))
        return PriceResolution(rule=user_matches[-1][3], reason="user_custom_active")

    if catalog_rules:
        cat_matches = []
        for idx, rule in enumerate(catalog_rules):
            rank = _rule_specificity(
                rule,
                canonical_model_key=ck_norm,
                provider_id=p_norm,
                profile_id=prof_norm,
                vendor_model_id=m_norm,
                service_type=st_norm,
            )
            if rank > 0 and rule.effective_timestamp <= eff_ts + 1e-6:
                cat_matches.append((rank, rule.effective_timestamp, idx, rule))
        if cat_matches:
            cat_matches.sort(key=lambda item: (item[0], item[1], item[2]))
            return PriceResolution(rule=cat_matches[-1][3], reason="catalog_metadata")

    official_matches = []
    for idx, rule in enumerate(OFFICIAL_BUILTIN_PRICE_CATALOG):
        rank = _rule_specificity(
            rule,
            canonical_model_key=ck_norm,
            provider_id=p_norm,
            profile_id=prof_norm,
            vendor_model_id=m_norm,
            service_type=st_norm,
        )
        if rank > 0:
            official_matches.append((rank, idx, rule))
    if official_matches and not future_user_matches:
        official_matches.sort(key=lambda item: (item[0], item[1]))
        return PriceResolution(rule=official_matches[-1][2], reason="builtin_official_or_local")

    if future_user_matches:
        if allow_reestimate_with_latest:
            future_user_matches.sort(key=lambda item: (item[0], item[1], item[2]))
            return PriceResolution(
                rule=future_user_matches[-1][3],
                reestimated_with_current_price=True,
                reason="reestimated_with_newer_custom_price",
            )
        return PriceResolution(
            rule=None,
            reestimated_with_current_price=False,
            reason="historical_price_snapshot_missing",
        )

    if official_matches:
        official_matches.sort(key=lambda item: (item[0], item[1]))
        return PriceResolution(rule=official_matches[-1][2], reason="builtin_official_or_local")

    return PriceResolution(rule=None, reason="price_unknown")


def list_pricing_catalog(
    *,
    user_root: Path | None = None,
) -> dict[str, Any]:
    """Return separated official/local rules and user custom rules (read-only)."""
    custom = load_custom_price_rules_readonly(user_root)
    return {
        "official_rules": [r.to_dict() for r in OFFICIAL_BUILTIN_PRICE_CATALOG],
        "custom_rules": [r.to_dict() for r in custom],
        "notes": {
            "estimated_only": "所有费用均为基于配置单价与统计用量计算的“预计费用”，不代表供应商实际账单或实时扣费。",
            "unknown_not_free": "未核验或动态阶梯价格保持 UNKNOWN / PRICING_UNSUPPORTED，绝不按 0 元处理。",
            "local_compute_note": "本地模型（如 Ollama）无外部商业 API 费用，但仍产生本地硬件与电力算力成本。",
        },
    }
