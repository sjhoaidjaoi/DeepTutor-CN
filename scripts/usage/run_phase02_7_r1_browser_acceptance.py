"""Phase 02.7-R1: isolated backend + built Next.js + real Edge closure checks."""

from __future__ import annotations

import asyncio
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request
from uuid import uuid4

REPO_ROOT = Path(__file__).resolve().parents[2]
WEB_DIR = REPO_ROOT / "web"
ARTIFACT_DIR = REPO_ROOT / "docs-cn" / "phase-02-7-r1"
LOG_DIR = ARTIFACT_DIR / "logs"

if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from scripts.usage.seed_phase02_7_r1_browser_env import seed_isolated_home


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


def _http_json(url: str, method: str = "GET", payload: dict | None = None) -> dict:
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    request = urllib.request.Request(
        url,
        data=data,
        method=method,
        headers={"Content-Type": "application/json"} if data else {},
    )
    with urllib.request.urlopen(request, timeout=15.0) as resp:
        return json.loads(resp.read().decode("utf-8"))


def _post_browser_checks(home_dir: Path, api_base: str, expected: dict) -> dict:
    os.environ["DEEPTUTOR_HOME"] = str(home_dir)
    os.environ["DEEPTUTOR_MODEL_RUNTIME_MODE"] = "offline_test"
    if str(REPO_ROOT) not in sys.path:
        sys.path.insert(0, str(REPO_ROOT))

    from deeptutor.multi_user.models import LOCAL_ADMIN_ID
    from deeptutor.services.llm import metrics, request_budget, usage_accounting

    budget_cfg = request_budget.load_budget_config()
    assert budget_cfg.llm_max_calls == expected["budget_limit"], (
        f"browser budget save not persisted: {budget_cfg} != {expected['budget_limit']}"
    )
    pricing = _http_json(f"{api_base}/api/settings/usage/pricing")
    rules = [
        rule
        for rule in pricing.get("custom_rules", [])
        if rule.get("canonical_model_key") == "r1vendor:r1profile:r1-model"
    ]
    assert rules, "custom browser price rule missing"
    assert rules[0].get("version_id"), "custom browser price rule has no version id"

    # Insert one new call after the browser-saved price became effective. The
    # earlier seeded call must remain PRICE_UNKNOWN (no silent retroactive repricing).
    db_path = home_dir / "data" / "user" / "usage.sqlite3"
    now = time.time()
    new_id = "r1_after_price"
    columns = (
        "request_id, logical_request_id, parent_request_id, reserved_at, sent_at, finished_at, "
        "owner_id, user_id, session_id, turn_id, task_id, provider_id, model_id, profile_id, "
        "canonical_model_key, service_type, source, background, retry, fallback, test_mode, "
        "runtime_mode, test_run_id, budget_precision, status, http_status, failure_category, "
        "sent_evidence, token_usage_source, prompt_tokens, completion_tokens, total_tokens, "
        "cache_read_input_tokens, cache_creation_input_tokens, reasoning_tokens, task_kind, attempt_index"
    )
    values = (
        new_id, new_id, "", now + 1, now + 1.01, now + 1.5,
        LOCAL_ADMIN_ID, LOCAL_ADMIN_ID, "sess_r1", "turn_r1", "task_r1",
        "r1vendor", "r1-model", "r1profile", "r1vendor:r1profile:r1-model",
        "llm", "chat", 0, 0, 0, 0, "normal", "", "exact_network", "success",
        200, "", "exact_network_sent", "provider", 1000, 500, 1500, 0, 0, 0, "literature_review", 0,
    )
    conn = request_budget._connect(db_path)
    try:
        conn.execute("BEGIN IMMEDIATE")
        conn.execute(f"INSERT INTO model_request_events ({columns}) VALUES ({','.join('?' for _ in values)})", values)
        conn.execute("COMMIT")
    finally:
        conn.close()

    time.sleep(1.6)
    today = _http_json(f"{api_base}/api/settings/usage/overview?preset=today")
    # New 1000/500 call at 2/6 CNY per 1M = 0.005 CNY.
    expected_cny = str(__import__("decimal").Decimal(expected["today"]["cny"]) + __import__("decimal").Decimal("0.005"))
    actual_cny = str(today.get("estimated_costs_by_currency", {}).get("CNY", "0"))
    assert __import__("decimal").Decimal(actual_cny) == __import__("decimal").Decimal(expected_cny), (
        actual_cny,
        expected_cny,
    )

    calls = _http_json(
        f"{api_base}/api/settings/usage/calls?preset=today&data_scope=normal&model=r1-model&page=1&page_size=50"
    )
    by_id = {item["entry_id"]: item for item in calls.get("items", [])}
    assert by_id["r1_today_hist_price"]["cost"]["status"] == "PRICE_UNKNOWN"
    assert by_id["r1_today_hist_price"]["cost"]["total_cost"] is None
    assert by_id[new_id]["cost"]["status"] == "ESTIMATED_FROM_PROVIDER_USAGE"
    assert __import__("decimal").Decimal(str(by_id[new_id]["cost"]["total_cost"])) == __import__("decimal").Decimal("0.005")

    # Budget enforcement against a real loopback HTTP model endpoint.
    hits = {"count": 0}

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):  # noqa: N802
            hits["count"] += 1
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(b'{"ok":true}')

        def log_message(self, *_args):
            return

    server = ThreadingHTTPServer(("127.0.0.1", 18128), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()

    async def _run_budget_calls() -> dict:
        collector = metrics.TurnUsage(
            session_id=f"r1-budget-{uuid4().hex}",
            turn_id=f"r1-turn-{uuid4().hex}",
            owner_id=LOCAL_ADMIN_ID,
        )
        usage_token = metrics.current_usage.set(collector)
        try:
            with request_budget.model_call_scope(
                provider_id="local-verify",
                model_id="local-r1",
                service_type="llm",
                source="browser-r1-verify",
            ):
                async with request_budget.governed_async_client(timeout=10.0) as client:
                    first = await client.post(
                        "http://127.0.0.1:18128/v1/chat/completions",
                        json={"model": "local-r1"},
                    )
                    assert first.status_code == 200
                    blocked = False
                    reason = ""
                    try:
                        await client.post(
                            "http://127.0.0.1:18128/v1/chat/completions",
                            json={"model": "local-r1"},
                        )
                    except request_budget.ModelBudgetExceeded as exc:
                        blocked = True
                        reason = getattr(exc, "reason", "budget_exceeded")
                    return {"blocked": blocked, "reason": reason, "first_status": first.status_code}
        finally:
            metrics.current_usage.reset(usage_token)

    try:
        enforcement = asyncio.run(_run_budget_calls())
    finally:
        server.shutdown()
        server.server_close()
    assert enforcement["blocked"], "saved llm_max_calls=1 did not block the second send"
    assert hits["count"] == 1, f"expected exactly one physical loopback send, saw {hits['count']}"

    return {
        "budget_config_llm_max_calls": budget_cfg.llm_max_calls,
        "budget_enforcement": enforcement,
        "loopback_physical_sends": hits["count"],
        "price_rule_version": rules[0].get("version_id"),
        "historical_cost_status": by_id["r1_today_hist_price"]["cost"]["status"],
        "new_call_cost_status": by_id[new_id]["cost"]["status"],
        "new_call_total_cost": str(by_id[new_id]["cost"]["total_cost"]),
        "today_cny_before_new_call": expected["today"]["cny"],
        "today_cny_after_new_call": actual_cny,
    }


def main() -> int:
    ARTIFACT_DIR.mkdir(parents=True, exist_ok=True)
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="p027r1_browser_home_") as tmp:
        home_dir = Path(tmp)
        seed_info = seed_isolated_home(home_dir)
        expected = seed_info["expected"]

        backend_env = {
            **os.environ,
            "DEEPTUTOR_HOME": str(home_dir),
            "DEEPTUTOR_MODEL_RUNTIME_MODE": "offline_test",
            "DEEPTUTOR_AUTH_ENABLED": "false",
            "BACKEND_PORT": "18028",
            "FRONTEND_PORT": "13028",
        }
        frontend_env = {
            **os.environ,
            "DEEPTUTOR_HOME": str(home_dir),
            "DEEPTUTOR_API_BASE_URL": "http://127.0.0.1:18028",
            "NEXT_PUBLIC_API_BASE": "http://127.0.0.1:18028",
            "DEEPTUTOR_AUTH_ENABLED": "false",
            "NEXT_PUBLIC_AUTH_ENABLED": "false",
            "PORT": "13028",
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
                    "18028",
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
            _wait_http("http://127.0.0.1:18028/health/live", timeout_s=90.0)

            fe_proc = subprocess.Popen(
                ["npm.cmd" if os.name == "nt" else "npm", "run", "start", "--", "-H", "127.0.0.1", "-p", "13028"],
                cwd=str(WEB_DIR),
                env=frontend_env,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                encoding="utf-8",
                errors="replace",
            )
            _wait_http("http://127.0.0.1:13028/settings/usage", timeout_s=90.0)

            overview = _http_json(
                "http://127.0.0.1:13028/api/settings/usage/overview?preset=last_30d"
            )
            recorded = int((overview.get("counts") or {}).get("recorded_call_count") or 0)
            currencies = overview.get("estimated_costs_by_currency") or {}
            if recorded != expected["last_30d"]["recorded"]:
                raise RuntimeError(
                    f"overview precheck mismatch: {recorded} != {expected['last_30d']['recorded']}: "
                    f"{json.dumps(overview, ensure_ascii=False)}"
                )
            if currencies.get("CNY") != expected["last_30d"]["cny"]:
                raise RuntimeError(
                    f"CNY precheck mismatch: {currencies.get('CNY')} != {expected['last_30d']['cny']}"
                )
            print("Seeded R1 overview:", json.dumps({
                "recorded": recorded,
                "currencies": currencies,
                "coverage": overview.get("cost_coverage"),
            }, ensure_ascii=False))

            pw_env = {
                **os.environ,
                "PHASE02_7_R1_BASE_URL": "http://127.0.0.1:13028",
                "PHASE02_7_R1_EXPECTED": json.dumps(expected, ensure_ascii=False),
                "PHASE02_7_R1_ARTIFACT_DIR": str(ARTIFACT_DIR),
                "PHASE02_7_R1_LOG_DIR": str(LOG_DIR),
            }
            pw = subprocess.run(
                [
                    "npx.cmd" if os.name == "nt" else "npx",
                    "playwright",
                    "test",
                    "-c",
                    "playwright.phase02-7-r1.config.ts",
                ],
                cwd=str(WEB_DIR),
                env=pw_env,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                encoding="utf-8",
                errors="replace",
            )
            (LOG_DIR / "playwright-phase02-7-r1.log").write_text(pw.stdout or "", encoding="utf-8")
            print(pw.stdout)
            if pw.returncode != 0:
                return pw.returncode

            checks = _post_browser_checks(home_dir, "http://127.0.0.1:18028", expected)
            (LOG_DIR / "post-browser-verification.json").write_text(
                json.dumps(checks, ensure_ascii=False, indent=2), encoding="utf-8"
            )
            print("Post-browser checks:", json.dumps(checks, ensure_ascii=False))
            return 0
        finally:
            _terminate_tree(fe_proc)
            _terminate_tree(be_proc)


if __name__ == "__main__":
    raise SystemExit(main())
