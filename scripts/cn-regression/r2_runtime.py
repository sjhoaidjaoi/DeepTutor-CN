"""Start and verify an isolated Phase 01-R2 runtime with a local fake model."""

from __future__ import annotations

import argparse
import asyncio
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import re
import socket
import subprocess
import sys
import tempfile
import threading
import time
from urllib.error import URLError
from urllib.request import ProxyHandler, build_opener

import websockets

from r2_preflight import token_identity


SCRIPTS = Path(__file__).resolve().parent
REPO = SCRIPTS.parents[1]
PYTHON = REPO / ".venv" / "Scripts" / "python.exe"
NODE = Path.home() / "AppData/Local/DeepTutor/tools/node-v22.23.5-win-x64/node.exe"
OUTPUT = REPO / "docs-cn" / "phase-01-r2"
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


class FakeModelState:
    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.requests: list[dict[str, object]] = []
        self.rejected_auth = 0

    def record(self, path: str, authorization: str, stream: bool) -> None:
        with self.lock:
            self.requests.append({
                "path": path,
                "stream": stream,
                "fixture_auth": authorization == "Bearer fixture-r2-model",
            })


class FakeModelHandler(BaseHTTPRequestHandler):
    state: FakeModelState

    def log_message(self, format: str, *args: object) -> None:
        return

    def _json(self, payload: dict, status: int = 200) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self) -> None:  # noqa: N802
        if self.path.rstrip("/") in {"/v1/models", "/models"}:
            self._json({
                "object": "list",
                "data": [
                    {"id": "r2-fixture-model", "object": "model", "owned_by": "fixture"},
                    {"id": "r2-alt-model", "object": "model", "owned_by": "fixture"},
                ],
            })
            return
        self._json({"error": {"message": "fixture route not found"}}, 404)

    def do_POST(self) -> None:  # noqa: N802
        length = int(self.headers.get("Content-Length") or "0")
        raw = self.rfile.read(length)
        try:
            payload = json.loads(raw or b"{}")
        except json.JSONDecodeError:
            payload = {}
        path = self.path.split("?", 1)[0]
        authorization = self.headers.get("Authorization", "")
        stream = bool(payload.get("stream")) if isinstance(payload, dict) else False
        if authorization != "Bearer fixture-r2-model":
            with self.state.lock:
                self.state.rejected_auth += 1
            self._json({"error": {"message": "fixture credential required"}}, 401)
            return
        self.state.record(path, authorization, stream)
        if path.endswith("/chat/completions"):
            self._chat_completion(payload, stream)
            return
        if path.endswith("/responses"):
            self._responses(payload, stream)
            return
        if path.endswith("/embeddings"):
            self._json({
                "object": "list",
                "data": [{"object": "embedding", "index": 0, "embedding": [0.01] * 32}],
                "model": "r2-fixture-model",
                "usage": {"prompt_tokens": 1, "total_tokens": 1},
            })
            return
        self._json({"error": {"message": "fixture route not found"}}, 404)

    def _chat_completion(self, payload: dict, stream: bool) -> None:
        model = str(payload.get("model") or "r2-fixture-model")
        content = "R2 fixture model response"
        request_id = f"chatcmpl-r2-{int(time.time() * 1000)}"
        if stream:
            chunks = [
                {
                    "id": request_id,
                    "object": "chat.completion.chunk",
                    "created": int(time.time()),
                    "model": model,
                    "choices": [{
                        "index": 0,
                        "delta": {"role": "assistant", "content": content},
                        "finish_reason": None,
                    }],
                },
                {
                    "id": request_id,
                    "object": "chat.completion.chunk",
                    "created": int(time.time()),
                    "model": model,
                    "choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}],
                    "usage": {"prompt_tokens": 8, "completion_tokens": 4, "total_tokens": 12},
                },
            ]
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Cache-Control", "no-cache")
            self.end_headers()
            for chunk in chunks:
                self.wfile.write(
                    f"data: {json.dumps(chunk, ensure_ascii=False)}\n\n".encode("utf-8")
                )
                self.wfile.flush()
            self.wfile.write(b"data: [DONE]\n\n")
            self.wfile.flush()
            return
        self._json({
            "id": request_id,
            "object": "chat.completion",
            "created": int(time.time()),
            "model": model,
            "choices": [{
                "index": 0,
                "message": {"role": "assistant", "content": content},
                "finish_reason": "stop",
            }],
            "usage": {"prompt_tokens": 8, "completion_tokens": 4, "total_tokens": 12},
        })

    def _responses(self, payload: dict, stream: bool) -> None:
        content = "R2 fixture model response"
        if stream:
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.end_headers()
            events = [
                {
                    "type": "response.output_text.delta",
                    "delta": content,
                    "output_index": 0,
                    "content_index": 0,
                },
                {"type": "response.completed", "response": {"status": "completed"}},
            ]
            for event in events:
                self.wfile.write(
                    f"event: {event['type']}\ndata: {json.dumps(event)}\n\n".encode("utf-8")
                )
            self.wfile.flush()
            return
        self._json({
            "id": "resp-r2-fixture",
            "object": "response",
            "status": "completed",
            "model": str(payload.get("model") or "r2-fixture-model"),
            "output": [{
                "type": "message",
                "role": "assistant",
                "content": [{"type": "output_text", "text": content}],
            }],
        })


def free_port(used: set[int]) -> int:
    while True:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        if port not in used:
            used.add(port)
            return port


def runtime_env(root: Path) -> dict[str, str]:
    env = {key: value for key, value in os.environ.items() if key.upper() in PASSTHROUGH}
    home = root / "home"
    temp = root / "tmp"
    runtime = root / "runtime"
    local = root / "local"
    roaming = root / "roaming"
    for directory in (home, temp, runtime, local, roaming):
        directory.mkdir(parents=True, exist_ok=True)
    drive, home_path = os.path.splitdrive(home)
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
        DEEPTUTOR_HOME=str(root),
        DEEPTUTOR_OFFLINE_SOURCE=str(REPO),
        DEEPTUTOR_R2_NETWORK_MODE="LOOPBACK_ONLY",
        DEEPTUTOR_REGRESSION_MODE="OFFLINE",
        PYTHONPATH=os.pathsep.join(map(str, (SCRIPTS / "r2_loopback", REPO, SCRIPTS))),
        PYTHONNOUSERSITE="1",
        PYTHONUTF8="1",
        PYTHONDONTWRITEBYTECODE="1",
        PYTHONSAFEPATH="1",
        NEXT_TELEMETRY_DISABLED="1",
        NEXT_FONT_GOOGLE_MOCKED_RESPONSES=str(
            REPO / "web/scripts/phase01-r1-font-responses.cjs"
        ),
        NODE_OPTIONS=f"--require={SCRIPTS / 'r2_loopback' / 'node_guard.cjs'}",
        NPM_CONFIG_OFFLINE="true",
        NPM_CONFIG_UPDATE_NOTIFIER="false",
        NPM_CONFIG_AUDIT="false",
        NPM_CONFIG_FUND="false",
        PIP_NO_INDEX="1",
        PIP_CONFIG_FILE=os.devnull,
        GIT_CONFIG_NOSYSTEM="1",
        GIT_CONFIG_GLOBAL=os.devnull,
        NO_PROXY="*",
        PATH=os.pathsep.join(
            (str(NODE.parent), str(PYTHON.parent), env.get("PATH", ""))
        ),
    )
    return env


def write_fixture_settings(root: Path, backend_port: int, frontend_port: int, model_port: int) -> None:
    settings = root / "data" / "user" / "settings"
    settings.mkdir(parents=True, exist_ok=True)
    (settings / "system.json").write_text(json.dumps({
        "version": 1,
        "version_check_enabled": False,
        "backend_port": backend_port,
        "backend_workers": 1,
        "frontend_port": frontend_port,
        "next_public_api_base": "",
        "next_public_api_base_external": "",
        "cors_origins": [f"http://127.0.0.1:{frontend_port}", f"http://localhost:{frontend_port}"],
        "security_guard": {"enabled": False},
    }, indent=2) + "\n", encoding="utf-8")
    (settings / "auth.json").write_text(json.dumps({
        "version": 1,
        "enabled": False,
        "username": "r2-fixture",
        "password_hash": "",
    }, indent=2) + "\n", encoding="utf-8")
    (settings / "model_catalog.json").write_text(json.dumps({
        "version": 1,
        "services": {
            "llm": {
                "active_profile_id": "r2-profile",
                "active_model_id": "r2-chat",
                "profiles": [{
                    "id": "r2-profile",
                    "name": "R2 Local Fixture",
                    "binding": "openai",
                    "base_url": f"http://127.0.0.1:{model_port}/v1",
                    "api_key": "fixture-r2-model",
                    "api_format": "openai_chat",
                    "models": [
                        {
                            "id": "r2-chat",
                            "name": "R2 Fixture Model",
                            "model": "r2-fixture-model",
                            "capabilities": {"tools": False, "vision": False, "json_output": True},
                        },
                        {
                            "id": "r2-alt",
                            "name": "R2 Alt Model",
                            "model": "r2-alt-model",
                            "capabilities": {"tools": False, "vision": False, "json_output": True},
                        },
                    ],
                }],
                "fallbacks": [],
            }
        },
    }, indent=2) + "\n", encoding="utf-8")


def http_json(url: str, timeout: float = 3) -> tuple[int, object]:
    opener = build_opener(ProxyHandler({}))
    with opener.open(url, timeout=timeout) as response:
        return response.status, json.loads(response.read())


def wait_ready(backend: str, frontend: str, timeout: float = 600) -> dict[str, object]:
    deadline = time.monotonic() + timeout
    last_error = ""
    while time.monotonic() < deadline:
        try:
            backend_status, health = http_json(f"{backend}/health/ready", timeout=2)
            with build_opener(ProxyHandler({})).open(frontend, timeout=3) as response:
                frontend_status = response.status
            if backend_status == 200 and frontend_status == 200:
                return {
                    "backend_status": backend_status,
                    "health": health,
                    "frontend_status": frontend_status,
                    "seconds": round(timeout - (deadline - time.monotonic()), 3),
                }
        except (OSError, URLError, ValueError) as exc:
            last_error = f"{type(exc).__name__}: {exc}"
        time.sleep(0.5)
    raise TimeoutError(f"isolated runtime did not become ready: {last_error}")


async def create_session(backend: str) -> dict[str, object]:
    events: list[dict[str, object]] = []
    session_id = ""
    turn_id = ""
    async with websockets.connect(
        backend.replace("http://", "ws://") + "/ws",
        max_size=None,
        open_timeout=10,
    ) as socket:
        await socket.send(json.dumps({
            "type": "start_turn",
            "protocol_version": "2.0",
            "content": "请用 R2 本地假模型回答，并用于历史持久化验证。",
            "capability": "chat",
            "llm_selection": {"profile_id": "r2-profile", "model_id": "r2-chat"},
        }, ensure_ascii=False))
        deadline = time.monotonic() + 90
        while time.monotonic() < deadline:
            raw = await asyncio.wait_for(socket.recv(), timeout=max(1, deadline - time.monotonic()))
            frame = json.loads(raw)
            events.append(frame)
            session_id = str(frame.get("session_id") or session_id)
            turn_id = str(frame.get("turn_id") or turn_id)
            if frame.get("type") in {"error", "protocol_error"}:
                raise RuntimeError(f"fixture turn failed: {frame}")
            if frame.get("type") == "done":
                return {
                    "session_id": session_id,
                    "turn_id": turn_id,
                    "event_count": len(events),
                    "types": [str(item.get("type") or "") for item in events],
                    "events": events[-12:],
                }
    raise TimeoutError("fixture turn did not emit done")


def run_ui(root: Path, frontend: str, session_id: str, env: dict[str, str]) -> dict[str, object]:
    ui_env = dict(env)
    # Playwright creates a new temporary user-data directory under these host
    # paths. Chrome rejects DevTools when its profile parent is inside this
    # checkout's isolated test temp tree, so use the host temp locations while
    # retaining the network guard and never opening the user's browser profile.
    for key in ("HOME", "USERPROFILE", "LOCALAPPDATA", "APPDATA", "TEMP", "TMP", "TMPDIR"):
        value = os.environ.get(key)
        if value:
            ui_env[key] = value
    ui_env.update(
        R2_FRONTEND_URL=frontend,
        R2_SESSION_ID=session_id,
        R2_UI_OUTPUT_DIR=str(OUTPUT),
    )
    completed = subprocess.run(
        [str(NODE), str(REPO / "web/scripts/phase01-r2-ui.mjs")],
        cwd=REPO / "web",
        env=ui_env,
        capture_output=True,
        text=True,
        timeout=900,
    )
    (OUTPUT / "logs").mkdir(parents=True, exist_ok=True)
    (OUTPUT / "logs" / "ui-browser.log").write_text(
        completed.stdout + completed.stderr,
        encoding="utf-8",
    )
    report = json.loads((OUTPUT / "ui-regression.json").read_text(encoding="utf-8"))
    return {"exit_code": completed.returncode, "report": report}


def start_backend(
    root: Path, env: dict[str, str], backend_port: int
) -> tuple[subprocess.Popen, Path]:
    log = root / "backend.log"
    output = log.open("wb")
    process = subprocess.Popen(
        [
            str(PYTHON),
            "-m",
            "uvicorn",
            "deeptutor.api.main:app",
            "--app-dir",
            str(REPO),
            "--host",
            "127.0.0.1",
            "--port",
            str(backend_port),
            "--log-level",
            "info",
            "--no-access-log",
            "--no-proxy-headers",
        ],
        cwd=REPO,
        env=env,
        stdout=output,
        stderr=subprocess.STDOUT,
    )
    process._r2_log = output  # type: ignore[attr-defined]
    return process, log


def start_frontend(
    root: Path,
    env: dict[str, str],
    dist_name: str,
    frontend_port: int,
    backend: str,
) -> tuple[subprocess.Popen, Path]:
    standalone = REPO / "web" / dist_name / "standalone"
    server = standalone / "server.js"
    if not server.is_file():
        raise FileNotFoundError(f"standalone frontend is absent: {server}")
    frontend_env = dict(env)
    frontend_env.update(
        PORT=str(frontend_port),
        HOSTNAME="127.0.0.1",
        DEEPTUTOR_API_BASE_URL=backend,
        BACKEND_PORT=backend.rsplit(":", 1)[-1],
        NEXT_PUBLIC_AUTH_ENABLED="false",
        DEEPTUTOR_AUTH_ENABLED="false",
    )
    log = root / "frontend.log"
    output = log.open("wb")
    process = subprocess.Popen(
        [str(NODE), str(server)],
        cwd=standalone,
        env=frontend_env,
        stdout=output,
        stderr=subprocess.STDOUT,
    )
    process._r2_log = output  # type: ignore[attr-defined]
    return process, log


def stop_process(name: str, process: subprocess.Popen) -> dict[str, object]:
    from deeptutor.runtime.process import kill_process_tree

    before = process.poll()
    if before is None:
        try:
            kill_process_tree(process.pid)
        finally:
            try:
                process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=10)
    output = getattr(process, "_r2_log", None)
    if output is not None:
        output.close()
    return {"name": name, "before_exit": before, "after_exit": process.poll()}


def prepare_build(
    env: dict[str, str], backend: str, dist_name: str
) -> subprocess.CompletedProcess:
    build_env = dict(env)
    build_env.update(
        DEEPTUTOR_NEXT_DIST_DIR=dist_name,
        NEXT_PUBLIC_API_BASE=backend,
        NEXT_PUBLIC_AUTH_ENABLED="false",
    )
    return subprocess.run(
        [
            str(NODE),
            str(NODE.parent / "node_modules" / "npm" / "bin" / "npm-cli.js"),
            "run",
            "build",
        ],
        cwd=REPO / "web",
        env=build_env,
        capture_output=True,
        text=True,
        timeout=900,
    )


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--timeout", type=int, default=900)
    parser.add_argument(
        "--reuse-dist",
        action="store_true",
        help="Reuse the newest completed isolated R2 production build.",
    )
    args = parser.parse_args()
    if token_identity().get("appcontainer") is True:
        parser.error("Run this check outside the network-disabled AppContainer.")
    OUTPUT.mkdir(parents=True, exist_ok=True)
    root = Path(tempfile.mkdtemp(prefix="r2-runtime-", dir=REPO / ".pytest_tmp"))
    used: set[int] = set()
    backend_port = free_port(used)
    frontend_port = free_port(used)
    model_port = free_port(used)
    write_fixture_settings(root, backend_port, frontend_port, model_port)
    env = runtime_env(root)
    state = FakeModelState()
    handler = type("BoundFakeModelHandler", (FakeModelHandler,), {"state": state})
    fake_server = ThreadingHTTPServer(("127.0.0.1", model_port), handler)
    threading.Thread(target=fake_server.serve_forever, daemon=True).start()
    result: dict[str, object] = {
        "phase": "01-R2",
        "recorded_at": datetime.now().astimezone().isoformat(),
        "runtime_home": str(root),
        "ports": {
            "backend": backend_port,
            "frontend": frontend_port,
            "fake_model": model_port,
        },
        "credentials": "fixture-r2-model only; no real provider environment",
        "fake_model_requests": [],
        "stages": [],
    }
    dist_name = f".next-r2-{root.name}"
    if args.reuse_dist:
        candidates = sorted(
            (
                path
                for path in (REPO / "web").glob(".next-r2-*")
                if (path / "standalone" / "server.js").is_file()
                and (path / "BUILD_ID").is_file()
            ),
            key=lambda path: path.stat().st_mtime,
            reverse=True,
        )
        if not candidates:
            parser.error("--reuse-dist was requested but no completed R2 build exists")
        dist_name = candidates[0].name
        built = (REPO / "web" / dist_name / "standalone" / "server.js").read_text(
            encoding="utf-8"
        )
        match = re.search(
            r'"NEXT_PUBLIC_API_BASE":"http://127\.0\.0\.1:(\d+)"', built
        )
        if match:
            backend_port = int(match.group(1))
            write_fixture_settings(root, backend_port, frontend_port, model_port)
    backend = f"http://127.0.0.1:{backend_port}"
    frontend = f"http://127.0.0.1:{frontend_port}"
    result["ports"]["backend"] = backend_port
    backend_process: subprocess.Popen | None = None
    frontend_process: subprocess.Popen | None = None
    try:
        build = (
            subprocess.CompletedProcess([], 0, stdout="reused isolated R2 build\n", stderr="")
            if args.reuse_dist
            else prepare_build(env, backend, dist_name)
        )
        result["production_build"] = {
            "dist_name": dist_name,
            "exit_code": build.returncode,
            "stdout": build.stdout[-12000:],
            "stderr": build.stderr[-12000:],
        }
        if build.returncode != 0:
            raise RuntimeError(f"production build failed: {build.stderr or build.stdout}")
        backend_process, backend_log = start_backend(root, env, backend_port)
        frontend_process, frontend_log = start_frontend(
            root, env, dist_name, frontend_port, backend
        )
        result["processes"] = {
            "backend_pid": backend_process.pid,
            "frontend_pid": frontend_process.pid,
            "backend_log": str(backend_log),
            "frontend_log": str(frontend_log),
        }
        ready = wait_ready(backend, frontend, timeout=args.timeout)
        result["first_ready"] = ready
        openapi_status, openapi = http_json(f"{backend}/openapi.json")
        sessions_status, sessions = http_json(f"{backend}/api/sessions?limit=20")
        result["api"] = {
            "health_status": ready["backend_status"],
            "openapi_status": openapi_status,
            "openapi_path_count": len(openapi.get("paths", {})),
            "sessions_status": sessions_status,
            "sessions_before": len(sessions.get("sessions", sessions.get("items", [])))
            if isinstance(sessions, dict)
            else None,
        }
        turn = asyncio.run(create_session(backend))
        session_id = str(turn["session_id"])
        if not session_id:
            raise RuntimeError("turn completed without a session id")
        result["turn"] = turn
        ui = run_ui(root, frontend, session_id, env)
        result["ui"] = {
            "exit_code": ui["exit_code"],
            "passed": bool(ui["report"].get("passed")),
            "page_count": ui["report"].get("pageCount"),
            "interactions": ui["report"].get("interactions"),
            "blocked_external_requests": len(ui["report"].get("blockedExternalRequests", [])),
        }
        result["stop"] = [
            stop_process("frontend", frontend_process),
            stop_process("backend", backend_process),
        ]
        frontend_process = None
        backend_process = None
        time.sleep(2)
        backend_process, backend_log = start_backend(root, env, backend_port)
        frontend_process, frontend_log = start_frontend(
            root, env, dist_name, frontend_port, backend
        )
        result["restart_processes"] = {
            "backend_pid": backend_process.pid,
            "frontend_pid": frontend_process.pid,
            "backend_log": str(backend_log),
            "frontend_log": str(frontend_log),
        }
        result["second_ready"] = wait_ready(backend, frontend, timeout=args.timeout)
        detail_status, detail = http_json(f"{backend}/api/sessions/{session_id}")
        history_status, history = http_json(f"{backend}/api/sessions?limit=20")
        rows = history.get("sessions", history.get("items", [])) if isinstance(history, dict) else []
        result["persistence"] = {
            "detail_status": detail_status,
            "history_status": history_status,
            "session_found": any(str(row.get("id") or "") == session_id for row in rows),
            "sqlite_exists": (root / "data/user/chat_history.db").is_file(),
            "sqlite_bytes": (root / "data/user/chat_history.db").stat().st_size
            if (root / "data/user/chat_history.db").is_file()
            else 0,
            "message_count": len(detail.get("messages", [])) if isinstance(detail, dict) else None,
        }
        result["final_stop"] = [
            stop_process("frontend", frontend_process),
            stop_process("backend", backend_process),
        ]
        frontend_process = None
        backend_process = None
        result["fake_model_requests"] = state.requests
        result["fake_model_rejected_auth"] = state.rejected_auth
        result["passed"] = bool(
            ready["backend_status"] == 200
            and ready["frontend_status"] == 200
            and openapi_status == 200
            and sessions_status == 200
            and ui["report"].get("passed")
            and result["persistence"]["session_found"]
            and result["persistence"]["sqlite_exists"]
            and len(state.requests) > 0
            and state.rejected_auth == 0
        )
    except Exception as exc:
        result["error"] = f"{type(exc).__name__}: {exc}"
        result["cleanup_stop"] = []
        for name, process in (
            ("frontend", frontend_process),
            ("backend", backend_process),
        ):
            if process is None:
                continue
            try:
                result["cleanup_stop"].append(stop_process(name, process))
            except Exception as cleanup_error:
                result.setdefault("cleanup_errors", []).append(
                    f"{name}: {type(cleanup_error).__name__}: {cleanup_error}"
                )
        result["passed"] = False
    finally:
        fake_server.shutdown()
        fake_server.server_close()
    (OUTPUT / "final-runtime-report.json").write_text(
        json.dumps(result, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    print(json.dumps({
        "passed": result["passed"],
        "runtime_home": result["runtime_home"],
        "ports": result["ports"],
        "ui": result.get("ui"),
        "persistence": result.get("persistence"),
        "fake_model_requests": len(result["fake_model_requests"]),
        "error": result.get("error"),
    }, ensure_ascii=False, indent=2))
    return 0 if result["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
