"""Vision-image preparation: orientation fix, bounded resize, metadata stripping.

Goals:

* Never upscale and never aggressively compress text, formulas or handwriting.
* Keep PNG for screenshots and images with transparency; otherwise emit a
  high-quality JPEG (quality >= 92).
* Strip EXIF/GPS on output; the consumer never receives original metadata.

``assess_quality`` is a lightweight numpy heuristic. It intentionally avoids
OpenCV so the module can run in the base environment.
"""

from __future__ import annotations

import io
from dataclasses import dataclass

import numpy as np
from PIL import Image, ImageOps

from deeptutor.services.multimodal.image_security import (
    _MIME_BY_FORMAT,
    ImageInfo,
    ImageLimits,
    inspect_image,
)

# Thresholds are expressed on the 0-255 luminance scale.
LOW_RESOLUTION_SHORT_SIDE = 256  # below this, small text is usually unreadable
DARK_MEAN_LUMINANCE = 60.0  # < ~23% mean brightness counts as dark
LOW_CONTRAST_STD = 25.0  # < ~10% standard deviation counts as low contrast
BLURRY_EDGE_P99_5 = 40.0  # p99.5 gradient below this looks soft/blurry

_MIN_JPEG_QUALITY = 92


@dataclass(frozen=True)
class PreparedImage:
    """A sanitized, size-bounded image ready for a vision model."""

    data: bytes
    mime_type: str
    width: int
    height: int
    original_width: int
    original_height: int
    scale: float
    steps: tuple[str, ...]
    quality_flags: dict
    info: ImageInfo


def assess_quality(img: Image.Image) -> dict:
    """Return explainable quality heuristics for a PIL image.

    * ``low_resolution``: short side < 256 px.
    * ``dark``: mean luminance < 60/255.
    * ``low_contrast``: luminance std-dev < 25 levels.
    * ``maybe_blurry``: mean absolute gradient (edge energy) < 8 levels.

    Large images are measured on a bounded thumbnail: converting a 40 MP image
    to numpy at full resolution would cost ~160 MB for a heuristic that does
    not need it.
    """
    probe = img
    if img.width * img.height > 4_000_000:
        probe = img.copy()
        probe.thumbnail((1600, 1600), Image.Resampling.BILINEAR)
    gray = np.asarray(probe.convert("L"), dtype=np.float32)
    mean = float(gray.mean()) if gray.size else 0.0
    std = float(gray.std()) if gray.size else 0.0

    if gray.ndim == 2 and gray.shape[0] > 1 and gray.shape[1] > 1:
        gx = np.abs(np.diff(gray, axis=1))
        gy = np.abs(np.diff(gray, axis=0))
        # Mean gradient is dominated by large white margins, which made crisp
        # text screenshots look "blurry". A thin curve can occupy <1% of the
        # canvas, so p99 also missed it; p99.5 measures the strongest strokes
        # and separates blurred text (<=16) from clean text (>=90).
        edge_energy = float(np.percentile(np.concatenate((gx.ravel(), gy.ravel())), 99.5))
    else:
        edge_energy = 0.0

    return {
        "low_resolution": min(img.size) < LOW_RESOLUTION_SHORT_SIDE,
        "dark": mean < DARK_MEAN_LUMINANCE,
        "low_contrast": std < LOW_CONTRAST_STD,
        "maybe_blurry": edge_energy < BLURRY_EDGE_P99_5,
        "mean_luminance": round(mean, 2),
        "contrast_std": round(std, 2),
        "edge_energy_p99_5": round(edge_energy, 2),
    }


def _has_alpha(img: Image.Image) -> bool:
    if img.mode in ("RGBA", "LA", "PA"):
        return True
    return img.mode == "P" and "transparency" in img.info


def _resize_to_long_side(img: Image.Image, target: int) -> Image.Image:
    width, height = img.size
    if max(width, height) <= target:
        return img
    if width >= height:
        new_w = target
        new_h = max(1, int(round(height * target / width)))
    else:
        new_h = target
        new_w = max(1, int(round(width * target / height)))
    if (new_w, new_h) == (width, height):
        return img
    return img.resize((new_w, new_h), Image.Resampling.LANCZOS)


def _to_rgb(img: Image.Image) -> Image.Image:
    if img.mode in ("RGB", "L"):
        return img
    if img.mode in ("RGBA", "LA") or (img.mode == "P" and "transparency" in img.info):
        rgba = img.convert("RGBA")
        background = Image.new("RGB", rgba.size, (255, 255, 255))
        background.paste(rgba, mask=rgba.split()[-1])
        return background
    return img.convert("RGB")


def _prepare_png_source(img: Image.Image) -> Image.Image:
    if img.mode in ("CMYK", "YCbCr", "HSV"):
        return img.convert("RGB")
    if img.mode == "P" and "transparency" in img.info:
        return img.convert("RGBA")
    return img


def _encode_once(
    img: Image.Image, *, prefer_png: bool, jpeg_quality: int
) -> tuple[Image.Image, bytes, str]:
    """Encode ``img`` once, returning the encoded image, payload and format."""
    if prefer_png:
        out_img = _prepare_png_source(img).copy()
        out_img.info = {}
        buffer = io.BytesIO()
        out_img.save(buffer, format="PNG", optimize=True)
        return out_img, buffer.getvalue(), "PNG"

    out_img = _to_rgb(img).copy()
    out_img.info = {}
    quality = max(_MIN_JPEG_QUALITY, int(jpeg_quality))
    buffer = io.BytesIO()
    out_img.save(buffer, format="JPEG", quality=quality, optimize=True)
    return out_img, buffer.getvalue(), "JPEG"


def _encode_within_budget(
    img: Image.Image,
    *,
    prefer_png: bool,
    limits: ImageLimits,
    jpeg_quality: int,
    steps: list[str],
) -> tuple[Image.Image, bytes, str]:
    """Encode, downscaling/format-switching only while the byte cap is exceeded."""
    out_img, payload, format_name = _encode_once(
        img, prefer_png=prefer_png, jpeg_quality=jpeg_quality
    )

    attempts = 0
    while len(payload) > limits.max_bytes and attempts < 8:
        attempts += 1
        current_long = max(img.size)
        proposed = int(current_long * 0.75)
        floor = max(limits.min_side, 2)
        if proposed >= floor:
            img = _resize_to_long_side(img, proposed)
            if "resize" not in steps:
                steps.append("resize")
        elif prefer_png and not _has_alpha(img):
            # A photo-like PNG that cannot shrink further falls back to JPEG.
            prefer_png = False
        else:
            break
        out_img, payload, format_name = _encode_once(
            img, prefer_png=prefer_png, jpeg_quality=jpeg_quality
        )

    return out_img, payload, format_name


def prepare_vision_image(
    data: bytes,
    *,
    filename: str,
    declared_mime: str = "",
    limits: ImageLimits = ImageLimits(),
    max_side: int = 2400,
    jpeg_quality: int = 92,
) -> PreparedImage:
    """Validate, orient, resize and sanitize an image for vision models."""
    info = inspect_image(
        data, filename=filename, declared_mime=declared_mime, limits=limits
    )

    steps: list[str] = []

    try:
        with Image.open(io.BytesIO(data)) as raw:
            raw.load()
            img = raw.copy()
    except Exception as exc:  # inspect_image already verified; defensive only
        from deeptutor.services.multimodal.image_security import ImageValidationError

        raise ImageValidationError(
            "CORRUPT_IMAGE", filename=filename, size=len(data)
        ) from exc

    if info.exif_orientation not in (None, 1):
        img = ImageOps.exif_transpose(img)
        steps.append("exif_transpose")

    baseline_width, baseline_height = img.size
    prefer_png = info.format == "PNG" or _has_alpha(img)

    if max(baseline_width, baseline_height) > max_side:
        img = _resize_to_long_side(img, max_side)
        steps.append("resize")

    quality_flags = assess_quality(img)

    steps.append("metadata_stripped")
    out_img, payload, output_format = _encode_within_budget(
        img,
        prefer_png=prefer_png,
        limits=limits,
        jpeg_quality=jpeg_quality,
        steps=steps,
    )
    steps.append("encode_png" if output_format == "PNG" else "encode_jpeg")

    out_width, out_height = out_img.size
    baseline_long = max(baseline_width, baseline_height)
    scale = (max(out_width, out_height) / baseline_long) if baseline_long else 1.0

    quality_flags["metadata_stripped"] = info.has_exif or info.gps_present
    quality_flags["within_byte_limit"] = len(payload) <= limits.max_bytes
    quality_flags["output_format"] = output_format
    quality_flags["output_bytes"] = len(payload)

    return PreparedImage(
        data=payload,
        mime_type=_MIME_BY_FORMAT[output_format],
        width=out_width,
        height=out_height,
        original_width=info.width,
        original_height=info.height,
        scale=scale,
        steps=tuple(steps),
        quality_flags=quality_flags,
        info=info,
    )
