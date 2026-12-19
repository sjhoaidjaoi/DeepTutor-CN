"""Structured tri-state model capability registry and provenance/evidence store.

Reuses DeepTutor's existing capability overrides, model catalog, reasoning
parameter definitions, and context-window snapshots while adding:
- Explicit tri-state support (SUPPORTED / UNSUPPORTED / UNKNOWN)
- Provenance & verification evidence per capability (official doc, upstream
  builtin table, user override, local protocol test, real vendor verified)
- Explicit conflict preservation without fabricating certainty
- Null-safe resource limits and pricing (never turns unknown price into 0
  or unknown context length into a guessed large window)
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from datetime import datetime, timezone
from enum import Enum
import threading
from typing import Any

from deeptutor.services.llm.capabilities import (
    MODEL_OVERRIDES,
    PROVIDER_CAPABILITIES,
    catalog_capability_override,
    disable_forced_tool_choice_at_runtime,  # noqa: F401 - documented relationship
    is_reasoning_params_disabled_at_runtime,
    is_response_format_disabled_at_runtime,
)
from deeptutor.services.llm.context_window import known_context_window
from deeptutor.services.llm.reasoning_params import resolve_reasoning_control
from deeptutor.services.provider_registry import canonical_provider_name, find_by_name

from .model_registry import (
    DOMESTIC_PROVIDER_PROFILES,
    ModelIdentity,
    ModelOrigin,
    ModelStatus,
    build_model_identity,
    get_domestic_provider_meta,
    provider_budget_precision,
)


class CapabilitySupport(str, Enum):
    SUPPORTED = "supported"
    UNSUPPORTED = "unsupported"
    UNKNOWN = "unknown"


class CapabilityEvidenceType(str, Enum):
    OFFICIAL_DOC = "official_doc"
    USER_OVERRIDE = "user_override"
    UPSTREAM_BUILTIN = "upstream_builtin"
    SIMULATED_PROTOCOL_TEST = "simulated_protocol_test"
    REAL_VENDOR_VERIFIED = "real_vendor_verified"


IO_CAPABILITY_NAMES: tuple[str, ...] = (
    "text_input",
    "image_input",
    "audio_input",
    "video_input",
    "text_output",
    "embedding_output",
    "streaming_output",
)

REASONING_INTERACTION_CAPABILITY_NAMES: tuple[str, ...] = (
    "general_chat",
    "reasoning_mode",
    "tool_calling",
    "parallel_tool_calling",
    "structured_json_output",
    "system_message",
    "multi_turn_context",
)

ALL_CAPABILITY_NAMES: tuple[str, ...] = (
    IO_CAPABILITY_NAMES + REASONING_INTERACTION_CAPABILITY_NAMES
)

# Map DeepTutor UI / catalog legacy keys <-> canonical capability keys
CATALOG_TO_CANONICAL_CAPABILITY: dict[str, str] = {
    "tools": "tool_calling",
    "vision": "image_input",
    "json_output": "structured_json_output",
    "reasoning": "reasoning_mode",
}
CANONICAL_TO_CATALOG_CAPABILITY: dict[str, str] = {
    v: k for k, v in CATALOG_TO_CANONICAL_CAPABILITY.items()
}

_CHECKED_DATE = "2026-12-08"


@dataclass(frozen=True)
class CapabilityEvidence:
    """Single provenance record explaining why a capability has a given state."""

    capability: str
    state: CapabilitySupport
    evidence_type: CapabilityEvidenceType
    source: str
    source_url_or_version: str
    checked_at: str
    verification_type: str
    verification_result: str
    known_limitations: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "capability": self.capability,
            "state": self.state.value,
            "evidence_type": self.evidence_type.value,
            "source": self.source,
            "source_url_or_version": self.source_url_or_version,
            "checked_at": self.checked_at,
            "verification_type": self.verification_type,
            "verification_result": self.verification_result,
            "known_limitations": self.known_limitations,
        }


@dataclass(frozen=True)
class CapabilityRecord:
    """Aggregated tri-state view of one capability across all evidence."""

    capability: str
    state: CapabilitySupport
    conflicted: bool = False
    conflict_detail: str = ""
    real_vendor_verified: bool = False
    evidences: tuple[CapabilityEvidence, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {
            "capability": self.capability,
            "state": self.state.value,
            "conflicted": self.conflicted,
            "conflict_detail": self.conflict_detail,
            "real_vendor_verified": self.real_vendor_verified,
            "evidences": [item.to_dict() for item in self.evidences],
        }


@dataclass(frozen=True)
class ModelResourceLimits:
    """Strict resource limits (unknown values remain ``None``, never fabricated)."""

    context_window: int | None
    context_window_source: str | None
    max_output_tokens: int | None
    supported_embedding_dimensions: tuple[int, ...] | None
    supported_reasoning_params: tuple[str, ...]
    known_rate_limits: dict[str, Any] | None
    budget_precision: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "context_window": self.context_window,
            "context_window_source": self.context_window_source,
            "max_output_tokens": self.max_output_tokens,
            "supported_embedding_dimensions": (
                list(self.supported_embedding_dimensions)
                if self.supported_embedding_dimensions is not None
                else None
            ),
            "supported_reasoning_params": list(self.supported_reasoning_params),
            "known_rate_limits": self.known_rate_limits,
            "budget_precision": self.budget_precision,
        }


@dataclass(frozen=True)
class ModelCostAvailability:
    """Pricing and operational readiness; unknown prices stay ``None`` (never 0)."""

    input_price: float | None
    output_price: float | None
    cache_read_price: float | None
    currency: str | None
    price_unit: str | None
    price_source: str | None
    price_checked_at: str | None
    credentials_configured: bool
    auto_routing_eligible: bool
    availability_status: str
    known_errors: tuple[str, ...] = ()
    known_limitations: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {
            "input_price": self.input_price,
            "output_price": self.output_price,
            "cache_read_price": self.cache_read_price,
            "currency": self.currency,
            "price_unit": self.price_unit,
            "price_source": self.price_source,
            "price_checked_at": self.price_checked_at,
            "credentials_configured": self.credentials_configured,
            "auto_routing_eligible": self.auto_routing_eligible,
            "availability_status": self.availability_status,
            "known_errors": list(self.known_errors),
            "known_limitations": list(self.known_limitations),
        }


@dataclass(frozen=True)
class ModelCapabilityProfile:
    """Full structured capability & provenance snapshot for a catalog model."""

    identity: ModelIdentity
    capabilities: dict[str, CapabilityRecord]
    limits: ModelResourceLimits
    cost_availability: ModelCostAvailability
    summary: dict[str, Any] = field(default_factory=dict)

    def state_of(self, capability: str) -> CapabilitySupport:
        rec = self.capabilities.get(capability)
        return rec.state if rec is not None else CapabilitySupport.UNKNOWN

    def to_dict(self) -> dict[str, Any]:
        return {
            "identity": self.identity.to_dict(),
            "capabilities": {k: v.to_dict() for k, v in self.capabilities.items()},
            "limits": self.limits.to_dict(),
            "cost_availability": self.cost_availability.to_dict(),
            "summary": dict(self.summary),
        }


@dataclass(frozen=True)
class _OfficialModelSeed:
    capabilities: dict[str, CapabilitySupport]
    doc_url: str
    source_label: str
    service_type: str = "llm"
    checked_at: str = ""
    context_window: int | None = None
    max_output_tokens: int | None = None
    embedding_dimensions: tuple[int, ...] | None = None
    reasoning_params: tuple[str, ...] = ()
    known_limitations: tuple[str, ...] = ()


def _text_chat_caps(
    *,
    reasoning: CapabilitySupport = CapabilitySupport.UNKNOWN,
    tools: CapabilitySupport = CapabilitySupport.SUPPORTED,
    parallel_tools: CapabilitySupport = CapabilitySupport.UNKNOWN,
    vision: CapabilitySupport = CapabilitySupport.UNSUPPORTED,
    json_output: CapabilitySupport = CapabilitySupport.UNKNOWN,
    streaming: CapabilitySupport = CapabilitySupport.SUPPORTED,
) -> dict[str, CapabilitySupport]:
    return {
        "text_input": CapabilitySupport.SUPPORTED,
        "image_input": vision,
        "audio_input": CapabilitySupport.UNKNOWN,
        "video_input": CapabilitySupport.UNKNOWN,
        "text_output": CapabilitySupport.SUPPORTED,
        "embedding_output": CapabilitySupport.UNSUPPORTED,
        "streaming_output": streaming,
        "general_chat": CapabilitySupport.SUPPORTED,
        "reasoning_mode": reasoning,
        "tool_calling": tools,
        "parallel_tool_calling": parallel_tools,
        "structured_json_output": json_output,
        "system_message": CapabilitySupport.SUPPORTED,
        "multi_turn_context": CapabilitySupport.SUPPORTED,
    }


def _embedding_caps() -> dict[str, CapabilitySupport]:
    return {
        "text_input": CapabilitySupport.SUPPORTED,
        "image_input": CapabilitySupport.UNSUPPORTED,
        "audio_input": CapabilitySupport.UNSUPPORTED,
        "video_input": CapabilitySupport.UNSUPPORTED,
        "text_output": CapabilitySupport.UNSUPPORTED,
        "embedding_output": CapabilitySupport.SUPPORTED,
        "streaming_output": CapabilitySupport.UNSUPPORTED,
        "general_chat": CapabilitySupport.UNSUPPORTED,
        "reasoning_mode": CapabilitySupport.UNSUPPORTED,
        "tool_calling": CapabilitySupport.UNSUPPORTED,
        "parallel_tool_calling": CapabilitySupport.UNSUPPORTED,
        "structured_json_output": CapabilitySupport.UNSUPPORTED,
        "system_message": CapabilitySupport.UNSUPPORTED,
        "multi_turn_context": CapabilitySupport.UNSUPPORTED,
    }


_DASHSCOPE_DOC = (
    "https://help.aliyun.com/zh/model-studio/developer-reference/"
    "compatibility-of-openai-with-dashscope"
)
_DEEPSEEK_DOC = "https://api-docs.deepseek.com/guides/reasoning_model"
_ZHIPU_DOC = "https://docs.bigmodel.cn/"
_MOONSHOT_DOC = "https://platform.moonshot.cn/docs/"
_VOLCENGINE_DOC = "https://www.volcengine.com/docs/82379"
_MINIMAX_DOC = "https://platform.minimax.io/docs/api-reference/text-openai-api"


# Strictly documented / upstream-verified P0 & P1 model facts only.
# Unverified fields (pricing, rate limits, audio/video, undocumented caps) stay UNKNOWN / None.
OFFICIAL_MODEL_CAPABILITIES: dict[tuple[str, str], _OfficialModelSeed] = {
    ("dashscope", "qwen-plus"): _OfficialModelSeed(
        capabilities=_text_chat_caps(
            reasoning=CapabilitySupport.UNKNOWN,
            tools=CapabilitySupport.SUPPORTED,
            vision=CapabilitySupport.UNSUPPORTED,
            json_output=CapabilitySupport.SUPPORTED,
        ),
        doc_url=_DASHSCOPE_DOC,
        source_label="Aliyun Model Studio docs (OpenAI-compatible)",
        reasoning_params=("enable_thinking",),
        known_limitations=(
            "Text-only chat model; vision requires explicit qwen-vl / multimodal variants.",
            "Whether enable_thinking applies depends on workspace/snapshot version.",
        ),
    ),
    ("dashscope", "qwen-max"): _OfficialModelSeed(
        capabilities=_text_chat_caps(
            reasoning=CapabilitySupport.UNKNOWN,
            tools=CapabilitySupport.SUPPORTED,
            vision=CapabilitySupport.UNSUPPORTED,
            json_output=CapabilitySupport.SUPPORTED,
        ),
        doc_url=_DASHSCOPE_DOC,
        source_label="Aliyun Model Studio docs (OpenAI-compatible)",
        reasoning_params=("enable_thinking",),
        known_limitations=("Text-only flagship model unless multimodal snapshot is specified.",),
    ),
    ("dashscope", "qwen-turbo"): _OfficialModelSeed(
        capabilities=_text_chat_caps(
            reasoning=CapabilitySupport.UNKNOWN,
            tools=CapabilitySupport.SUPPORTED,
            vision=CapabilitySupport.UNSUPPORTED,
            json_output=CapabilitySupport.SUPPORTED,
        ),
        doc_url=_DASHSCOPE_DOC,
        source_label="Aliyun Model Studio docs (OpenAI-compatible)",
        reasoning_params=("enable_thinking",),
        known_limitations=("Account tier rate limits / 429 behavior not tested in Phase 02.2.",),
    ),
    ("dashscope", "qwen3.5-plus"): _OfficialModelSeed(
        capabilities=_text_chat_caps(
            reasoning=CapabilitySupport.SUPPORTED,
            tools=CapabilitySupport.SUPPORTED,
            vision=CapabilitySupport.UNKNOWN,
            json_output=CapabilitySupport.SUPPORTED,
        ),
        doc_url=_DASHSCOPE_DOC,
        source_label="Aliyun Model Studio docs (Hybrid thinking)",
        reasoning_params=("enable_thinking", "thinking_budget"),
        known_limitations=("Hybrid thinking toggles via extra_body={'enable_thinking': bool}.",),
    ),
    ("dashscope", "qwen-vl-max"): _OfficialModelSeed(
        capabilities=_text_chat_caps(
            reasoning=CapabilitySupport.UNKNOWN,
            tools=CapabilitySupport.UNSUPPORTED,
            vision=CapabilitySupport.SUPPORTED,
            json_output=CapabilitySupport.SUPPORTED,
        ),
        doc_url="https://help.aliyun.com/zh/model-studio/qwen-vl-max",
        source_label="Aliyun Model Studio qwen-vl-max model page",
        checked_at="2026-12-09",
        context_window=131_072,
        max_output_tokens=8_192,
        known_limitations=(
            "Official model page lists Function Calling as unsupported for qwen-vl-max.",
            "Accepts text/image/video input and returns text; single image <=10MB (base64, local file, or URL); formats BMP/JPEG/PNG/TIFF/WEBP.",
            "Max images per request is not stated on the verified model page (UNKNOWN).",
            "Priced per million input/output tokens; no live request was made in this phase.",
        ),
    ),
    ("dashscope", "qwen-vl-plus"): _OfficialModelSeed(
        capabilities=_text_chat_caps(
            reasoning=CapabilitySupport.UNKNOWN,
            tools=CapabilitySupport.UNSUPPORTED,
            vision=CapabilitySupport.SUPPORTED,
            json_output=CapabilitySupport.SUPPORTED,
        ),
        doc_url="https://help.aliyun.com/zh/model-studio/qwen-vl-plus",
        source_label="Aliyun Model Studio qwen-vl-plus model page",
        checked_at="2026-12-09",
        context_window=131_072,
        max_output_tokens=8_192,
        known_limitations=(
            "Official model page lists Function Calling as unsupported for qwen-vl-plus.",
            "Accepts text/image/video input and returns text; single image <=10MB (base64, local file, or URL); formats BMP/JPEG/PNG/TIFF/WEBP.",
            "Max images per request is not stated on the verified model page (UNKNOWN).",
            "Priced per million input/output tokens; no live request was made in this phase.",
        ),
    ),
    ("dashscope", "qwen3-vl-plus"): _OfficialModelSeed(
        capabilities=_text_chat_caps(
            reasoning=CapabilitySupport.SUPPORTED,
            tools=CapabilitySupport.SUPPORTED,
            vision=CapabilitySupport.SUPPORTED,
            json_output=CapabilitySupport.SUPPORTED,
        ),
        doc_url="https://help.aliyun.com/zh/model-studio/qwen3-vl-plus",
        source_label="Aliyun Model Studio qwen3-vl-plus model page",
        checked_at="2026-12-09",
        context_window=262_144,
        max_output_tokens=32_768,
        known_limitations=(
            "Function Calling is supported in the Beijing region; the same page marks it unsupported in international/EU/global deployments.",
            "Fuses thinking and non-thinking modes; 262144-token total context with 32768 max output.",
            "Official vision docs cap the qwen3-vl-plus series at 2000 images per request; single image <=10MB; formats BMP/JPEG/PNG/TIFF/WEBP.",
            "Pricing is tiered by input length per million tokens; no live request was made in this phase.",
        ),
    ),
    ("dashscope", "qwen3-vl-flash"): _OfficialModelSeed(
        capabilities=_text_chat_caps(
            reasoning=CapabilitySupport.SUPPORTED,
            tools=CapabilitySupport.SUPPORTED,
            vision=CapabilitySupport.SUPPORTED,
            json_output=CapabilitySupport.SUPPORTED,
        ),
        doc_url="https://docs.bailian.console.aliyun.com/zh/model-studio/qwen3-vl-flash",
        source_label="Aliyun Model Studio qwen3-vl-flash model page",
        checked_at="2026-12-09",
        context_window=262_144,
        max_output_tokens=32_768,
        known_limitations=(
            "Function Calling is supported in the Beijing region; the same page marks it unsupported in international/EU/global deployments.",
            "Fuses thinking and non-thinking modes; 262144-token total context with 32768 max output.",
            "Max images per request is not stated for qwen3-vl-flash on verified docs (UNKNOWN); single image <=10MB; formats BMP/JPEG/PNG/TIFF/WEBP.",
            "Pricing is tiered by input length per million tokens; no live request was made in this phase.",
        ),
    ),
    ("dashscope", "qwen2.5-vl-72b-instruct"): _OfficialModelSeed(
        capabilities=_text_chat_caps(
            reasoning=CapabilitySupport.UNKNOWN,
            tools=CapabilitySupport.UNKNOWN,
            vision=CapabilitySupport.SUPPORTED,
            json_output=CapabilitySupport.UNKNOWN,
        ),
        doc_url="https://help.aliyun.com/zh/model-studio/model-deployment-token",
        source_label="Aliyun Model Studio model deployment pricing (Qwen2.5-VL-72B)",
        checked_at="2026-12-09",
        known_limitations=(
            "Open-source Qwen2.5-VL model listed under Model Studio token-based model deployment; standard OpenAI-compatible availability depends on deployment configuration.",
            "Official vision docs cap Qwen2.5-VL (commercial and open source) at 512 images per request; single image <=10MB; formats BMP/JPEG/PNG/TIFF/WEBP.",
            "Context window and max output are not stated on the verified deployment/pricing page (UNKNOWN).",
            "Function calling and structured output were not verified for this model (UNKNOWN).",
        ),
    ),
    ("dashscope", "text-embedding-v3"): _OfficialModelSeed(
        capabilities=_embedding_caps(),
        doc_url="https://help.aliyun.com/zh/model-studio/developer-reference/text-embedding-synchronous-api",
        source_label="Aliyun DashScope Native Text Embedding API v3",
        service_type="embedding",
        embedding_dimensions=(1024, 768, 512, 256, 128, 64),
        known_limitations=(
            "DashScope native embedding batches cap at 20 items per request; user baseline configures 1024 dimensions.",
        ),
    ),
    ("dashscope", "text-embedding-v4"): _OfficialModelSeed(
        capabilities=_embedding_caps(),
        doc_url="https://help.aliyun.com/zh/model-studio/developer-reference/text-embedding-synchronous-api",
        source_label="Aliyun DashScope Native Text Embedding API v4",
        service_type="embedding",
        embedding_dimensions=(2048, 1536, 1024, 768, 512, 256, 128, 64),
        known_limitations=("DashScope native embedding batches cap at 20 items per request.",),
    ),
    ("deepseek", "deepseek-chat"): _OfficialModelSeed(
        capabilities=_text_chat_caps(
            reasoning=CapabilitySupport.UNKNOWN,
            tools=CapabilitySupport.SUPPORTED,
            parallel_tools=CapabilitySupport.SUPPORTED,
            vision=CapabilitySupport.UNSUPPORTED,
            json_output=CapabilitySupport.UNSUPPORTED,
        ),
        doc_url="https://api-docs.deepseek.com/",
        source_label="DeepSeek API docs + DeepTutor capabilities.py",
        reasoning_params=("thinking",),
        known_limitations=(
            "Strict json_schema response_format disabled in DeepTutor upstream table; json_object mode requires prompt instruction.",
            "Text-only; vision models are separate (e.g. deepseek-v4.1-flash / deepseek-flash).",
        ),
    ),
    ("deepseek", "deepseek-reasoner"): _OfficialModelSeed(
        capabilities=_text_chat_caps(
            reasoning=CapabilitySupport.SUPPORTED,
            tools=CapabilitySupport.SUPPORTED,
            vision=CapabilitySupport.UNSUPPORTED,
            json_output=CapabilitySupport.UNSUPPORTED,
        ),
        doc_url=_DEEPSEEK_DOC,
        source_label="DeepSeek Reasoning Model official guide",
        reasoning_params=("thinking", "reasoning_content"),
        known_limitations=(
            "Multi-turn tool loops MUST echo assistant reasoning_content back to API.",
            "Named function tool_choice is refused in thinking mode (runtime softens to 'required').",
            "Strict json_schema response_format unsupported.",
        ),
    ),
    ("zhipu", "glm-4.5"): _OfficialModelSeed(
        capabilities=_text_chat_caps(
            reasoning=CapabilitySupport.SUPPORTED,
            tools=CapabilitySupport.SUPPORTED,
            vision=CapabilitySupport.UNSUPPORTED,
            json_output=CapabilitySupport.SUPPORTED,
        ),
        doc_url=_ZHIPU_DOC,
        source_label="Zhipu BigModel docs + DeepTutor context_window.py",
        context_window=131_072,
        reasoning_params=("thinking", "clear_thinking"),
    ),
    ("zhipu", "glm-4.6v"): _OfficialModelSeed(
        capabilities=_text_chat_caps(
            reasoning=CapabilitySupport.SUPPORTED,
            tools=CapabilitySupport.SUPPORTED,
            vision=CapabilitySupport.SUPPORTED,
            json_output=CapabilitySupport.SUPPORTED,
        ),
        doc_url=_ZHIPU_DOC,
        source_label="Zhipu BigModel vision docs + DeepTutor context_window.py",
        context_window=128_000,
        reasoning_params=("thinking", "clear_thinking"),
    ),
    ("zhipu", "glm-5"): _OfficialModelSeed(
        capabilities=_text_chat_caps(
            reasoning=CapabilitySupport.SUPPORTED,
            tools=CapabilitySupport.SUPPORTED,
            vision=CapabilitySupport.UNSUPPORTED,
            json_output=CapabilitySupport.SUPPORTED,
        ),
        doc_url=_ZHIPU_DOC,
        source_label="Zhipu BigModel docs + DeepTutor context_window.py",
        context_window=204_800,
        reasoning_params=("thinking", "clear_thinking", "reasoning_effort"),
    ),
    ("zhipu", "glm-5v-turbo"): _OfficialModelSeed(
        capabilities=_text_chat_caps(
            reasoning=CapabilitySupport.SUPPORTED,
            tools=CapabilitySupport.SUPPORTED,
            vision=CapabilitySupport.SUPPORTED,
            json_output=CapabilitySupport.SUPPORTED,
        ),
        doc_url=_ZHIPU_DOC,
        source_label="Zhipu BigModel docs + DeepTutor context_window.py",
        context_window=200_000,
        reasoning_params=("thinking", "clear_thinking"),
    ),
    ("moonshot", "kimi-k2"): _OfficialModelSeed(
        capabilities=_text_chat_caps(
            reasoning=CapabilitySupport.SUPPORTED,
            tools=CapabilitySupport.SUPPORTED,
            vision=CapabilitySupport.UNSUPPORTED,
            json_output=CapabilitySupport.SUPPORTED,
        ),
        doc_url=_MOONSHOT_DOC,
        source_label="Moonshot AI Platform docs + DeepTutor provider_registry.py",
        reasoning_params=("thinking",),
        known_limitations=(
            "Kimi K2/K2.5 variants enforce fixed temperature overrides in provider_registry.py.",
        ),
    ),
    ("moonshot", "kimi-thinking-preview"): _OfficialModelSeed(
        capabilities=_text_chat_caps(
            reasoning=CapabilitySupport.SUPPORTED,
            tools=CapabilitySupport.UNKNOWN,
            vision=CapabilitySupport.UNSUPPORTED,
            json_output=CapabilitySupport.UNKNOWN,
        ),
        doc_url=_MOONSHOT_DOC,
        source_label="Moonshot AI Platform docs",
        reasoning_params=("thinking", "reasoning_content"),
    ),
    ("moonshot", "kimi-k3"): _OfficialModelSeed(
        capabilities=_text_chat_caps(
            reasoning=CapabilitySupport.SUPPORTED,
            tools=CapabilitySupport.SUPPORTED,
            vision=CapabilitySupport.SUPPORTED,
            json_output=CapabilitySupport.SUPPORTED,
        ),
        doc_url=_MOONSHOT_DOC,
        source_label="Moonshot AI docs + DeepTutor capabilities/context_window",
        context_window=1_048_576,
        reasoning_params=("thinking",),
        known_limitations=("Vision requires inline base64 data URL (vision_url_supported=False).",),
    ),
    ("volcengine", "doubao-pro-32k"): _OfficialModelSeed(
        capabilities=_text_chat_caps(
            reasoning=CapabilitySupport.UNSUPPORTED,
            tools=CapabilitySupport.SUPPORTED,
            vision=CapabilitySupport.UNSUPPORTED,
            json_output=CapabilitySupport.SUPPORTED,
        ),
        doc_url=_VOLCENGINE_DOC,
        source_label="VolcEngine Ark docs",
    ),
    ("volcengine", "doubao-seed-1-6"): _OfficialModelSeed(
        capabilities=_text_chat_caps(
            reasoning=CapabilitySupport.SUPPORTED,
            tools=CapabilitySupport.SUPPORTED,
            vision=CapabilitySupport.UNKNOWN,
            json_output=CapabilitySupport.SUPPORTED,
        ),
        doc_url=_VOLCENGINE_DOC,
        source_label="VolcEngine Ark docs",
        reasoning_params=("thinking", "reasoning_content"),
    ),
    ("minimax", "MiniMax-M2.7"): _OfficialModelSeed(
        capabilities=_text_chat_caps(
            reasoning=CapabilitySupport.SUPPORTED,
            tools=CapabilitySupport.SUPPORTED,
            vision=CapabilitySupport.UNSUPPORTED,
            json_output=CapabilitySupport.UNSUPPORTED,
        ),
        doc_url=_MINIMAX_DOC,
        source_label="MiniMax API docs + DeepTutor context_window.py",
        context_window=204_800,
        reasoning_params=("reasoning_split",),
        known_limitations=("response_format disabled by upstream MiniMax capability overrides.",),
    ),
    ("minimax", "MiniMax-M3"): _OfficialModelSeed(
        capabilities=_text_chat_caps(
            reasoning=CapabilitySupport.SUPPORTED,
            tools=CapabilitySupport.SUPPORTED,
            vision=CapabilitySupport.UNSUPPORTED,
            json_output=CapabilitySupport.UNSUPPORTED,
        ),
        doc_url=_MINIMAX_DOC,
        source_label="MiniMax API docs + DeepTutor context_window/reasoning_params",
        context_window=1_000_000,
        reasoning_params=("reasoning_split",),
        known_limitations=("MiniMax-M3 locks reasoning split behavior on upstream endpoints.",),
    ),
    ("minimax", "MiniMax-M3.1-Flash"): _OfficialModelSeed(
        capabilities=_text_chat_caps(
            reasoning=CapabilitySupport.SUPPORTED,
            tools=CapabilitySupport.SUPPORTED,
            vision=CapabilitySupport.UNSUPPORTED,
            json_output=CapabilitySupport.UNSUPPORTED,
        ),
        doc_url=_MINIMAX_DOC,
        source_label="MiniMax API docs + DeepTutor context_window/reasoning_params",
        context_window=1_000_000,
        reasoning_params=("reasoning_split",),
    ),
}


def _match_official_seed(provider_id: str, model_id: str) -> _OfficialModelSeed | None:
    canonical = canonical_provider_name((provider_id or "").strip().lower())
    if canonical in {"aliyun", "bailian"}:
        canonical = "dashscope"
    if canonical in {"volcengine_coding_plan", "byteplus"}:
        canonical = "volcengine"
    normalized_model = (model_id or "").strip().lower()
    if not normalized_model:
        return None
    for (seed_provider, seed_model), seed in OFFICIAL_MODEL_CAPABILITIES.items():
        if seed_provider == canonical and seed_model.lower() == normalized_model:
            return seed
    return None


def _match_upstream_model_override(model_id: str) -> tuple[str, dict[str, object]] | None:
    model_lower = (model_id or "").strip().lower().removeprefix("models/")
    if not model_lower:
        return None
    for pattern, overrides in sorted(MODEL_OVERRIDES.items(), key=lambda x: -len(x[0])):
        if model_lower.startswith(pattern):
            return pattern, overrides
    return None


def _upstream_builtin_evidences(
    provider_id: str,
    model_id: str,
    service_type: str,
) -> dict[str, CapabilityEvidence]:
    """Extract honest evidence from DeepTutor's existing static capability tables."""
    canonical = canonical_provider_name((provider_id or "").strip().lower())
    # Custom relays without explicit model pattern match stay UNKNOWN by default
    # instead of fabricating certainty from generic OpenAI defaults.
    is_custom_or_unknown = canonical == "custom" or (
        canonical not in PROVIDER_CAPABILITIES and find_by_name(canonical) is None
    )
    matched_override = _match_upstream_model_override(model_id)
    evidences: dict[str, CapabilityEvidence] = {}

    if service_type == "embedding":
        for cap, state in _embedding_caps().items():
            evidences[cap] = CapabilityEvidence(
                capability=cap,
                state=state,
                evidence_type=CapabilityEvidenceType.UPSTREAM_BUILTIN,
                source="deeptutor.services.config.provider_runtime.EMBEDDING_PROVIDERS",
                source_url_or_version="DeepTutor v1.7.5",
                checked_at=_CHECKED_DATE,
                verification_type="service_type_contract",
                verification_result="static_definition",
            )
        return evidences

    if is_custom_or_unknown and matched_override is None:
        return evidences

    provider_caps = PROVIDER_CAPABILITIES.get(canonical, {})
    override_caps = matched_override[1] if matched_override else {}
    pattern_note = f"MODEL_OVERRIDES[{matched_override[0]!r}]" if matched_override else f"PROVIDER_CAPABILITIES[{canonical!r}]"

    def _add(cap: str, val: Any, limit: str = "") -> None:
        if isinstance(val, bool):
            evidences[cap] = CapabilityEvidence(
                capability=cap,
                state=CapabilitySupport.SUPPORTED if val else CapabilitySupport.UNSUPPORTED,
                evidence_type=CapabilityEvidenceType.UPSTREAM_BUILTIN,
                source="deeptutor.services.llm.capabilities",
                source_url_or_version=pattern_note,
                checked_at=_CHECKED_DATE,
                verification_type="upstream_table_lookup",
                verification_result="static_definition",
                known_limitations=limit,
            )

    if "supports_tools" in override_caps:
        _add("tool_calling", override_caps["supports_tools"])
    elif "supports_tools" in provider_caps:
        _add("tool_calling", provider_caps["supports_tools"])

    if "supports_vision" in override_caps:
        limit = (
            "Requires inline base64 bytes (vision_url_supported=False)"
            if provider_caps.get("vision_url_supported") is False and override_caps["supports_vision"]
            else ""
        )
        _add("image_input", override_caps["supports_vision"], limit=limit)
    elif not is_custom_or_unknown and "supports_vision" in provider_caps:
        _add("image_input", provider_caps["supports_vision"])

    if "supports_response_format" in override_caps:
        _add("structured_json_output", override_caps["supports_response_format"])
    elif "supports_response_format" in provider_caps:
        _add("structured_json_output", provider_caps["supports_response_format"])

    if "supports_streaming" in provider_caps:
        _add("streaming_output", provider_caps["supports_streaming"])

    if "system_in_messages" in provider_caps:
        # Both system_in_messages=True and Anthropic top-level system=False support system prompts
        _add("system_message", True)

    reasoning_ctrl = resolve_reasoning_control(canonical, model_id)
    if reasoning_ctrl.get("mode") and reasoning_ctrl["mode"] != "none":
        _add(
            "reasoning_mode",
            True,
            limit=f"Supported control mode via reasoning_params: {reasoning_ctrl['mode']}",
        )
    elif override_caps.get("has_thinking_tags") is True or provider_caps.get("has_thinking_tags") is True:
        _add("reasoning_mode", True)

    if canonical in PROVIDER_CAPABILITIES:
        _add("text_input", True)
        _add("text_output", True)
        _add("general_chat", True)
        _add("multi_turn_context", True)

    return evidences


def _reconcile_capability(
    capability: str,
    evidences: list[CapabilityEvidence],
) -> CapabilityRecord:
    """Resolve tri-state + conflict preservation cleanly without faking certainty."""
    if not evidences:
        return CapabilityRecord(capability=capability, state=CapabilitySupport.UNKNOWN)

    real_vendor_evidences = [
        ev
        for ev in evidences
        if ev.evidence_type is CapabilityEvidenceType.REAL_VENDOR_VERIFIED
        and ev.state is not CapabilitySupport.UNKNOWN
    ]
    real_unsupported = any(ev.state is CapabilitySupport.UNSUPPORTED for ev in real_vendor_evidences)

    user_overrides = [
        ev
        for ev in evidences
        if ev.evidence_type is CapabilityEvidenceType.USER_OVERRIDE
        and ev.state is not CapabilitySupport.UNKNOWN
    ]

    non_unknown = [ev for ev in evidences if ev.state is not CapabilitySupport.UNKNOWN]
    distinct_states = {ev.state for ev in non_unknown}
    conflicted = len(distinct_states) > 1
    conflict_detail = ""
    if conflicted:
        parts = [f"{ev.evidence_type.value}={ev.state.value} ({ev.source})" for ev in non_unknown]
        conflict_detail = "Conflicting capability evidence: " + "; ".join(parts)

    if real_unsupported:
        # Real-vendor verified UNSUPPORTED cannot be overridden into a fake SUPPORTED value.
        effective_state = CapabilitySupport.UNSUPPORTED
    elif user_overrides:
        effective_state = user_overrides[-1].state
    elif conflicted:
        # Preserve UNKNOWN instead of silently guessing when sources disagree
        effective_state = CapabilitySupport.UNKNOWN
    elif non_unknown:
        effective_state = non_unknown[-1].state
    else:
        effective_state = CapabilitySupport.UNKNOWN

    real_verified = (
        effective_state is CapabilitySupport.SUPPORTED
        and any(ev.state is CapabilitySupport.SUPPORTED for ev in real_vendor_evidences)
        and not real_unsupported
    )

    return CapabilityRecord(
        capability=capability,
        state=effective_state,
        conflicted=conflicted,
        conflict_detail=conflict_detail,
        real_vendor_verified=real_verified,
        evidences=tuple(evidences),
    )


def _parse_supported_dimensions(raw_model: dict[str, Any]) -> tuple[int, ...] | None:
    raw = raw_model.get("supported_dimensions")
    dims: list[int] = []
    if isinstance(raw, str):
        for part in raw.split(","):
            text = part.strip()
            if text.isdigit() and int(text) > 0:
                dims.append(int(text))
    elif isinstance(raw, (list, tuple)):
        for item in raw:
            try:
                val = int(item)
                if val > 0:
                    dims.append(val)
            except (TypeError, ValueError):
                continue
    configured_dim = raw_model.get("dimension")
    if configured_dim is not None and str(configured_dim).strip().isdigit():
        val = int(str(configured_dim).strip())
        if val > 0 and val not in dims:
            dims.insert(0, val)
    return tuple(dims) if dims else None


def _coerce_positive_int_strict(value: Any) -> int | None:
    try:
        parsed = int(str(value).strip())
    except (TypeError, ValueError):
        return None
    return parsed if parsed > 0 else None


def _coerce_float_or_none(value: Any) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _coerce_support(value: Any) -> CapabilitySupport | None:
    if isinstance(value, CapabilitySupport):
        return value
    if isinstance(value, bool):
        return CapabilitySupport.SUPPORTED if value else CapabilitySupport.UNSUPPORTED
    if isinstance(value, str):
        norm = value.strip().lower()
        for member in CapabilitySupport:
            if norm == member.value:
                return member
    return None


class ModelCapabilityRegistry:
    """Central structured query & evidence registry for model capabilities."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._runtime_evidences: dict[tuple[str, str, str], list[CapabilityEvidence]] = {}

    def record_evidence(
        self,
        *,
        provider_id: str,
        model_id: str,
        evidence: CapabilityEvidence,
        profile_id: str = "",
    ) -> None:
        """Attach runtime/simulated/real verification evidence for one capability."""
        canonical = canonical_provider_name((provider_id or "").strip().lower())
        key = (canonical, (profile_id or "").strip(), (model_id or "").strip().lower())
        with self._lock:
            bucket = self._runtime_evidences.setdefault(key, [])
            # Avoid unbounded duplicate entries with identical source + state + type
            for idx, existing in enumerate(bucket):
                if (
                    existing.capability == evidence.capability
                    and existing.evidence_type == evidence.evidence_type
                    and existing.source == evidence.source
                ):
                    bucket[idx] = evidence
                    return
            bucket.append(evidence)

    def clear_runtime_evidences(self) -> None:
        with self._lock:
            self._runtime_evidences.clear()

    def _get_runtime_evidences(
        self,
        provider_id: str,
        profile_id: str,
        model_id: str,
    ) -> list[CapabilityEvidence]:
        canonical = canonical_provider_name((provider_id or "").strip().lower())
        norm_model = (model_id or "").strip().lower()
        with self._lock:
            exact = list(self._runtime_evidences.get((canonical, profile_id, norm_model), ()))
            shared = (
                list(self._runtime_evidences.get((canonical, "", norm_model), ()))
                if profile_id
                else []
            )
        return shared + exact

    def resolve(
        self,
        *,
        provider_id: str,
        model_id: str,
        profile_id: str = "",
        service_type: str = "llm",
        raw_model: dict[str, Any] | None = None,
        base_url: str = "",
        api_key: Any = None,
        api_format: str = "auto",
        wire_api: str = "auto",
        configured: bool | None = None,
        apply_discovery_cache: bool = True,
    ) -> ModelCapabilityProfile:
        """Build a full structured ``ModelCapabilityProfile`` with zero fake certainty."""
        raw = dict(raw_model or {"id": model_id, "model": model_id})
        is_configured = (
            bool(configured)
            if configured is not None
            else bool(raw.get("configured", True))
        )
        identity = build_model_identity(
            provider_id=provider_id,
            profile_id=profile_id or f"{provider_id}-default",
            service_type=service_type,
            raw_model=raw,
            base_url=base_url,
            api_key=api_key,
            api_format=api_format,
            wire_api=wire_api,
        )
        vendor_model = identity.vendor_model_id
        discovery_status: str | None = None
        if apply_discovery_cache:
            from .catalog_discovery import get_persisted_discovery_status_map

            status_map = get_persisted_discovery_status_map(
                identity.provider_id,
                profile_id=profile_id,
                base_url=base_url,
                service_type=service_type,
            )
            discovered_entry = status_map.get(vendor_model.strip().lower())
            if discovered_entry is not None:
                discovery_status = str(discovered_entry.get("status") or "").strip().lower() or None
                if (
                    discovery_status == ModelStatus.UNAVAILABLE.value
                    and identity.origin is not ModelOrigin.USER_CUSTOM
                    and identity.status is not ModelStatus.DEPRECATED
                ):
                    identity = replace(identity, status=ModelStatus.UNAVAILABLE)
                elif (
                    discovery_status == ModelStatus.ACTIVE.value
                    and identity.status is ModelStatus.UNAVAILABLE
                    and identity.origin is ModelOrigin.DISCOVERED
                ):
                    identity = replace(identity, status=ModelStatus.ACTIVE)
                if not raw.get("discovered_capabilities") and discovered_entry.get(
                    "discovered_capabilities"
                ):
                    raw["discovered_capabilities"] = dict(
                        discovered_entry["discovered_capabilities"]
                    )

        official_seed = _match_official_seed(identity.provider_id, vendor_model)
        upstream_map = _upstream_builtin_evidences(identity.provider_id, vendor_model, service_type)
        runtime_list = self._get_runtime_evidences(identity.provider_id, profile_id, vendor_model)

        # User explicit overrides: when profile-scoped raw_model is given for a
        # specific profile, read strictly from that profile's model dict to prevent
        # global overrides from bleeding across profiles with the same vendor_model_id.
        explicit_profile_model = bool((profile_id or "").strip() and raw_model is not None)
        user_override_map: dict[str, bool] = {}
        raw_caps = raw.get("capabilities")
        if isinstance(raw_caps, dict):
            for k, v in raw_caps.items():
                canonical_cap = CATALOG_TO_CANONICAL_CAPABILITY.get(k, k)
                if canonical_cap in ALL_CAPABILITY_NAMES and isinstance(v, bool):
                    user_override_map[canonical_cap] = v
        if not explicit_profile_model:
            for legacy_key, internal_key in (
                ("tools", "supports_tools"),
                ("vision", "supports_vision"),
                ("json_output", "supports_response_format"),
            ):
                canonical_cap = CATALOG_TO_CANONICAL_CAPABILITY[legacy_key]
                if canonical_cap not in user_override_map:
                    global_override = catalog_capability_override(
                        provider_id, vendor_model, internal_key
                    )
                    if isinstance(global_override, bool):
                        user_override_map[canonical_cap] = global_override

        # Optional declared metadata from catalog / discovery cache (e.g. OpenRouter/DashScope)
        discovered_caps = raw.get("discovered_capabilities")
        discovered_map: dict[str, CapabilityEvidence] = {}
        if isinstance(discovered_caps, dict):
            for cap_name, cap_val in discovered_caps.items():
                canonical_cap = CATALOG_TO_CANONICAL_CAPABILITY.get(cap_name, cap_name)
                support = _coerce_support(cap_val)
                if canonical_cap in ALL_CAPABILITY_NAMES and support is not None:
                    discovered_map[canonical_cap] = CapabilityEvidence(
                        capability=canonical_cap,
                        state=support,
                        evidence_type=CapabilityEvidenceType.OFFICIAL_DOC,
                        source="provider_discovery_metadata",
                        source_url_or_version=identity.base_url_fingerprint or "endpoint_models",
                        checked_at=str(raw.get("discovered_at") or _CHECKED_DATE),
                        verification_type="metadata_endpoint_declaration",
                        verification_result="declared_by_endpoint",
                    )

        records: dict[str, CapabilityRecord] = {}
        for cap in ALL_CAPABILITY_NAMES:
            evidences: list[CapabilityEvidence] = []
            if official_seed is not None and cap in official_seed.capabilities:
                official_state = official_seed.capabilities[cap]
                if official_state is not CapabilitySupport.UNKNOWN:
                    evidences.append(
                        CapabilityEvidence(
                            capability=cap,
                            state=official_state,
                            evidence_type=CapabilityEvidenceType.OFFICIAL_DOC,
                            source=official_seed.source_label,
                            source_url_or_version=official_seed.doc_url,
                            checked_at=official_seed.checked_at or _CHECKED_DATE,
                            verification_type="official_documentation",
                            verification_result="documented",
                            known_limitations="; ".join(official_seed.known_limitations),
                        )
                    )
            if cap in discovered_map:
                evidences.append(discovered_map[cap])
            if cap in upstream_map:
                # Model-specific official docs take precedence over broad
                # provider/substring heuristics; only attach upstream heuristic
                # when official_seed did not already settle this capability.
                official_settled = (
                    official_seed is not None
                    and cap in official_seed.capabilities
                    and official_seed.capabilities[cap] is not CapabilitySupport.UNKNOWN
                )
                if not official_settled:
                    evidences.append(upstream_map[cap])
            if cap in user_override_map:
                evidences.append(
                    CapabilityEvidence(
                        capability=cap,
                        state=(
                            CapabilitySupport.SUPPORTED
                            if user_override_map[cap]
                            else CapabilitySupport.UNSUPPORTED
                        ),
                        evidence_type=CapabilityEvidenceType.USER_OVERRIDE,
                        source="model_catalog_user_override",
                        source_url_or_version=identity.canonical_key,
                        checked_at=datetime.now(timezone.utc).strftime("%Y-%m-%d"),
                        verification_type="user_manual_configuration",
                        verification_result="configured_by_user",
                    )
                )
            for rt_ev in runtime_list:
                if rt_ev.capability == cap:
                    evidences.append(rt_ev)

            # Runtime disablement recorded by provider_core after a real 400 rejection
            if cap == "structured_json_output" and is_response_format_disabled_at_runtime(
                provider_id, vendor_model
            ):
                evidences.append(
                    CapabilityEvidence(
                        capability=cap,
                        state=CapabilitySupport.UNSUPPORTED,
                        evidence_type=CapabilityEvidenceType.REAL_VENDOR_VERIFIED,
                        source="runtime_rejection_cache",
                        source_url_or_version=identity.base_url_fingerprint,
                        checked_at=_CHECKED_DATE,
                        verification_type="runtime_http_rejection",
                        verification_result="rejected_by_endpoint",
                    )
                )
            elif cap == "reasoning_mode" and is_reasoning_params_disabled_at_runtime(
                provider_id, vendor_model, base_url
            ):
                evidences.append(
                    CapabilityEvidence(
                        capability=cap,
                        state=CapabilitySupport.UNSUPPORTED,
                        evidence_type=CapabilityEvidenceType.REAL_VENDOR_VERIFIED,
                        source="runtime_rejection_cache",
                        source_url_or_version=identity.base_url_fingerprint,
                        checked_at=_CHECKED_DATE,
                        verification_type="runtime_http_rejection",
                        verification_result="rejected_by_endpoint",
                    )
                )

            records[cap] = _reconcile_capability(cap, evidences)

        # Resource limits: NULL when unknown — NEVER fill fallback constants as facts
        explicit_ctx = _coerce_positive_int_strict(
            raw.get("context_window") or raw.get("context_window_tokens")
        )
        known_ctx = known_context_window(vendor_model)
        if explicit_ctx is not None:
            ctx_val: int | None = explicit_ctx
            ctx_src: str | None = str(raw.get("context_window_source") or "catalog_configured")
        elif official_seed is not None and official_seed.context_window is not None:
            ctx_val = official_seed.context_window
            ctx_src = official_seed.source_label
        elif known_ctx is not None:
            ctx_val = known_ctx
            ctx_src = "deeptutor.context_window.KNOWN_CONTEXT_WINDOWS"
        else:
            ctx_val = None
            ctx_src = None

        max_output_tokens = _coerce_positive_int_strict(raw.get("max_output_tokens"))
        if max_output_tokens is None and official_seed is not None:
            max_output_tokens = official_seed.max_output_tokens

        emb_dims = _parse_supported_dimensions(raw)
        if emb_dims is None and official_seed is not None:
            emb_dims = official_seed.embedding_dimensions

        reasoning_params: tuple[str, ...] = ()
        if official_seed is not None and official_seed.reasoning_params:
            reasoning_params = official_seed.reasoning_params
        elif records["reasoning_mode"].state is CapabilitySupport.SUPPORTED:
            ctrl = resolve_reasoning_control(identity.provider_id, vendor_model)
            levels = ctrl.get("levels")
            if isinstance(levels, (list, tuple)) and levels:
                reasoning_params = tuple(str(lv) for lv in levels)
            elif ctrl.get("mode") and ctrl["mode"] != "none":
                reasoning_params = (str(ctrl["mode"]),)

        known_rate_limits = (
            dict(raw["known_rate_limits"]) if isinstance(raw.get("known_rate_limits"), dict) else None
        )

        limits = ModelResourceLimits(
            context_window=ctx_val,
            context_window_source=ctx_src,
            max_output_tokens=max_output_tokens,
            supported_embedding_dimensions=emb_dims,
            supported_reasoning_params=reasoning_params,
            known_rate_limits=known_rate_limits,
            budget_precision=identity.budget_precision,
        )

        # Pricing: NULL when unknown — NEVER treat unknown price as 0.0 (free)
        pricing_raw = raw.get("pricing") if isinstance(raw.get("pricing"), dict) else {}
        input_price = _coerce_float_or_none(pricing_raw.get("input_price", raw.get("input_price")))
        output_price = _coerce_float_or_none(pricing_raw.get("output_price", raw.get("output_price")))
        cache_price = _coerce_float_or_none(
            pricing_raw.get("cache_read_price", raw.get("cache_read_price"))
        )
        currency = pricing_raw.get("currency") or raw.get("currency")
        price_unit = pricing_raw.get("price_unit") or raw.get("price_unit")
        price_source = pricing_raw.get("price_source") or raw.get("price_source")
        price_checked_at = pricing_raw.get("price_checked_at") or raw.get("price_checked_at")

        if identity.status in {ModelStatus.DEPRECATED, ModelStatus.UNAVAILABLE}:
            availability_status = identity.status.value
        elif not is_configured:
            availability_status = "unconfigured"
        elif not identity.credentials_configured:
            availability_status = "missing_credentials"
        elif identity.status is ModelStatus.ACTIVE:
            availability_status = "available"
        else:
            availability_status = "unknown"

        user_routing_flag = raw.get("auto_routing_eligible")
        auto_eligible = (
            False
            if (not is_configured or availability_status != "available")
            else (
                bool(user_routing_flag)
                if isinstance(user_routing_flag, bool)
                else (
                    identity.status is ModelStatus.ACTIVE
                    and identity.credentials_configured
                    and availability_status == "available"
                )
            )
        )

        provider_meta = get_domestic_provider_meta(identity.provider_id)
        limitations: list[str] = []
        if official_seed:
            limitations.extend(official_seed.known_limitations)
        if provider_meta:
            for note in provider_meta.known_limitations:
                if note not in limitations:
                    limitations.append(note)
        known_errors = (
            tuple(str(item) for item in raw.get("known_errors", []) if item)
            if isinstance(raw.get("known_errors"), (list, tuple))
            else ()
        )

        cost_availability = ModelCostAvailability(
            input_price=input_price,
            output_price=output_price,
            cache_read_price=cache_price,
            currency=str(currency) if currency else None,
            price_unit=str(price_unit) if price_unit else None,
            price_source=str(price_source) if price_source else None,
            price_checked_at=str(price_checked_at) if price_checked_at else None,
            credentials_configured=identity.credentials_configured,
            auto_routing_eligible=auto_eligible,
            availability_status=availability_status,
            known_errors=known_errors,
            known_limitations=tuple(limitations),
        )

        supported_count = sum(
            1 for r in records.values() if r.state is CapabilitySupport.SUPPORTED
        )
        unsupported_count = sum(
            1 for r in records.values() if r.state is CapabilitySupport.UNSUPPORTED
        )
        unknown_count = sum(
            1 for r in records.values() if r.state is CapabilitySupport.UNKNOWN
        )
        conflicted_caps = [k for k, r in records.items() if r.conflicted]
        verified_vendor_caps = [k for k, r in records.items() if r.real_vendor_verified]
        return ModelCapabilityProfile(
            identity=identity,
            capabilities=records,
            limits=limits,
            cost_availability=cost_availability,
            summary={
                "supported_count": supported_count,
                "unsupported_count": unsupported_count,
                "unknown_count": unknown_count,
                "conflicted_capabilities": conflicted_caps,
                "real_vendor_verified_capabilities": verified_vendor_caps,
                "domestic_provider": provider_meta.display_name if provider_meta else None,
                "domestic_tier": provider_meta.tier if provider_meta else None,
                "configured": is_configured,
                "discovery_status": discovery_status,
            },
        )


_DEFAULT_REGISTRY = ModelCapabilityRegistry()


def get_capability_registry() -> ModelCapabilityRegistry:
    return _DEFAULT_REGISTRY


__all__ = [
    "ALL_CAPABILITY_NAMES",
    "CANONICAL_TO_CATALOG_CAPABILITY",
    "CATALOG_TO_CANONICAL_CAPABILITY",
    "CapabilityEvidence",
    "CapabilityEvidenceType",
    "CapabilityRecord",
    "CapabilitySupport",
    "IO_CAPABILITY_NAMES",
    "ModelCapabilityProfile",
    "ModelCapabilityRegistry",
    "ModelCostAvailability",
    "ModelResourceLimits",
    "OFFICIAL_MODEL_CAPABILITIES",
    "REASONING_INTERACTION_CAPABILITY_NAMES",
    "get_capability_registry",
]
