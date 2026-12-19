"""Optional OCR adapter.

OCR engines are never installed or downloaded automatically. The capability
probe only inspects what is already importable and, for pytesseract, whether
the external ``tesseract`` binary exists on PATH.

When no engine is usable, ``run_ocr`` returns an ``UNAVAILABLE`` result with
empty text; it never fabricates recognition output.
"""

from __future__ import annotations

import importlib.util
import io
import shutil
from dataclasses import dataclass
from enum import Enum


class OCRStatus(str, Enum):
    AVAILABLE = "available"
    UNAVAILABLE = "unavailable"


@dataclass(frozen=True)
class OCRResult:
    text: str
    status: OCRStatus
    engine: str
    detail: str


def _module_available(name: str) -> bool:
    try:
        return importlib.util.find_spec(name) is not None
    except (ImportError, ValueError):
        return False


def get_ocr_capability() -> dict:
    """Report which optional OCR engines are ready without side effects."""
    candidates = {
        "pytesseract": _module_available("pytesseract"),
        "rapidocr": _module_available("rapidocr"),
        "paddleocr": _module_available("paddleocr"),
    }
    tesseract_binary = shutil.which("tesseract")

    if candidates["pytesseract"] and tesseract_binary:
        return {
            "available": True,
            "engine": "pytesseract",
            "reason": "pytesseract module and tesseract binary are available",
            "candidates": candidates,
            "tesseract_binary": tesseract_binary,
        }

    if candidates["pytesseract"] and not tesseract_binary:
        reason = "pytesseract is installed but the tesseract binary is missing"
    else:
        reason = "no supported OCR engine is installed (pytesseract/rapidocr/paddleocr)"

    return {
        "available": False,
        "engine": "",
        "reason": reason,
        "candidates": candidates,
        "tesseract_binary": tesseract_binary,
    }


def run_ocr(image_bytes: bytes, *, lang: str = "ch") -> OCRResult:
    """Run real OCR only when pytesseract and the tesseract binary exist."""
    capability = get_ocr_capability()
    if not capability["available"]:
        return OCRResult(
            text="",
            status=OCRStatus.UNAVAILABLE,
            engine=capability.get("engine", ""),
            detail=capability["reason"],
        )

    try:
        import pytesseract
        from PIL import Image

        with Image.open(io.BytesIO(image_bytes)) as image:
            text = pytesseract.image_to_string(image, lang=lang)
    except Exception as exc:  # never echo payloads; class name only
        return OCRResult(
            text="",
            status=OCRStatus.UNAVAILABLE,
            engine="pytesseract",
            detail=f"pytesseract failed: {type(exc).__name__}",
        )

    return OCRResult(
        text=text or "",
        status=OCRStatus.AVAILABLE,
        engine="pytesseract",
        detail=f"lang={lang}",
    )
