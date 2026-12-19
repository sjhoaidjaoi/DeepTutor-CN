"""Phase 02.8-R1 browser security acceptance runner.

Starts, in order:

1. the local OpenAI-compatible vision mock on ``127.0.0.1:18049``;
2. an isolated FastAPI backend on ``127.0.0.1:18048`` with a temporary
   ``DEEPTUTOR_HOME`` seeded by
   :mod:`scripts.multimodal.seed_phase02_8_browser_env`;
3. the already-built Next.js frontend (``npm run start``) on
   ``127.0.0.1:13048``;
4. the Playwright spec ``web/tests/phase02-8-r1-security.browser.spec.ts``.

No external network, no paid model calls, no real credentials. Screenshots go
to ``docs-cn/phase-02-8-r1/screenshots`` and logs to
``docs-cn/phase-02-8-r1/logs``.
"""

from __future__ import annotations

import hashlib
import io
import json
import os
from pathlib import Path
import random
import subprocess
import sys
import tempfile
import time
import urllib.request

REPO_ROOT = Path(__file__).resolve().parents[2]
WEB_DIR = REPO_ROOT / "web"
ARTIFACT_DIR = REPO_ROOT / "docs-cn" / "phase-02-8-r1"
SCREENSHOT_DIR = ARTIFACT_DIR / "screenshots"
LOG_DIR = ARTIFACT_DIR / "logs"

BACKEND_PORT = 18048
FRONTEND_PORT = 13048
MOCK_PORT = 18049

if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from scripts.multimodal.seed_phase02_8_browser_env import seed_isolated_home  # noqa: E402


def _wait_http(url: str, timeout_s: float = 120.0) -> None:
    deadline = time.monotonic() + timeout_s
    last_err = ""
    while time.monotonic() < deadline:
        try:
            with urllib.request.urlopen(url, timeout=2.0) as resp:
                if resp.status < 500:
                    return
        except Exception as exc:  # noqa: BLE001 - retry until deadline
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
        proc.wait(timeout=8)
    except Exception:  # noqa: BLE001
        proc.kill()


def _generate_images(target_dir: Path) -> dict[str, str]:
    """Small samples plus one ~8.6 MiB PNG so three copies exceed 25 MiB."""
    from PIL import Image, ImageDraw

    target_dir.mkdir(parents=True, exist_ok=True)

    def small(name: str, background: str, accent: str) -> str:
        image = Image.new("RGB", (300, 190), background)
        draw = ImageDraw.Draw(image)
        draw.rectangle((3, 3, 296, 186), outline="black", width=2)
        if accent == "circle":
            draw.ellipse((190, 100, 285, 180), outline="darkblue", width=3)
        else:
            draw.polygon([(200, 175), (245, 95), (290, 175)], outline="darkgreen", width=3)
        path = target_dir / name
        buffer = io.BytesIO()
        image.save(buffer, format="PNG")
        path.write_bytes(buffer.getvalue())
        return str(path)

    a = small("synth-a.png", "white", "circle")
    b = small("synth-b.png", "lightyellow", "triangle")

    # Incompressible noise keeps the PNG close to its raw size.
    rng = random.Random(20261210)
    big_image = Image.frombytes(
        "RGB", (1700, 1700), bytes(rng.randrange(256) for _ in range(1700 * 1700 * 3))
    )
    big_path = target_dir / "synth-big.png"
    big_buffer = io.BytesIO()
    big_image.save(big_buffer, format="PNG")
    big_path.write_bytes(big_buffer.getvalue())

    return {"a": a, "b": b, "big": str(big_path)}


def _retarget_catalog_to_mock(home_dir: Path, base_url: str) -> None:
    """Point the seeded catalog at *this* run's mock port.

    The shared seeder hard-codes the Phase 02.8 mock port; R1 runs on its own
    ports, so the catalog must be retargeted or the backend would try to reach
    a server that is not listening.
    """
    catalog_path = home_dir / "data" / "user" / "settings" / "model_catalog.json"
    payload = json.loads(catalog_path.read_text(encoding="utf-8"))
    profiles = payload["services"]["llm"]["profiles"]
    for profile in profiles:
        profile["base_url"] = base_url
    catalog_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")


def main() -> int:
    ARTIFACT_DIR.mkdir(parents=True, exist_ok=True)
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    SCREENSHOT_DIR.mkdir(parents=True, exist_ok=True)

    from scripts.multimodal.local_vision_mock_server import LocalVisionMockServer

    with tempfile.TemporaryDirectory(prefix="p028r1_browser_home_") as tmp:
        home_dir = Path(tmp)
        seed_info = seed_isolated_home(home_dir)
        _retarget_catalog_to_mock(home_dir, f"http://127.0.0.1:{MOCK_PORT}/v1")
        images = _generate_images(home_dir / "phase02_8_r1_images")
        a_sha12 = hashlib.sha256(Path(images["a"]).read_bytes()).hexdigest()[:12]
        print("Seeded isolated home:", json.dumps(seed_info, ensure_ascii=False))
        print("Generated images:", json.dumps(images, ensure_ascii=False))

        backend_env = {
            **os.environ,
            "DEEPTUTOR_HOME": str(home_dir),
            "DEEPTUTOR_AUTH_ENABLED": "false",
            "BACKEND_PORT": str(BACKEND_PORT),
            "FRONTEND_PORT": str(FRONTEND_PORT),
        }
        frontend_env = {
            **os.environ,
            "DEEPTUTOR_HOME": str(home_dir),
            "DEEPTUTOR_API_BASE_URL": f"http://127.0.0.1:{BACKEND_PORT}",
            "NEXT_PUBLIC_API_BASE": f"http://127.0.0.1:{BACKEND_PORT}",
            "DEEPTUTOR_AUTH_ENABLED": "false",
            "NEXT_PUBLIC_AUTH_ENABLED": "false",
            "BACKEND_PORT": str(BACKEND_PORT),
            "PORT": str(FRONTEND_PORT),
            "HOSTNAME": "127.0.0.1",
        }

        mock = LocalVisionMockServer("127.0.0.1", MOCK_PORT).start()
        backend_log = (LOG_DIR / "backend.log").open("w", encoding="utf-8", errors="replace")
        frontend_log = (LOG_DIR / "frontend.log").open("w", encoding="utf-8", errors="replace")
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
                    str(BACKEND_PORT),
                    "--no-access-log",
                ],
                cwd=str(REPO_ROOT),
                env=backend_env,
                stdout=backend_log,
                stderr=subprocess.STDOUT,
            )
            _wait_http(f"http://127.0.0.1:{BACKEND_PORT}/health/live", timeout_s=120.0)

            fe_proc = subprocess.Popen(
                [
                    "npm.cmd" if os.name == "nt" else "npm",
                    "run",
                    "start",
                    "--",
                    "-H",
                    "127.0.0.1",
                    "-p",
                    str(FRONTEND_PORT),
                ],
                cwd=str(WEB_DIR),
                env=frontend_env,
                stdout=frontend_log,
                stderr=subprocess.STDOUT,
            )
            _wait_http(f"http://127.0.0.1:{FRONTEND_PORT}/chat", timeout_s=180.0)

            pw_env = {
                **os.environ,
                "PHASE02_8_R1_BASE_URL": f"http://127.0.0.1:{FRONTEND_PORT}",
                "PHASE02_8_R1_API_BASE": f"http://127.0.0.1:{BACKEND_PORT}",
                "PHASE02_8_R1_MOCK_BASE": f"http://127.0.0.1:{MOCK_PORT}",
                "PHASE02_8_R1_SCREENSHOT_DIR": str(SCREENSHOT_DIR),
                "PHASE02_8_R1_LOG_DIR": str(LOG_DIR),
                "PHASE02_8_R1_PLAYWRIGHT_JSON": str(LOG_DIR / "playwright-report.json"),
                "PHASE02_8_R1_IMAGES": json.dumps(images, ensure_ascii=False),
                "PHASE02_8_R1_A_SHA12": a_sha12,
            }
            pw = subprocess.run(
                [
                    "npx.cmd" if os.name == "nt" else "npx",
                    "playwright",
                    "test",
                    "-c",
                    "playwright.phase02-8-r1.config.ts",
                ],
                cwd=str(WEB_DIR),
                env=pw_env,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                encoding="utf-8",
                errors="replace",
            )
            (LOG_DIR / "playwright-phase02-8-r1.log").write_text(
                pw.stdout or "", encoding="utf-8"
            )
            print(pw.stdout)

            records = mock.records()
            (LOG_DIR / "mock-request-records.json").write_text(
                json.dumps(records, ensure_ascii=False, indent=2), encoding="utf-8"
            )
            image_requests = sum(
                1 for record in records if record.get("image_part_count", 0) > 0
            )
            summary = {
                "total_requests": len(records),
                "requests_with_image_parts": image_requests,
                "screenshots": sorted(p.name for p in SCREENSHOT_DIR.glob("*.png")),
            }
            (LOG_DIR / "mock-summary.json").write_text(
                json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8"
            )
            print("Mock summary:", json.dumps(summary, ensure_ascii=False))
            print(f"Playwright exit code: {pw.returncode}")
            return pw.returncode
        finally:
            _terminate_tree(fe_proc)
            _terminate_tree(be_proc)
            mock.stop()
            backend_log.close()
            frontend_log.close()


if __name__ == "__main__":
    raise SystemExit(main())
