"""Compare Phase 01-R2 screenshots with the preserved Phase 01 baseline."""

from __future__ import annotations

import json
from pathlib import Path

from PIL import Image, ImageChops, ImageEnhance, ImageStat


REPO = Path(__file__).resolve().parents[2]
BASELINE = REPO / "docs-cn" / "phase-01" / "screenshots"
CURRENT = REPO / "docs-cn" / "phase-01-r2" / "screenshots"
DIFF = CURRENT / "diff"
OUTPUT = REPO / "docs-cn" / "phase-01-r2" / "screenshot-comparison.json"


def main() -> int:
    DIFF.mkdir(parents=True, exist_ok=True)
    aliases = {
        "desktop-home-dark.png": "desktop-home-dark-theme.png",
    }
    rows = []
    for current in sorted(CURRENT.glob("*.png")):
        baseline_name = aliases.get(current.name, current.name)
        baseline = BASELINE / baseline_name
        if not baseline.is_file():
            continue
        with Image.open(baseline) as before_image, Image.open(current) as after_image:
            before = before_image.convert("RGB")
            after = after_image.convert("RGB")
            if before.size != after.size:
                rows.append({
                    "baseline": str(baseline.relative_to(REPO)),
                    "current": str(current.relative_to(REPO)),
                    "baseline_size": before.size,
                    "current_size": after.size,
                    "status": "SIZE_MISMATCH",
                })
                continue
            difference = ImageChops.difference(before, after)
            stat = ImageStat.Stat(difference)
            rms = (sum(value * value for value in stat.rms) / len(stat.rms)) ** 0.5
            changed = sum(difference.convert("L").histogram()[9:])
            pixels = before.width * before.height
            amplified = ImageEnhance.Contrast(difference).enhance(3)
            diff_name = f"{current.stem}.diff.png"
            amplified.save(DIFF / diff_name)
            rows.append({
                "baseline": str(baseline.relative_to(REPO)),
                "current": str(current.relative_to(REPO)),
                "diff": str((DIFF / diff_name).relative_to(REPO)),
                "rms": round(rms, 4),
                "changed_pixel_ratio": round(changed / pixels, 6),
                "status": "PASS" if rms < 8 else "REVIEW",
            })
    result = {
        "baseline_directory": str(BASELINE.relative_to(REPO)),
        "current_directory": str(CURRENT.relative_to(REPO)),
        "compared": len(rows),
        "status_counts": {
            status: sum(1 for row in rows if row["status"] == status)
            for status in sorted({row["status"] for row in rows})
        },
        "rows": rows,
        "note": (
            "RMS is a diagnostic, not a pass/fail threshold for dynamic data such "
            "as session titles and generated answers. Layout overflow and runtime "
            "errors are evaluated separately in ui-regression.json."
        ),
    }
    OUTPUT.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(result["status_counts"], ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
