"""Image upload security, preprocessing and optional OCR for multimodal turns.

Public facade for Phase 02.8. The module is deliberately dependency-light:
Pillow and numpy are required, while OCR engines are optional adapters that
never auto-install or fetch anything from the network.
"""

from __future__ import annotations

from deeptutor.services.multimodal.contract import (
    CONTRACT_VERSION,
    SOURCE_KINDS,
    build_image_meta,
    ocr_context_block,
    validate_meta,
)
from deeptutor.services.multimodal.image_preprocess import (
    PreparedImage,
    assess_quality,
    prepare_vision_image,
)
from deeptutor.services.multimodal.image_security import (
    ImageInfo,
    ImageLimits,
    ImageValidationError,
    canonical_base64_text,
    decode_base64_image,
    enforce_image_batch,
    estimate_decoded_bytes,
    inspect_image,
    is_image_record,
    preflight_encoded_image,
    preflight_image_batch,
    summarize_batch,
)
from deeptutor.services.multimodal.ocr_adapter import (
    OCRResult,
    OCRStatus,
    get_ocr_capability,
    run_ocr,
)

__all__ = [
    "CONTRACT_VERSION",
    "SOURCE_KINDS",
    "ImageInfo",
    "ImageLimits",
    "ImageValidationError",
    "OCRResult",
    "OCRStatus",
    "PreparedImage",
    "assess_quality",
    "build_image_meta",
    "canonical_base64_text",
    "decode_base64_image",
    "enforce_image_batch",
    "estimate_decoded_bytes",
    "get_ocr_capability",
    "inspect_image",
    "is_image_record",
    "ocr_context_block",
    "preflight_encoded_image",
    "preflight_image_batch",
    "prepare_vision_image",
    "run_ocr",
    "summarize_batch",
    "validate_meta",
]
