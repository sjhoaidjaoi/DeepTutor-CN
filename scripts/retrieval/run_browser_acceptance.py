"""Run the real Web knowledge page against an isolated API and loopback embedding."""

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts.multimodal.run_phase02_8_r1_1_browser_acceptance import _terminate_tree, _wait_http
from scripts.multimodal.seed_phase02_8_browser_env import seed_isolated_home
from scripts.retrieval.local_embedding_server import local_embedding_server


def main() -> int:
    report = ROOT / "docs-cn" / "phase-02-9"
    logs = report / "logs"
    screenshots = report / "screenshots"
    logs.mkdir(parents=True, exist_ok=True)
    screenshots.mkdir(parents=True, exist_ok=True)
    temp = ROOT / ".pytest_tmp"
    temp.mkdir(exist_ok=True)
    web = ROOT / "web"
    node = shutil.which("node")
    if not node:
        raise RuntimeError("Node.js is required to run Playwright.")
    backend_url = "http://127.0.0.1:18068"
    frontend_url = "http://127.0.0.1:13068"
    with tempfile.TemporaryDirectory(dir=temp, prefix="p029-browser-") as directory:
        with local_embedding_server() as (endpoint, receipts, _control):
            home = Path(directory)
            seed = seed_isolated_home(home)
            catalog_path = Path(seed["catalog_path"])
            catalog = json.loads(catalog_path.read_text(encoding="utf-8"))
            catalog["services"]["llm"]["profiles"][0]["base_url"] = endpoint.removesuffix("/embeddings")
            catalog["services"]["embedding"] = {
                "active_profile_id": "phase029-local-embedding", "active_model_id": "fixture",
                "profiles": [{
                    "id": "phase029-local-embedding", "name": "Mock embedding (loopback)",
                    "binding": "openai", "base_url": endpoint, "api_key": "sk-test-local",
                    "models": [{
                        "id": "fixture", "name": "Mock 8D", "model": "phase029-embedding",
                        "dimension": 8, "send_dimensions": True,
                    }],
                }],
            }
            catalog_path.write_text(json.dumps(catalog), encoding="utf-8")
            env = {
                **os.environ,
                "DEEPTUTOR_HOME": str(home),
                "DEEPTUTOR_MODEL_RUNTIME_MODE": "offline_test",
                "DEEPTUTOR_MODEL_TEST_RUN_ID": "phase029-browser",
                "DEEPTUTOR_AUTH_ENABLED": "false",
                "DEEPTUTOR_API_BASE_URL": backend_url,
                "NEXT_PUBLIC_API_BASE": backend_url,
                "NEXT_PUBLIC_AUTH_ENABLED": "false",
                "BACKEND_PORT": "18068",
                "FRONTEND_PORT": "13068",
                "P029_API": backend_url,
                "P029_WEB": frontend_url,
                "P029_SCREENSHOTS": str(screenshots),
                "P029_REPORT": str(logs / "playwright-report.json"),
                "P029_RECEIPTS": endpoint.removesuffix("/v1/embeddings") + "/__test/requests",
                "P029_CATALOG": str(catalog_path),
            }
            backend = frontend = None
            try:
                with (
                    (logs / "browser-backend.log").open("w", encoding="utf-8") as be_log,
                    (logs / "browser-frontend.log").open("w", encoding="utf-8") as fe_log,
                    (logs / "playwright.log").open("w", encoding="utf-8") as pw_log,
                ):
                    backend = subprocess.Popen(
                        [sys.executable, "-m", "uvicorn", "deeptutor.api.main:app",
                         "--host", "127.0.0.1", "--port", "18068"],
                        cwd=ROOT, env=env, stdout=be_log, stderr=subprocess.STDOUT,
                    )
                    _wait_http(f"{backend_url}/health/live", timeout_s=50)
                    frontend = subprocess.Popen(
                        [node, "node_modules/next/dist/bin/next", "start", "-H", "127.0.0.1",
                         "-p", "13068"],
                        cwd=web, env=env, stdout=fe_log, stderr=subprocess.STDOUT,
                    )
                    _wait_http(f"{frontend_url}/knowledge-bases", timeout_s=50)
                    result = subprocess.run(
                        [node, "node_modules/@playwright/test/cli.js", "test",
                         "-c", "playwright.phase02-9.config.ts"],
                        cwd=web, env=env, stdout=pw_log, stderr=subprocess.STDOUT,
                        timeout=220, check=False,
                    )
                    return result.returncode
            finally:
                _terminate_tree(frontend)
                _terminate_tree(backend)
                (logs / "browser-http-requests.json").write_text(
                    json.dumps(receipts, indent=2) + "\n", encoding="utf-8"
                )


if __name__ == "__main__":
    raise SystemExit(main())
