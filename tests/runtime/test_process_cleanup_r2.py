"""Phase 01-R2 real process-tree cleanup regressions."""

from __future__ import annotations

import os
from pathlib import Path
import subprocess
import sys
import time

import pytest

from deeptutor.runtime import process


def _wait_pids(path: Path, timeout: float = 15) -> tuple[int, int]:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            text = path.read_text(encoding="utf-8").strip()
        except FileNotFoundError:
            text = ""
        if text:
            child, grandchild = (int(part) for part in text.split())
            return child, grandchild
        time.sleep(0.02)
    raise AssertionError(f"fixture did not publish a child pid: {path}")


def _spawn_tree(
    tmp_path: Path, *, parent_exits: bool = False, bind_tree: bool = False
) -> tuple[subprocess.Popen, int, int]:
    marker = tmp_path / "grandchild.pid"
    child_code = (
        "import os,subprocess,sys,time\n"
        "from pathlib import Path\n"
        "grandchild=subprocess.Popen([sys.executable,'-c','import time; time.sleep(60)'],"
        "stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)\n"
        "Path(sys.argv[1]).write_text(f'{os.getpid()} {grandchild.pid}',encoding='utf-8')\n"
        "time.sleep(60)\n"
    )
    parent_code = (
        "import subprocess,sys,time\n"
        "subprocess.Popen([sys.executable,'-c',sys.argv[1],sys.argv[2]],"
        "stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)\n"
        + ("time.sleep(60)\n" if not parent_exits else "")
    )
    parent = subprocess.Popen(
        [sys.executable, "-c", parent_code, child_code, str(marker)],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    if bind_tree:
        assert process.bind_process_tree(parent)
    child, grandchild = _wait_pids(marker)
    if parent_exits:
        parent.wait(timeout=15)
        assert process.probe_process_liveness(parent.pid) == "dead"
    return parent, child, grandchild


def _settle(*pids: int) -> None:
    for pid in pids:
        if process.probe_process_liveness(pid) != "dead":
            try:
                os.kill(pid, 15)
            except OSError:
                pass
    for pid in pids:
        deadline = time.monotonic() + 5
        while (
            process.probe_process_liveness(pid) != "dead"
            and time.monotonic() < deadline
        ):
            time.sleep(0.02)


def test_taskkill_success_cleans_the_real_tree_and_preserves_unrelated(tmp_path):
    parent, child, grandchild = _spawn_tree(tmp_path)
    unrelated = subprocess.Popen(
        [sys.executable, "-c", "import time; time.sleep(60)"],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        process.kill_process_tree(parent.pid)
        assert process.probe_process_liveness(parent.pid) == "dead"
        assert process.probe_process_liveness(grandchild) == "dead"
        assert unrelated.poll() is None
    finally:
        _settle(parent.pid, child, grandchild)
        unrelated.terminate()
        unrelated.wait(timeout=5)


def test_taskkill_missing_parent_does_not_hide_a_live_grandchild(tmp_path):
    parent, child, grandchild = _spawn_tree(
        tmp_path, parent_exits=True, bind_tree=True
    )
    try:
        assert process.probe_process_liveness(child) == "alive"
        assert process.probe_process_liveness(grandchild) == "alive"
        process.kill_process_tree(parent.pid)
        assert process.probe_process_liveness(grandchild) == "dead"
    finally:
        _settle(child, grandchild)


def test_taskkill_failure_falls_back_to_the_whole_tree(tmp_path, monkeypatch):
    parent, child, grandchild = _spawn_tree(tmp_path)
    real_run = process.subprocess.run

    def failed_taskkill(argv, **kwargs):
        if list(argv[:1]) == ["taskkill"]:
            return subprocess.CompletedProcess(argv, 5, stdout=b"", stderr=b"denied")
        return real_run(argv, **kwargs)

    monkeypatch.setattr(process.subprocess, "run", failed_taskkill)
    unrelated = subprocess.Popen(
        [sys.executable, "-c", "import time; time.sleep(60)"],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        process.kill_process_tree(parent.pid)
        assert process.probe_process_liveness(parent.pid) == "dead"
        assert process.probe_process_liveness(grandchild) == "dead"
        assert unrelated.poll() is None
    finally:
        _settle(parent.pid, child, grandchild)
        unrelated.terminate()
        unrelated.wait(timeout=5)


def test_taskkill_timeout_falls_back_to_the_whole_tree(tmp_path, monkeypatch):
    parent, child, grandchild = _spawn_tree(tmp_path)
    real_run = process.subprocess.run

    def timed_out_taskkill(argv, **kwargs):
        if list(argv[:1]) == ["taskkill"]:
            raise subprocess.TimeoutExpired(argv, kwargs.get("timeout", 10))
        return real_run(argv, **kwargs)

    monkeypatch.setattr(process.subprocess, "run", timed_out_taskkill)
    try:
        process.kill_process_tree(parent.pid)
        assert process.probe_process_liveness(parent.pid) == "dead"
        assert process.probe_process_liveness(grandchild) == "dead"
    finally:
        _settle(parent.pid, child, grandchild)


def test_repeated_cleanup_is_idempotent(tmp_path):
    parent, child, grandchild = _spawn_tree(
        tmp_path, parent_exits=True, bind_tree=True
    )
    try:
        assert process.probe_process_liveness(child) == "alive"
        assert process.probe_process_liveness(grandchild) == "alive"
        process.kill_process_tree(parent.pid)
        process.kill_process_tree(parent.pid)
        assert process.probe_process_liveness(grandchild) == "dead"
    finally:
        _settle(child, grandchild)


def test_invalid_and_dead_pid_never_touch_an_unrelated_process():
    unrelated = subprocess.Popen(
        [sys.executable, "-c", "import time; time.sleep(60)"],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        process.kill_process_tree(0xFFFFFFFE)
        process.kill_process_tree(999_999_999)
        assert unrelated.poll() is None
    finally:
        unrelated.terminate()
        unrelated.wait(timeout=5)


def test_completed_job_handle_is_released_without_affecting_a_live_process():
    process_handle = subprocess.Popen(
        [sys.executable, "-c", "import time; time.sleep(0.1)"],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    assert process.bind_process_tree(process_handle)
    process.release_process_tree(process_handle.pid)
    assert process_handle.poll() is None
    assert process_handle.pid in process._WINDOWS_JOBS
    process_handle.wait(timeout=5)
    process.release_process_tree(process_handle.pid)
    assert process_handle.pid not in process._WINDOWS_JOBS
