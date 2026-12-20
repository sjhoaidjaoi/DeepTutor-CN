"""Explicitly opt in to checking the public CET collection, without touching user data."""
import argparse
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from deeptutor.services.cn_study import cet_catalog, cet_live


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--public", action="store_true", required=True,
                        help="read public exam PDFs, keys and university self-tests")
    parser.parse_args()
    report = []
    with TemporaryDirectory(prefix="cet-coverage-") as folder:
        root = Path(folder)
        catalog = cet_catalog.read(root)["catalog"]
        cet_live.annotate(catalog)
        for p in catalog:
            if not (2024, 6) <= (p["year"], p["month"]) <= (2026, 6):
                continue
            key = cet_live.edition(p)
            data = cet_live.practice(root, key)
            qs = data["questions"]
            positions = [q["position"] for q in qs]
            assert len(positions) == len(set(positions))
            assert set(positions) | set(data["missing"]) == set(range(1, 58))
            assert all(not q["answer"] for q in qs if q["position"] in data["conflicts"])
            assert all(q["explanation"] for q in qs)
            report.append([key, len(qs), data["graded"], data.get("compared", 0),
                           data["conflicts"], len(data["tracks"]),
                           sum(q["position"] > 55 and bool(q["answer"]) for q in qs),
                           data["alternate"]])
    print(json.dumps(report, ensure_ascii=False))


if __name__ == "__main__":
    main()
