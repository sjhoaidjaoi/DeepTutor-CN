"""Run the R3 real symlink and process-boundary security tests."""

from __future__ import annotations

import argparse
import collections
from datetime import datetime
import json
import os
from pathlib import Path
import subprocess
import tempfile


SCRIPTS = Path(__file__).resolve().parent
REPO = SCRIPTS.parents[1]
PYTHON = REPO / ".venv" / "Scripts" / "python.exe"
OUTPUT = REPO / "docs-cn" / "phase-01-r3"


def _env(root: Path) -> dict[str, str]:
    allowed = {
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
    env = {key: value for key, value in os.environ.items() if key.upper() in allowed}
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
        DEEPTUTOR_HOME=str(runtime),
        DEEPTUTOR_OFFLINE_SOURCE=str(REPO),
        DEEPTUTOR_R2_NETWORK_MODE="LOOPBACK_ONLY",
        PYTHONPATH=os.pathsep.join(map(str, (SCRIPTS / "r2_loopback", REPO, SCRIPTS))),
        PYTHONNOUSERSITE="1",
        PYTHONUTF8="1",
        PYTHONDONTWRITEBYTECODE="1",
        NO_PROXY="*",
    )
    return env


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--timeout", type=int, default=600)
    args = parser.parse_args()
    r2_results = json.loads(
        (REPO / "docs-cn/phase-01-r2/symlink-results.json").read_text(encoding="utf-8")
    )
    symlink_nodes = r2_results["groups"]["WINDOWS_SYMLINK_PRIVILEGE"]
    if len(symlink_nodes) != 15:
        parser.error("Expected exactly 15 historical symlink node IDs")
    process_nodes = [
        "tests/runtime/test_process_cleanup_r2.py",
        "tests/runtime/test_process_boundary_r3.py",
    ]
    requested_specs = [*symlink_nodes, *process_nodes]
    root = Path(tempfile.mkdtemp(prefix="r3-security-", dir=REPO / ".pytest_tmp"))
    report = root / "cases.json"
    env = _env(root)
    env["DEEPTUTOR_R1_PYTEST_REPORT"] = str(report)
    log_dir = OUTPUT / "logs"
    log_dir.mkdir(parents=True, exist_ok=True)
    log = log_dir / "final-security.log"
    command = [
        str(PYTHON),
        "-m",
        "pytest",
        "-p",
        "no:cacheprovider",
        "-p",
        "pytest_phase01_r1",
        "--basetemp",
        "\\\\?\\" + str(root / "basetemp"),
        "-q",
        "--tb=short",
        *requested_specs,
    ]
    with log.open("wb") as output:
        process = subprocess.Popen(
            command,
            cwd=REPO,
            env=env,
            stdout=output,
            stderr=subprocess.STDOUT,
        )
        try:
            exit_code = process.wait(timeout=args.timeout)
            timed_out = False
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait()
            exit_code = 124
            timed_out = True
    cases = json.loads(report.read_text(encoding="utf-8")) if report.is_file() else None
    statuses: dict[str, str] = {}
    if cases:
        for node_id, phases in cases["cases"].items():
            if any(row.get("outcome") == "failed" for row in phases.values()):
                statuses[node_id] = "failed"
            elif any(row.get("outcome") == "skipped" for row in phases.values()):
                statuses[node_id] = "skipped"
            else:
                statuses[node_id] = "passed"
    collected = list(cases.get("collected", [])) if cases else []
    result = {
        "phase": "01-R3",
        "recorded_at": datetime.now().astimezone().isoformat(),
        "requested": len(collected),
        "symlink_nodes": symlink_nodes,
        "process_test_files": process_nodes,
        "exit_code": exit_code,
        "timed_out": timed_out,
        "import_path": cases.get("module_path") if cases else None,
        "collected": len(cases["collected"]) if cases else None,
        "executed": len(cases["cases"]) if cases else None,
        "status_counts": dict(collections.Counter(statuses.values())),
        "collection_skips": cases.get("collection_skips", []) if cases else [],
        "collection_errors": cases.get("collection_errors", []) if cases else [],
        "subtests": cases.get("subtests", {}) if cases else {},
        "statuses": statuses,
        "missing": sorted(set(symlink_nodes) - set(collected)),
        "log": str(log.relative_to(REPO)),
        "scratch": str(root),
    }
    output_json = OUTPUT / "targeted-results.json"
    output_json.write_text(
        json.dumps(result, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    print(json.dumps({
        "exit_code": exit_code,
        "requested": result["requested"],
        "status_counts": result["status_counts"],
        "missing": len(result["missing"]),
        "log": result["log"],
    }, ensure_ascii=False, indent=2))
    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())
