# Copyright (c) 2026 Meta-Xceed, Inc.
# SPDX-License-Identifier: Apache-2.0
"""Batch Studio (Python edition) - process primitives (the processx / ps replacement).

    spawn_detached   a worker that outlives the app (closed tab, Ctrl+C, app stop)
    start_child      a SAS / R / Python program, in its own process group (POSIX)
                     or a kill-on-close Job Object (Windows)
    pid_alive        cross-edition lock checks (a zombie counts as dead)
    kill_tree        a process and every descendant
"""

from __future__ import annotations

import os
import signal
import subprocess
import sys
import time
from typing import Dict, List, Optional

IS_WINDOWS = os.name == "nt"

if IS_WINDOWS:  # pragma: no cover - exercised on Windows only
    import ctypes
    from ctypes import wintypes

    _k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
    PROCESS_TERMINATE = 0x0001
    PROCESS_SET_QUOTA = 0x0100
    STILL_ACTIVE = 259
    JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE = 0x2000
    JobObjectExtendedLimitInformation = 9

    class _IO_COUNTERS(ctypes.Structure):
        _fields_ = [(n, ctypes.c_ulonglong) for n in ("ReadOperationCount", "WriteOperationCount",
                                                      "OtherOperationCount", "ReadTransferCount",
                                                      "WriteTransferCount", "OtherTransferCount")]

    class _BASIC_LIMIT(ctypes.Structure):
        _fields_ = [("PerProcessUserTimeLimit", ctypes.c_longlong), ("PerJobUserTimeLimit", ctypes.c_longlong),
                    ("LimitFlags", wintypes.DWORD), ("MinimumWorkingSetSize", ctypes.c_size_t),
                    ("MaximumWorkingSetSize", ctypes.c_size_t), ("ActiveProcessLimit", wintypes.DWORD),
                    ("Affinity", ctypes.c_size_t), ("PriorityClass", wintypes.DWORD),
                    ("SchedulingClass", wintypes.DWORD)]

    class _EXTENDED_LIMIT(ctypes.Structure):
        _fields_ = [("BasicLimitInformation", _BASIC_LIMIT), ("IoInfo", _IO_COUNTERS),
                    ("ProcessMemoryLimit", ctypes.c_size_t), ("JobMemoryLimit", ctypes.c_size_t),
                    ("PeakProcessMemoryUsed", ctypes.c_size_t), ("PeakJobMemoryUsed", ctypes.c_size_t)]

    _k32.OpenProcess.restype = wintypes.HANDLE
    _k32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    _k32.GetExitCodeProcess.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
    _k32.CloseHandle.argtypes = [wintypes.HANDLE]
    _k32.CreateJobObjectW.restype = wintypes.HANDLE
    _k32.CreateJobObjectW.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR]
    _k32.SetInformationJobObject.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
    _k32.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
    _k32.TerminateJobObject.argtypes = [wintypes.HANDLE, wintypes.UINT]


# ---------------------------------------------------------------------------
# Liveness and trees
# ---------------------------------------------------------------------------

def pid_alive(pid) -> bool:
    try:
        pid = int(pid)
    except (TypeError, ValueError):
        return False
    if pid <= 0:
        return False
    if IS_WINDOWS:  # pragma: no cover
        handle = _k32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
        if not handle:
            return False
        try:
            code = wintypes.DWORD()
            if not _k32.GetExitCodeProcess(handle, ctypes.byref(code)):
                return False
            return code.value == STILL_ACTIVE
        finally:
            _k32.CloseHandle(handle)
    try:
        done, _ = os.waitpid(pid, os.WNOHANG)     # reap our own exited children
        if done == pid:
            return False
    except ChildProcessError:
        pass
    except OSError:
        pass
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return False
    try:
        with open(f"/proc/{pid}/stat", "rb") as handle:
            state = handle.read().rsplit(b")", 1)[1].split()[0]
        return state not in (b"Z", b"X")
    except (OSError, IndexError):
        return True


def _children_map() -> Dict[int, List[int]]:
    kids: Dict[int, List[int]] = {}
    if os.path.isdir("/proc"):
        for entry in os.listdir("/proc"):
            if not entry.isdigit():
                continue
            try:
                with open(f"/proc/{entry}/stat", "rb") as handle:
                    fields = handle.read().rsplit(b")", 1)[1].split()
                kids.setdefault(int(fields[1]), []).append(int(entry))
            except (OSError, IndexError, ValueError):
                continue
        return kids
    try:
        out = subprocess.run(["ps", "-A", "-o", "pid=,ppid="], capture_output=True, text=True, timeout=10).stdout
    except (OSError, subprocess.SubprocessError):
        return kids
    for line in out.splitlines():
        parts = line.split()
        if len(parts) == 2 and parts[0].isdigit() and parts[1].isdigit():
            kids.setdefault(int(parts[1]), []).append(int(parts[0]))
    return kids


def descendants(pid: int) -> List[int]:
    kids = _children_map()
    out: List[int] = []
    stack = list(kids.get(pid, []))
    while stack:
        p = stack.pop()
        if p in out:
            continue
        out.append(p)
        stack.extend(kids.get(p, []))
    return out


def kill_tree(pid) -> bool:
    """Kill a process and all its descendants (R: bs_kill_tree_pid / process$kill_tree)."""
    try:
        pid = int(pid)
    except (TypeError, ValueError):
        return False
    if IS_WINDOWS:  # pragma: no cover
        try:
            subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"], capture_output=True, timeout=30,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        except (OSError, subprocess.SubprocessError):
            return False
        return True
    victims = descendants(pid)
    for p in reversed(victims):
        try:
            os.kill(p, signal.SIGKILL)
        except OSError:
            pass
    try:
        os.killpg(pid, signal.SIGKILL)
    except OSError:
        pass
    try:
        os.kill(pid, signal.SIGKILL)
    except OSError:
        pass
    return True


# ---------------------------------------------------------------------------
# Spawning
# ---------------------------------------------------------------------------

def spawn_detached(cmd: List[str], log_file: str, cwd: Optional[str] = None,
                   env: Optional[Dict[str, str]] = None) -> subprocess.Popen:
    """A process that outlives this one (R: bs_spawn_detached)."""
    out = open(log_file, "ab")
    try:
        if IS_WINDOWS:  # pragma: no cover
            flags = (getattr(subprocess, "DETACHED_PROCESS", 0x8) |
                     getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0x200))
            breakaway = getattr(subprocess, "CREATE_BREAKAWAY_FROM_JOB", 0x01000000)
            try:
                return subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=out, stderr=subprocess.STDOUT,
                                        cwd=cwd, env=env, close_fds=True, creationflags=flags | breakaway)
            except OSError:
                return subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=out, stderr=subprocess.STDOUT,
                                        cwd=cwd, env=env, close_fds=True, creationflags=flags)
        # Ignore SIGINT/SIGHUP so Ctrl+C in the launcher's terminal does not end the run.
        wrapped = ["/bin/sh", "-c", "trap '' INT HUP; exec \"$@\"", "batch-studio-worker"] + list(cmd)
        return subprocess.Popen(wrapped, stdin=subprocess.DEVNULL, stdout=out, stderr=subprocess.STDOUT,
                                cwd=cwd, env=env, close_fds=True, start_new_session=True)
    finally:
        out.close()


def _linux_pdeathsig() -> None:
    """In the child: die with the worker (processx cleanup_tree)."""
    try:
        import ctypes
        libc = ctypes.CDLL("libc.so.6", use_errno=True)
        libc.prctl(1, signal.SIGKILL)       # PR_SET_PDEATHSIG
    except Exception:
        pass


class Child:
    """A program run by the worker."""

    def __init__(self, args: List[str], cwd: str, output: str, env: Optional[Dict[str, str]] = None):
        self._out = open(output, "ab")
        self.job = None
        try:
            if IS_WINDOWS:  # pragma: no cover
                flags = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000) | \
                    getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0x200)
                self.proc = subprocess.Popen(args, cwd=cwd, stdin=subprocess.DEVNULL, stdout=self._out,
                                             stderr=subprocess.STDOUT, env=env, creationflags=flags)
                self.job = _job_for(self.proc)
            else:
                preexec = _linux_pdeathsig if sys.platform.startswith("linux") else None
                self.proc = subprocess.Popen(args, cwd=cwd, stdin=subprocess.DEVNULL, stdout=self._out,
                                             stderr=subprocess.STDOUT, env=env, start_new_session=True,
                                             preexec_fn=preexec)
        except BaseException:
            self._out.close()
            raise
        self.pid = self.proc.pid

    def is_alive(self) -> bool:
        return self.proc.poll() is None

    def wait(self, seconds: Optional[float]) -> None:
        try:
            self.proc.wait(timeout=seconds)
        except subprocess.TimeoutExpired:
            pass

    def exit_status(self) -> Optional[int]:
        return self.proc.poll()

    def signal_term(self) -> None:
        try:
            self.proc.send_signal(signal.SIGTERM)
        except OSError:
            pass

    def kill_tree(self) -> None:
        if IS_WINDOWS and self.job:  # pragma: no cover
            try:
                _k32.TerminateJobObject(self.job, 1)
            except OSError:
                pass
        kill_tree(self.pid)

    def close(self) -> None:
        try:
            self._out.close()
        except OSError:
            pass
        if IS_WINDOWS and self.job:  # pragma: no cover
            _k32.CloseHandle(self.job)
            self.job = None


def _job_for(proc: subprocess.Popen):  # pragma: no cover - Windows only
    """A Job Object that kills the program tree when the worker goes away."""
    try:
        job = _k32.CreateJobObjectW(None, None)
        if not job:
            return None
        info = _EXTENDED_LIMIT()
        info.BasicLimitInformation.LimitFlags = JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        _k32.SetInformationJobObject(job, JobObjectExtendedLimitInformation, ctypes.byref(info), ctypes.sizeof(info))
        handle = _k32.OpenProcess(PROCESS_SET_QUOTA | PROCESS_TERMINATE, False, proc.pid)
        if handle:
            _k32.AssignProcessToJobObject(job, handle)
            _k32.CloseHandle(handle)
        return job
    except Exception:
        return None


def wait_any(children: List[Child], timeout: float) -> None:
    """processx::poll - return when one child ends or after timeout."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if any(not c.is_alive() for c in children):
            return
        time.sleep(0.02)
