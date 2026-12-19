"""Windows long-path helpers.

``MAX_PATH`` (260 chars) still applies to Win32 calls that do not opt in to
long paths — ``shutil.copy2`` on CPython 3.14 goes through ``CopyFile2`` and
fails with ``WinError 3`` once the destination exceeds 260 characters. Moving a
knowledge base stages a copy under ``.km-<uuid>`` inside a per-user workspace,
which routinely crosses that limit for real installations.

Sandboxed tests and Windows developer machines therefore need the extended
``\\\\?\\`` prefix; Linux never does.
"""

from __future__ import annotations

import os
from pathlib import Path

MAX_PATH = 260
_EXTENDED_PREFIX = "\\\\?\\"


def extended_path(path: str | os.PathLike[str]) -> str:
    """Return ``path`` in extended-length form on Windows when it is absolute.

    Relative paths and already-prefixed paths are returned unchanged. On any
    non-Windows platform the input is returned as a plain string.
    """
    if os.name != "nt":
        return str(path)
    text = str(path)
    if text.startswith(_EXTENDED_PREFIX) or text.startswith("\\\\?\\UNC\\"):
        return text
    if not os.path.isabs(text):
        return text
    return _EXTENDED_PREFIX + os.path.abspath(text)


def copy_file(src: Path, dst: Path) -> None:
    """Copy one file, using the extended-length prefix on Windows."""
    import shutil

    shutil.copy2(extended_path(src), extended_path(dst))


def mkdirs(path: Path) -> None:
    """Create ``path`` (and parents) even when it exceeds ``MAX_PATH``."""
    os.makedirs(extended_path(path), exist_ok=True)


def open_file(path: Path, mode: str = "rb"):
    """Open ``path`` through the extended-length prefix on Windows."""
    return open(extended_path(path), mode)


def move_path(src: Path, dst: Path) -> None:
    """Rename/move ``src`` to ``dst`` even past ``MAX_PATH``."""
    os.replace(extended_path(src), extended_path(dst))


def remove_tree(path: Path) -> None:
    """Delete a directory tree even when its paths exceed ``MAX_PATH``."""
    import shutil
    import stat

    def _force(func, target, _exc):
        os.chmod(target, stat.S_IWRITE)
        func(target)

    shutil.rmtree(extended_path(path), onexc=_force)
