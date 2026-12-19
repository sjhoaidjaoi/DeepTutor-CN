"""Unified model identity and domestic CN provider metadata layer.

Builds strictly on top of DeepTutor's existing ``provider_registry``,
``model_catalog``, and ``request_budget`` modules without introducing a
conflicting second model catalog database.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
import re
from typing import Any
from urllib.parse import urlsplit

from deeptutor.services.config.model_catalog import get_model_catalog_service
from deeptutor.services.keypool import primary_api_key
from deeptutor.services.provider_registry import (
    ProviderSpec,
    canonical_provider_name,
    effective_backend,
    find_by_name,
    normalize_api_format,
    wire_api_from_api_format,
)

from .request_budget import ModelBudgetPrecision

_CHECKED_DATE = "2026-12-08"


class ModelOrigin(str, Enum):
    OFFICIAL_REGISTERED = "official_registered"
    UPSTREAM_BUILTIN = "upstream_builtin"
    DISCOVERED = "discovered"
    USER_CUSTOM = "user_custom"


class ModelStatus(str, Enum):
    ACTIVE = "active"
    DEPRECATED = "deprecated"
    UNAVAILABLE = "unavailable"
    UNKNOWN = "unknown"


@dataclass(frozen=True)
class DomesticProviderMeta:
    """Authoritative integration metadata for mainland China & custom providers."""

    provider_id: str
    display_name: str
    chinese_name: str
    tier: str  # "P0" | "P1" | "candidate" | "legacy"
    domestic_cn: bool
    upstream_supported: bool
    protocol: str
    supported_api_formats: tuple[str, ...]
    auth_method: str
    default_api_base: str
    alternate_api_bases: tuple[str, ...]
    official_model_ids: tuple[str, ...]
    special_params: tuple[str, ...]
    region_and_deployment_notes: str
    known_limitations: tuple[str, ...]
    official_doc_url: str
    doc_checked_at: str
    verification_scope: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "provider_id": self.provider_id,
            "display_name": self.display_name,
            "chinese_name": self.chinese_name,
            "tier": self.tier,
            "domestic_cn": self.domestic_cn,
            "upstream_supported": self.upstream_supported,
            "protocol": self.protocol,
            "supported_api_formats": list(self.supported_api_formats),
            "auth_method": self.auth_method,
            "default_api_base": self.default_api_base,
            "alternate_api_bases": list(self.alternate_api_bases),
            "official_model_ids": list(self.official_model_ids),
            "special_params": list(self.special_params),
            "region_and_deployment_notes": self.region_and_deployment_notes,
            "known_limitations": list(self.known_limitations),
            "official_doc_url": self.official_doc_url,
            "doc_checked_at": self.doc_checked_at,
            "verification_scope": self.verification_scope,
            "budget_precision": provider_budget_precision(self.provider_id),
        }


DOMESTIC_PROVIDER_PROFILES: dict[str, DomesticProviderMeta] = {
    "dashscope": DomesticProviderMeta(
        provider_id="dashscope",
        display_name="Aliyun Bailian / DashScope",
        chinese_name="阿里云百炼 / 通义千问",
        tier="P0",
        domestic_cn=True,
        upstream_supported=True,
        protocol="openai_chat + dashscope_native_embedding_v2",
        supported_api_formats=("openai_chat",),
        auth_method="Bearer token (DASHSCOPE_API_KEY)",
        default_api_base="https://dashscope.aliyuncs.com/compatible-mode/v1",
        alternate_api_bases=(
            "https://dashscope-intl.aliyuncs.com/compatible-mode/v1",
            "https://dashscope.aliyuncs.com/api/v1/services/embeddings/text-embedding/text-embedding",
            "https://coding.dashscope.aliyuncs.com/v1",
        ),
        official_model_ids=(
            "qwen-plus",
            "qwen-max",
            "qwen-turbo",
            "qwen-vl-max",
            "qwen3.5-plus",
            "text-embedding-v3",
            "text-embedding-v4",
        ),
        special_params=("enable_thinking", "thinking_budget", "dimension"),
        region_and_deployment_notes=(
            "Mainland China uses dashscope.aliyuncs.com (or workspace MAAS domain); "
            "international accounts use dashscope-intl.aliyuncs.com; Coding Plan uses coding.dashscope.aliyuncs.com."
        ),
        known_limitations=(
            "Native text-embedding-v3 defaults/configured to 1024 dimensions in current user setup.",
            "Legacy dashscope Python SDK fallback is invocation_only and rejected under strict exact_network budget; HTTPX v2 embedding and OpenAI-compatible HTTPX paths provide exact_network precision.",
            "Non-official/custom relays on compatible-mode may not support native /api/v1/models pagination.",
        ),
        official_doc_url=(
            "https://help.aliyun.com/zh/model-studio/developer-reference/"
            "compatibility-of-openai-with-dashscope"
        ),
        doc_checked_at=_CHECKED_DATE,
        verification_scope="official_docs + local_http_protocol_simulation (no live paid calls)",
    ),
    "deepseek": DomesticProviderMeta(
        provider_id="deepseek",
        display_name="DeepSeek",
        chinese_name="深度求索 DeepSeek",
        tier="P0",
        domestic_cn=True,
        upstream_supported=True,
        protocol="openai_chat",
        supported_api_formats=("openai_chat",),
        auth_method="Bearer token (DEEPSEEK_API_KEY)",
        default_api_base="https://api.deepseek.com",
        alternate_api_bases=("https://api.deepseek.com/v1",),
        official_model_ids=("deepseek-chat", "deepseek-reasoner"),
        special_params=("thinking", "reasoning_content"),
        region_and_deployment_notes=(
            "Official API hosted at api.deepseek.com; compatible with standard OpenAI Chat Completions and /v1 prefix."
        ),
        known_limitations=(
            "When tools are enabled with thinking mode, historical assistant turns MUST return reasoning_content (including empty string if absent) to avoid HTTP 400.",
            "Forced named function tool_choice is rejected by thinking mode; runtime adapter softens to 'required'.",
            "Strict json_schema response_format is disabled by upstream capability defaults.",
        ),
        official_doc_url="https://api-docs.deepseek.com/guides/reasoning_model",
        doc_checked_at=_CHECKED_DATE,
        verification_scope="official_docs + local_http_protocol_simulation (no live paid calls)",
    ),
    "custom": DomesticProviderMeta(
        provider_id="custom",
        display_name="Custom OpenAI-Compatible / Relay",
        chinese_name="自定义 OpenAI 兼容端点 / 中转站",
        tier="P0",
        domestic_cn=True,
        upstream_supported=True,
        protocol="selectable (openai_chat | openai_responses | anthropic | auto)",
        supported_api_formats=("auto", "openai_chat", "openai_responses", "anthropic"),
        auth_method="Bearer token or x-api-key (when api_format=anthropic) + optional extra_headers",
        default_api_base="",
        alternate_api_bases=(),
        official_model_ids=(),
        special_params=("api_format", "wire_api", "extra_headers"),
        region_and_deployment_notes=(
            "Supports self-hosted vLLM/Ollama gateways, university clusters, and third-party OpenAI-compatible relays; vendor model IDs may differ from display names."
        ),
        known_limitations=(
            "Model capabilities and resource limits default to UNKNOWN unless declared by the endpoint or overridden by the user.",
            "Setting api_format='anthropic' uses AsyncAnthropic SDK (invocation_only budget precision), which is rejected under strict exact_network budget.",
        ),
        official_doc_url="internal://deeptutor/provider_registry#custom",
        doc_checked_at=_CHECKED_DATE,
        verification_scope="upstream_spec + local_http_protocol_simulation",
    ),
    "zhipu": DomesticProviderMeta(
        provider_id="zhipu",
        display_name="Zhipu AI (GLM)",
        chinese_name="智谱清言 BigModel GLM",
        tier="P1",
        domestic_cn=True,
        upstream_supported=True,
        protocol="openai_chat",
        supported_api_formats=("openai_chat",),
        auth_method="Bearer token (ZHIPU_API_KEY)",
        default_api_base="https://open.bigmodel.cn/api/paas/v4",
        alternate_api_bases=("https://open.bigmodel.cn/api/coding/paas/v4",),
        official_model_ids=("glm-4.5", "glm-4.6", "glm-4.6v", "glm-5", "glm-5v-turbo"),
        special_params=("thinking", "clear_thinking", "reasoning_effort", "reasoning_content"),
        region_and_deployment_notes=(
            "Mainland China endpoint open.bigmodel.cn/api/paas/v4; Coding endpoint uses /api/coding/paas/v4."
        ),
        known_limitations=(
            "Mandatory-thinking flagship GLM variants reject thinking={'type':'disabled'}.",
            "Interleaved tool calling expects historical reasoning_content on assistant turns.",
        ),
        official_doc_url="https://docs.bigmodel.cn/",
        doc_checked_at=_CHECKED_DATE,
        verification_scope="official_docs + upstream_registry_and_param_tests (no live paid calls)",
    ),
    "moonshot": DomesticProviderMeta(
        provider_id="moonshot",
        display_name="Moonshot AI (Kimi)",
        chinese_name="月之暗面 Kimi",
        tier="P1",
        domestic_cn=True,
        upstream_supported=True,
        protocol="openai_chat",
        supported_api_formats=("openai_chat",),
        auth_method="Bearer token (MOONSHOT_API_KEY)",
        default_api_base="https://api.moonshot.cn/v1",
        alternate_api_bases=("https://api.moonshot.ai/v1", "https://api.kimi.com/coding/v1"),
        official_model_ids=(
            "moonshot-v1-8k",
            "moonshot-v1-32k",
            "moonshot-v1-128k",
            "kimi-k2",
            "kimi-thinking-preview",
            "kimi-k3",
        ),
        special_params=("thinking", "temperature_override", "reasoning_content"),
        region_and_deployment_notes=(
            "Mainland China uses api.moonshot.cn/v1; international uses api.moonshot.ai/v1."
        ),
        known_limitations=(
            "Certain Kimi K2/K2.5 variants enforce fixed temperature rules or reject arbitrary temperature values.",
            "Vision-capable Kimi models require inline base64 data URLs rather than remote image URLs.",
        ),
        official_doc_url="https://platform.moonshot.cn/docs/",
        doc_checked_at=_CHECKED_DATE,
        verification_scope="official_docs + upstream_registry_and_param_tests (no live paid calls)",
    ),
    "volcengine": DomesticProviderMeta(
        provider_id="volcengine",
        display_name="VolcEngine Ark (Doubao)",
        chinese_name="火山方舟 / 豆包",
        tier="P1",
        domestic_cn=True,
        upstream_supported=True,
        protocol="openai_chat",
        supported_api_formats=("openai_chat",),
        auth_method="Bearer token (ARK_API_KEY)",
        default_api_base="https://ark.cn-beijing.volces.com/api/v3",
        alternate_api_bases=("https://ark.cn-beijing.volces.com/api/coding/v3",),
        official_model_ids=("doubao-pro-32k", "doubao-seed-1-6"),
        special_params=("thinking", "reasoning_content", "endpoint_id"),
        region_and_deployment_notes=(
            "Model field accepts either preset model IDs or user-created inference endpoint IDs (ep-...)."
        ),
        known_limitations=(
            "Using custom ep-* endpoint IDs obscures intrinsic model capabilities; user declaration or profile override is recommended.",
            "Vision requests require base64 inline bytes rather than un-resolved external image URLs.",
        ),
        official_doc_url="https://www.volcengine.com/docs/82379",
        doc_checked_at=_CHECKED_DATE,
        verification_scope="official_docs + upstream_registry_and_param_tests (no live paid calls)",
    ),
    "minimax": DomesticProviderMeta(
        provider_id="minimax",
        display_name="MiniMax",
        chinese_name="稀宇科技 MiniMax",
        tier="P1",
        domestic_cn=True,
        upstream_supported=True,
        protocol="openai_chat (optional anthropic endpoint)",
        supported_api_formats=("openai_chat", "anthropic"),
        auth_method="Bearer token (MINIMAX_API_KEY)",
        default_api_base="https://api.minimax.io/v1",
        alternate_api_bases=(
            "https://api.minimaxi.com/v1",
            "https://api.minimax.io/anthropic",
            "https://api.minimaxi.com/anthropic",
        ),
        official_model_ids=("MiniMax-M2.7", "MiniMax-M3", "MiniMax-M3.1-Flash"),
        special_params=("reasoning_split", "reasoning_content"),
        region_and_deployment_notes=(
            "Global endpoint uses api.minimax.io/v1; mainland China domestic accounts use api.minimaxi.com/v1."
        ),
        known_limitations=(
            "response_format is disabled in upstream MiniMax capability overrides.",
            "Switching api_format='anthropic' shifts endpoint to /anthropic with invocation_only budget precision.",
        ),
        official_doc_url="https://platform.minimax.io/docs/api-reference/text-openai-api",
        doc_checked_at=_CHECKED_DATE,
        verification_scope="official_docs + upstream_registry_and_param_tests (no live paid calls)",
    ),
    "siliconflow": DomesticProviderMeta(
        provider_id="siliconflow",
        display_name="SiliconFlow",
        chinese_name="硅基流动",
        tier="P1",
        domestic_cn=True,
        upstream_supported=True,
        protocol="openai_chat",
        supported_api_formats=("openai_chat",),
        auth_method="Bearer token (SILICONFLOW_API_KEY)",
        default_api_base="https://api.siliconflow.cn/v1",
        alternate_api_bases=(),
        official_model_ids=("Qwen/Qwen3-Embedding-8B", "BAAI/bge-m3"),
        special_params=("enable_thinking",),
        region_and_deployment_notes="Mainland China hosted multi-model gateway at api.siliconflow.cn/v1.",
        known_limitations=(
            "Per-model capabilities vary across hosted open-weight models; Qwen3 embeddings cap batches at 32 items.",
        ),
        official_doc_url="https://docs.siliconflow.cn/",
        doc_checked_at=_CHECKED_DATE,
        verification_scope="upstream_registry_only (no live paid calls)",
    ),
    "stepfun": DomesticProviderMeta(
        provider_id="stepfun",
        display_name="StepFun",
        chinese_name="阶跃星辰",
        tier="candidate",
        domestic_cn=True,
        upstream_supported=True,
        protocol="openai_chat",
        supported_api_formats=("openai_chat",),
        auth_method="Bearer token (STEPFUN_API_KEY)",
        default_api_base="https://api.stepfun.com/v1",
        alternate_api_bases=(),
        official_model_ids=(),
        special_params=(),
        region_and_deployment_notes="Mainland China hosted API at api.stepfun.com/v1.",
        known_limitations=(
            "Registered as candidate provider from upstream registry; detailed model capability docs not individually verified.",
        ),
        official_doc_url="UNKNOWN",
        doc_checked_at=_CHECKED_DATE,
        verification_scope="upstream_registry_candidate_only",
    ),
    "xiaomi_mimo": DomesticProviderMeta(
        provider_id="xiaomi_mimo",
        display_name="Xiaomi MiMo",
        chinese_name="小米 MiMo",
        tier="candidate",
        domestic_cn=True,
        upstream_supported=True,
        protocol="openai_chat + anthropic",
        supported_api_formats=("openai_chat", "anthropic"),
        auth_method="Bearer token (XIAOMI_MIMO_API_KEY)",
        default_api_base="https://api.xiaomimimo.com/v1",
        alternate_api_bases=("https://api.xiaomimimo.com/anthropic",),
        official_model_ids=(),
        special_params=("thinking",),
        region_and_deployment_notes="Official MiMo API endpoint at api.xiaomimimo.com.",
        known_limitations=(
            "Registered as candidate provider from upstream registry; detailed model capability matrix marked UNKNOWN.",
        ),
        official_doc_url="UNKNOWN",
        doc_checked_at=_CHECKED_DATE,
        verification_scope="upstream_registry_candidate_only",
    ),
    "qianfan": DomesticProviderMeta(
        provider_id="qianfan",
        display_name="Baidu Qianfan",
        chinese_name="百度智能云千帆",
        tier="candidate",
        domestic_cn=True,
        upstream_supported=True,
        protocol="openai_chat",
        supported_api_formats=("openai_chat",),
        auth_method="Bearer token (QIANFAN_API_KEY)",
        default_api_base="https://qianfan.baidubce.com/v2",
        alternate_api_bases=(),
        official_model_ids=(),
        special_params=(),
        region_and_deployment_notes="Baidu Cloud Qianfan V2 OpenAI-compatible API at qianfan.baidubce.com/v2.",
        known_limitations=(
            "Registered as candidate provider from upstream registry; model capability details not individually verified.",
        ),
        official_doc_url="UNKNOWN",
        doc_checked_at=_CHECKED_DATE,
        verification_scope="upstream_registry_candidate_only",
    ),
}

DOMESTIC_PROVIDER_IDS: frozenset[str] = frozenset(DOMESTIC_PROVIDER_PROFILES)


def get_domestic_provider_meta(provider_id: str | None) -> DomesticProviderMeta | None:
    """Return curated metadata for *provider_id* (handles aliases), or None."""
    normalized = (provider_id or "").strip().lower()
    if not normalized:
        return None
    if normalized in DOMESTIC_PROVIDER_PROFILES:
        return DOMESTIC_PROVIDER_PROFILES[normalized]
    canonical = canonical_provider_name(normalized)
    if canonical in DOMESTIC_PROVIDER_PROFILES:
        return DOMESTIC_PROVIDER_PROFILES[canonical]
    if canonical in {"volcengine_coding_plan", "byteplus"}:
        return DOMESTIC_PROVIDER_PROFILES["volcengine"]
    if normalized in {"aliyun", "bailian"}:
        return DOMESTIC_PROVIDER_PROFILES["dashscope"]
    return None


def is_domestic_provider(provider_id: str | None) -> bool:
    meta = get_domestic_provider_meta(provider_id)
    return bool(meta and meta.domestic_cn)


def _base_url_fingerprint(base_url: str | None) -> str:
    """Return scheme://host[:port]/path with credentials stripped."""
    raw = (base_url or "").strip()
    if not raw:
        return ""
    parsed = urlsplit(raw)
    if not parsed.scheme or not parsed.netloc:
        return raw.rstrip("/")
    host = parsed.hostname or ""
    if ":" in host and not host.startswith("["):
        host = f"[{host}]"
    port = parsed.port
    port_suffix = f":{port}" if port is not None else ""
    path = parsed.path.rstrip("/")
    return f"{parsed.scheme.lower()}://{host.lower()}{port_suffix}{path}"


_OPENAI_COMPAT_API_FORMATS: frozenset[str] = frozenset(
    {"", "auto", "openai", "openai_chat", "openai_responses", "chat_completions", "responses"}
)
_EXACT_NETWORK_CUSTOM_BINDINGS: frozenset[str] = frozenset(
    {"custom", "openai", "openai_compat", "openai_compatible"}
)


def _dashscope_v2_async_available() -> bool:
    try:
        import dashscope  # type: ignore[import-untyped]

        return getattr(dashscope, "AsyncClient", None) is not None
    except Exception:
        return False


def _is_verified_embedding_provider(normalized: str, canonical: str) -> bool:
    if normalized in _EXACT_NETWORK_CUSTOM_BINDINGS or canonical in _EXACT_NETWORK_CUSTOM_BINDINGS:
        return True
    try:
        from deeptutor.services.config.provider_runtime import (
            EMBEDDING_PROVIDERS,
            EMBEDDING_PROVIDER_ALIASES,
        )
    except Exception:
        return False
    for candidate in (normalized, canonical):
        if not candidate:
            continue
        aliased = EMBEDDING_PROVIDER_ALIASES.get(candidate, candidate)
        if aliased in EMBEDDING_PROVIDERS or candidate in EMBEDDING_PROVIDERS:
            return True
    return False


def provider_budget_precision(
    provider_id: str | None,
    *,
    api_format: str = "auto",
    service_type: str = "llm",
    base_url: str | None = None,
) -> str:
    """Report Phase 02.1 budget governance precision for a provider route.

    - ``exact_network``: adapter is explicitly verified to execute through
      ``governed_async_client`` so every HTTP request/retry is bounded.
    - ``invocation_only``: adapter executes through an opaque SDK or external
      CLI subprocess; disallowed under strict ``exact_network`` budgets.
    - ``unknown``: unrecognized provider/protocol or unverified service surface
      (e.g. voice, imagegen, videogen, search); never falsely upgraded.
    """
    _ = base_url
    svc = (service_type or "llm").strip().lower() or "llm"
    normalized = (provider_id or "").strip().lower()
    canonical = canonical_provider_name(normalized)
    raw_fmt = str(api_format or "auto").strip().lower()
    fmt = normalize_api_format(api_format)
    spec: ProviderSpec | None = find_by_name(normalized) or find_by_name(canonical)

    if svc not in {"llm", "task", "embedding"}:
        return ModelBudgetPrecision.UNKNOWN.value

    if svc == "embedding":
        if normalized == "custom_openai_sdk":
            return ModelBudgetPrecision.INVOCATION_ONLY.value
        if canonical == "dashscope" or normalized in {"aliyun", "bailian"}:
            return (
                ModelBudgetPrecision.EXACT_NETWORK.value
                if _dashscope_v2_async_available()
                else ModelBudgetPrecision.INVOCATION_ONLY.value
            )
        if _is_verified_embedding_provider(normalized, canonical):
            return ModelBudgetPrecision.EXACT_NETWORK.value
        return ModelBudgetPrecision.UNKNOWN.value

    if canonical in {"claude_code", "github_copilot", "codebuddy", "anthropic"}:
        return ModelBudgetPrecision.INVOCATION_ONLY.value
    if normalized in {"claude", "custom_anthropic", "minimax_anthropic"}:
        return ModelBudgetPrecision.INVOCATION_ONLY.value
    if raw_fmt == "anthropic" or fmt == "anthropic":
        return ModelBudgetPrecision.INVOCATION_ONLY.value
    if spec is not None and effective_backend(spec, fmt) == "anthropic":
        return ModelBudgetPrecision.INVOCATION_ONLY.value
    if spec is not None and spec.is_oauth:
        if canonical == "openai_codex":
            return ModelBudgetPrecision.EXACT_NETWORK.value
        return ModelBudgetPrecision.INVOCATION_ONLY.value

    if raw_fmt not in _OPENAI_COMPAT_API_FORMATS:
        return ModelBudgetPrecision.UNKNOWN.value

    if canonical in {"openai_codex", "azure", "azure_openai"}:
        return ModelBudgetPrecision.EXACT_NETWORK.value
    if spec is not None and effective_backend(spec, fmt) in {
        "openai_compat",
        "openai_codex",
        "azure_openai",
    }:
        return ModelBudgetPrecision.EXACT_NETWORK.value
    if normalized in _EXACT_NETWORK_CUSTOM_BINDINGS:
        return ModelBudgetPrecision.EXACT_NETWORK.value

    return ModelBudgetPrecision.UNKNOWN.value


def resolve_effective_protocol(
    provider_id: str | None,
    *,
    api_format: str = "auto",
    wire_api: str = "auto",
    service_type: str = "llm",
) -> str:
    """Resolve effective wire protocol for identity & capability lookup."""
    normalized = (provider_id or "").strip().lower()
    canonical = canonical_provider_name(normalized)
    if service_type == "embedding":
        if canonical in {"dashscope"} or normalized in {"aliyun", "bailian"}:
            return "dashscope_native"
        if canonical == "ollama":
            return "ollama_embed"
        return "openai_embeddings"
    if canonical in {"claude_code", "github_copilot", "codebuddy"}:
        return f"cli_oauth:{canonical}"
    spec = find_by_name(normalized) or find_by_name(canonical)
    fmt = normalize_api_format(api_format)
    backend = effective_backend(spec, fmt)
    if backend == "anthropic":
        return "anthropic"
    resolved_wire = wire_api_from_api_format(fmt)
    if resolved_wire == "auto" and wire_api and wire_api != "auto":
        resolved_wire = wire_api
    if resolved_wire == "responses":
        return "openai_responses"
    if canonical == "openai_codex":
        return "openai_responses"
    return "openai_chat"


@dataclass(frozen=True)
class ModelIdentity:
    """Canonical identity record layered over a ModelCatalog entry."""

    canonical_key: str
    provider_id: str
    profile_id: str
    catalog_entry_id: str
    vendor_model_id: str
    display_name: str
    aliases: tuple[str, ...]
    protocol: str
    service_type: str
    origin: ModelOrigin
    status: ModelStatus
    base_url_fingerprint: str
    credentials_configured: bool
    budget_precision: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "canonical_key": self.canonical_key,
            "provider_id": self.provider_id,
            "profile_id": self.profile_id,
            "catalog_entry_id": self.catalog_entry_id,
            "vendor_model_id": self.vendor_model_id,
            "display_name": self.display_name,
            "aliases": list(self.aliases),
            "protocol": self.protocol,
            "service_type": self.service_type,
            "origin": self.origin.value,
            "status": self.status.value,
            "base_url_fingerprint": self.base_url_fingerprint,
            "credentials_configured": self.credentials_configured,
            "budget_precision": self.budget_precision,
            "domestic_cn": is_domestic_provider(self.provider_id),
        }


def _infer_origin(
    provider_id: str,
    vendor_model_id: str,
    raw_model: dict[str, Any],
) -> ModelOrigin:
    raw_origin = str(raw_model.get("origin") or "").strip().lower()
    for candidate in ModelOrigin:
        if raw_origin == candidate.value:
            return candidate
    if raw_model.get("discovered") is True or raw_model.get("managed_by"):
        return ModelOrigin.DISCOVERED
    meta = get_domestic_provider_meta(provider_id)
    if meta and vendor_model_id in meta.official_model_ids:
        return ModelOrigin.OFFICIAL_REGISTERED
    return ModelOrigin.USER_CUSTOM


def _infer_status(raw_model: dict[str, Any]) -> ModelStatus:
    raw_status = str(raw_model.get("status") or "").strip().lower()
    for candidate in ModelStatus:
        if raw_status == candidate.value:
            return candidate
    return ModelStatus.ACTIVE


def _normalize_aliases(
    *,
    catalog_entry_id: str,
    vendor_model_id: str,
    display_name: str,
    raw_aliases: Any,
) -> tuple[str, ...]:
    collected: list[str] = []
    for item in (
        vendor_model_id,
        catalog_entry_id,
        display_name,
        *(raw_aliases if isinstance(raw_aliases, (list, tuple)) else ()),
    ):
        text = str(item or "").strip()
        if text and text not in collected:
            collected.append(text)
    return tuple(collected)


def build_model_identity(
    *,
    provider_id: str,
    profile_id: str,
    service_type: str,
    raw_model: dict[str, Any],
    base_url: str = "",
    api_key: Any = None,
    api_format: str = "auto",
    wire_api: str = "auto",
) -> ModelIdentity:
    """Build a canonical ``ModelIdentity`` from a catalog profile/model dict."""
    raw_binding = (provider_id or "").strip().lower() or "custom"
    canonical_provider = canonical_provider_name(raw_binding)
    entry_id = str(raw_model.get("id") or raw_model.get("model") or "unnamed").strip()
    vendor_model_id = str(
        raw_model.get("vendor_model_id") or raw_model.get("model") or entry_id
    ).strip()
    display_name = str(
        raw_model.get("name") or raw_model.get("user_name") or vendor_model_id or entry_id
    ).strip()
    protocol = str(raw_model.get("protocol") or "").strip() or resolve_effective_protocol(
        raw_binding,
        api_format=api_format,
        wire_api=wire_api,
        service_type=service_type,
    )
    origin = _infer_origin(canonical_provider, vendor_model_id, raw_model)
    status = _infer_status(raw_model)
    spec = find_by_name(raw_binding) or find_by_name(canonical_provider)
    local_provider = bool(spec and spec.is_local)
    primary = primary_api_key(api_key)
    key_ok = bool(primary and primary.strip() not in {"no-key", "sk-no-key-required"})
    creds_ok = bool(local_provider or key_ok or (spec and spec.is_oauth))
    precision = provider_budget_precision(
        raw_binding,
        api_format=api_format,
        service_type=service_type,
        base_url=base_url,
    )
    return ModelIdentity(
        canonical_key=f"{service_type}:{profile_id}:{entry_id}",
        provider_id=canonical_provider,
        profile_id=profile_id,
        catalog_entry_id=entry_id,
        vendor_model_id=vendor_model_id,
        display_name=display_name,
        aliases=_normalize_aliases(
            catalog_entry_id=entry_id,
            vendor_model_id=vendor_model_id,
            display_name=display_name,
            raw_aliases=raw_model.get("aliases"),
        ),
        protocol=protocol,
        service_type=service_type,
        origin=origin,
        status=status,
        base_url_fingerprint=_base_url_fingerprint(base_url),
        credentials_configured=creds_ok,
        budget_precision=precision,
    )


def resolve_catalog_identities(
    catalog: dict[str, Any] | None = None,
    *,
    service: str | None = None,
) -> list[ModelIdentity]:
    """Enumerate canonical model identities from the unified ModelCatalog."""
    data = catalog if catalog is not None else get_model_catalog_service().load()
    services = data.get("services")
    if not isinstance(services, dict):
        return []
    target_services = (service,) if service else ("llm", "task", "embedding", "tts", "stt", "imagegen", "videogen")
    identities: list[ModelIdentity] = []
    for svc_name in target_services:
        svc = services.get(svc_name)
        if not isinstance(svc, dict):
            continue
        for profile in svc.get("profiles") or ():
            if not isinstance(profile, dict):
                continue
            profile_id = str(profile.get("id") or "").strip()
            binding = str(profile.get("binding") or profile.get("provider") or "custom").strip()
            base_url = str(profile.get("base_url") or "")
            api_key = profile.get("api_key")
            api_format = str(profile.get("api_format") or "auto")
            wire_api = str(profile.get("wire_api") or "auto")
            for model in profile.get("models") or ():
                if not isinstance(model, dict):
                    continue
                identities.append(
                    build_model_identity(
                        provider_id=binding,
                        profile_id=profile_id,
                        service_type=svc_name,
                        raw_model=model,
                        base_url=base_url,
                        api_key=api_key,
                        api_format=api_format,
                        wire_api=wire_api,
                    )
                )
    return identities


def resolve_model_identity_for_usage(
    catalog: dict[str, Any] | None,
    *,
    profile_id: str | None = None,
    model_or_alias: str,
    service: str | None = "llm",
) -> ModelIdentity | None:
    """Resolve an alias, entry id, or vendor model id back to its real identity.

    Scoped by ``profile_id`` first so same-named models on different providers
    or profiles never collide in usage ledger attribution.
    """
    needle = re.sub(r"\s+", " ", (model_or_alias or "").strip())
    if not needle:
        return None
    needle_lower = needle.lower()
    identities = resolve_catalog_identities(catalog, service=service)
    if profile_id:
        scoped = [item for item in identities if item.profile_id == profile_id]
        for item in scoped:
            if item.vendor_model_id.lower() == needle_lower:
                return item
        for item in scoped:
            if item.catalog_entry_id.lower() == needle_lower:
                return item
        for item in scoped:
            if any(alias.lower() == needle_lower for alias in item.aliases):
                return item
        return None

    exact_vendor = [item for item in identities if item.vendor_model_id.lower() == needle_lower]
    if len(exact_vendor) == 1:
        return exact_vendor[0]
    exact_alias = [
        item for item in identities if any(alias.lower() == needle_lower for alias in item.aliases)
    ]
    if len(exact_alias) == 1:
        return exact_alias[0]
    return None


__all__ = [
    "DOMESTIC_PROVIDER_IDS",
    "DOMESTIC_PROVIDER_PROFILES",
    "DomesticProviderMeta",
    "ModelIdentity",
    "ModelOrigin",
    "ModelStatus",
    "build_model_identity",
    "get_domestic_provider_meta",
    "is_domestic_provider",
    "provider_budget_precision",
    "resolve_catalog_identities",
    "resolve_effective_protocol",
    "resolve_model_identity_for_usage",
]
