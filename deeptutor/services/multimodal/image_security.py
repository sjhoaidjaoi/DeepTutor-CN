"""Upload-time image validation: magic bytes, limits and metadata probing.

The real container format is decided from magic bytes, never from a filename
extension or a client-declared MIME type. Validation happens in two stages so
that decompression bombs are rejected before any full pixel decode:

1. ``Image.verify()`` checks container integrity without materialising pixels.
2. The file is reopened and ``width * height`` is compared with ``max_pixels``.

Error objects only ever expose a short code, the filename and the byte size --
never raw image bytes or base64 payloads.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import io
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from PIL import Image, UnidentifiedImageError

_MIME_BY_FORMAT: dict[str, str] = {
    "JPEG": "image/jpeg",
    "PNG": "image/png",
    "WEBP": "image/webp",
    "GIF": "image/gif",
    "BMP": "image/bmp",
    "TIFF": "image/tiff",
    "HEIF": "image/heic",
}

_FORMAT_BY_EXT: dict[str, str] = {
    ".jpg": "JPEG",
    ".jpeg": "JPEG",
    ".jpe": "JPEG",
    ".jfif": "JPEG",
    ".png": "PNG",
    ".webp": "WEBP",
    ".gif": "GIF",
    ".bmp": "BMP",
    ".tif": "TIFF",
    ".tiff": "TIFF",
    ".heic": "HEIF",
    ".heif": "HEIF",
}

_MIME_ALIASES: dict[str, str] = {
    "image/jpg": "image/jpeg",
    "image/pjpeg": "image/jpeg",
    "image/x-png": "image/png",
    "image/x-webp": "image/webp",
}


@dataclass(frozen=True)
class ImageLimits:
    """Hard caps applied to every uploaded image and to a whole batch."""

    max_bytes: int = 10 * 1024 * 1024
    max_pixels: int = 40_000_000
    min_side: int = 16
    max_side: int = 8192
    allowed_formats: tuple[str, ...] = ("JPEG", "PNG", "WEBP")
    max_images: int = 6
    max_total_bytes: int = 25 * 1024 * 1024


class ImageValidationError(Exception):
    """Validation failure carrying a stable machine-readable ``code``.

    ``str(exc)`` intentionally contains only the error code, filename and byte
    size. It must never contain the image payload (raw bytes or base64).
    """

    def __init__(
        self,
        code: str,
        *,
        filename: str = "",
        size: int | None = None,
        detail: str = "",
    ) -> None:
        self.code = code
        self.filename = filename
        self.size = size
        self.detail = detail
        # Surface a stable turn-level failure code to the executor, which reads
        # ``error_code`` from escaping exceptions.
        self.error_code = f"image_{str(code).lower()}"
        self.retryable = False
        safe_name = filename or "<unnamed>"
        size_text = f"{size} bytes" if size is not None else "unknown size"
        message = f"[{code}] {safe_name} ({size_text})"
        if detail:
            message = f"{message}: {detail}"
        super().__init__(message)


@dataclass(frozen=True)
class ImageInfo:
    """Metadata extracted without trusting client-supplied headers."""

    mime_type: str
    format: str
    width: int
    height: int
    bytes: int
    sha256: str
    has_exif: bool
    exif_orientation: int | None
    gps_present: bool


def _detect_format(data: bytes) -> str | None:
    """Return the real container format from magic bytes.

    Unknown signatures return ``None`` (treated as corrupt input). Recognised
    but disallowed formats are returned so the caller can report
    ``UNSUPPORTED_FORMAT`` instead of a generic corruption error.
    """
    if data.startswith(b"\xff\xd8\xff"):
        return "JPEG"
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "PNG"
    if len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "WEBP"
    if data[:6] in (b"GIF87a", b"GIF89a"):
        return "GIF"
    if data[:2] == b"BM":
        return "BMP"
    if data[:4] in (b"II*\x00", b"MM\x00*"):
        return "TIFF"
    if len(data) >= 12 and data[4:12] in (
        b"ftypheic",
        b"ftypheix",
        b"ftyphevc",
        b"ftypmif1",
    ):
        return "HEIF"
    return None


def _check_declared_metadata(
    *, format_name: str, filename: str, declared_mime: str, size: int
) -> None:
    """Reject obvious client-side spoofing of MIME type or extension."""
    actual_mime = _MIME_BY_FORMAT[format_name]

    declared = (declared_mime or "").split(";", 1)[0].strip().lower()
    if declared.startswith("image/"):
        declared = _MIME_ALIASES.get(declared, declared)
        if declared != actual_mime:
            raise ImageValidationError(
                "MIME_MISMATCH",
                filename=filename,
                size=size,
                detail=f"declared {declared} but content is {actual_mime}",
            )

    suffix = Path(filename).suffix.lower() if filename else ""
    ext_format = _FORMAT_BY_EXT.get(suffix)
    if ext_format is not None and ext_format != format_name:
        raise ImageValidationError(
            "MIME_MISMATCH",
            filename=filename,
            size=size,
            detail=f"extension {suffix} does not match {actual_mime}",
        )


def _read_exif(img: Image.Image) -> tuple[bool, int | None, bool]:
    """Return ``(has_exif, orientation, gps_present)`` from an open image."""
    try:
        exif = img.getexif()
        exif_dict = dict(exif)
    except Exception:  # pragma: no cover - Pillow metadata edge cases
        return False, None, False

    orientation = exif_dict.get(274)
    exif_orientation = int(orientation) if isinstance(orientation, int) else None

    gps_present = False
    if 34853 in exif_dict:
        try:
            gps_present = bool(exif.get_ifd(34853))
        except Exception:
            gps_present = True

    return bool(exif_dict), exif_orientation, gps_present


def inspect_image(
    data: bytes,
    *,
    filename: str,
    declared_mime: str = "",
    limits: ImageLimits = ImageLimits(),
) -> ImageInfo:
    """Validate ``data`` and return trusted metadata.

    The order is: size -> magic bytes -> declared MIME / extension ->
    container verify -> dimensions and pixel budget. A full pixel decode is
    never performed here.
    """
    size = len(data) if data else 0
    if size == 0:
        raise ImageValidationError("EMPTY_FILE", filename=filename, size=0)

    if size > limits.max_bytes:
        raise ImageValidationError(
            "FILE_TOO_LARGE",
            filename=filename,
            size=size,
            detail=f"limit {limits.max_bytes} bytes",
        )

    format_name = _detect_format(data)
    if format_name is None:
        raise ImageValidationError("CORRUPT_IMAGE", filename=filename, size=size)

    allowed = {fmt.upper() for fmt in limits.allowed_formats}
    if format_name.upper() not in allowed:
        raise ImageValidationError(
            "UNSUPPORTED_FORMAT",
            filename=filename,
            size=size,
            detail=f"{format_name} is not in {limits.allowed_formats}",
        )

    _check_declared_metadata(
        format_name=format_name,
        filename=filename,
        declared_mime=declared_mime,
        size=size,
    )

    try:
        with Image.open(io.BytesIO(data)) as probe:
            probe.verify()
    except Image.DecompressionBombError as exc:
        raise ImageValidationError(
            "PIXEL_LIMIT_EXCEEDED",
            filename=filename,
            size=size,
            detail="Pillow decompression bomb guard",
        ) from exc
    except (UnidentifiedImageError, OSError, SyntaxError, ValueError) as exc:
        raise ImageValidationError(
            "CORRUPT_IMAGE", filename=filename, size=size
        ) from exc

    try:
        with Image.open(io.BytesIO(data)) as img:
            width, height = img.size
            pillow_format = (img.format or "").upper()
            has_exif, orientation, gps_present = _read_exif(img)
    except Image.DecompressionBombError as exc:
        raise ImageValidationError(
            "PIXEL_LIMIT_EXCEEDED",
            filename=filename,
            size=size,
            detail="Pillow decompression bomb guard",
        ) from exc
    except (UnidentifiedImageError, OSError, SyntaxError, ValueError) as exc:
        raise ImageValidationError(
            "CORRUPT_IMAGE", filename=filename, size=size
        ) from exc

    compatible = {format_name.upper(), "MPO"} if format_name == "JPEG" else {format_name.upper()}
    if pillow_format and pillow_format not in compatible:
        raise ImageValidationError(
            "CORRUPT_IMAGE",
            filename=filename,
            size=size,
            detail="container format does not match magic bytes",
        )

    if width <= 0 or height <= 0:
        raise ImageValidationError("CORRUPT_IMAGE", filename=filename, size=size)

    if width * height > limits.max_pixels:
        raise ImageValidationError(
            "PIXEL_LIMIT_EXCEEDED",
            filename=filename,
            size=size,
            detail=f"{width}x{height} exceeds {limits.max_pixels} pixels",
        )

    if width < limits.min_side or height < limits.min_side:
        raise ImageValidationError(
            "DIMENSION_TOO_SMALL",
            filename=filename,
            size=size,
            detail=f"{width}x{height} below min side {limits.min_side}",
        )

    if width > limits.max_side or height > limits.max_side:
        raise ImageValidationError(
            "DIMENSION_TOO_LARGE",
            filename=filename,
            size=size,
            detail=f"{width}x{height} above max side {limits.max_side}",
        )

    return ImageInfo(
        mime_type=_MIME_BY_FORMAT[format_name],
        format=format_name,
        width=width,
        height=height,
        bytes=size,
        sha256=hashlib.sha256(data).hexdigest(),
        has_exif=has_exif,
        exif_orientation=orientation,
        gps_present=gps_present,
    )


def is_image_record(record: Any) -> bool:
    """Whether an attachment record should be treated as an image.

    The client-declared ``type`` / ``mime_type`` only decide *routing* here;
    the real format is always re-derived from magic bytes by
    :func:`inspect_image`.
    """
    if not isinstance(record, dict):
        return False
    kind = str(record.get("type", "") or "").strip().lower()
    mime = str(record.get("mime_type", "") or "").strip().lower()
    return kind == "image" or mime.startswith("image/")


_B64_ALPHABET = frozenset(
    "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/"
)


def _strip_and_validate_data_url(text: str, *, filename: str) -> str:
    """Split a Data URI, keeping only the ``;base64`` form.

    Percent-encoded Data URIs are not base64 and are refused rather than being
    handed to a decoder that would silently ignore their payload.
    """
    raw = str(text or "")
    if not raw.startswith("data:"):
        return raw
    header, sep, payload = raw.partition(",")
    if not sep:
        raise ImageValidationError(
            "NON_CANONICAL_BASE64",
            filename=filename,
            detail="malformed data URI: missing payload separator",
        )
    if ";base64" not in header.lower():
        raise ImageValidationError(
            "NON_CANONICAL_BASE64",
            filename=filename,
            detail="data URI is not base64-encoded",
        )
    return payload


def canonical_base64_text(encoded: str, *, filename: str = "") -> str:
    """Validate base64 structure and return the canonical payload text.

    Checks (all cheap, no decoding):

    * only the base64 alphabet, ``=`` permitted at the end only;
    * at most two padding characters (extra padding is refused instead of being
      ignored by the decoder);
    * the total length is a multiple of four.

    ``estimate_decoded_bytes`` used to subtract *every* ``=`` it found, so
    ``b64encode(x) + "=" * 100`` produced a size estimate below the real decode
    size and slipped past the per-image cap. Strict structure validation closes
    that gap: with a canonical payload the decoded size is exact, not bounded.
    """
    text = _strip_and_validate_data_url(encoded, filename=filename)
    if not text:
        return ""

    core = text.rstrip("=")
    padding = len(text) - len(core)

    if "=" in core:
        raise ImageValidationError(
            "NON_CANONICAL_BASE64",
            filename=filename,
            detail="padding characters may only appear at the end",
        )
    if padding > 2:
        raise ImageValidationError(
            "NON_CANONICAL_BASE64",
            filename=filename,
            detail=f"{padding} trailing padding characters (at most 2 allowed)",
        )
    if len(text) % 4 != 0:
        raise ImageValidationError(
            "NON_CANONICAL_BASE64",
            filename=filename,
            detail="encoded length is not a multiple of 4 (truncated payload)",
        )
    for index, char in enumerate(core):
        if char not in _B64_ALPHABET:
            raise ImageValidationError(
                "NON_CANONICAL_BASE64",
                filename=filename,
                detail=f"invalid base64 character at offset {index}",
            )
    return text


def estimate_decoded_bytes(encoded: str, *, filename: str = "") -> int:
    """Exact decoded size of a canonical payload, computed without decoding.

    Structural validation runs first, so an over-padded or otherwise
    non-canonical encoding is refused before it can distort the size estimate.
    """
    text = canonical_base64_text(encoded, filename=filename)
    if not text:
        return 0
    padding = len(text) - len(text.rstrip("="))
    return (len(text) * 3) // 4 - padding


def decode_base64_image(
    encoded: str,
    *,
    filename: str = "",
    limits: ImageLimits = ImageLimits(),
) -> bytes:
    """Strictly decode an image payload and re-verify its real size.

    The decoded byte count must equal the preflight estimate and the canonical
    re-encoding must reproduce the input, so a payload cannot be smuggled
    through with ignored characters, extra padding or non-canonical tail bits.
    """
    text = canonical_base64_text(encoded, filename=filename)
    if not text:
        return b""
    expected = estimate_decoded_bytes(text, filename=filename)
    if expected > limits.max_bytes:
        raise ImageValidationError(
            "FILE_TOO_LARGE",
            filename=filename,
            size=expected,
            detail=f"base64 payload exceeds {limits.max_bytes} bytes before decoding",
        )
    try:
        raw = base64.b64decode(text, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise ImageValidationError(
            "NON_CANONICAL_BASE64",
            filename=filename,
            detail="payload does not decode under strict base64 rules",
        ) from exc
    if len(raw) != expected:
        raise ImageValidationError(
            "NON_CANONICAL_BASE64",
            filename=filename,
            size=len(raw),
            detail=(
                f"decoded {len(raw)} bytes but preflight accounted for {expected}"
            ),
        )
    if base64.b64encode(raw).decode("ascii") != text:
        raise ImageValidationError(
            "NON_CANONICAL_BASE64",
            filename=filename,
            size=len(raw),
            detail="encoding is not the canonical form of the decoded bytes",
        )
    return raw


def preflight_encoded_image(
    encoded: str,
    *,
    filename: str = "",
    limits: ImageLimits = ImageLimits(),
) -> int:
    """Reject an oversized or non-canonical base64 payload *before* decoding it."""
    estimate = estimate_decoded_bytes(encoded, filename=filename)
    if estimate > limits.max_bytes:
        raise ImageValidationError(
            "FILE_TOO_LARGE",
            filename=filename,
            size=estimate,
            detail=f"base64 payload exceeds {limits.max_bytes} bytes before decoding",
        )
    return estimate


def preflight_image_batch(
    records: Any,
    limits: ImageLimits = ImageLimits(),
    *,
    url_size_resolver: Any = None,
) -> dict:
    """Whole-batch pre-check over raw attachment records.

    Runs before any base64 decode, any persistence and any model request, so an
    over-limit batch is rejected as a whole instead of leaving a partially
    uploaded turn behind.

    ``url_size_resolver`` lets the caller contribute the *real* size of an
    already-hosted attachment. Without it, a URL image could be counted as zero
    bytes and three 9 MiB files would pass a 25 MiB batch cap; a URL image that
    cannot be accounted for therefore fails closed.
    """
    image_records = [record for record in (records or []) if is_image_record(record)]
    reasons: list[str] = []
    oversized: list[str] = []
    unaccounted: list[str] = []
    total_bytes = 0

    for record in image_records:
        filename = str(record.get("filename") or "")
        encoded = str(record.get("base64") or "")
        if encoded:
            estimate = estimate_decoded_bytes(encoded, filename=filename)
        elif url_size_resolver is not None and record.get("url"):
            estimate = url_size_resolver(record)
            if estimate is None:
                # Trusted attachment whose file is gone: nothing will be sent.
                continue
            estimate = int(estimate)
        elif record.get("url"):
            unaccounted.append(filename or "<unnamed>")
            continue
        else:
            continue
        if estimate > limits.max_bytes:
            oversized.append(filename or "<unnamed>")
        total_bytes += estimate

    exceeds_count = len(image_records) > limits.max_images
    exceeds_single = bool(oversized)
    exceeds_total_bytes = total_bytes > limits.max_total_bytes
    has_unaccounted = bool(unaccounted)

    if exceeds_count:
        reasons.append("TOO_MANY_IMAGES")
    if exceeds_single:
        reasons.append("FILE_TOO_LARGE")
    if exceeds_total_bytes:
        reasons.append("TOTAL_BYTES_EXCEEDED")
    if has_unaccounted:
        reasons.append("UNVERIFIED_IMAGE_SOURCE")

    return {
        "count": len(image_records),
        "total_bytes": total_bytes,
        "max_images": limits.max_images,
        "max_bytes": limits.max_bytes,
        "max_total_bytes": limits.max_total_bytes,
        "oversized": oversized,
        "unaccounted": unaccounted,
        "exceeds_count": exceeds_count,
        "exceeds_single": exceeds_single,
        "exceeds_total_bytes": exceeds_total_bytes,
        "has_unaccounted": has_unaccounted,
        "limit_exceeded": bool(reasons),
        "reasons": reasons,
    }


def enforce_image_batch(
    records: Any,
    limits: ImageLimits = ImageLimits(),
    *,
    url_size_resolver: Any = None,
) -> dict:
    """Raise :class:`ImageValidationError` when the whole batch must be refused."""
    summary = preflight_image_batch(records, limits, url_size_resolver=url_size_resolver)
    if not summary["limit_exceeded"]:
        return summary

    reason = summary["reasons"][0]
    if reason == "TOO_MANY_IMAGES":
        detail = f"{summary['count']} images exceeds the batch limit of {limits.max_images}"
    elif reason == "FILE_TOO_LARGE":
        detail = (
            f"{len(summary['oversized'])} image(s) exceed {limits.max_bytes} bytes"
        )
    elif reason == "UNVERIFIED_IMAGE_SOURCE":
        detail = (
            f"{len(summary['unaccounted'])} hosted image(s) cannot be size-verified"
        )
    else:
        detail = (
            f"{summary['total_bytes']} bytes exceeds the batch limit of "
            f"{limits.max_total_bytes} bytes"
        )
    raise ImageValidationError(
        reason,
        filename="",
        size=summary["total_bytes"],
        detail=f"whole batch rejected; {detail}",
    )


def summarize_batch(
    infos: list[ImageInfo], limits: ImageLimits = ImageLimits()
) -> dict:
    """Aggregate batch counts/bytes and report every real over-limit reason."""
    count = len(infos)
    total_bytes = sum(info.bytes for info in infos)
    exceeds_count = count > limits.max_images
    exceeds_total_bytes = total_bytes > limits.max_total_bytes

    reasons: list[str] = []
    if exceeds_count:
        reasons.append("TOO_MANY_IMAGES")
    if exceeds_total_bytes:
        reasons.append("TOTAL_BYTES_EXCEEDED")

    return {
        "count": count,
        "total_bytes": total_bytes,
        "max_images": limits.max_images,
        "max_total_bytes": limits.max_total_bytes,
        "exceeds_count": exceeds_count,
        "exceeds_total_bytes": exceeds_total_bytes,
        "limit_exceeded": bool(reasons),
        "reasons": reasons,
    }
