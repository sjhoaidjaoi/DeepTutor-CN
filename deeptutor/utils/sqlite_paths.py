"""Build SQLite read-only URIs without interpreting characters in the path."""

from pathlib import Path
from urllib.parse import quote


def readonly_uri(path: Path) -> str:
    # Encode the path separately from the query, including the question mark
    # in a Windows extended-length path and percent signs in ordinary names.
    return f"file:{quote(str(path.resolve()), safe='')}?mode=ro"
