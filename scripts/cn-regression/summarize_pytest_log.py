#!/usr/bin/env python
"""Write a sanitized, machine-readable pytest failure index from a captured log."""

from __future__ import annotations

import json
from pathlib import Path
import re


ROOT = Path(__file__).resolve().parents[2]
SOURCE = (
    ROOT
    / ".pytest_tmp"
    / "cn-regression"
    / "full-python-suite--offline-wide--explicit-live-tests-excluded-.stdout.log"
)
OUTPUT = ROOT / "docs-cn" / "phase-01" / "full-python-failures.json"


def main() -> int:
    text = SOURCE.read_text(encoding="utf-8", errors="replace")
    pattern = re.compile(
        r"^(FAILED|ERROR) ([^:\r\n]+)::(.+?)(?: - .*)?\r?$",
        re.MULTILINE,
    )
    items = [
        {"kind": match.group(1), "file": match.group(2), "test": match.group(3)}
        for match in pattern.finditer(text)
    ]
    by_file: dict[str, int] = {}
    for item in items:
        by_file[item["file"]] = by_file.get(item["file"], 0) + 1

    summary = re.search(
        r"(\d+) failed, (\d+) passed, (\d+) skipped, .*? (\d+) error.*? in "
        r"(\d+(?:\.\d+)?s)",
        text,
    )
    result = {
        "source": str(SOURCE.relative_to(ROOT)),
        "summary_line": summary.group(0) if summary else None,
        "counts": {
            "failed": int(summary.group(1)) if summary else None,
            "passed": int(summary.group(2)) if summary else None,
            "skipped": int(summary.group(3)) if summary else None,
            "errors": int(summary.group(4)) if summary else None,
        },
        "failure_or_error_items": len(items),
        "by_file": dict(sorted(by_file.items(), key=lambda row: (-row[1], row[0]))),
        "items": items,
        "note": (
            "Only the compact FAILED/ERROR entries are indexed. Full tracebacks remain "
            "in the ignored raw pytest log and may contain local, non-secret paths."
        ),
    }
    OUTPUT.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(result["counts"], ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
