"""Run a named V0.1 implementation check in an isolated home and retain log/JUnit XML."""
from __future__ import annotations

import hashlib
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

root = Path(__file__).resolve().parents[1]
logs = root / "docs-cn" / "v0.1-impl" / "logs"
logs.mkdir(parents=True, exist_ok=True)
tmp = root / ".pytest_tmp"
tmp.mkdir(exist_ok=True)

tag, mode, *args = sys.argv[1:]
home = Path(tempfile.mkdtemp(prefix="v01_", dir=tmp))
env = dict(
    os.environ,
    TEMP=str(home),
    TMP=str(home),
    TMPDIR=str(home),
    DEEPTUTOR_HOME=str(home),
    PYTHONUTF8="1",
    NO_PROXY="127.0.0.1,localhost,::1",
    CAMPUS_MODEL_STOP="1",
    DEEPTUTOR_MODEL_RUNTIME_MODE="offline_test",
    DEEPTUTOR_REGRESSION_MODE="OFFLINE",
    LIVE_MODEL_AUTHORIZATION="PENDING",
    PRODUCTION_AUTO_ROUTING_ALLOWED="False",
    NEXT_TELEMETRY_DISABLED="1",
    LITELLM_LOCAL_MODEL_COST_MAP="True",
    DEEPTUTOR_NEXT_DIST_DIR=".next-v01-impl",
)

# Use pre-existing pinned public tokenizer table when available; never copy user settings.
if mode == "test":
    ranks = root / ".pytest_tmp/r11encoding/9b5ad71b2ce5302211f9c61530b329a4922fc6a4"
    if ranks.is_file() and hashlib.sha256(ranks.read_bytes()).hexdigest() == (
        "223921b76ee99bde995b7ff738513eef100fb51d18c93597a113bcffe865b2a7"
    ):
        shutil.copyfile(ranks, home / ranks.name)
        env["TIKTOKEN_CACHE_DIR"] = str(home)

cwd = root
if mode == "web":
    cwd = root / "web"
    cmd = ["npm.cmd", "run", *args]
elif mode == "scan":
    cmd = [
        "powershell.exe",
        "-NoProfile",
        "-ExecutionPolicy",
        "Bypass",
        "-File",
        "scripts/cn-regression/security_scan.ps1",
    ]
elif mode == "node":
    cwd = root / "web"
    cmd = ["node", *args]
else:
    cmd = [sys.executable, *args]
    if mode == "test":
        base = (home / "t").relative_to(root).as_posix()
        if os.name == "nt" and os.getenv("R3_LONG_PATHS") == "1":
            base = "\\\\?\\" + str(home / "t")
        cmd = [
            sys.executable,
            "-m",
            "pytest",
            "-q",
            "-rsf",
            "--tb=short",
            "--junitxml=" + str(logs / f"{tag}.xml"),
            *args,
            "--basetemp=" + base,
        ]

log_file = logs / f"{tag}.txt"
with log_file.open("w", encoding="utf-8") as f:
    print(cwd.relative_to(root), ">", subprocess.list2cmdline(cmd), file=f, flush=True)
    if mode == "test":
        subprocess.run(
            [
                sys.executable,
                "-c",
                "from deeptutor.services.setup import init_user_directories; init_user_directories()",
            ],
            env=env,
            cwd=root,
            check=True,
            stdout=f,
            stderr=subprocess.STDOUT,
        )
    rc = subprocess.call(cmd, env=env, cwd=cwd, stdout=f, stderr=subprocess.STDOUT)
    print(f"\nEXIT {rc}", file=f)

sys.exit(rc)
