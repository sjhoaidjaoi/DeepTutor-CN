"""Prevent offline regression modes from silently reaching external services."""

from __future__ import annotations

import socket
from typing import Any

import pytest


_LOOPBACK_HOSTS = {"", "localhost", "127.0.0.1", "::1"}
_original_connect = socket.socket.connect
_original_connect_ex = socket.socket.connect_ex


def _host_from_address(address: Any) -> str | None:
    if isinstance(address, tuple) and address:
        return str(address[0]).lower()
    if isinstance(address, (str, bytes)):
        return None
    return None


def _guard_connect(address: Any) -> None:
    host = _host_from_address(address)
    if host is not None and host not in _LOOPBACK_HOSTS:
        raise OSError(
            f"Phase 01 offline regression blocked external network target: {host}"
        )


def _connect(self: socket.socket, address: Any) -> Any:
    _guard_connect(address)
    return _original_connect(self, address)


def _connect_ex(self: socket.socket, address: Any) -> int:
    _guard_connect(address)
    return _original_connect_ex(self, address)


@pytest.fixture(autouse=True)
def _block_external_socket_connections(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(socket.socket, "connect", _connect)
    monkeypatch.setattr(socket.socket, "connect_ex", _connect_ex)
