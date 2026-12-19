"""Request-parameter compatibility adaptation & required-capability preflight.

Distinguishes:
1. **Required capabilities** (explicitly requested by caller, or implicit via
   multimodal message blocks when strict preflight is active): missing support
   raises :class:`UnsupportedModelCapabilityError` instead of silently
   downgrading.
2. **Optional parameters** (``temperature``, ``top_p``, ``max_tokens`` vs
   ``max_completion_tokens``, ``reasoning``/``thinking``, ``response_format``,
   ``stream_options``): incompatible optional knobs are omitted or normalized
   without disguising an unsupported model as capable.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from deeptutor.services.llm.exceptions import LLMConfigError
from deeptutor.services.llm.reasoning_params import strip_reasoning_kwargs
from deeptutor.services.provider_registry import model_overrides_for

from .capability_registry import (
    CapabilityRecord,
    CapabilitySupport,
    ModelCapabilityProfile,
    get_capability_registry,
)


class UnsupportedModelCapabilityError(LLMConfigError):
    """Raised before network send when required model capabilities are unmet."""

    error_code = "model_capability_unsupported"
    retryable = False

    def __init__(
        self,
        message: str,
        *,
        provider_id: str,
        model_id: str,
        missing_capabilities: Sequence[str],
        reasons: Sequence[str],
        evidences: Mapping[str, Any] | None = None,
    ) -> None:
        super().__init__(
            message,
            details={
                "provider_id": provider_id,
                "model_id": model_id,
                "missing_capabilities": list(missing_capabilities),
                "reasons": list(reasons),
                "evidences": dict(evidences or {}),
            },
            provider=provider_id or None,
        )
        self.provider_id = provider_id
        self.model_id = model_id
        self.missing_capabilities = tuple(missing_capabilities)
        self.reasons = tuple(reasons)
        self.evidences = dict(evidences or {})


@dataclass
class ParameterAdaptationResult:
    """Output of parameter compatibility adaptation before API submission."""

    kwargs: dict[str, Any]
    dropped_optional_params: dict[str, str] = field(default_factory=dict)
    normalized_params: dict[str, str] = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)
    profile: ModelCapabilityProfile | None = None


def _detect_message_modalities(messages: Sequence[Mapping[str, Any]]) -> set[str]:
    modalities: set[str] = set()
    for msg in messages:
        if not isinstance(msg, Mapping):
            continue
        content = msg.get("content")
        if not isinstance(content, list):
            continue
        for block in content:
            if not isinstance(block, Mapping):
                continue
            btype = str(block.get("type") or "").strip().lower()
            if btype in {"image_url", "input_image", "image"}:
                modalities.add("image_input")
            elif btype in {"input_audio", "audio", "audio_url"}:
                modalities.add("audio_input")
            elif btype in {"video_url", "input_video", "video"}:
                modalities.add("video_input")
    return modalities


def _is_named_tool_choice(tool_choice: Any) -> bool:
    if not isinstance(tool_choice, Mapping):
        return False
    return bool(tool_choice.get("name") or (tool_choice.get("function") or {}).get("name"))


def _sampling_disallowed(
    provider_id: str,
    model_id: str,
    request_kwargs: Mapping[str, Any],
    spec: Any = None,
) -> tuple[bool, float | None]:
    """Check whether temperature/top_p must be suppressed or forced."""
    name = (model_id or "").strip().lower()
    base_name = name.removeprefix("openai/").rsplit("/", 1)[-1]
    overrides = model_overrides_for(model_id, spec)
    if "temperature" in overrides:
        forced = overrides["temperature"]
        return (forced is None, forced if isinstance(forced, (int, float)) else None)

    reasoning_active = bool(
        request_kwargs.get("reasoning_effort")
        or request_kwargs.get("reasoning")
        or request_kwargs.get("thinking")
        or request_kwargs.get("enable_thinking")
    )
    if "deepseek-reasoner" in base_name or (reasoning_active and "deepseek" in base_name):
        return True, None
    if any(token in base_name for token in ("gpt-5", "o1", "o3", "o4")):
        return True, None
    if base_name == "gpt-6" or base_name.startswith(("gpt-6-", "gpt-6.")):
        return True, None
    return False, None


def _evidence_summary(record: CapabilityRecord | None) -> list[dict[str, Any]]:
    if record is None:
        return []
    return [item.to_dict() for item in record.evidences]


def validate_required_capabilities(
    *,
    provider_id: str,
    model_id: str,
    messages: Sequence[Mapping[str, Any]] | None = None,
    tools: Sequence[Any] | None = None,
    tool_choice: Any = None,
    response_format: Any = None,
    streaming: bool | None = None,
    required_capabilities: Iterable[str] = (),
    require_verified: bool = False,
    enforce_implicit_modalities: bool = True,
    profile: ModelCapabilityProfile | None = None,
    profile_id: str = "",
    base_url: str = "",
    raw_model: dict[str, Any] | None = None,
) -> tuple[ModelCapabilityProfile, list[str], list[str]]:
    """Validate all explicit and inferred required capabilities before any network send."""
    _ = response_format  # reserved for callers passing explicit schema/format context
    resolved_profile = profile or get_capability_registry().resolve(
        provider_id=provider_id,
        model_id=model_id,
        profile_id=profile_id,
        service_type="llm",
        raw_model=raw_model,
        base_url=base_url,
    )
    required: list[str] = []
    for item in required_capabilities:
        cap = str(item or "").strip()
        if cap and cap not in required:
            required.append(cap)

    if enforce_implicit_modalities and messages is not None:
        for modality in sorted(_detect_message_modalities(messages)):
            if modality not in required:
                required.append(modality)

    if tools and (tool_choice == "required" or _is_named_tool_choice(tool_choice)):
        if "tool_calling" not in required:
            required.append("tool_calling")

    if streaming and "streaming_output" in required_capabilities and "streaming_output" not in required:
        required.append("streaming_output")

    warnings: list[str] = []
    missing: list[str] = []
    reasons: list[str] = []
    evidence_map: dict[str, Any] = {}
    for cap in required:
        record = resolved_profile.capabilities.get(cap)
        state = record.state if record is not None else CapabilitySupport.UNKNOWN
        if state is CapabilitySupport.UNSUPPORTED:
            missing.append(cap)
            reasons.append(
                f"Model '{model_id}' on provider '{provider_id}' does not support required capability '{cap}'."
            )
            evidence_map[cap] = _evidence_summary(record)
        elif state is CapabilitySupport.UNKNOWN:
            if require_verified:
                missing.append(cap)
                reasons.append(
                    f"Capability '{cap}' is UNKNOWN (unverified) for '{model_id}' on '{provider_id}'."
                )
                evidence_map[cap] = _evidence_summary(record)
            else:
                warnings.append(
                    f"Required capability '{cap}' is UNKNOWN for '{model_id}' on '{provider_id}'; sending without verified guarantee."
                )

    if missing:
        raise UnsupportedModelCapabilityError(
            " ".join(reasons),
            provider_id=provider_id,
            model_id=model_id,
            missing_capabilities=missing,
            reasons=reasons,
            evidences=evidence_map,
        )

    return resolved_profile, required, warnings


def adapt_chat_request_parameters(
    request_kwargs: Mapping[str, Any],
    *,
    provider_id: str,
    model_id: str,
    profile: ModelCapabilityProfile | None = None,
    profile_id: str = "",
    spec: Any = None,
    required_capabilities: Iterable[str] = (),
    streaming: bool | None = None,
    require_verified: bool = False,
    enforce_implicit_modalities: bool = True,
    base_url: str = "",
    raw_model: dict[str, Any] | None = None,
) -> ParameterAdaptationResult:
    """Validate required capabilities and adapt optional parameters safely.

    Args:
        request_kwargs: Draft OpenAI-compatible payload kwargs.
        provider_id: Canonical or configured provider binding.
        model_id: Vendor model ID or catalog model ID.
        profile: Optional pre-resolved :class:`ModelCapabilityProfile`.
        profile_id: Optional catalog profile ID scoping capability overrides.
        spec: Optional upstream ``ProviderSpec``.
        required_capabilities: Task-essential capability names (e.g., ``tool_calling``,
            ``reasoning_mode``, ``image_input``, ``structured_json_output``).
        streaming: Whether the request runs in streaming mode.
        require_verified: If True, reject ``UNKNOWN`` capabilities for required items
            instead of only ``UNSUPPORTED``.
        enforce_implicit_modalities: Reject ``UNSUPPORTED`` image/audio/video messages
            instead of pretending a text model supports multimodal input.
    """
    adapted = dict(request_kwargs)
    dropped: dict[str, str] = {}
    normalized: dict[str, str] = {}

    messages = adapted.get("messages")
    resolved_profile, required, warnings = validate_required_capabilities(
        provider_id=provider_id,
        model_id=model_id,
        messages=messages if isinstance(messages, Sequence) else None,
        tools=adapted.get("tools") if isinstance(adapted.get("tools"), Sequence) else None,
        tool_choice=adapted.get("tool_choice"),
        response_format=adapted.get("response_format"),
        streaming=bool(adapted.get("stream") if streaming is None else streaming),
        required_capabilities=required_capabilities,
        require_verified=require_verified,
        enforce_implicit_modalities=enforce_implicit_modalities,
        profile=profile,
        profile_id=profile_id,
        base_url=base_url,
        raw_model=raw_model,
    )

    # 2. Validate streaming & stream_options
    is_stream = bool(adapted.get("stream") if streaming is None else streaming)
    if not is_stream and "stream_options" in adapted:
        adapted.pop("stream_options", None)
        dropped["stream_options"] = "omitted_when_not_streaming"
    elif is_stream and spec is not None and not getattr(spec, "supports_stream_options", True):
        if "stream_options" in adapted:
            adapted.pop("stream_options", None)
            dropped["stream_options"] = "provider_does_not_support_stream_options"

    # 3. Validate max_tokens vs max_completion_tokens
    use_max_completion = bool(spec and getattr(spec, "supports_max_completion_tokens", False))
    if use_max_completion and "max_tokens" in adapted and "max_completion_tokens" not in adapted:
        adapted["max_completion_tokens"] = adapted.pop("max_tokens")
        normalized["max_tokens"] = "max_completion_tokens"
    elif not use_max_completion and "max_completion_tokens" in adapted and "max_tokens" not in adapted:
        adapted["max_tokens"] = adapted.pop("max_completion_tokens")
        normalized["max_completion_tokens"] = "max_tokens"

    # 4. Reasoning/thinking parameters (only omit if model is known UNSUPPORTED)
    reasoning_record = resolved_profile.capabilities.get("reasoning_mode")
    if reasoning_record is not None and reasoning_record.state is CapabilitySupport.UNSUPPORTED:
        stripped = strip_reasoning_kwargs(adapted)
        removed_keys = [k for k in adapted if k not in stripped]
        for key in removed_keys:
            dropped[key] = "reasoning_mode_unsupported_by_model"
        adapted = stripped

    # 5. Sampling knobs (temperature / top_p)
    disallow_sampling, forced_temp = _sampling_disallowed(provider_id, model_id, adapted, spec=spec)
    if disallow_sampling:
        if "temperature" in adapted:
            adapted.pop("temperature", None)
            dropped["temperature"] = "model_or_reasoning_mode_rejects_temperature"
        if "top_p" in adapted:
            adapted.pop("top_p", None)
            dropped["top_p"] = "model_or_reasoning_mode_rejects_top_p"
    elif forced_temp is not None and "temperature" in adapted:
        if adapted["temperature"] != forced_temp:
            adapted["temperature"] = forced_temp
            normalized["temperature"] = f"forced:{forced_temp}"

    # 6. Optional response_format
    if "response_format" in adapted and "structured_json_output" not in required:
        json_record = resolved_profile.capabilities.get("structured_json_output")
        if json_record is not None and json_record.state is CapabilitySupport.UNSUPPORTED:
            adapted.pop("response_format", None)
            dropped["response_format"] = "structured_json_output_unsupported_by_provider_or_model"

    # 7. Optional tools / tool_choice when caller explicitly did not mark tools required
    if "tools" in adapted and "tool_calling" not in required:
        tools_record = resolved_profile.capabilities.get("tool_calling")
        if tools_record is not None and tools_record.state is CapabilitySupport.UNSUPPORTED:
            adapted.pop("tools", None)
            adapted.pop("tool_choice", None)
            dropped["tools"] = "optional_tools_unsupported_by_model"
            dropped["tool_choice"] = "optional_tools_unsupported_by_model"

    # 8. DeepSeek / thinking tool_choice softening
    if (
        _is_named_tool_choice(adapted.get("tool_choice"))
        and "deepseek" in resolved_profile.identity.provider_id
        and resolved_profile.state_of("reasoning_mode") is CapabilitySupport.SUPPORTED
    ):
        adapted["tool_choice"] = "required"
        normalized["tool_choice"] = "softened_named_to_required_for_thinking_mode"

    return ParameterAdaptationResult(
        kwargs=adapted,
        dropped_optional_params=dropped,
        normalized_params=normalized,
        warnings=warnings,
        profile=resolved_profile,
    )


__all__ = [
    "ParameterAdaptationResult",
    "UnsupportedModelCapabilityError",
    "adapt_chat_request_parameters",
    "validate_required_capabilities",
]
