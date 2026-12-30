"""Windows file locks and process-tree containment for detached dispatch."""
from __future__ import annotations

import ctypes
from ctypes import wintypes
from contextlib import contextmanager
from functools import lru_cache
import os
from pathlib import Path
import stat
import subprocess
import sys
import time


PROTOCOL = "windows-lock-v1"
START_BYTE = 0
RUNNER_BYTE = 1
START_TIMEOUT = 30.0
CLEANUP_TIMEOUT = 2.0
POLL = 0.1

# The trusted interpreter starts in isolation and has no access to the
# command until the parent releases the gate. EOF means never launch.
_BOOTSTRAP = """import subprocess, sys
if sys.stdin.buffer.read(1) != b'1':
    sys.exit(2)
code = subprocess.call(sys.argv[1:], stdin=subprocess.DEVNULL)
# Keep the same DWORD bit pattern when CPython passes the code as a signed int.
sys.exit(code if code < 2**31 else code - 2**32)
"""


class Overlapped(ctypes.Structure):
    _fields_ = [
        ("internal", ctypes.c_size_t), ("internal_high", ctypes.c_size_t),
        ("offset", wintypes.DWORD), ("offset_high", wintypes.DWORD),
        ("event", wintypes.HANDLE),
    ]


class BasicLimit(ctypes.Structure):
    _fields_ = [
        ("process_time", ctypes.c_longlong), ("job_time", ctypes.c_longlong),
        ("flags", wintypes.DWORD), ("min_working_set", ctypes.c_size_t),
        ("max_working_set", ctypes.c_size_t), ("active_limit", wintypes.DWORD),
        ("affinity", ctypes.c_size_t), ("priority", wintypes.DWORD),
        ("scheduling_class", wintypes.DWORD),
    ]


class ExtendedLimit(ctypes.Structure):
    _fields_ = [
        ("basic", BasicLimit), ("io", ctypes.c_ulonglong * 6),
        ("process_memory", ctypes.c_size_t), ("job_memory", ctypes.c_size_t),
        ("peak_process_memory", ctypes.c_size_t), ("peak_job_memory", ctypes.c_size_t),
    ]


class Accounting(ctypes.Structure):
    _fields_ = [
        ("times", ctypes.c_longlong * 4), ("page_faults", wintypes.DWORD),
        ("total_processes", wintypes.DWORD), ("active_processes", wintypes.DWORD),
        ("terminated_processes", wintypes.DWORD),
    ]


@lru_cache(maxsize=1)
def api():
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    handle, dword, pointer = wintypes.HANDLE, wintypes.DWORD, wintypes.LPVOID
    signatures = {
        "CreateJobObjectW": ((pointer, wintypes.LPCWSTR), handle),
        "SetInformationJobObject": ((handle, ctypes.c_int, pointer, dword), wintypes.BOOL),
        "AssignProcessToJobObject": ((handle, handle), wintypes.BOOL),
        "QueryInformationJobObject": ((handle, ctypes.c_int, pointer, dword, pointer), wintypes.BOOL),
        "TerminateJobObject": ((handle, wintypes.UINT), wintypes.BOOL),
        "CloseHandle": ((handle,), wintypes.BOOL),
        "LockFileEx": ((handle, dword, dword, dword, dword, ctypes.POINTER(Overlapped)), wintypes.BOOL),
        "UnlockFileEx": ((handle, dword, dword, dword, ctypes.POINTER(Overlapped)), wintypes.BOOL),
    }
    for name, (argtypes, restype) in signatures.items():
        function = getattr(kernel, name)
        function.argtypes, function.restype = argtypes, restype
    return kernel


def checked(ok):
    if not ok:
        raise ctypes.WinError(ctypes.get_last_error())


@contextmanager
def lock_file(directory: Path):
    from dispatch_role_usage import _open_record

    fd = _open_record(directory, "lock")
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_size != 0:
            raise OSError("unsafe Windows job lock")
        yield fd
    finally:
        os.close(fd)


@contextmanager
def byte_lock(fd: int, offset: int, *, exclusive: bool, count: int = 1, wait_for: float = 0):
    import msvcrt

    handle = msvcrt.get_osfhandle(fd)
    position = Overlapped(offset=offset)
    flags = 3 if exclusive else 1  # LOCKFILE_FAIL_IMMEDIATELY | optional EXCLUSIVE
    deadline = time.monotonic() + wait_for
    while True:
        locked = api().LockFileEx(handle, flags, 0, count, 0, ctypes.byref(position))
        if locked:
            break
        if ctypes.get_last_error() != 33:  # ERROR_LOCK_VIOLATION
            checked(locked)
        if time.monotonic() >= deadline:
            break
        time.sleep(0.025)
    try:
        yield bool(locked)
    finally:
        if locked:
            checked(api().UnlockFileEx(handle, 0, count, 0, ctypes.byref(position)))


def lock_held(directory: Path, offset: int = START_BYTE, count: int = 2) -> bool:
    with lock_file(directory) as fd, byte_lock(fd, offset, exclusive=False, count=count) as free:
        return not free


def directory(stack, path, parent=None, *, private=False):
    from dispatch_role_usage import _open_directory

    pinned = _open_directory(stack, path, parent)
    if private:
        from director_schedule import Refused, _check_windows_acl

        try:
            _check_windows_acl(pinned)
        except Refused as error:
            raise OSError(str(error)) from error
    return pinned


@contextmanager
def job_object():
    kernel = api()
    handle = kernel.CreateJobObjectW(None, None)  # unnamed and non-inheritable
    checked(handle)
    try:
        limits = ExtendedLimit()
        limits.basic.flags = 0x2000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        checked(kernel.SetInformationJobObject(handle, 9, ctypes.byref(limits), ctypes.sizeof(limits)))
        yield handle
    finally:
        checked(kernel.CloseHandle(handle))


def attach(job, process):
    # CPython's Windows Popen retains the exact process handle. Never open a
    # process by PID, which could have been reused after the child exited.
    checked(api().AssignProcessToJobObject(job, int(process._handle)))


def active_processes(job):
    info = Accounting()
    checked(api().QueryInformationJobObject(job, 1, ctypes.byref(info), ctypes.sizeof(info), None))
    return info.active_processes


def drain_job(job):
    if active_processes(job):
        checked(api().TerminateJobObject(job, 1))
        deadline = time.monotonic() + CLEANUP_TIMEOUT
        while active_processes(job):
            if time.monotonic() >= deadline:
                raise OSError("Windows Job Object teardown could not be confirmed")
            time.sleep(0.025)


def executable(name: str) -> str:
    # Windows may implicitly run .cmd/.bat files through a shell even with
    # shell=False. A specialist prompt is not shell input.
    if os.path.isabs(name):
        candidates = (name,)
    else:
        native_name = name if name.lower().endswith(".exe") else name + ".exe"
        candidates = (Path(entry) / native_name for entry in os.get_exec_path() if os.path.isabs(entry))
    for candidate in candidates:
        if Path(candidate).suffix.lower() == ".exe" and os.path.isfile(candidate):
            return str(candidate)
    raise OSError("native detached dispatch needs an absolute .exe on PATH; batch shims are unsupported")


def base_python() -> str:
    # Windows venv launchers can spawn the real interpreter before the launch
    # handle is assigned. Use CPython's base executable for our stdlib scripts.
    path = getattr(sys, "_base_executable", None)
    if not path or not os.path.isabs(path):
        raise OSError("native detached dispatch cannot determine its base Python executable")
    return executable(os.path.realpath(path))


def output_text(value: bytes) -> str:
    return value.decode("utf-8", errors="replace").replace("\r\n", "\n").replace("\r", "\n")


def run_contained(cmd, *, capture_output, text, timeout, cancelled, cancellation_error, ready, env=None):
    if not capture_output or not text:
        raise ValueError("Windows detached runner requires captured text output")
    target = executable(cmd[0])
    with job_object() as job:
        if cancelled():
            raise cancellation_error()
        process = subprocess.Popen(
            [base_python(), "-I", "-S", "-c", _BOOTSTRAP, target, *cmd[1:]],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            text=False, creationflags=subprocess.CREATE_NO_WINDOW, env=env,
        )
        attached = False
        output = (b"", b"")
        try:
            attach(job, process)
            attached = True
            ready()
            if cancelled():
                raise cancellation_error()
            process.stdin.write(b"1")
            process.stdin.close()
            process.stdin = None
            deadline = time.monotonic() + timeout
            while process.poll() is None and not cancelled() and time.monotonic() < deadline:
                try:
                    output = process.communicate(timeout=min(POLL, max(0, deadline - time.monotonic())))
                except subprocess.TimeoutExpired:
                    continue
            reason = None if process.poll() is not None else ("cancel" if cancelled() else "timeout")
            try:
                drain_job(job)
                output = process.communicate(timeout=CLEANUP_TIMEOUT)
            except (OSError, subprocess.TimeoutExpired) as error:
                raise cancellation_error(*(output_text(part) for part in output), spawned=True,
                                         failure="Windows Job Object teardown could not be confirmed") from error
            stdout, stderr = map(output_text, output)
            if reason == "cancel":
                raise cancellation_error(stdout, stderr, spawned=True)
            if reason == "timeout":
                raise subprocess.TimeoutExpired(cmd, timeout, output=stdout, stderr=stderr)
            return subprocess.CompletedProcess(cmd, process.returncode, stdout, stderr)
        finally:
            if process.stdin is not None:
                process.stdin.close()  # Without the gate byte, bootstrap exits on EOF.
            if not attached:
                try:
                    process.wait(timeout=CLEANUP_TIMEOUT)
                except subprocess.TimeoutExpired:
                    # This is only the trusted bootstrap, still behind the gate.
                    process.kill()
            # Closing the Job Object also kills contained processes on an
            # exception or a runner crash. It is not a teardown receipt.
