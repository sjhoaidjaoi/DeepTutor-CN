"""Start Phase 01-R1 regression processes inside a verified offline boundary."""

from __future__ import annotations

import argparse
import ctypes
from ctypes import wintypes
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile


SCRIPTS = Path(__file__).resolve().parent
REPO = SCRIPTS.parents[1]
PASSTHROUGH = {
    "COMSPEC", "NUMBER_OF_PROCESSORS", "OS", "PATH", "PATHEXT", "SYSTEMDRIVE",
    "SYSTEMROOT", "WINDIR", "PROCESSOR_ARCHITECTURE", "PROCESSOR_IDENTIFIER",
}


def isolated_env(root: Path, source: Path, node: Path) -> dict[str, str]:
    env = {key: value for key, value in os.environ.items() if key.upper() in PASSTHROUGH}
    dirs = {name: root / name for name in ("home", "tmp", "local", "roaming", "runtime")}
    for directory in dirs.values():
        directory.mkdir(parents=True, exist_ok=True)
    drive, home_path = os.path.splitdrive(dirs["home"])
    env.update(
        HOME=str(dirs["home"]), USERPROFILE=str(dirs["home"]), HOMEDRIVE=drive,
        HOMEPATH=home_path, TEMP=str(dirs["tmp"]), TMP=str(dirs["tmp"]),
        TMPDIR=str(dirs["tmp"]), APPDATA=str(dirs["roaming"]), LOCALAPPDATA=str(dirs["local"]),
        XDG_CONFIG_HOME=str(dirs["roaming"]), XDG_DATA_HOME=str(dirs["local"]),
        XDG_CACHE_HOME=str(dirs["local"]), DEEPTUTOR_HOME=str(dirs["runtime"]),
        PYTHONPATH=os.pathsep.join(map(str, (SCRIPTS / "offline", source, SCRIPTS))),
        PYTHONUTF8="1", PYTHONNOUSERSITE="1", NEXT_TELEMETRY_DISABLED="1",
        GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull,
        NPM_CONFIG_OFFLINE="true", PIP_NO_INDEX="1", PIP_CONFIG_FILE=os.devnull,
        NO_PROXY="*", DEEPTUTOR_REGRESSION_MODE="OFFLINE",
        DEEPTUTOR_OFFLINE_SOURCE=str(source),
        PATH=os.pathsep.join((str(node.parent), str(Path(sys.executable).parent), env.get("PATH", ""))),
    )
    return env


def require_appcontainer() -> None:
    if os.name != "nt" or os.environ.get("CODEX_SANDBOX_NETWORK_DISABLED") != "1":
        raise RuntimeError("OFFLINE requires the Windows network-disabled process sandbox")
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    security = ctypes.WinDLL("advapi32", use_last_error=True)
    kernel.GetCurrentProcess.restype = wintypes.HANDLE
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    security.ConvertSidToStringSidW.argtypes = [ctypes.c_void_p, ctypes.POINTER(wintypes.LPWSTR)]
    kernel.LocalFree.argtypes = [wintypes.HLOCAL]
    security.OpenProcessToken.argtypes = [wintypes.HANDLE, wintypes.DWORD, ctypes.POINTER(wintypes.HANDLE)]
    security.GetTokenInformation.argtypes = [
        wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD),
    ]
    token = wintypes.HANDLE()
    if not security.OpenProcessToken(kernel.GetCurrentProcess(), 0x0008, ctypes.byref(token)):
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        appcontainer = wintypes.DWORD()
        size = wintypes.DWORD()
        if not security.GetTokenInformation(
            token, 29, ctypes.byref(appcontainer), ctypes.sizeof(appcontainer), ctypes.byref(size)
        ):
            raise ctypes.WinError(ctypes.get_last_error())
        if not appcontainer.value:
            raise RuntimeError("OFFLINE requires an AppContainer process token")
        # TokenCapabilities contains the capabilities actually granted to the
        # process. A loopback denial alone doesn't prove Internet is disabled.
        security.GetTokenInformation(token, 30, None, 0, ctypes.byref(size))
        capabilities = ctypes.create_string_buffer(size.value)
        if not security.GetTokenInformation(token, 30, capabilities, size, ctypes.byref(size)):
            raise ctypes.WinError(ctypes.get_last_error())

        class SidAndAttributes(ctypes.Structure):
            _fields_ = [("sid", ctypes.c_void_p), ("attributes", wintypes.DWORD)]

        class TokenGroups(ctypes.Structure):
            _fields_ = [("count", wintypes.DWORD), ("groups", SidAndAttributes * 1)]

        count = TokenGroups.from_buffer(capabilities).count
        groups = (SidAndAttributes * count).from_buffer(capabilities, TokenGroups.groups.offset)
        for group in groups:
            sid = wintypes.LPWSTR()
            if not security.ConvertSidToStringSidW(group.sid, ctypes.byref(sid)):
                raise ctypes.WinError(ctypes.get_last_error())
            try:
                if sid.value in {"S-1-15-3-1", "S-1-15-3-2", "S-1-15-3-3"}:
                    raise RuntimeError("OFFLINE AppContainer has a network capability")
            finally:
                kernel.LocalFree(ctypes.cast(sid, wintypes.HLOCAL))
    finally:
        kernel.CloseHandle(token)


def verify_boundary(node: Path, env: dict[str, str]) -> dict:
    """Challenge the OS using a local listener; never probe a provider or the Internet."""
    require_appcontainer()
    records = []
    for host in ("127.0.0.1", "::1"):
        family = socket.AF_INET6 if ":" in host else socket.AF_INET
        with socket.socket(family) as listener:
            listener.bind((host, 0))
            listener.listen()
            port = listener.getsockname()[1]
            # -S intentionally bypasses sitecustomize. The Node and native
            # commands likewise use their underlying socket implementations.
            py = subprocess.run([sys.executable, "-S", "-c", (
                "import socket, sys\n"
                "try: socket.create_connection((sys.argv[1], int(sys.argv[2])), 2).close()\n"
                "except OSError as exc: print(exc.winerror)\n"
            ), host, str(port)], env=env, capture_output=True, text=True, timeout=10, check=True)
            js = subprocess.run([str(node), "-e", (
                "const s = require('node:net').connect(+process.argv[2],process.argv[1]);"
                "s.setTimeout(2000,()=>s.destroy());"
                "s.on('error',e=>console.log(e.code));s.on('connect',()=>s.end());"
            ), host, str(port)], env=env, capture_output=True, text=True, timeout=10, check=True)
            address = f"[{host}]" if ":" in host else host
            curl = subprocess.run([
                str(Path(env["SYSTEMROOT"]) / "System32" / "curl.exe"), "-q", "--noproxy", "*",
                "--connect-timeout", "2", "--max-time", "3", "-sS", f"http://{address}:{port}/",
            ], env=env, capture_output=True, text=True, timeout=10)
            listener.setblocking(False)
            try:
                reached, _ = listener.accept()
            except BlockingIOError:
                reached = None
            if reached is not None:
                reached.close()
            if py.stdout.strip() != "10013" or js.stdout.strip() not in {"EACCES", "EPERM"} or curl.returncode != 7 or reached:
                raise RuntimeError(
                    f"OFFLINE boundary probe failed on {host}: "
                    f"Python={py.stdout.strip()} Node={js.stdout.strip()} curl={curl.returncode}"
                )
            records.append({"host": host, "python_winerror": 10013, "node_error": js.stdout.strip(),
                            "curl_exit": curl.returncode, "connections_received": 0})
    return {"windows_appcontainer": True, "network_capabilities": [],
            "network_disabled": True, "probes": records}


def project_node() -> Path:
    return Path.home() / "AppData/Local/DeepTutor/tools/node-v22.23.5-win-x64/node.exe"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, default=REPO)
    parser.add_argument("--cwd", type=Path, default=Path("."), help="work directory relative to the selected source")
    parser.add_argument("--scratch", type=Path, default=REPO / ".pytest_tmp")
    parser.add_argument("--node", type=Path, default=project_node())
    parser.add_argument("command", nargs=argparse.REMAINDER)
    args = parser.parse_args()
    require_appcontainer()
    source = args.source.resolve(strict=True)
    cwd = (source / args.cwd).resolve(strict=True)
    if not cwd.is_relative_to(source):
        parser.error("--cwd must stay inside --source")
    node = args.node.resolve(strict=True)
    if not (source / "deeptutor/__init__.py").is_file():
        parser.error("--source must contain an independent DeepTutor source tree or the current checkout")
    root = Path(tempfile.mkdtemp(prefix="r1-", dir=args.scratch.resolve(strict=True)))
    env = isolated_env(root, source, node)
    boundary = verify_boundary(node, env)
    print(json.dumps({"mode": "OFFLINE", "run_root": str(root), **boundary}), flush=True)
    command = args.command[1:] if args.command[:1] == ["--"] else args.command
    if not command:
        return 0
    command[0] = {"python": sys.executable, "node": str(node)}.get(command[0], command[0])
    return subprocess.call(command, cwd=cwd, env=env)


if __name__ == "__main__":
    raise SystemExit(main())
