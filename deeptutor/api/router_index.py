"""Check the generated router index without loading the API."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

INDEX_PATH = Path(__file__).with_name("router_index.json")


def source_fingerprint() -> str:
    digest = hashlib.sha256()
    root = Path(__file__).with_name("routers")
    # A checkout can change separators and newlines without changing Python source.
    for path in sorted(root.rglob("*.py"), key=lambda item: item.relative_to(root).as_posix()):
        digest.update(path.relative_to(root).as_posix().encode())
        digest.update(path.read_bytes().replace(b"\r\n", b"\n"))
    return digest.hexdigest()


def main() -> None:
    try:
        recorded = json.loads(INDEX_PATH.read_text(encoding="utf-8"))["fingerprint"]
    except (KeyError, OSError, TypeError, ValueError) as exc:
        raise SystemExit(
            f"Cannot read the router index fingerprint: {exc}. "
            "Run python scripts/build_router_index.py."
        ) from exc

    if recorded != source_fingerprint():
        raise SystemExit(
            "The router index fingerprint is out of date. Run python scripts/build_router_index.py."
        )

    print("The router index fingerprint matches the router sources.")


if __name__ == "__main__":
    main()
