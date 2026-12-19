"""Cross-platform liveness checks and cleanup of owned subprocess trees."""

from __future__ import annotations

import os
import signal
import subprocess
import sys
import time
from typing import Literal


_WINDOWS_JOBS: dict[int, int] = {}


def windows_suspended_creation_flags() -> int:
    """Return CREATE_SUSPENDED so a Job can own the process before it runs."""
    if sys.platform != "win32":
        return 0
    return getattr(subprocess, "CREATE_SUSPENDED", 0x00000004)


def _assign_pid_to_job(job: int, pid: int) -> bool:
    try:
        import ctypes
        from ctypes import wintypes

        win_dll = getattr(ctypes, "WinDLL", None)
        if win_dll is None:
            return False
        kernel32 = win_dll("kernel32", use_last_error=True)
        kernel32.OpenProcess.argtypes = (
            wintypes.DWORD,
            wintypes.BOOL,
            wintypes.DWORD,
        )
        kernel32.OpenProcess.restype = ctypes.c_void_p
        kernel32.AssignProcessToJobObject.argtypes = (ctypes.c_void_p, ctypes.c_void_p)
        kernel32.AssignProcessToJobObject.restype = wintypes.BOOL
        kernel32.CloseHandle.argtypes = (ctypes.c_void_p,)
        kernel32.CloseHandle.restype = wintypes.BOOL
        process_set_quota = 0x0100
        process_terminate = 0x0001
        process_handle = kernel32.OpenProcess(
            process_set_quota | process_terminate, False, pid
        )
        if not process_handle:
            return False
        try:
            return bool(kernel32.AssignProcessToJobObject(job, process_handle))
        finally:
            kernel32.CloseHandle(process_handle)
    except (AttributeError, ImportError, OSError):
        return False


def _resume_windows_process(pid: int) -> bool:
    try:
        import ctypes
        from ctypes import wintypes

        win_dll = getattr(ctypes, "WinDLL", None)
        nt_dll = getattr(ctypes, "WinDLL", None)
        if win_dll is None or nt_dll is None:
            return False
        kernel32 = win_dll("kernel32", use_last_error=True)
        ntdll = nt_dll("ntdll", use_last_error=True)
        kernel32.OpenProcess.argtypes = (
            wintypes.DWORD,
            wintypes.BOOL,
            wintypes.DWORD,
        )
        kernel32.OpenProcess.restype = ctypes.c_void_p
        kernel32.CloseHandle.argtypes = (ctypes.c_void_p,)
        kernel32.CloseHandle.restype = wintypes.BOOL
        ntdll.NtResumeProcess.argtypes = (ctypes.c_void_p,)
        ntdll.NtResumeProcess.restype = ctypes.c_long
        process_suspend_resume = 0x0800
        handle = kernel32.OpenProcess(process_suspend_resume, False, pid)
        if not handle:
            return False
        try:
            return ntdll.NtResumeProcess(handle) >= 0
        finally:
            kernel32.CloseHandle(handle)
    except (AttributeError, ImportError, OSError):
        return False


def bind_process_tree(process: object) -> bool:
    """Bind a just-started Windows process to an owned kill-on-close Job.

    A PID-only snapshot cannot identify grandchildren after Windows reparents
    them on parent exit. The Job retains that ownership in the kernel. Callers
    should invoke this immediately after ``Popen`` returns and before waiting.
    """
    if sys.platform != "win32":
        return True
    pid = getattr(process, "pid", None)
    if type(pid) is not int or pid <= 0:
        return False
    existing = _WINDOWS_JOBS.pop(pid, None)
    if existing:
        _close_windows_handle(existing)
    try:
        import ctypes
        from ctypes import wintypes

        win_dll = getattr(ctypes, "WinDLL", None)
        if win_dll is None:
            return False
        kernel32 = win_dll("kernel32", use_last_error=True)
        kernel32.CreateJobObjectW.argtypes = (ctypes.c_void_p, wintypes.LPCWSTR)
        kernel32.CreateJobObjectW.restype = ctypes.c_void_p
        kernel32.SetInformationJobObject.argtypes = (
            ctypes.c_void_p,
            ctypes.c_int,
            ctypes.c_void_p,
            wintypes.DWORD,
        )
        kernel32.SetInformationJobObject.restype = wintypes.BOOL
        kernel32.OpenProcess.argtypes = (
            wintypes.DWORD,
            wintypes.BOOL,
            wintypes.DWORD,
        )
        kernel32.OpenProcess.restype = ctypes.c_void_p
        kernel32.AssignProcessToJobObject.argtypes = (ctypes.c_void_p, ctypes.c_void_p)
        kernel32.AssignProcessToJobObject.restype = wintypes.BOOL
        kernel32.CloseHandle.argtypes = (ctypes.c_void_p,)
        kernel32.CloseHandle.restype = wintypes.BOOL

        class IoCounters(ctypes.Structure):
            _fields_ = [
                ("ReadOperationCount", ctypes.c_ulonglong),
                ("WriteOperationCount", ctypes.c_ulonglong),
                ("OtherOperationCount", ctypes.c_ulonglong),
                ("ReadTransferCount", ctypes.c_ulonglong),
                ("WriteTransferCount", ctypes.c_ulonglong),
                ("OtherTransferCount", ctypes.c_ulonglong),
            ]

        class BasicLimitInformation(ctypes.Structure):
            _fields_ = [
                ("PerProcessUserTimeLimit", ctypes.c_longlong),
                ("PerJobUserTimeLimit", ctypes.c_longlong),
                ("LimitFlags", wintypes.DWORD),
                ("MinimumWorkingSetSize", ctypes.c_size_t),
                ("MaximumWorkingSetSize", ctypes.c_size_t),
                ("ActiveProcessLimit", wintypes.DWORD),
                ("Affinity", ctypes.c_size_t),
                ("PriorityClass", wintypes.DWORD),
                ("SchedulingClass", wintypes.DWORD),
            ]

        class ExtendedLimitInformation(ctypes.Structure):
            _fields_ = [
                ("BasicLimitInformation", BasicLimitInformation),
                ("IoInfo", IoCounters),
                ("ProcessMemoryLimit", ctypes.c_size_t),
                ("JobMemoryLimit", ctypes.c_size_t),
                ("PeakProcessMemoryUsed", ctypes.c_size_t),
                ("PeakJobMemoryUsed", ctypes.c_size_t),
            ]

        job = kernel32.CreateJobObjectW(None, None)
        if not job:
            return False
        try:
            limits = ExtendedLimitInformation()
            limits.BasicLimitInformation.LimitFlags = 0x00002000  # KILL_ON_JOB_CLOSE
            if not kernel32.SetInformationJobObject(
                job, 9, ctypes.byref(limits), ctypes.sizeof(limits)
            ):
                return False
            if not _assign_pid_to_job(int(job), pid):
                return False
            # Production callers use CREATE_SUSPENDED. If a non-suspended
            # child managed to spawn first, assign every already-visible
            # descendant before resuming/continuing cleanup ownership.
            assigned = {pid}
            for _ in range(16):
                visible = set(_windows_tree_depths(pid))
                pending = visible - assigned
                if not pending:
                    break
                for descendant in pending:
                    if not _assign_pid_to_job(int(job), descendant):
                        return False
                    assigned.add(descendant)
            else:
                return False
            if not _resume_windows_process(pid):
                return False
            _WINDOWS_JOBS[pid] = int(job)
            return True
        finally:
            if pid not in _WINDOWS_JOBS:
                kernel32.CloseHandle(job)
    except (AttributeError, ImportError, OSError, ValueError):
        return False


def _close_windows_handle(handle: int) -> None:
    try:
        import ctypes
        from ctypes import wintypes

        win_dll = getattr(ctypes, "WinDLL", None)
        if win_dll is None:
            return
        kernel32 = win_dll("kernel32", use_last_error=True)
        kernel32.CloseHandle.argtypes = (ctypes.c_void_p,)
        kernel32.CloseHandle.restype = wintypes.BOOL
        kernel32.CloseHandle(handle)
    except (AttributeError, ImportError, OSError):
        return


def release_process_tree(pid: int) -> None:
    """Release a completed process's Job handle without touching live processes."""
    if sys.platform != "win32" or type(pid) is not int:
        return
    job = _WINDOWS_JOBS.get(pid)
    if not job:
        return
    if _windows_job_active_processes(job) == 0:
        _WINDOWS_JOBS.pop(pid, None)
        _close_windows_handle(job)


def _windows_job_active_processes(job: int) -> int | None:
    try:
        import ctypes
        from ctypes import wintypes

        win_dll = getattr(ctypes, "WinDLL", None)
        if win_dll is None:
            return None
        kernel32 = win_dll("kernel32", use_last_error=True)
        kernel32.QueryInformationJobObject.argtypes = (
            ctypes.c_void_p,
            ctypes.c_int,
            ctypes.c_void_p,
            wintypes.DWORD,
            ctypes.POINTER(wintypes.DWORD),
        )
        kernel32.QueryInformationJobObject.restype = wintypes.BOOL

        class BasicAccountingInformation(ctypes.Structure):
            _fields_ = [
                ("TotalUserTime", ctypes.c_longlong),
                ("TotalKernelTime", ctypes.c_longlong),
                ("ThisPeriodTotalUserTime", ctypes.c_longlong),
                ("ThisPeriodTotalKernelTime", ctypes.c_longlong),
                ("TotalPageFaultCount", wintypes.DWORD),
                ("TotalProcesses", wintypes.DWORD),
                ("ActiveProcesses", wintypes.DWORD),
                ("TotalTerminatedProcesses", wintypes.DWORD),
            ]

        info = BasicAccountingInformation()
        returned = wintypes.DWORD()
        if not kernel32.QueryInformationJobObject(
            job, 1, ctypes.byref(info), ctypes.sizeof(info), ctypes.byref(returned)
        ):
            return None
        return int(info.ActiveProcesses)
    except (AttributeError, ImportError, OSError):
        return None


def _terminate_windows_job(job: int) -> None:
    try:
        import ctypes
        from ctypes import wintypes

        win_dll = getattr(ctypes, "WinDLL", None)
        if win_dll is None:
            raise RuntimeError("Windows Job API is unavailable")
        kernel32 = win_dll("kernel32", use_last_error=True)
        kernel32.TerminateJobObject.argtypes = (ctypes.c_void_p, wintypes.UINT)
        kernel32.TerminateJobObject.restype = wintypes.BOOL
        if not kernel32.TerminateJobObject(job, 1):
            raise RuntimeError(
                f"TerminateJobObject failed: {ctypes.get_last_error()}"
            )
        deadline = time.monotonic() + 3
        while time.monotonic() < deadline:
            active = _windows_job_active_processes(job)
            if active == 0:
                return
            if active is None:
                raise RuntimeError("Could not verify Job process count")
            time.sleep(0.02)
        raise RuntimeError("Job still reports active processes after termination")
    except (AttributeError, ImportError, OSError) as exc:
        raise RuntimeError("Windows Job termination failed") from exc


def kill_process_tree(pid: int) -> None:
    """Kill an owned child (started in a new POSIX session) and its helpers.

    Callers still reap their process/streams before releasing runtime leases.
    Windows Process.kill() alone leaves build and renderer children running.
    """
    if sys.platform != "win32":
        for attempt in range(5):
            try:
                os.killpg(pid, signal.SIGKILL)
                return
            except ProcessLookupError:
                return
            except PermissionError:
                # macOS can briefly report EPERM (even for signal 0) while
                # reaping a group. Retry only briefly; persistent permission
                # failures must still reach the caller, never imply cleanup.
                if attempt == 4:
                    raise
                time.sleep(0.01)
        return
    if type(pid) is not int or pid <= 0 or pid > 0xFFFFFFFF:
        return
    descendants = _windows_tree_depths(pid)
    job = _WINDOWS_JOBS.pop(pid, None)
    if job:
        try:
            _terminate_windows_job(job)
        finally:
            # KILL_ON_JOB_CLOSE also covers a failed terminate call.
            _close_windows_handle(job)
        return
    # Fixed Windows utility and argument list; no shell or caller-supplied executable.
    taskkill_result: int | str
    try:
        result = subprocess.run(  # nosec B607
            ["taskkill", "/PID", str(pid), "/T", "/F"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=10,
            check=False,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        taskkill_result = result.returncode
    except (OSError, subprocess.TimeoutExpired) as exc:
        taskkill_result = type(exc).__name__

    # taskkill can return success without terminating every descendant when the
    # caller runs under a restricted token. It also reports "not found" when the
    # direct parent has exited while its children still hold inherited handles.
    # Keep the pre-kill tree, take one post-kill snapshot, and verify every PID.
    for target, depth in _windows_tree_depths(pid).items():
        descendants[target] = max(depth, descendants.get(target, depth))
    targets = set(descendants)
    target_states = {
        target: _windows_probe_liveness(target) for target in targets
    }
    survivors = [
        target for target, state in target_states.items() if state != "dead"
    ]
    root_state = _windows_probe_liveness(pid)
    if root_state != "dead":
        survivors.append(pid)
    if not survivors:
        return

    # Terminate leaves first so they cannot create replacements while their
    # parents are still running. The root is always last.
    for target in sorted(survivors, key=lambda item: descendants.get(item, 0), reverse=True):
        _terminate_windows_pid(target)
    deadline = time.monotonic() + 3
    while time.monotonic() < deadline:
        remaining = [
            target
            for target in set(survivors) | {pid}
            if _windows_probe_liveness(target) != "dead"
        ]
        if not remaining:
            return
        time.sleep(0.02)
    raise RuntimeError(
        f"Could not terminate process tree {pid}: taskkill={taskkill_result}, "
        f"remaining={remaining}"
    )


def _windows_process_table() -> dict[int, int]:
    """Return ``pid -> parent pid`` without requiring psutil."""
    try:
        import ctypes
        from ctypes import wintypes

        win_dll = getattr(ctypes, "WinDLL", None)
        if win_dll is None:
            return {}
        kernel32 = win_dll("kernel32", use_last_error=True)
        kernel32.CreateToolhelp32Snapshot.argtypes = (wintypes.DWORD, wintypes.DWORD)
        kernel32.CreateToolhelp32Snapshot.restype = ctypes.c_void_p
        kernel32.Process32FirstW.argtypes = (
            ctypes.c_void_p,
            ctypes.c_void_p,
        )
        kernel32.Process32FirstW.restype = wintypes.BOOL
        kernel32.Process32NextW.argtypes = (
            ctypes.c_void_p,
            ctypes.c_void_p,
        )
        kernel32.Process32NextW.restype = wintypes.BOOL
        kernel32.CloseHandle.argtypes = (ctypes.c_void_p,)
        kernel32.CloseHandle.restype = wintypes.BOOL

        class ProcessEntry32W(ctypes.Structure):
            _fields_ = [
                ("dwSize", wintypes.DWORD),
                ("cntUsage", wintypes.DWORD),
                ("th32ProcessID", wintypes.DWORD),
                ("th32DefaultHeapID", ctypes.c_size_t),
                ("th32ModuleID", wintypes.DWORD),
                ("cntThreads", wintypes.DWORD),
                ("th32ParentProcessID", wintypes.DWORD),
                ("pcPriClassBase", wintypes.LONG),
                ("dwFlags", wintypes.DWORD),
                ("szExeFile", wintypes.WCHAR * 260),
            ]

        snapshot = kernel32.CreateToolhelp32Snapshot(0x00000002, 0)
        invalid_handle = ctypes.c_void_p(-1).value
        if not snapshot or snapshot == invalid_handle:
            return {}
        table: dict[int, int] = {}
        try:
            entry = ProcessEntry32W()
            entry.dwSize = ctypes.sizeof(entry)
            found = kernel32.Process32FirstW(snapshot, ctypes.byref(entry))
            while found:
                table[int(entry.th32ProcessID)] = int(entry.th32ParentProcessID)
                found = kernel32.Process32NextW(snapshot, ctypes.byref(entry))
        finally:
            kernel32.CloseHandle(snapshot)
        return table
    except (AttributeError, ImportError, OSError):
        return {}


def _windows_descendant_pids(pid: int) -> set[int]:
    """Find descendants even after their direct parent has exited."""
    return set(_windows_tree_depths(pid))


def _windows_tree_depths(pid: int) -> dict[int, int]:
    """Map descendants to their depth below ``pid`` using a process snapshot."""
    table = _windows_process_table()
    if not table:
        return {}
    children: dict[int, list[int]] = {}
    for child, parent in table.items():
        children.setdefault(parent, []).append(child)
    descendants: dict[int, int] = {}
    pending = [(child, 1) for child in children.get(pid, ())]
    while pending:
        child, depth = pending.pop()
        if child in descendants or child == pid:
            continue
        descendants[child] = depth
        pending.extend((grandchild, depth + 1) for grandchild in children.get(child, ()))
    return descendants


def _terminate_windows_pid(pid: int) -> None:
    try:
        import ctypes
        from ctypes import wintypes

        win_dll = getattr(ctypes, "WinDLL", None)
        if win_dll is None:
            return
        kernel32 = win_dll("kernel32", use_last_error=True)
        kernel32.OpenProcess.argtypes = (
            wintypes.DWORD,
            wintypes.BOOL,
            wintypes.DWORD,
        )
        kernel32.OpenProcess.restype = ctypes.c_void_p
        kernel32.TerminateProcess.argtypes = (ctypes.c_void_p, wintypes.UINT)
        kernel32.TerminateProcess.restype = wintypes.BOOL
        kernel32.CloseHandle.argtypes = (ctypes.c_void_p,)
        kernel32.CloseHandle.restype = wintypes.BOOL

        process_terminate = 0x0001
        handle = kernel32.OpenProcess(process_terminate, False, pid)
        if not handle:
            error = ctypes.get_last_error()
            if _windows_probe_liveness(pid) == "dead":
                return
            raise RuntimeError(f"Could not open process tree member {pid}: {error}")
        try:
            if not kernel32.TerminateProcess(handle, 1):
                error = ctypes.get_last_error()
                if _windows_probe_liveness(pid) == "dead":
                    return
                raise RuntimeError(f"Could not terminate process tree member {pid}: {error}")
        finally:
            kernel32.CloseHandle(handle)
    except (AttributeError, ImportError, OSError) as exc:
        raise RuntimeError(f"Windows process termination failed for {pid}") from exc


def _is_windows_process_alive(pid: int) -> bool:
    try:
        import ctypes
        from ctypes import wintypes

        process_query_limited_information = 0x1000
        still_active = 259
        win_dll = getattr(ctypes, "WinDLL", None)
        if win_dll is None:
            return False
        kernel32 = win_dll("kernel32", use_last_error=True)
        handle = kernel32.OpenProcess(process_query_limited_information, False, pid)
        if not handle:
            return False
        try:
            exit_code = wintypes.DWORD()
            if not kernel32.GetExitCodeProcess(handle, ctypes.byref(exit_code)):
                return False
            return exit_code.value == still_active
        finally:
            kernel32.CloseHandle(handle)
    except (AttributeError, OSError):
        return False


def is_process_alive(pid: int | None) -> bool:
    """Return whether ``pid`` is alive without signalling or terminating it."""

    if pid is None or pid <= 0:
        return False
    if os.name == "nt":
        # CPython implements ordinary os.kill signals with TerminateProcess on
        # Windows, so os.kill(pid, 0) is destructive rather than a POSIX probe.
        return _is_windows_process_alive(pid)
    try:
        os.kill(pid, 0)
    except PermissionError:
        return True
    except OSError:
        return False
    return True


def _windows_probe_liveness(pid: int) -> Literal["alive", "dead", "unknown"]:
    try:
        import ctypes
        from ctypes import wintypes

        win_dll = getattr(ctypes, "WinDLL", None)
        if win_dll is None:
            return "unknown"
        kernel32 = win_dll("kernel32", use_last_error=True)
        kernel32.OpenProcess.argtypes = (
            wintypes.DWORD,
            wintypes.BOOL,
            wintypes.DWORD,
        )
        kernel32.OpenProcess.restype = ctypes.c_void_p
        kernel32.GetExitCodeProcess.argtypes = (
            ctypes.c_void_p,
            ctypes.POINTER(wintypes.DWORD),
        )
        kernel32.GetExitCodeProcess.restype = wintypes.BOOL
        kernel32.CloseHandle.argtypes = (ctypes.c_void_p,)
        kernel32.CloseHandle.restype = wintypes.BOOL

        handle = kernel32.OpenProcess(0x1000, False, pid)
        if not handle:
            # psutil treats OpenProcess error 87 (ERROR_INVALID_PARAMETER)
            # for a validated DWORD pid as "no such process"; every other
            # failure (including access denied) stays unknown.
            return "dead" if ctypes.get_last_error() == 87 else "unknown"  # type: ignore[attr-defined]  # Windows-only API
        state: Literal["alive", "dead", "unknown"] = "unknown"
        try:
            exit_code = wintypes.DWORD()
            if kernel32.GetExitCodeProcess(handle, ctypes.byref(exit_code)):
                state = "alive" if exit_code.value == 259 else "dead"
        finally:
            # A failed close means the handle state is untrustworthy; the
            # computed state may only be reported when the close succeeded.
            closed = kernel32.CloseHandle(handle)
        return state if closed else "unknown"
    except (AttributeError, ImportError, OSError):
        return "unknown"


def probe_process_liveness(pid: int) -> Literal["alive", "dead", "unknown"]:
    """Classify ``pid`` as alive, dead or unknown without signalling it.

    ``unknown`` is returned for invalid pids and for any probe failure so
    callers can stay conservative; only confirmed liveness or exit is
    reported. Windows never uses ``os.kill``, which terminates processes.
    """

    if type(pid) is not int or pid <= 0:
        return "unknown"
    if os.name == "nt":
        # CPython implements ordinary os.kill signals with TerminateProcess
        # on Windows, so os.kill(pid, 0) is destructive rather than a probe.
        if pid > 0xFFFFFFFF:
            return "unknown"
        return _windows_probe_liveness(pid)
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return "dead"
    except (OverflowError, OSError):
        # Permission errors and overflow cannot confirm either state.
        return "unknown"
    return "alive"


__all__ = [
    "bind_process_tree",
    "is_process_alive",
    "kill_process_tree",
    "probe_process_liveness",
    "release_process_tree",
    "windows_suspended_creation_flags",
]
