"""Phase 01-R3 deterministic process-ownership boundary tests."""

from __future__ import annotations

import os
import subprocess
import sys
import time

import pytest

from deeptutor.runtime import process


def _wait_dead(pid: int, timeout: float = 5) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if process.probe_process_liveness(pid) == "dead":
            return True
        time.sleep(0.02)
    return False


def test_unknown_liveness_never_returns_cleanup_success(monkeypatch):
    monkeypatch.setattr(process, "_windows_tree_depths", lambda _pid: {})
    monkeypatch.setattr(process, "_windows_probe_liveness", lambda _pid: "unknown")
    monkeypatch.setattr(
        process.subprocess,
        "run",
        lambda *_args, **_kwargs: subprocess.CompletedProcess([], 5),
    )

    def cannot_confirm(pid: int) -> None:
        raise RuntimeError(f"Cannot confirm process {pid} exited")

    monkeypatch.setattr(process, "_terminate_windows_pid", cannot_confirm)
    with pytest.raises(RuntimeError, match="Cannot confirm"):
        process.kill_process_tree(424242)


def test_job_path_never_falls_back_to_reused_pid_kill(monkeypatch):
    unrelated = subprocess.Popen(
        [sys.executable, "-c", "import time; time.sleep(60)"],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    managed = subprocess.Popen(
        [sys.executable, "-c", "import time; time.sleep(60)"],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        creationflags=process.windows_suspended_creation_flags(),
    )
    try:
        assert process.bind_process_tree(managed)
        # These adapters model a reused PID / inaccessible process. A bound
        # Job must be authoritative and must never send taskkill to that PID.
        monkeypatch.setattr(process, "_windows_probe_liveness", lambda _pid: "alive")
        monkeypatch.setattr(
            process,
            "_terminate_windows_pid",
            lambda _pid: pytest.fail("PID adapter must not run for a bound Job"),
        )
        monkeypatch.setattr(
            process.subprocess,
            "run",
            lambda *_args, **_kwargs: pytest.fail("taskkill must not run for a bound Job"),
        )

        process.kill_process_tree(managed.pid)
        managed.wait(timeout=5)
        assert managed.returncode is not None
        assert unrelated.poll() is None
    finally:
        for item in (managed, unrelated):
            if item.poll() is None:
                item.kill()
                item.wait(timeout=5)


def test_binding_failure_is_explicit_and_leaves_no_owned_tree(monkeypatch):
    child = subprocess.Popen(
        [sys.executable, "-c", "import time; time.sleep(60)"],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        creationflags=process.windows_suspended_creation_flags(),
    )
    monkeypatch.setattr(process, "_assign_pid_to_job", lambda _job, _pid: False)
    try:
        assert process.bind_process_tree(child) is False
        process.kill_process_tree(child.pid)
        child.wait(timeout=5)
        assert child.returncode is not None
    finally:
        if child.poll() is None:
            child.kill()
            child.wait(timeout=5)


@pytest.mark.skipif(os.name != "nt", reason="Windows CREATE_SUSPENDED contract")
def test_windows_process_creation_is_suspended_before_binding():
    flags = process.windows_suspended_creation_flags()
    assert flags & 0x00000004
