"""Cross-process serialization and durable publication of auth state."""
from contextlib import contextmanager
import json
import os
from pathlib import Path
import tempfile
import threading

from deeptutor.core.errors import AccessError

_guard = threading.RLock()
_local = threading.local()


def unavailable():
    return AccessError(status_code=503, detail="Authentication storage unavailable")


@contextmanager
def locked(directory: Path):
    with _guard:
        if getattr(_local, "active", False):
            yield
            return
        try:
            directory.mkdir(mode=0o700, parents=True, exist_ok=True)
            with (directory / ".identity.lock").open("a+b") as handle:
                if os.name == "nt":
                    import msvcrt
                    handle.seek(0)
                    msvcrt.locking(handle.fileno(), msvcrt.LK_LOCK, 1)
                else:
                    import fcntl
                    fcntl.flock(handle, fcntl.LOCK_EX)
                _local.active = True
                try:
                    yield
                finally:
                    _local.active = False
        except OSError as exc:
            raise unavailable() from exc


def unique_object(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError("Duplicate identity key")
    return obj


def publish(path: Path, data: dict | list):
    fd, name = tempfile.mkstemp(dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf8") as stream:
            json.dump(data, stream, ensure_ascii=False, indent=2)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(name, path)
        if os.name != "nt":
            parent = os.open(path.parent, os.O_RDONLY)
            try:
                os.fsync(parent)
            finally:
                os.close(parent)
    finally:
        Path(name).unlink(missing_ok=True)
