"""Phase 02.8 multimodal browser acceptance runner (loopback only).

Starts, in order:

1. the local OpenAI-compatible vision mock on ``127.0.0.1:18039``;
2. an isolated FastAPI backend (``uvicorn deeptutor.api.main:app``) on
   ``127.0.0.1:18038`` with a temporary ``DEEPTUTOR_HOME`` seeded by
   :mod:`scripts.multimodal.seed_phase02_8_browser_env`;
3. the already-built Next.js frontend (``npm run start``) on
   ``127.0.0.1:13038``;
4. the Playwright spec ``web/tests/phase02-8-multimodal.browser.spec.ts``.

No external network, no paid model calls, no real credentials. Screenshots go
to ``docs-cn/phase-02-8/screenshots`` and logs to ``docs-cn/phase-02-8/logs``.
"""

from __future__ import annotations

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
from uuid import uuid4

REPO_ROOT = Path(__file__).resolve().parents[2]
WEB_DIR = REPO_ROOT / "web"
ARTIFACT_DIR = REPO_ROOT / "docs-cn" / "phase-02-8"
SCREENSHOT_DIR = ARTIFACT_DIR / "screenshots"
LOG_DIR = ARTIFACT_DIR / "logs"

BACKEND_PORT = 18038
FRONTEND_PORT = 13038
MOCK_PORT = 18039

if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from scripts.multimodal.seed_phase02_8_browser_env import seed_isolated_home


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


def _http_json(url: str) -> dict:
    with urllib.request.urlopen(url, timeout=15.0) as resp:
        return json.loads(resp.read().decode("utf-8"))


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


def _load_cjk_font(size: int):
    from PIL import ImageFont

    fonts_dir = Path(os.environ.get("WINDIR", r"C:\Windows")) / "Fonts"
    for name in ("msyh.ttc", "msyhbd.ttc", "simhei.ttf", "simsun.ttc"):
        candidate = fonts_dir / name
        if not candidate.is_file():
            continue
        try:
            return ImageFont.truetype(str(candidate), size)
        except OSError:
            continue
    return ImageFont.load_default()


def _generate_images(target_dir: Path) -> dict[str, str]:
    """Create Pillow images (Chinese text + a formula) inside the isolated home."""
    from PIL import Image, ImageDraw

    target_dir.mkdir(parents=True, exist_ok=True)
    title_font = _load_cjk_font(20)
    body_font = _load_cjk_font(15)

    def make(name: str, background: str, accent: str, lines: list[str]) -> str:
        image = Image.new("RGB", (300, 190), background)
        draw = ImageDraw.Draw(image)
        draw.rectangle((3, 3, 296, 186), outline="black", width=2)
        y = 12
        for index, line in enumerate(lines):
            draw.text((14, y), line, fill="black", font=title_font if index == 0 else body_font)
            y += 30 if index == 0 else 26
        if accent == "circle":
            draw.ellipse((190, 100, 285, 180), outline="darkblue", width=3)
        elif accent == "triangle":
            draw.polygon([(200, 175), (245, 95), (290, 175)], outline="darkgreen", width=3)
        elif accent == "line":
            draw.line((20, 165, 280, 125), fill="darkred", width=3)
        path = target_dir / name
        buffer = io.BytesIO()
        image.save(buffer, format="PNG")
        path.write_bytes(buffer.getvalue())
        return str(path)

    a = make(
        "synth-a.png",
        "white",
        "circle",
        ["图像 A：视觉测试", "圆与公式", "x^2 + y^2 = r^2"],
    )
    b = make(
        "synth-b.png",
        "lightyellow",
        "triangle",
        ["图像 B：几何图形", "三角形的边", "a^2 + b^2 = c^2"],
    )
    c = make(
        "synth-c.png",
        "lightcyan",
        "line",
        ["图像 C：直线方程", "y = kx + b", "斜率 k = 2"],
    )

    # A file whose extension says PNG but whose bytes are not a decodable image.
    bad = target_dir / "broken.png"
    rng = random.Random(20260208)
    bad.write_bytes(b"\x89PNG\r\n\x1a\n" + bytes(rng.randrange(256) for _ in range(4096)))

    return {"a": a, "b": b, "c": c, "bad": str(bad)}


def _clear_old_screenshots() -> None:
    SCREENSHOT_DIR.mkdir(parents=True, exist_ok=True)
    for png in SCREENSHOT_DIR.glob("*.png"):
        try:
            png.unlink()
        except OSError:
            pass


def main() -> int:
    ARTIFACT_DIR.mkdir(parents=True, exist_ok=True)
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    _clear_old_screenshots()

    from scripts.multimodal.local_vision_mock_server import LocalVisionMockServer

    with tempfile.TemporaryDirectory(prefix="p028_browser_home_") as tmp:
        home_dir = Path(tmp)
        seed_info = seed_isolated_home(home_dir)
        images = _generate_images(home_dir / "phase02_8_images")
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

            # Proof that the seeded catalog reached the running backend: the
            # model option carries the explicit vision declaration.
            try:
                options = _http_json(
                    f"http://127.0.0.1:{BACKEND_PORT}/api/settings/llm-options"
                )
                (LOG_DIR / "llm-options.json").write_text(
                    json.dumps(options, ensure_ascii=False, indent=2), encoding="utf-8"
                )
                vl = next(
                    (
                        item
                        for item in options.get("options", [])
                        if item.get("model") == "mock-vl"
                    ),
                    None,
                )
                print("mock-vl option:", json.dumps(vl, ensure_ascii=False))
            except Exception as exc:  # noqa: BLE001 - diagnostic only
                print(f"warning: could not read llm options: {exc}")

            pw_env = {
                **os.environ,
                "PHASE02_8_BASE_URL": f"http://127.0.0.1:{FRONTEND_PORT}",
                "PHASE02_8_MOCK_BASE": f"http://127.0.0.1:{MOCK_PORT}",
                "PHASE02_8_SCREENSHOT_DIR": str(SCREENSHOT_DIR),
                "PHASE02_8_LOG_DIR": str(LOG_DIR),
                "PHASE02_8_PLAYWRIGHT_JSON": str(LOG_DIR / "playwright-report.json"),
                "PHASE02_8_IMAGES": json.dumps(images, ensure_ascii=False),
            }
            pw = subprocess.run(
                [
                    "npx.cmd" if os.name == "nt" else "npx",
                    "playwright",
                    "test",
                    "-c",
                    "playwright.phase02-8.config.ts",
                ],
                cwd=str(WEB_DIR),
                env=pw_env,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                encoding="utf-8",
                errors="replace",
            )
            (LOG_DIR / "playwright-phase02-8.log").write_text(
                pw.stdout or "", encoding="utf-8"
            )
            print(pw.stdout)

            records = mock.records()
            (LOG_DIR / "mock-request-records.json").write_text(
                json.dumps(records, ensure_ascii=False, indent=2), encoding="utf-8"
            )
            by_model: dict[str, int] = {}
            image_requests = 0
            for record in records:
                by_model[record.get("model", "")] = by_model.get(record.get("model", ""), 0) + 1
                if record.get("image_part_count", 0) > 0:
                    image_requests += 1
            summary = {
                "total_requests": len(records),
                "by_model": by_model,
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
