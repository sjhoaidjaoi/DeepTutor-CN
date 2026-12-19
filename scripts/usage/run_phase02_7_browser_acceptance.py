"""Orchestrate isolated backend + built Next.js server + real Edge Playwright run for Phase 02.7."""

from __future__ import annotations

import asyncio
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import urllib.request

REPO_ROOT = Path(__file__).resolve().parents[2]
WEB_DIR = REPO_ROOT / "web"
LOG_PATH = REPO_ROOT / "docs-cn" / "phase-02-7" / "logs" / "playwright-phase02-7.log"

if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from scripts.usage.seed_phase02_7_browser_env import seed_isolated_home


def _wait_http(url: str, timeout_s: float = 60.0) -> None:
    deadline = time.monotonic() + timeout_s
    last_err = ""
    while time.monotonic() < deadline:
        try:
            with urllib.request.urlopen(url, timeout=2.0) as resp:
                if resp.status < 500:
                    return
        except Exception as exc:
            last_err = str(exc)
        time.sleep(0.4)
    raise RuntimeError(f"Timed out waiting for {url}: {last_err}")


def _terminate_tree(proc: subprocess.Popen | None) -> None:
    if proc is None or proc.poll() is not None:
        return
    if os.name == "nt":
        subprocess.run(
            ["taskkill", "/F", "/T", "/PID", str(proc.pid)],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            check=False,
        )
    else:
        proc.terminate()
    try:
        proc.wait(timeout=5)
    except Exception:
        proc.kill()


def main() -> int:
    LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="p027_browser_home_") as tmp:
        home_dir = Path(tmp)
        seed_info = asyncio.run(seed_isolated_home(home_dir))
        demo_sess_id = seed_info["session_id"]

        backend_env = {
            **os.environ,
            "DEEPTUTOR_HOME": str(home_dir),
            "DEEPTUTOR_MODEL_RUNTIME_MODE": "offline_test",
            "DEEPTUTOR_AUTH_ENABLED": "false",
            "BACKEND_PORT": "18027",
            "FRONTEND_PORT": "13027",
        }
        frontend_env = {
            **os.environ,
            "DEEPTUTOR_HOME": str(home_dir),
            "DEEPTUTOR_API_BASE_URL": "http://127.0.0.1:18027",
            "NEXT_PUBLIC_API_BASE": "http://127.0.0.1:18027",
            "DEEPTUTOR_AUTH_ENABLED": "false",
            "NEXT_PUBLIC_AUTH_ENABLED": "false",
            "PORT": "13027",
            "HOSTNAME": "127.0.0.1",
        }

        be_proc: subprocess.Popen | None = None
        fe_proc: subprocess.Popen | None = None
        try:
            be_proc = subprocess.Popen(
                [
                    str(REPO_ROOT / ".venv" / "Scripts" / "python.exe"),
                    "-m",
                    "uvicorn",
                    "deeptutor.api.main:app",
                    "--host",
                    "127.0.0.1",
                    "--port",
                    "18027",
                    "--no-access-log",
                ],
                cwd=str(REPO_ROOT),
                env=backend_env,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                encoding="utf-8",
                errors="replace",
            )
            _wait_http("http://127.0.0.1:18027/health/live", timeout_s=60.0)

            fe_proc = subprocess.Popen(
                ["npm.cmd" if os.name == "nt" else "npm", "run", "start", "--", "-H", "127.0.0.1", "-p", "13027"],
                cwd=str(WEB_DIR),
                env=frontend_env,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                encoding="utf-8",
                errors="replace",
            )
            _wait_http("http://127.0.0.1:13027/settings/usage", timeout_s=60.0)

            with urllib.request.urlopen(
                "http://127.0.0.1:13027/api/settings/usage/overview?preset=last_30d",
                timeout=10.0,
            ) as resp:
                overview = json.loads(resp.read().decode("utf-8"))
            recorded_calls = int((overview.get("counts") or {}).get("recorded_call_count") or 0)
            currencies = overview.get("estimated_costs_by_currency") or {}
            unknown_cost_calls = int((overview.get("cost_coverage") or {}).get("unknown_cost_calls") or 0)
            if recorded_calls != 24 or "CNY" not in currencies or "USD" not in currencies or unknown_cost_calls < 2:
                raise RuntimeError(
                    f"Unexpected overview precheck before Playwright: {json.dumps(overview, ensure_ascii=False)}"
                )
            print("Verified seeded usage overview:", json.dumps({
                "recorded_call_count": recorded_calls,
                "estimated_costs_by_currency": currencies,
                "unknown_cost_calls": unknown_cost_calls,
            }, ensure_ascii=False))

            pw_env = {
                **os.environ,
                "WEB_BASE_URL": "http://127.0.0.1:13027",
                "PHASE02_7_DEMO_SESSION_ID": demo_sess_id,
            }
            pw = subprocess.run(
                [
                    "npx.cmd" if os.name == "nt" else "npx",
                    "playwright",
                    "test",
                    "-c",
                    "playwright.phase02-7.config.ts",
                ],
                cwd=str(WEB_DIR),
                env=pw_env,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                encoding="utf-8",
                errors="replace",
            )
            LOG_PATH.write_text(pw.stdout or "", encoding="utf-8")
            print(pw.stdout)
            return pw.returncode
        finally:
            _terminate_tree(fe_proc)
            _terminate_tree(be_proc)


if __name__ == "__main__":
    raise SystemExit(main())
