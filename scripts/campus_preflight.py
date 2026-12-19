#!/usr/bin/env python3
"""Campus beta preflight: check a target Linux host before first deployment.

Usage:
    python3 scripts/campus_preflight.py [--data-dir data] [--json]

Exit code 0 = no BLOCKER findings (WARNs allowed), 1 = at least one BLOCKER.
Run against an isolated deployment home. The runtime may normalize settings.
"""

from __future__ import annotations

import argparse
import json
import os
import platform
import shutil
import socket
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
REQUIRED_PYTHON = (3, 11)
REQUIRED_NODE_MAJOR = 22
PORTS_UNDER_TEST = (8001, 3782)
MIN_FREE_GB = 5.0


def _check(name: str, status: str, detail: str) -> dict[str, str]:
    return {"check": name, "status": status, "detail": detail}


def _port_free(port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            sock.bind(("127.0.0.1", port))
        except OSError:
            return False
    return True


def run_checks(data_dir: Path) -> list[dict[str, str]]:
    findings: list[dict[str, str]] = []

    if sys.version_info >= REQUIRED_PYTHON:
        findings.append(_check("python", "OK", platform.python_version()))
    else:
        findings.append(
            _check(
                "python",
                "BLOCKER",
                f"{platform.python_version()} < {'.'.join(map(str, REQUIRED_PYTHON))}",
            )
        )

    node = shutil.which("node")
    if node:
        try:
            import subprocess

            major = int(
                subprocess.check_output([node, "--version"], text=True)
                .strip()
                .lstrip("v")
                .split(".")[0]
            )
            status = "OK" if major >= REQUIRED_NODE_MAJOR else "WARN"
            detail = f"{major} (needs >= {REQUIRED_NODE_MAJOR} only for host-side web builds)"
            findings.append(_check("node", status, detail))
        except Exception as exc:  # pragma: no cover - defensive
            findings.append(_check("node", "WARN", f"could not read version: {exc}"))
    else:
        findings.append(
            _check("node", "WARN", "node not found (fine for Docker deploys; the image builds the web app)")
        )

    if data_dir.is_dir():
        writable = os.access(data_dir, os.W_OK)
        findings.append(
            _check(
                "data-dir",
                "OK" if writable else "BLOCKER",
                f"{data_dir} {'writable' if writable else 'NOT writable'}",
            )
        )
    else:
        findings.append(_check("data-dir", "WARN", f"{data_dir} does not exist yet (created on first start)"))

    for name in ("user/chat_history.db", "user/usage.sqlite3", "user/model-budget.sqlite3"):
        path = data_dir / name
        findings.append(
            _check(
                f"sqlite:{name}",
                "OK" if path.exists() else "INFO",
                "present" if path.exists() else "absent (created on first start)",
            )
        )

    logs_dir = data_dir / "user" / "logs"
    if logs_dir.is_dir():
        findings.append(
            _check(
                "logs-dir",
                "OK" if os.access(logs_dir, os.W_OK) else "BLOCKER",
                f"{logs_dir} {'writable' if os.access(logs_dir, os.W_OK) else 'NOT writable'}",
            )
        )

    if platform.system() != "Windows" and hasattr(os, "geteuid") and os.geteuid() == 0:
        findings.append(
            _check("non-root", "WARN", "preflight running as root; production containers must run as non-root UID 1000")
        )

    settings = data_dir / "user" / "settings"
    findings.append(
        _check(
            "settings",
            "OK" if settings.is_dir() else "WARN",
            str(settings) if settings.is_dir() else "runtime settings not initialized yet",
        )
    )

    for port in PORTS_UNDER_TEST:
        free = _port_free(port)
        findings.append(
            _check(
                f"port:{port}",
                "OK" if free else "BLOCKER",
                "free" if free else "already in use (another instance running?)",
            )
        )

    try:
        usage = shutil.disk_usage(str(data_dir if data_dir.exists() else PROJECT_ROOT))
        free_gb = usage.free / (1024**3)
        findings.append(
            _check(
                "disk",
                "OK" if free_gb >= MIN_FREE_GB else "WARN",
                f"{free_gb:.1f} GiB free (want >= {MIN_FREE_GB:.0f})",
            )
        )
    except OSError as exc:
        findings.append(_check("disk", "WARN", f"could not stat: {exc}"))

    for tool, status_if_missing in (("ffmpeg", "WARN"), ("libreoffice", "WARN")):
        path = shutil.which(tool)
        findings.append(
            _check(
                f"optional:{tool}",
                "OK" if path else status_if_missing,
                path or "not installed (only needed for media/office features)",
            )
        )

    if platform.system() == "Linux":
        findings.append(_check("os", "OK", f"{platform.system()} {platform.release()}"))
    else:
        findings.append(
            _check("os", "WARN", f"{platform.system()} — production target is Linux; this run is a dry check")
        )

    return findings


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-dir", type=Path, default=PROJECT_ROOT / "data")
    parser.add_argument("--json", action="store_true", help="machine-readable output")
    args = parser.parse_args(argv)
    data = args.data_dir.resolve()
    findings = run_checks(data)
    try:
        if data.name != "data":
            raise ValueError
        for rel in ("system/auth/users.json", "system/auth/auth_secret",
                    "system/auth/revoked.json", "user/settings/auth.json",
                    "user/settings/model_budget.json", "user/settings/system.json",
                    "user/settings/integrations.json"):
            if not (data / rel).is_file():
                raise ValueError
        os.environ.update(DEEPTUTOR_HOME=str(data.parent), DEEPTUTOR_CAMPUS="1",
                          DEEPTUTOR_IGNORE_PROCESS_ENV_OVERRIDES="1")
        sys.path.insert(0, str(PROJECT_ROOT))
        from deeptutor.multi_user.campus import validate
        validate()
        findings.append(_check("campus", "OK", "secure runtime settings"))
    except Exception:
        findings.append(_check("campus", "BLOCKER", "check origin, settings, accounts and budgets"))
    blockers = [f for f in findings if f["status"] == "BLOCKER"]
    if args.json:
        print(json.dumps({"findings": findings, "blockers": len(blockers)}, ensure_ascii=False, indent=2))
    else:
        for item in findings:
            print(f"[{item['status']:7}] {item['check']:22} {item['detail']}")
        print()
        print(f"{len(blockers)} blocker(s), {sum(1 for f in findings if f['status'] == 'WARN')} warning(s)")
    return 1 if blockers else 0


if __name__ == "__main__":
    raise SystemExit(main())
