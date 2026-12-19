"""Phase 02.8 image pipeline contract tests.

These tests use real Pillow/numpy code paths; only optional OCR engines are
checked as unavailable because the environment intentionally ships none.
"""

from __future__ import annotations

import io

import pytest
from PIL import Image

from deeptutor.services.multimodal import (
    ImageLimits,
    ImageValidationError,
    OCRStatus,
    assess_quality,
    get_ocr_capability,
    inspect_image,
    prepare_vision_image,
    run_ocr,
    summarize_batch,
)

JPEG = "JPEG"
PNG = "PNG"


def _encode(image: Image.Image, format_name: str, **kwargs) -> bytes:
    buffer = io.BytesIO()
    image.save(buffer, format=format_name, **kwargs)
    return buffer.getvalue()


def _png_bytes(size: tuple[int, int], color="white") -> bytes:
    with Image.new("RGB", size, color) as image:
        return _encode(image, PNG)


def _jpeg_with_orientation(size: tuple[int, int], orientation: int) -> bytes:
    with Image.new("RGB", size, "white") as image:
        exif = Image.Exif()
        exif[274] = orientation
        return _encode(image, JPEG, exif=exif, quality=95)


def _jpeg_with_gps(size: tuple[int, int]) -> bytes:
    with Image.new("RGB", size, "red") as image:
        exif = Image.Exif()
        exif[34853] = {
            1: "N",
            2: (30.0, 15.0, 0.0),
            3: "E",
            4: (120.0, 30.0, 0.0),
        }
        return _encode(image, JPEG, exif=exif, quality=90)


def _info_for(size: tuple[int, int], color="white"):
    return inspect_image(_png_bytes(size, color), filename="batch.png")


def test_spoofed_extension_and_mime_raise_mime_mismatch() -> None:
    png = _png_bytes((64, 64))

    with pytest.raises(ImageValidationError) as extension_error:
        inspect_image(png, filename="photo.jpg")
    assert extension_error.value.code == "MIME_MISMATCH"

    with pytest.raises(ImageValidationError) as declared_error:
        inspect_image(png, filename="photo", declared_mime="image/jpeg")
    assert declared_error.value.code == "MIME_MISMATCH"


def test_random_and_truncated_bytes_raise_corrupt_image() -> None:
    random_like = bytes((index * 37 + 11) % 256 for index in range(128))
    with pytest.raises(ImageValidationError) as random_error:
        inspect_image(random_like, filename="random.png")
    assert random_error.value.code == "CORRUPT_IMAGE"

    png = _png_bytes((64, 64), "blue")
    truncated = png[: len(png) - 20]
    with pytest.raises(ImageValidationError) as truncated_error:
        inspect_image(truncated, filename="truncated.png")
    assert truncated_error.value.code == "CORRUPT_IMAGE"


def test_empty_and_unsupported_inputs_are_rejected() -> None:
    with pytest.raises(ImageValidationError) as empty_error:
        inspect_image(b"", filename="empty.png")
    assert empty_error.value.code == "EMPTY_FILE"

    gif = _encode(Image.new("P", (64, 64)), "GIF")
    with pytest.raises(ImageValidationError) as gif_error:
        inspect_image(gif, filename="animation.gif")
    assert gif_error.value.code == "UNSUPPORTED_FORMAT"


def test_pixel_limit_is_checked_before_full_decode() -> None:
    small = _png_bytes((2, 2))
    with pytest.raises(ImageValidationError) as error:
        inspect_image(small, filename="tiny.png", limits=ImageLimits(max_pixels=1))
    assert error.value.code == "PIXEL_LIMIT_EXCEEDED"


def test_dimension_minimum_is_enforced() -> None:
    tiny = _png_bytes((8, 8))
    with pytest.raises(ImageValidationError) as error:
        inspect_image(tiny, filename="tiny.png")
    assert error.value.code == "DIMENSION_TOO_SMALL"


def test_exif_orientation_is_applied_and_dimensions_swap() -> None:
    raw = _jpeg_with_orientation((200, 100), 6)

    info = inspect_image(raw, filename="rotated.jpg")
    assert info.exif_orientation == 6
    assert (info.width, info.height) == (200, 100)

    prepared = prepare_vision_image(raw, filename="rotated.jpg")
    assert (prepared.width, prepared.height) == (100, 200)
    assert "exif_transpose" in prepared.steps
    assert prepared.scale == pytest.approx(1.0)


def test_gps_and_exif_are_stripped_from_prepared_output() -> None:
    raw = _jpeg_with_gps((80, 60))

    info = inspect_image(raw, filename="gps.jpg")
    assert info.gps_present is True
    assert info.has_exif is True

    prepared = prepare_vision_image(raw, filename="gps.jpg")
    assert "metadata_stripped" in prepared.steps

    with Image.open(io.BytesIO(prepared.data)) as reopened:
        assert dict(reopened.getexif()) == {}

    cleaned = inspect_image(prepared.data, filename="clean.jpg")
    assert cleaned.gps_present is False
    assert cleaned.has_exif is False


def test_long_edge_is_downscaled_with_lanczos_never_upscaled() -> None:
    raw = _png_bytes((4000, 1000), "white")

    prepared = prepare_vision_image(raw, filename="wide.png", max_side=1600)
    assert (prepared.width, prepared.height) == (1600, 400)
    assert prepared.original_width == 4000
    assert prepared.original_height == 1000
    assert prepared.scale < 1.0
    assert "resize" in prepared.steps

    small = prepare_vision_image(_png_bytes((320, 200)), filename="small.png")
    assert (small.width, small.height) == (320, 200)
    assert small.scale == pytest.approx(1.0)
    assert "resize" not in small.steps


def test_quality_assessment_flags_dark_low_resolution_images() -> None:
    with Image.new("RGB", (32, 32), (0, 0, 0)) as tiny_dark:
        flags = assess_quality(tiny_dark)

    assert flags["dark"] is True
    assert flags["low_resolution"] is True
    assert isinstance(flags["low_contrast"], bool)
    assert isinstance(flags["maybe_blurry"], bool)


def test_ocr_capability_reports_unavailable_without_fabricating_text() -> None:
    capability = get_ocr_capability()
    assert capability["available"] is False
    assert capability["reason"]

    result = run_ocr(_png_bytes((64, 64)), lang="ch")
    assert result.status is OCRStatus.UNAVAILABLE
    assert result.text == ""
    assert result.detail


def test_batch_summary_counts_and_byte_limits_are_real() -> None:
    six = [_info_for((64, 64), (index * 20, index * 20, index * 20)) for index in range(6)]

    summary = summarize_batch(six)
    assert summary["count"] == 6
    assert summary["total_bytes"] == sum(item.bytes for item in six)
    assert summary["exceeds_count"] is False
    assert summary["limit_exceeded"] is False

    seven = six + [_info_for((64, 64), "green")]
    over_count = summarize_batch(seven)
    assert over_count["count"] == 7
    assert over_count["exceeds_count"] is True
    assert over_count["limit_exceeded"] is True
    assert "TOO_MANY_IMAGES" in over_count["reasons"]

    tight = ImageLimits(max_images=10, max_total_bytes=1)
    over_bytes = summarize_batch(six[:1], tight)
    assert over_bytes["total_bytes"] > 1
    assert over_bytes["exceeds_total_bytes"] is True
    assert "TOTAL_BYTES_EXCEEDED" in over_bytes["reasons"]

    empty = summarize_batch([])
    assert empty["count"] == 0
    assert empty["total_bytes"] == 0
    assert empty["limit_exceeded"] is False
