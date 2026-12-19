"""Run the R2 residual node IDs in an isolated loopback-capable process."""

from __future__ import annotations

import argparse
import collections
from datetime import datetime
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import time

from r2_preflight import token_identity


SCRIPTS = Path(__file__).resolve().parent
REPO = SCRIPTS.parents[1]
PYTHON = REPO / ".venv" / "Scripts" / "python.exe"
NODE = Path.home() / "AppData/Local/DeepTutor/tools/node-v22.23.5-win-x64/node.exe"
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


def _env(root: Path) -> dict[str, str]:
    env = {key: value for key, value in os.environ.items() if key.upper() in PASSTHROUGH}
    home = root / "home"
    temp = root / "tmp"
    local = root / "local"
    roaming = root / "roaming"
    runtime = root / "runtime"
    for directory in (home, temp, local, roaming, runtime):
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
        PYTHONPATH=os.pathsep.join(
            map(
                str,
                (SCRIPTS / "r2_loopback", REPO, SCRIPTS),
            )
        ),
        PYTHONNOUSERSITE="1",
        PYTHONUTF8="1",
        PYTHONDONTWRITEBYTECODE="1",
        NEXT_TELEMETRY_DISABLED="1",
        NPM_CONFIG_OFFLINE="true",
        PIP_NO_INDEX="1",
        PIP_CONFIG_FILE=os.devnull,
        GIT_CONFIG_NOSYSTEM="1",
        GIT_CONFIG_GLOBAL=os.devnull,
        NO_PROXY="*",
        PATH=os.pathsep.join(
            (
                str(NODE.parent),
                str(PYTHON.parent),
                env.get("PATH", ""),
            )
        ),
    )
    return env


def _rows() -> list[dict]:
    path = REPO / "docs-cn/phase-01-r1/full-failure-triage.json"
    return json.loads(path.read_text(encoding="utf-8"))["rows"]


def _groups(rows: list[dict]) -> dict[str, list[str]]:
    groups: dict[str, list[str]] = collections.defaultdict(list)
    for row in rows:
        groups[row["category"]].append(row["node_id"])
    return dict(groups)


def _clean(text: str) -> str:
    text = re.sub(
        re.escape(str(Path.home())),
        "<USER_HOME>",
        text,
        flags=re.IGNORECASE,
    )
    return re.sub(
        re.escape(str(REPO)),
        "<REPO>",
        text,
        flags=re.IGNORECASE,
    )


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--include-symlink",
        action="store_true",
        help="Include the 15 privilege-dependent symlink cases.",
    )
    parser.add_argument(
        "--symlink-only",
        action="store_true",
        help="Run only the privilege-dependent symlink cases.",
    )
    parser.add_argument("--timeout", type=int, default=1800)
    parser.add_argument(
        "--output",
        type=Path,
        default=REPO / "docs-cn/phase-01-r2/residual-test-results.json",
    )
    parser.add_argument(
        "--log-dir",
        type=Path,
        default=REPO / "docs-cn/phase-01-r2/logs",
    )
    args = parser.parse_args()
    if token_identity().get("appcontainer") is True:
        parser.error(
            "Run from the approved non-AppContainer test process; "
            "the AppContainer cannot create the loopback fixtures."
        )
    if not PYTHON.is_file():
        parser.error(f"Existing project interpreter is absent: {PYTHON}")

    rows = _rows()
    groups = _groups(rows)
    if args.symlink_only:
        selected_groups = {
            "WINDOWS_SYMLINK_PRIVILEGE": groups["WINDOWS_SYMLINK_PRIVILEGE"]
        }
    elif args.include_symlink:
        selected_groups = groups
    else:
        selected_groups = {
            name: values
            for name, values in groups.items()
            if name != "WINDOWS_SYMLINK_PRIVILEGE"
        }
    node_ids = [node for values in selected_groups.values() for node in values]
    if len(node_ids) != len(set(node_ids)):
        raise RuntimeError("Residual node IDs are not unique")

    args.log_dir = args.log_dir.resolve()
    args.output = args.output.resolve()
    args.log_dir.mkdir(parents=True, exist_ok=True)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    root = Path(tempfile.mkdtemp(prefix="r2-targeted-", dir=REPO / ".pytest_tmp"))
    env = _env(root)
    report = root / "cases.json"
    env["DEEPTUTOR_R1_PYTEST_REPORT"] = str(report)
    log = args.log_dir / "residual-python.log"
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
        *node_ids,
    ]
    started = time.monotonic()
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
    status_counts = collections.Counter(statuses.values())
    missing = sorted(set(node_ids) - set(statuses))
    log_text = _clean(log.read_text(encoding="utf-8", errors="replace"))
    summary_lines = [
        line
        for line in log_text.splitlines()
        if re.search(r"\d+ (?:failed|passed|skipped)|tests collected", line)
    ][-10:]
    result = {
        "phase": "01-R2",
        "recorded_at": datetime.now().astimezone().isoformat(),
        "mode": "R2_LOOPBACK_ONLY",
        "source": str(REPO),
        "command_cwd": str(REPO),
        "node_count_requested": len(node_ids),
        "groups": selected_groups,
        "excluded_groups": {
            name: values
            for name, values in groups.items()
            if name not in selected_groups
        },
        "exit_code": exit_code,
        "timed_out": timed_out,
        "seconds": round(time.monotonic() - started, 3),
        "log": str(log.relative_to(REPO)),
        "scratch": str(root),
        "import_path": (
            str(Path(cases["module_path"]).relative_to(REPO))
            if cases and Path(cases["module_path"]).is_relative_to(REPO)
            else None
        ),
        "collected": len(cases["collected"]) if cases else None,
        "executed": len(cases["cases"]) if cases else None,
        "status_counts": dict(status_counts),
        "collection_skips": cases.get("collection_skips", []) if cases else [],
        "collection_errors": cases.get("collection_errors", []) if cases else [],
        "subtests": cases.get("subtests", {}) if cases else {},
        "missing_node_ids": missing,
        "statuses": statuses,
        "summary_lines": summary_lines,
        "network_guard": {
            "python": "non-loopback connect/connect_ex/sendto/getaddrinfo denied",
            "credentials": "allow-list process environment; provider and proxy variables removed",
            "native_processes": "not OS-enclosed in this fallback; selected node IDs use local Git/Python fixtures only",
            "provider_contacted_by_runner": False,
        },
    }
    args.output.write_text(
        json.dumps(result, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    print(json.dumps({
        "exit_code": exit_code,
        "requested": len(node_ids),
        "executed": result["executed"],
        "status_counts": result["status_counts"],
        "missing": len(missing),
        "log": result["log"],
        "output": str(args.output.relative_to(REPO)),
    }, ensure_ascii=False, indent=2))
    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())
