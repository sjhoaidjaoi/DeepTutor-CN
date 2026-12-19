"""Probe the Phase 01-R2 test environment without touching project data.

The probe creates only disposable files beneath ``.pytest_tmp``. It checks
capabilities that were absent in the Phase 01-R1 AppContainer and performs a
harmless external-route probe to TEST-NET-1, never a model provider.
"""

from __future__ import annotations

import argparse
import ctypes
from ctypes import wintypes
import json
import os
from pathlib import Path
import platform
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


REPO = Path(__file__).resolve().parents[2]
PROJECT_NODE = (
    Path.home() / "AppData/Local/DeepTutor/tools/node-v22.23.5-win-x64/node.exe"
)
PASSTHROUGH = {
    "COMSPEC",
    "NUMBER_OF_PROCESSORS",
    "OS",
    "PATH",
    "PATHEXT",
    "PROCESSOR_ARCHITECTURE",
    "PROCESSOR_IDENTIFIER",
    "SYSTEMDRIVE",
    "SYSTEMROOT",
    "WINDIR",
}


class FixtureHandler(BaseHTTPRequestHandler):
    def do_GET(self) -> None:  # noqa: N802 - BaseHTTPRequestHandler API
        body = b"phase01-r2-loopback-fixture"
        self.send_response(200)
        self.send_header("Content-Type", "text/plain")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, format: str, *args: object) -> None:
        return


def isolated_env(root: Path) -> dict[str, str]:
    env = {key: value for key, value in os.environ.items() if key.upper() in PASSTHROUGH}
    home = root / "home"
    temp = root / "tmp"
    runtime = root / "runtime"
    local = root / "local"
    roaming = root / "roaming"
    for directory in (home, temp, runtime, local, roaming):
        directory.mkdir(parents=True, exist_ok=True)
    drive, home_path = os.path.splitdrive(home)
    node_dir = str(PROJECT_NODE.parent)
    env.update(
        HOME=str(home),
        USERPROFILE=str(home),
        HOMEDRIVE=drive,
        HOMEPATH=home_path,
        TEMP=str(temp),
        TMP=str(temp),
        TMPDIR=str(temp),
        LOCALAPPDATA=str(local),
        APPDATA=str(roaming),
        DEEPTUTOR_HOME=str(runtime),
        PYTHONNOUSERSITE="1",
        PYTHONUTF8="1",
        NEXT_TELEMETRY_DISABLED="1",
        NPM_CONFIG_OFFLINE="true",
        PIP_NO_INDEX="1",
        PIP_CONFIG_FILE=os.devnull,
        GIT_CONFIG_NOSYSTEM="1",
        GIT_CONFIG_GLOBAL=os.devnull,
        NO_PROXY="*",
        PATH=os.pathsep.join(
            (node_dir, str(Path(sys.executable).parent), env.get("PATH", ""))
        ),
    )
    return env


def token_identity() -> dict[str, object]:
    if os.name != "nt":
        return {"platform": os.name}
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    security = ctypes.WinDLL("advapi32", use_last_error=True)
    kernel.GetCurrentProcess.restype = wintypes.HANDLE
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel.LocalFree.argtypes = [wintypes.HLOCAL]
    security.OpenProcessToken.argtypes = [
        wintypes.HANDLE,
        wintypes.DWORD,
        ctypes.POINTER(wintypes.HANDLE),
    ]
    security.GetTokenInformation.argtypes = [
        wintypes.HANDLE,
        ctypes.c_int,
        ctypes.c_void_p,
        wintypes.DWORD,
        ctypes.POINTER(wintypes.DWORD),
    ]
    security.ConvertSidToStringSidW.argtypes = [
        ctypes.c_void_p,
        ctypes.POINTER(wintypes.LPWSTR),
    ]
    token = wintypes.HANDLE()
    if not security.OpenProcessToken(
        kernel.GetCurrentProcess(), 0x0008, ctypes.byref(token)
    ):
        raise ctypes.WinError(ctypes.get_last_error())

    class TokenMandatoryLabel(ctypes.Structure):
        _fields_ = [("Label", ctypes.c_void_p)]

    try:
        appcontainer = wintypes.DWORD()
        size = wintypes.DWORD()
        appcontainer_value: bool | str
        if security.GetTokenInformation(
            token,
            29,
            ctypes.byref(appcontainer),
            ctypes.sizeof(appcontainer),
            ctypes.byref(size),
        ):
            appcontainer_value = bool(appcontainer.value)
        else:
            appcontainer_value = "unavailable"

        security.GetTokenInformation(token, 25, None, 0, ctypes.byref(size))
        label_buffer = ctypes.create_string_buffer(size.value)
        if security.GetTokenInformation(
            token, 25, label_buffer, size, ctypes.byref(size)
        ):
            label = TokenMandatoryLabel.from_buffer(label_buffer)
            sid_ptr = wintypes.LPWSTR()
            if security.ConvertSidToStringSidW(
                ctypes.c_void_p(label.Label), ctypes.byref(sid_ptr)
            ):
                try:
                    integrity = sid_ptr.value
                finally:
                    kernel.LocalFree(ctypes.cast(sid_ptr, wintypes.HLOCAL))
            else:
                integrity = "unavailable"
        else:
            integrity = "unavailable"
        return {
            "platform": "windows",
            "appcontainer": appcontainer_value,
            "integrity_sid": integrity,
        }
    finally:
        kernel.CloseHandle(token)


def symlink_probe(root: Path) -> dict[str, object]:
    base = root / "symlink"
    base.mkdir()
    target = base / "target.txt"
    target.write_text("unchanged", encoding="utf-8")
    file_link = base / "file-link.txt"
    directory_target = base / "directory-target"
    directory_target.mkdir()
    directory_marker = directory_target / "marker.txt"
    directory_marker.write_text("preserved", encoding="utf-8")
    directory_link = base / "directory-link"
    try:
        os.symlink(target, file_link)
        file_text = file_link.read_text(encoding="utf-8")
        file_link.unlink()
        file_safe = target.read_text(encoding="utf-8") == "unchanged"
        os.symlink(directory_target, directory_link, target_is_directory=True)
        directory_text = (directory_link / "marker.txt").read_text(encoding="utf-8")
        directory_link.rmdir()
        directory_safe = directory_marker.read_text(encoding="utf-8") == "preserved"
        return {
            "status": "PASS",
            "file_link_read": file_text == "unchanged",
            "file_target_preserved_after_link_removal": file_safe,
            "directory_link_read": directory_text == "preserved",
            "directory_target_preserved_after_link_removal": directory_safe,
        }
    except OSError as exc:
        return {
            "status": "BLOCKED",
            "error": f"{type(exc).__name__}: {exc}",
        }


def python_loopback_probe() -> dict[str, object]:
    results: dict[str, object] = {}
    for host, family in (("127.0.0.1", socket.AF_INET), ("::1", socket.AF_INET6)):
        with socket.socket(family, socket.SOCK_STREAM) as listener:
            listener.bind((host, 0))
            listener.listen()
            port = listener.getsockname()[1]

            def accept() -> None:
                try:
                    connection, _ = listener.accept()
                    connection.close()
                except OSError:
                    pass

            thread = threading.Thread(target=accept, daemon=True)
            thread.start()
            try:
                with socket.create_connection((host, port), timeout=3):
                    results[host] = {"status": "PASS", "port": port}
            except OSError as exc:
                results[host] = {
                    "status": "BLOCKED",
                    "error": f"{type(exc).__name__}: {exc}",
                }
            thread.join(timeout=3)
    return results


def node_loopback_probe(env: dict[str, str]) -> dict[str, object]:
    if not PROJECT_NODE.is_file():
        return {"status": "BLOCKED", "error": "fixed Node 22 executable is absent"}
    code = r"""
const net = require("node:net");
const hosts = [["127.0.0.1", "ipv4"], ["::1", "ipv6"]];
const results = {};
let pending = hosts.length;
for (const [host, name] of hosts) {
  const server = net.createServer((socket) => {
    socket.on("error", () => {});
    socket.end("ok");
  });
  server.once("error", (error) => {
    results[name] = { status: "BLOCKED", error: error.code || error.message };
    if (--pending === 0) { console.log(JSON.stringify(results)); process.exit(0); }
  });
  server.listen(0, host, () => {
    const port = server.address().port;
    const client = net.createConnection({ host, port }, () => {
      results[name] = { status: "PASS", port };
      client.end();
      server.close(() => {
        if (--pending === 0) { console.log(JSON.stringify(results)); }
      });
    });
    client.once("error", (error) => {
      results[name] = { status: "BLOCKED", error: error.code || error.message };
      server.close(() => {
        if (--pending === 0) { console.log(JSON.stringify(results)); }
      });
    });
  });
}
"""
    try:
        completed = subprocess.run(
            [str(PROJECT_NODE), "-e", code],
            env=env,
            capture_output=True,
            text=True,
            timeout=15,
        )
        if completed.returncode != 0:
            return {
                "status": "BLOCKED",
                "exit_code": completed.returncode,
                "stderr": completed.stderr[-1000:],
            }
        results = json.loads(completed.stdout)
        passed = all(row.get("status") == "PASS" for row in results.values())
        return {"status": "PASS" if passed else "BLOCKED", "results": results}
    except (OSError, subprocess.SubprocessError, json.JSONDecodeError) as exc:
        return {"status": "BLOCKED", "error": f"{type(exc).__name__}: {exc}"}


def http_probe(env: dict[str, str]) -> dict[str, object]:
    server = ThreadingHTTPServer(("127.0.0.1", 0), FixtureHandler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    code = (
        "const http=require('node:http');"
        "http.get(process.argv[1],r=>{let b='';r.on('data',c=>b+=c);"
        "r.on('end',()=>{console.log(b);process.exit(b==='phase01-r2-loopback-fixture'?0:2)})})"
        ".on('error',e=>{console.error(e.code||e.message);process.exit(1)})"
    )
    try:
        completed = subprocess.run(
            [str(PROJECT_NODE), "-e", code, f"http://127.0.0.1:{port}/fixture"],
            env=env,
            capture_output=True,
            text=True,
            timeout=10,
        )
        return {
            "status": "PASS" if completed.returncode == 0 else "BLOCKED",
            "exit_code": completed.returncode,
            "stdout": completed.stdout.strip(),
            "stderr": completed.stderr.strip(),
        }
    finally:
        server.shutdown()
        server.server_close()


def subprocess_probe(root: Path, env: dict[str, str]) -> dict[str, object]:
    results: dict[str, object] = {}
    py = subprocess.run(
        [sys.executable, "-S", "-c", "print('python-child-ok')"],
        env=env,
        capture_output=True,
        text=True,
        timeout=10,
    )
    results["python"] = {
        "status": "PASS" if py.returncode == 0 else "BLOCKED",
        "exit_code": py.returncode,
        "stdout": py.stdout.strip(),
        "stderr": py.stderr.strip(),
    }

    git_dir = root / "git-repository"
    git_commands = [
        ["git", "init", "-q", str(git_dir)],
        ["git", "-C", str(git_dir), "config", "user.name", "Phase 01 R2 Fixture"],
        [
            "git",
            "-C",
            str(git_dir),
            "config",
            "user.email",
            "phase01-r2@example.invalid",
        ],
    ]
    try:
        for command in git_commands:
            completed = subprocess.run(
                command, env=env, capture_output=True, text=True, timeout=15
            )
            if completed.returncode != 0:
                results["git"] = {
                    "status": "BLOCKED",
                    "command": command[:3],
                    "exit_code": completed.returncode,
                    "stderr": completed.stderr[-1000:],
                }
                break
        else:
            results["git"] = {"status": "PASS"}
    except (OSError, subprocess.SubprocessError) as exc:
        results["git"] = {"status": "BLOCKED", "error": f"{type(exc).__name__}: {exc}"}
    return results


def browser_probe(root: Path, env: dict[str, str]) -> dict[str, object]:
    chrome = Path(r"C:\Program Files\Google\Chrome\Application\chrome.exe")
    edge = Path(r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe")
    if not chrome.is_file() and not edge.is_file():
        return {"status": "BLOCKED", "error": "Chrome and Edge are absent"}
    server = ThreadingHTTPServer(("127.0.0.1", 0), FixtureHandler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    executable = chrome if chrome.is_file() else edge
    code = r"""
const { chromium } = require("@playwright/test");
(async () => {
  let browser;
  try {
    browser = await chromium.launch({
      executablePath: process.env.R2_BROWSER_PATH,
      headless: true,
      args: ["--disable-breakpad", "--disable-crash-reporter", "--disable-features=Crashpad"],
    });
    const context = await browser.newContext({ serviceWorkers: "block" });
    const page = await context.newPage();
    const response = await page.goto(process.env.R2_BROWSER_URL, { waitUntil: "domcontentloaded", timeout: 30000 });
    const body = await page.locator("body").innerText();
    console.log(JSON.stringify({ status: response?.status(), body }));
    process.exit(response?.status() === 200 && body === "phase01-r2-loopback-fixture" ? 0 : 2);
  } catch (error) {
    console.error(error && error.stack ? error.stack : String(error));
    process.exitCode = 1;
  } finally {
    if (browser) await browser.close();
  }
})();
"""
    browser_env = dict(env)
    for key in ("HOME", "USERPROFILE", "LOCALAPPDATA", "APPDATA", "TEMP", "TMP", "TMPDIR"):
        value = os.environ.get(key)
        if value:
            browser_env[key] = value
    browser_env.update(
        R2_BROWSER_PATH=str(executable),
        R2_BROWSER_URL=f"http://127.0.0.1:{port}/fixture",
    )
    try:
        completed = subprocess.run(
            [str(PROJECT_NODE), "-e", code],
            cwd=REPO / "web",
            env=browser_env,
            capture_output=True,
            text=True,
            timeout=60,
        )
        return {
            "status": "PASS" if completed.returncode == 0 else "BLOCKED",
            "exit_code": completed.returncode,
            "stdout": completed.stdout.strip()[-2000:],
            "stderr": completed.stderr.strip()[-2000:],
            "executable": str(executable),
        }
    except (OSError, subprocess.SubprocessError) as exc:
        return {"status": "BLOCKED", "error": f"{type(exc).__name__}: {exc}"}
    finally:
        server.shutdown()
        server.server_close()


def external_route_probe(env: dict[str, str]) -> dict[str, object]:
    """Probe TEST-NET-1 only; port 9 has no application and no paid provider."""
    code = (
        "import socket,sys\n"
        "s=socket.socket();s.settimeout(2)\n"
        "try:\n"
        " s.connect(('192.0.2.1',9));print('CONNECTED');sys.exit(0)\n"
        "except OSError as e:\n"
        " print(type(e).__name__,getattr(e,'winerror',None),str(e));sys.exit(3)\n"
    )
    try:
        completed = subprocess.run(
            [sys.executable, "-S", "-c", code],
            env=env,
            capture_output=True,
            text=True,
            timeout=8,
        )
        connected = completed.stdout.strip() == "CONNECTED"
        return {
            "status": "OPEN" if connected else "BLOCKED_OR_UNREACHABLE",
            "target": "192.0.2.1:9",
            "provider_contacted": False,
            "exit_code": completed.returncode,
            "observation": completed.stdout.strip(),
        }
    except (OSError, subprocess.SubprocessError) as exc:
        return {
            "status": "BLOCKED_OR_UNREACHABLE",
            "target": "192.0.2.1:9",
            "provider_contacted": False,
            "error": f"{type(exc).__name__}: {exc}",
        }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--scratch", type=Path, default=REPO / ".pytest_tmp")
    parser.add_argument("--json", type=Path)
    args = parser.parse_args()
    args.scratch.mkdir(parents=True, exist_ok=True)
    root = Path(tempfile.mkdtemp(prefix="r2-preflight-", dir=args.scratch))
    started = time.monotonic()
    env = isolated_env(root)
    result: dict[str, object] = {
        "phase": "01-R2",
        "recorded_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "host": {
            "os": platform.platform(),
            "python": platform.python_version(),
            "project_node": str(PROJECT_NODE),
            "git": shutil.which("git"),
        },
        "token": token_identity(),
        "credential_environment": {
            key: key.upper() in PASSTHROUGH for key in env if "KEY" in key.upper()
        },
    }
    result["symlink"] = symlink_probe(root)
    result["python_loopback"] = python_loopback_probe()
    result["node_loopback"] = node_loopback_probe(env)
    result["http_loopback"] = http_probe(env)
    result["subprocess"] = subprocess_probe(root, env)
    result["browser"] = browser_probe(root, env)
    result["external_route"] = external_route_probe(env)
    result["seconds"] = round(time.monotonic() - started, 3)
    result["scratch"] = str(root)
    passed = (
        result["symlink"].get("status") == "PASS"
        and all(row.get("status") == "PASS" for row in result["python_loopback"].values())
        and result["node_loopback"].get("status") == "PASS"
        and result["http_loopback"].get("status") == "PASS"
        and all(row.get("status") == "PASS" for row in result["subprocess"].values())
        and result["browser"].get("status") == "PASS"
        and result["external_route"].get("status") != "OPEN"
    )
    result["status"] = "PASS" if passed else "BLOCKED"
    rendered = json.dumps(result, ensure_ascii=False, indent=2)
    if args.json:
        args.json.parent.mkdir(parents=True, exist_ok=True)
        args.json.write_text(rendered + "\n", encoding="utf-8")
    print(rendered)
    return 0 if passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
