"""Verify an isolated R3 frontend build cannot touch the production dist."""

from __future__ import annotations

from datetime import datetime
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import time


REPO = Path(__file__).resolve().parents[2]
WEB = REPO / "web"
NODE = Path.home() / "AppData/Local/DeepTutor/tools/node-v22.23.5-win-x64/node.exe"
PRODUCTION = WEB / ".next-deeptutor"
OUTPUT = REPO / "docs-cn" / "phase-01-r3"


def tree_digest(root: Path) -> dict[str, object]:
    if not root.is_dir():
        return {"exists": False, "sha256": None, "files": 0, "bytes": 0}
    digest = hashlib.sha256()
    files = 0
    size = 0
    for path in sorted(root.rglob("*")):
        if not path.is_file():
            continue
        relative = path.relative_to(root).as_posix()
        digest.update(relative.encode("utf-8"))
        digest.update(b"\0")
        with path.open("rb") as stream:
            for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                digest.update(chunk)
        files += 1
        size += path.stat().st_size
    return {
        "exists": True,
        "sha256": digest.hexdigest(),
        "files": files,
        "bytes": size,
    }


def main() -> int:
    OUTPUT.mkdir(parents=True, exist_ok=True)
    logs = OUTPUT / "logs"
    logs.mkdir(parents=True, exist_ok=True)
    root = Path(tempfile.mkdtemp(prefix="r3-build-env-", dir=REPO / ".pytest_tmp"))
    dist_name = f".next-r3-build-{root.name}"
    dist = WEB / dist_name
    if dist.exists():
        raise RuntimeError(f"Refusing to reuse unexpected isolated dist: {dist}")
    home = root / "home"
    temp = root / "tmp"
    local = root / "local"
    roaming = root / "roaming"
    for directory in (home, temp, local, roaming):
        directory.mkdir(parents=True, exist_ok=True)
    env = {
        key: value
        for key, value in os.environ.items()
        if key.upper()
        in {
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
    }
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
        DEEPTUTOR_HOME=str(root / "runtime"),
        DEEPTUTOR_REGRESSION_MODE="OFFLINE",
        DEEPTUTOR_NEXT_DIST_DIR=dist_name,
        NEXT_TELEMETRY_DISABLED="1",
        NEXT_FONT_GOOGLE_MOCKED_RESPONSES=str(
            WEB / "scripts" / "phase01-r1-font-responses.cjs"
        ),
        NODE_OPTIONS=f"--require={REPO / 'scripts/cn-regression/r2_loopback/node_guard.cjs'}",
        NPM_CONFIG_OFFLINE="true",
        NPM_CONFIG_UPDATE_NOTIFIER="false",
        NPM_CONFIG_AUDIT="false",
        NPM_CONFIG_FUND="false",
        PIP_NO_INDEX="1",
    )
    before = tree_digest(PRODUCTION)
    started = time.monotonic()
    completed = subprocess.run(
        [
            str(NODE),
            str(NODE.parent / "node_modules" / "npm" / "bin" / "npm-cli.js"),
            "run",
            "build",
        ],
        cwd=WEB,
        env=env,
        capture_output=True,
        text=True,
        timeout=900,
    )
    seconds = round(time.monotonic() - started, 3)
    after = tree_digest(PRODUCTION)
    isolated = {
        "build_id": (dist / "BUILD_ID").is_file(),
        "standalone_server": (dist / "standalone" / "server.js").is_file(),
        "static_dir": (dist / "static").is_dir(),
    }
    log = logs / "build-isolation.log"
    log.write_text(completed.stdout + completed.stderr, encoding="utf-8")
    result = {
        "phase": "01-R3",
        "recorded_at": datetime.now().astimezone().isoformat(),
        "exit_code": completed.returncode,
        "seconds": seconds,
        "isolated_dist": dist_name,
        "isolated_artifacts": isolated,
        "production_before": before,
        "production_after": after,
        "production_unchanged": before == after,
        "production_dist_used_as_build_target": False,
        "log": str(log.relative_to(REPO)),
        "passed": (
            completed.returncode == 0
            and all(isolated.values())
            and before == after
            and before.get("exists") is True
        ),
    }
    (OUTPUT / "build-isolation-results.json").write_text(
        json.dumps(result, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    # Clean only the isolated output created by this invocation.
    resolved_dist = dist.resolve()
    if resolved_dist.is_relative_to(WEB.resolve()) and resolved_dist.name.startswith(
        ".next-r3-build-"
    ):
        shutil.rmtree(resolved_dist, ignore_errors=True)
    print(json.dumps({
        "passed": result["passed"],
        "exit_code": completed.returncode,
        "isolated_artifacts": isolated,
        "production_unchanged": result["production_unchanged"],
        "production_files": before.get("files"),
        "production_bytes": before.get("bytes"),
    }, ensure_ascii=False, indent=2))
    return 0 if result["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
