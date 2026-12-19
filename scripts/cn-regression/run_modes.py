"""Run QUICK, CORE or FULL from an isolated source snapshot and save step evidence."""

import argparse
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import time

from compare_phase01 import unpack_source
from offline_runtime import REPO, SCRIPTS, isolated_env, project_node, require_appcontainer, verify_boundary


def snapshot(root):
    src = unpack_source(root, "HEAD")
    changes = subprocess.check_output(["git", "diff", "--name-only", "-z", "HEAD"], cwd=REPO).decode().split("\0")
    changes += subprocess.check_output([
        "git", "ls-files", "--others", "--exclude-standard", "-z", "--", "deeptutor", "deeptutor_cli", "tests",
    ], cwd=REPO).decode().split("\0")
    for name in changes:
        if not name.startswith(("deeptutor/", "deeptutor_cli/", "tests/", "web/")):
            continue
        target = src / name
        if (REPO / name).is_file():
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(REPO / name, target)
        elif target.is_file():
            target.unlink()
    budget_test = src / "scripts/cn-regression/test_model_budget.py"
    shutil.copyfile(SCRIPTS / budget_test.name, budget_test)
    return src


def run(args):
    require_appcontainer()
    root = Path(tempfile.mkdtemp(prefix=f"r1-{args.mode.lower()}-", dir=REPO / ".pytest_tmp"))
    node = project_node()
    env = isolated_env(root, REPO, node)
    boundary = verify_boundary(node, env)
    print(json.dumps({"mode": args.mode, "run": str(root), "boundary": boundary}), flush=True)
    src = snapshot(root)
    env = isolated_env(root, src, node)
    env.update(DEEPTUTOR_NEXT_DIST_DIR=f"dist/{root.name}", NEXT_PUBLIC_API_BASE="http://phase01-r1-ui.invalid",
               NEXT_PUBLIC_AUTH_ENABLED="false")
    result = {"mode": args.mode, "model_mode": "OFFLINE", "boundary": boundary, "steps": []}
    output = root / "run.json"

    def step(name, command, *, web=False, pytest=False):
        step_env = dict(env)
        if pytest:
            temp_path = "\\\\?\\" + str(root / f"p{len(result['steps']):x}")
            step_env["DEEPTUTOR_R1_PYTEST_REPORT"] = str(root / f"{name}.cases.json")
            command = [sys.executable, "-m", "pytest", "-p", "pytest_phase01_r1", "-p", "no:cacheprovider",
                       "--basetemp", temp_path, "-q", "--tb=short", *command]
        log = root / f"{name}.log"
        start = time.monotonic()
        with log.open("wb") as fd:
            proc = subprocess.Popen(command, cwd=REPO / "web" if web else src, env=step_env,
                                    stdout=fd, stderr=subprocess.STDOUT)
            try:
                code = proc.wait(timeout=args.timeout)
                timed_out = False
            except subprocess.TimeoutExpired:
                try:
                    subprocess.run([str(Path(env["SYSTEMROOT"]) / "System32/taskkill.exe"),
                                    "/PID", str(proc.pid), "/T", "/F"], timeout=15, capture_output=True)
                finally:
                    proc.kill()
                    proc.wait()
                code, timed_out = 124, True
        summary = {"name": name, "exit_code": code, "timed_out": timed_out,
                   "seconds": round(time.monotonic() - start, 2), "log": log.name}
        tail = log.read_bytes()[-12_000:].decode("utf-8", errors="replace")
        tail = re.sub(r"\x1b\[[\d;]*m", "", tail)
        lines = [line.strip() for line in tail.splitlines()]
        summary["summary_lines"] = [line for line in lines if re.search(
            r"tests collected|^(?:=+ )?\d+ (?:failed|passed|skipped)|^# (tests|pass|fail|skipped) |"
            r"\d+ problems? \(|^Tests\s|^Test Files\s|No broken requirements found|^OFFLINE source:", line
        )][-12:]
        cases_path = root / f"{name}.cases.json"
        if cases_path.exists():
            cases = json.loads(cases_path.read_text(encoding="utf-8"))
            phases = {"setup": {}, "call": {}, "teardown": {}}
            for rows in cases["cases"].values():
                for when, row in rows.items():
                    label = ("xfailed" if row["outcome"] == "skipped" else "xpassed") if row.get("xfail") else row["outcome"]
                    phases[when][label] = phases[when].get(label, 0) + 1
            summary.update(collected=len(cases["collected"]), nodes_executed=len(cases["cases"]),
                           phases=phases, subtests=cases["subtests"], collection_errors=cases["collection_errors"])
            summary["collection_skips"] = cases.get("collection_skips", [])
            final_statuses = {"passed": 0, "failed": 0, "skipped": 0}
            for row in cases["cases"].values():
                if any(phase.get("outcome") == "failed" for phase in row.values()):
                    final_statuses["failed"] += 1
                elif any(phase.get("outcome") == "skipped" for phase in row.values()):
                    final_statuses["skipped"] += 1
                else:
                    final_statuses["passed"] += 1
            summary["unique_final"] = final_statuses
        result["steps"].append(summary)
        output.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print(json.dumps(summary, ensure_ascii=False), flush=True)

    def npm(name, script):
        step(name, [str(node), str(node.parent / "node_modules/npm/bin/npm-cli.js"), "run", script], web=True)

    step("pip-check", [sys.executable, "-m", "pip", "check"])
    step("empty-message", ["tests/core/test_turn_request_empty_input.py", "tests/api/test_unified_ws_protocol.py"], pytest=True)
    step("api-routes", ["tests/api/test_canonical_route_surface.py"], pytest=True)
    npm("contracts", "contracts:check")
    npm("typecheck", "typecheck")
    if args.mode == "FULL":
        step("full-collection", ["tests", "deeptutor/learning/tests", "--collect-only"], pytest=True)
        step("full-python", ["tests", "deeptutor/learning/tests", "--ignore=tests/services/llm/test_llm_live.py",
                             "--deselect=tests/integration/test_prompt_cache.py::"
                             "test_real_provider_cache_survives_tool_turn_and_database_resume"],
             pytest=True)
    if args.mode == "CORE":
        step("core-python", ["tests/core"], pytest=True)
        step("budget", ["scripts/cn-regression/test_model_budget.py"], pytest=True)
        step("agent-offline", ["tests/phase01/test_agent_offline.py"], pytest=True)
        step("persistence-and-recovery", [
            "tests/services/session/test_sqlite_store.py", "tests/services/session/test_regenerate.py",
            "tests/app/test_cancel_handshake.py", "tests/app/test_lost_ack_resend_reuses_session.py",
            "tests/app/test_multiworker_turn_reply_after_queue_drop.py", "tests/app/test_waiting_turn_recovery.py",
            "tests/multi_user/test_kb_move.py", "tests/services/workspace/test_data_migration.py",
            "tests/services/memory/test_snapshot_adapters.py", "tests/services/sandbox/test_sandbox.py",
        ], pytest=True)
        step("rag-offline", ["tests/services/rag/test_pipeline_integration.py", "tests/services/rag/test_llamaindex_ingestion.py",
                             "tests/services/rag/test_llamaindex_embedding_failures.py"], pytest=True)
    if args.mode != "QUICK":
        npm("architecture", "architecture:check")
        npm("node", "test:node")
        npm("vitest", "test:unit")
        npm("lint", "lint")
        npm("i18n", "i18n:check")
        step("browser-guard", [str(node), "scripts/phase01-r1-browser-guard.mjs"], web=True)
    if args.mode == "FULL":
        npm("production-build", "build")
    result["exit_code"] = int(any(item["exit_code"] != 0 for item in result["steps"]))
    output.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return result["exit_code"]


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("QUICK", "CORE", "FULL"))
    parser.add_argument("--timeout", default=1800, type=int)
    raise SystemExit(run(parser.parse_args()))
