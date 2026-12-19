"""Allow local test fixtures while denying external IP connections.

This is a second boundary for Phase 01-R2 tests that need loopback but cannot
run in the network-disabled AppContainer. It is deliberately limited to Python
and inherited Python children; callers must also review native subprocesses and
browser routing.
"""

from __future__ import annotations

import ipaddress
import os
from pathlib import Path
import socket
import sys


_LOOPBACK_NAMES = {"", "localhost", "localhost.localdomain"}


def _is_loopback_host(host: object) -> bool:
    if host is None:
        return True
    if isinstance(host, bytes):
        host = host.decode("ascii", "replace")
    text = str(host).strip("[]").split("%", 1)[0].lower()
    if text in _LOOPBACK_NAMES:
        return True
    try:
        return ipaddress.ip_address(text).is_loopback
    except ValueError:
        return False


def _install() -> None:
    source = Path(os.environ["DEEPTUTOR_OFFLINE_SOURCE"]).resolve(strict=True)
    sys.path.insert(0, str(source))
    original_connect = socket.socket.connect
    original_connect_ex = socket.socket.connect_ex
    original_sendto = socket.socket.sendto
    original_getaddrinfo = socket.getaddrinfo

    def guard(address: object) -> None:
        if isinstance(address, tuple) and address:
            if not _is_loopback_host(address[0]):
                raise PermissionError(
                    f"Phase 01-R2 denied external network target: {address[0]}"
                )
        elif isinstance(address, (str, bytes)) and os.name == "nt":
            raise PermissionError("Phase 01-R2 denied a non-loopback socket target")

    def connect(current, *args, **kwargs):
        guard(args[-1] if args else kwargs.get("address"))
        return current(*args, **kwargs)

    def sendto(current, *args, **kwargs):
        address = args[-1] if args else kwargs.get("address")
        guard(address)
        return current(*args, **kwargs)

    def getaddrinfo(host, *args, **kwargs):
        if not _is_loopback_host(host):
            raise socket.gaierror(
                socket.EAI_NONAME,
                f"Phase 01-R2 denied external name resolution: {host}",
            )
        return original_getaddrinfo(host, *args, **kwargs)

    socket.socket.connect = lambda self, *args, **kwargs: connect(
        original_connect, self, *args, **kwargs
    )
    socket.socket.connect_ex = lambda self, *args, **kwargs: connect(
        original_connect_ex, self, *args, **kwargs
    )
    socket.socket.sendto = lambda self, *args, **kwargs: sendto(
        original_sendto, self, *args, **kwargs
    )
    socket.getaddrinfo = getaddrinfo


if os.getenv("DEEPTUTOR_R2_NETWORK_MODE") == "LOOPBACK_ONLY":
    _install()
