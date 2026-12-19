"""Phase 02.8 vision capability gate.

Fail-closed preflight for turns that carry image attachments:

- A model explicitly declared text-only (``supports_vision=False``) is blocked
  *before* the HTTP request, with a user-facing capability error. Images are
  never silently removed and no text-only answer is allowed to masquerade as a
  visual reading.
- An undeclared capability (``None``) is not treated as supported either; the
  user must pick a declared vision model (or enable Vision explicitly in the
  model catalog) before retrying.
- Declared vision models pass through unchanged, preserving upstream
  multimodal message construction.

Pure, side-effect-free helpers so the gate can be tested without a provider.
"""

from __future__ import annotations

from typing import Any, Iterable

from .capabilities import catalog_capability_override


class VisionCapabilityError(Exception):
    """Raised when a turn carries images but the selected model cannot read them."""

    error_code = "vision_capability_required"
    retryable = False

    def __init__(
        self,
        message: str,
        *,
        code: str,
        provider: str,
        model: str,
        state: str,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.provider = provider
        self.model = model
        self.state = state


def _is_image_attachment(attachment: Any) -> bool:
    kind = str(getattr(attachment, "type", "") or "").strip().lower()
    mime = str(getattr(attachment, "mime_type", "") or "").strip().lower()
    return kind == "image" or mime.startswith("image/")


def image_attachment_count(attachments: Iterable[Any] | None) -> int:
    if not attachments:
        return 0
    return sum(1 for attachment in attachments if _is_image_attachment(attachment))


def _has_model_level_support(record: Any) -> bool:
    """Whether a ``SUPPORTED`` record is backed by model-level evidence.

    Provider-wide generalisation (``PROVIDER_CAPABILITIES[...]``) is not a
    model declaration: an unregistered model hosted by a vision-capable
    provider must not be promoted to SUPPORTED on that basis.
    """
    from .capability_registry import CapabilityEvidenceType, CapabilitySupport

    evidences = getattr(record, "evidences", ()) or ()
    for evidence in evidences:
        if getattr(evidence, "state", None) is not CapabilitySupport.SUPPORTED:
            continue
        evidence_type = getattr(evidence, "evidence_type", None)
        if evidence_type in (
            CapabilityEvidenceType.OFFICIAL_DOC,
            CapabilityEvidenceType.USER_OVERRIDE,
            CapabilityEvidenceType.REAL_VENDOR_VERIFIED,
        ):
            return True
        if evidence_type is CapabilityEvidenceType.UPSTREAM_BUILTIN and str(
            getattr(evidence, "source_url_or_version", "")
        ).startswith("MODEL_OVERRIDES["):
            return True
    return False


def vision_support_state(provider: str | None, model: str | None) -> str:
    """Return ``SUPPORTED`` / ``UNSUPPORTED`` / ``UNKNOWN`` for this model.

    Resolution order (Phase 02.8-R1):

    1. An explicit per-model catalog declaration wins.
    2. The capability registry resolves the exact model. Only model-level
       evidence may produce ``SUPPORTED``; provider-level generalisation stays
       ``UNKNOWN``.
    3. Any registry failure is fail-closed and returns ``UNKNOWN`` — the gate
       never falls back to static provider tables.
    """
    binding = (provider or "openai").strip().lower()
    model_id = (model or "").strip()
    declared = catalog_capability_override(binding, model_id, "supports_vision")
    if isinstance(declared, bool):
        return "SUPPORTED" if declared else "UNSUPPORTED"

    try:
        from .capability_registry import CapabilitySupport, get_capability_registry

        profile = get_capability_registry().resolve(
            provider_id=binding,
            model_id=model_id,
            profile_id="",
            apply_discovery_cache=False,
        )
    except Exception:
        # Fail closed: an unavailable registry must never upgrade an unknown
        # model to "supported".
        return "UNKNOWN"

    record = getattr(profile, "capabilities", {}).get("image_input")
    if record is None:
        return "UNKNOWN"

    state = record.state
    if state is CapabilitySupport.UNSUPPORTED:
        return "UNSUPPORTED"
    if state is CapabilitySupport.SUPPORTED and _has_model_level_support(record):
        return "SUPPORTED"
    return "UNKNOWN"


def assert_vision_capability(
    attachments: Iterable[Any] | None,
    *,
    provider: str | None,
    model: str | None,
) -> str:
    """Validate that the selected model may receive the turn's images.

    Returns the resolved state for metadata/logging. Raises
    :class:`VisionCapabilityError` with a bilingual, actionable message when
    the turn cannot be sent without violating the multimodal contract.
    """
    count = image_attachment_count(attachments)
    if count == 0:
        return vision_support_state(provider, model)

    state = vision_support_state(provider, model)
    if state == "SUPPORTED":
        return state

    provider_label = str(provider or "openai")
    model_label = str(model or "unknown")
    if state == "UNSUPPORTED":
        code = "vision_capability_unsupported"
        message = (
            f"当前模型 {provider_label}:{model_label} 不支持图片输入（image_input=UNSUPPORTED）。"
            "请在模型设置中选择支持视觉的模型（例如 qwen-vl-max），或移除图片后重试。 "
            f"The selected model does not accept image input; choose a vision-capable model "
            f"or remove the {count} image attachment(s) and retry."
        )
    else:
        code = "vision_capability_unknown"
        message = (
            f"无法确认当前模型 {provider_label}:{model_label} 是否支持图片输入（image_input=UNKNOWN）。"
            "请选择已声明视觉能力的模型，或在模型设置中显式启用 Vision 后重试。 "
            "Unknown vision capability is not treated as supported; declare Vision explicitly "
            "in the model settings before sending images."
        )
    raise VisionCapabilityError(
        message,
        code=code,
        provider=provider_label,
        model=model_label,
        state=state,
    )


__all__ = [
    "VisionCapabilityError",
    "assert_vision_capability",
    "image_attachment_count",
    "vision_support_state",
]
