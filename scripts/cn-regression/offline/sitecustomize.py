"""Load before application imports in regression Python and inherited children."""

import os
from pathlib import Path
import socket
import sys


def install():
    source = Path(os.environ["DEEPTUTOR_OFFLINE_SOURCE"]).resolve(strict=True)
    sys.path.insert(0, str(source))  # Ahead of editable-install import hooks.

    def guard(sock, address):
        if sock.family not in (socket.AF_INET, socket.AF_INET6):
            return  # In-process socketpairs and local non-IP IPC.
        raise PermissionError("OFFLINE regression denied network destination")

    def guarded(method):
        def send(sock, *args, **kwargs):
            guard(sock, args[-1] if args else kwargs["address"])
            return method(sock, *args, **kwargs)
        return send

    socket.socket.connect = guarded(socket.socket.connect)
    socket.socket.connect_ex = guarded(socket.socket.connect_ex)
    socket.socket.sendto = guarded(socket.socket.sendto)

    if sys.platform == "win32":
        # CPython's Windows Proactor uses loopback TCP just to wake its own
        # thread. Use a local kernel pipe for that internal notification so
        # normal asyncio tests can run with all IP connections disabled.
        import _winapi
        import msvcrt
        from asyncio.proactor_events import BaseProactorEventLoop
        from asyncio.windows_utils import PipeHandle, pipe
        from threading import Lock

        class WakeWriter(PipeHandle):
            def __init__(self, handle):
                super().__init__(handle)
                self.lock = Lock()
                self.fd = msvcrt.open_osfhandle(handle, os.O_BINARY | os.O_WRONLY)

            def fileno(self):
                return self.fd

            def send(self, data):
                with self.lock:
                    if self.handle is not None:
                        _winapi.WriteFile(self.handle, data)

            def close(self):
                with self.lock:
                    if self.handle is not None:
                        os.close(self.fd)
                        self._handle = None

        def make_self_pipe(loop):
            reader, writer = pipe(overlapped=(True, False))
            loop._ssock, loop._csock = PipeHandle(reader), WakeWriter(writer)
            try:
                _winapi.SetNamedPipeHandleState(writer, 1, None, None)  # PIPE_NOWAIT
            except OSError:
                loop._ssock.close()
                loop._csock.close()
                raise
            loop._internal_fds += 1

        BaseProactorEventLoop._make_self_pipe = make_self_pipe


if os.getenv("DEEPTUTOR_REGRESSION_MODE") == "OFFLINE":
    try:
        install()
    except Exception as exc:
        # site.py ordinarily logs and ignores sitecustomize failures.
        raise SystemExit("OFFLINE Python guard failed to initialize") from exc
