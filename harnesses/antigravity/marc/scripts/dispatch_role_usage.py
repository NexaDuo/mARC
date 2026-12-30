#!/usr/bin/env python3
"""Read-only per-role report from retained detached dispatch jobs (#396)."""
from __future__ import annotations

import argparse
from contextlib import ExitStack
from functools import lru_cache
import json
import math
import re
import os
from pathlib import Path
import stat
import sys
import time

sys.dont_write_bytecode = True  # Reading a job store must not change the installed bundle.
sys.path.insert(0, str(Path(__file__).resolve().parent))
from dispatch_agent import (  # noqa: E402
    CANONICAL_ROLES, LOCK_NAME, READ_ONLY_ROLES, _AUDIT_COUNTS, _num_only, _status_of_result, _valid_job_id,
    fcntl, jobs_root,
)

MAX_META_BYTES = 64 * 1024
MAX_RESULT_BYTES = 32 * 1024 * 1024
FILE_FLAGS = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
DIR_FLAGS = FILE_FLAGS | getattr(os, "O_DIRECTORY", 0)
HARNESSES = {"claude-code", "codex", "antigravity", "copilot"}
TERMINAL = {"succeeded", "failed", "timed_out", "usage_limit", "cancelled"}
COVERAGE = "retained detached jobs only; native/synchronous dispatch and trigger eligibility are unknown"


@lru_cache(maxsize=1)
def _windows_api():
    import ctypes
    from ctypes import wintypes

    class AttributeTag(ctypes.Structure):
        _fields_ = [("attributes", wintypes.DWORD), ("tag", wintypes.DWORD)]

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.CreateFileW.argtypes = (wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD,
                                   wintypes.LPVOID, wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE)
    kernel.CreateFileW.restype = wintypes.HANDLE
    kernel.GetFileInformationByHandleEx.argtypes = (
        wintypes.HANDLE, ctypes.c_int, ctypes.POINTER(AttributeTag), wintypes.DWORD)
    kernel.GetFileInformationByHandleEx.restype = wintypes.BOOL
    kernel.GetFinalPathNameByHandleW.argtypes = (
        wintypes.HANDLE, wintypes.LPWSTR, wintypes.DWORD, wintypes.DWORD)
    kernel.GetFinalPathNameByHandleW.restype = wintypes.DWORD
    kernel.CloseHandle.argtypes = (wintypes.HANDLE,)
    kernel.CloseHandle.restype = wintypes.BOOL
    return kernel, AttributeTag


def _open_windows_handle(path: Path, *, directory: bool) -> int:
    import ctypes

    kernel, attribute_tag = _windows_api()
    # Attribute-only opens do not participate in Windows share-mode checks.
    permissions = 0x81 if directory else 0x80000000  # LIST_DIRECTORY | READ_ATTRIBUTES, or GENERIC_READ
    # Pin the directory against renames while paths below it are in use.
    share = 0x3 if directory else 0x7  # FILE_SHARE_READ | WRITE, and DELETE for record files
    flags = 0x00200000 | (0x02000000 if directory else 0)  # OPEN_REPARSE_POINT | BACKUP_SEMANTICS
    handle = kernel.CreateFileW(str(path), permissions, share, None, 3, flags, None)  # OPEN_EXISTING
    if handle == ctypes.c_void_p(-1).value:
        error = ctypes.get_last_error()
        if error in (2, 3):  # ERROR_FILE_NOT_FOUND, ERROR_PATH_NOT_FOUND
            raise FileNotFoundError(path)
        raise ctypes.WinError(error)
    try:
        info = attribute_tag()
        if not kernel.GetFileInformationByHandleEx(handle, 9, ctypes.byref(info), ctypes.sizeof(info)):
            raise ctypes.WinError(ctypes.get_last_error())  # FileAttributeTagInfo
        if (info.attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT
                or bool(info.attributes & stat.FILE_ATTRIBUTE_DIRECTORY) != directory):
            raise OSError("unexpected file type or reparse point")
    except BaseException:
        kernel.CloseHandle(handle)
        raise
    return handle


def _open_directory(stack: ExitStack, path: str | Path, parent: int | Path | None = None) -> int | Path:
    if os.name == "nt":
        import ctypes

        absolute = parent / path if isinstance(parent, Path) else Path(path).absolute()
        handle = _open_windows_handle(absolute, directory=True)
        kernel, _ = _windows_api()
        stack.callback(kernel.CloseHandle, handle)
        # Use the kernel's normalized name, not a spelling through an alias
        # in an ancestor of the directory we have pinned against renames.
        buffer = ctypes.create_unicode_buffer(32768)
        length = kernel.GetFinalPathNameByHandleW(handle, buffer, len(buffer), 0)
        if not length:
            raise OSError("could not resolve opened Windows directory") from ctypes.WinError(ctypes.get_last_error())
        if length >= len(buffer):
            raise OSError("resolved Windows directory path is too long")
        return Path(buffer.value)
    fd = os.open(path, DIR_FLAGS, dir_fd=parent)
    stack.callback(os.close, fd)
    return fd


def _open_record(directory: int | Path, name: str) -> int:
    if isinstance(directory, Path):
        import msvcrt

        handle = _open_windows_handle(directory / name, directory=False)
        try:
            return msvcrt.open_osfhandle(handle, os.O_RDONLY | os.O_BINARY | os.O_NOINHERIT)
        except BaseException:
            _windows_api()[0].CloseHandle(handle)
            raise
    return os.open(name, FILE_FLAGS, dir_fd=directory)


def unique_object(pairs: list[tuple[str, object]]) -> dict:
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate key in job record")
        result[key] = value
    return result


def read_record(directory: int | Path, name: str, limit: int) -> tuple[dict | None, str]:
    """Read only named regular files inside a pinned job directory."""
    try:
        fd = _open_record(directory, name)
    except FileNotFoundError:
        return None, "missing"
    except OSError:
        return None, "unavailable"
    try:
        with os.fdopen(fd, "rb") as stream:
            info = os.fstat(stream.fileno())
            if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_size > limit:
                return None, "unavailable"
            raw = stream.read(limit + 1)
            if len(raw) > limit:
                return None, "unavailable"
            value = json.loads(raw, object_pairs_hook=unique_object)
            if isinstance(value, dict):
                return value, "ok"
    except (OSError, ValueError, RecursionError):
        pass
    return None, "unavailable"


def lock_status(directory: int) -> str:
    """Use the same held/free lock test as wait, without creating a lock."""
    try:
        fd = os.open(LOCK_NAME, FILE_FLAGS, dir_fd=directory)
    except OSError:
        return "unknown"
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
            return "unknown"
        try:
            fcntl.flock(fd, fcntl.LOCK_SH | fcntl.LOCK_NB)
        except (BlockingIOError, PermissionError):
            return "running"
        except OSError:
            return "unknown"
        fcntl.flock(fd, fcntl.LOCK_UN)
        return "lost"
    finally:
        os.close(fd)


def classify_result(directory: int | Path) -> tuple[str, dict]:
    result, state = read_record(directory, "result.json", MAX_RESULT_BYTES)
    if state == "missing":
        if isinstance(directory, Path):
            from dispatch_windows import PROTOCOL, lock_held

            meta, _ = read_record(directory, "job.json", MAX_META_BYTES)
            if not meta or meta.get("job_id") != directory.name or meta.get("runner_protocol") != PROTOCOL:
                return "unknown", {}
            try:
                status = "running" if lock_held(directory) else "lost"
            except OSError:
                return "unknown", {}
        else:
            status = lock_status(directory)
        # A runner may publish result.json before releasing its lock.
        if status == "lost":
            result, state = read_record(directory, "result.json", MAX_RESULT_BYTES)
            if state == "missing":
                return status, {}
        else:
            return status, {}
    if result is None:
        return "unknown", {}
    status = result.get("status")
    if not isinstance(status, str) or status not in TERMINAL:
        status = _status_of_result(result) if type(result.get("success")) is bool else "unknown"
    usage = {key: value for key, value in _num_only(result.get("usage")).items() if value >= 0}
    return status, usage


def add_job(roles: dict, role: str, harness: str, status: str, usage: dict) -> None:
    group = roles.setdefault(role, {"jobs": 0, "statuses": {}, "by_harness": {}})
    group["jobs"] += 1
    if status in ("failed", "timed_out", "usage_limit"):
        reasons = group.setdefault("failure_reasons", {})
        reasons[status] = reasons.get(status, 0) + 1
        status = "failed"
    group["statuses"][status] = group["statuses"].get(status, 0) + 1
    # Token fields have different meanings across harnesses; keep them separate.
    bucket = group["by_harness"].setdefault(harness, {
        "jobs": 0, "usage_observed_jobs": 0, "metrics": {},
    })
    bucket["jobs"] += 1
    if not usage:
        return
    bucket["usage_observed_jobs"] += 1
    for key, value in usage.items():
        metric = bucket["metrics"].setdefault(key, {"total": 0, "observed_jobs": 0})
        metric["observed_jobs"] += 1
        if metric["total"] is not None:
            total = metric["total"] + value
            metric["total"] = None if isinstance(total, float) and not math.isfinite(total) else total


def audit_summary(record, key, ident):
    """Whitelist per-run output, including on read from an old or edited store."""
    if (not re.fullmatch(r"[0-9]{8}-[0-9]{6}-[a-f0-9]{8}", ident)
            or not isinstance(record, dict) or record.get(key) != ident
            or record.get("step") != "dispatch"):
        return None
    started = record.get("started_at")
    if type(started) not in (int, float) or not 0 <= started < 2 ** 63:
        return None
    role, harness = record.get("role"), record.get("harness")
    if (not isinstance(role, str) or role not in CANONICAL_ROLES.values() or role in READ_ONLY_ROLES
            or not isinstance(harness, str) or harness not in HARNESSES):
        return None
    summary = {key: ident, "started_at": started, "role": role, "harness": harness}
    for metric in sorted(_AUDIT_COUNTS | {"cache_share", "seconds", "exit"}):
        value = record.get(metric)
        if (type(value) not in (int, float) or abs(value) >= 2 ** 63 or not math.isfinite(value)
                or (metric != "exit" and value < 0) or (metric == "cache_share" and value > 1)):
            value = None
        summary[metric] = value
    summary["usage"] = ("available" if any(summary[k] is not None
                                            for k in ("input_tokens", "output_tokens", "cached_input_tokens"))
                        else "unavailable")
    return summary


def collect_run_audits(store: Path, cutoff: float, now: float, out: dict) -> None:
    with ExitStack() as stack:
        try:
            directory = _open_directory(stack, store.parent / "usage")
        except FileNotFoundError:
            out["run_audit_status"] = "missing"
            return
        except OSError:
            out["run_audit_status"] = "unreadable"
            return
        try:
            for name in os.listdir(directory):
                stem, suffix = os.path.splitext(name)
                key = "job_id" if stem.startswith("job-") else "run_id"
                ident = stem.removeprefix("job-")
                if suffix == ".json" and _valid_job_id(ident):
                    raw, _ = read_record(directory, name, MAX_META_BYTES)
                    row = audit_summary(raw, key, ident)
                    if row is None:
                        out["skipped_audits"] += 1
                    elif cutoff <= row["started_at"] <= now:
                        out["runs"].append(row)
            out["runs"].sort(key=lambda row: (row["started_at"], row.get("job_id", row.get("run_id"))))
            out["run_audit_status"] = "ok"
        except OSError:
            out["run_audit_status"] = "unreadable"


def report(store: Path, days: int, now: float | None = None, *, include_runs: bool = False) -> dict:
    now = time.time() if now is None else now
    cutoff = now - days * 86400
    out = {"store_status": "ok", "window_days": days, "from_epoch": cutoff,
           "to_epoch": now, "coverage": COVERAGE, "roles": {}, "skipped_jobs": 0}
    if os.name == "nt":
        out["coverage"] += "; Windows liveness is unknown without a terminal result"
    elif (fcntl is None or os.open not in os.supports_dir_fd or os.listdir not in os.supports_fd
          or not getattr(os, "O_NOFOLLOW", 0) or not getattr(os, "O_DIRECTORY", 0)):
        return dict(out, store_status="unsupported")
    if include_runs:
        out["runs"] = []
        out["skipped_audits"] = 0
        collect_run_audits(store, cutoff, now, out)
    with ExitStack() as stack:
        try:
            root = _open_directory(stack, store)
        except FileNotFoundError:
            return dict(out, store_status="missing")
        except OSError:
            return dict(out, store_status="unreadable")
        try:
            for name in os.listdir(root):
                if not _valid_job_id(name):
                    continue
                with ExitStack() as job:
                    try:
                        child = _open_directory(job, name, root)
                    except OSError:
                        out["skipped_jobs"] += 1
                        continue
                    meta, state = read_record(child, "job.json", MAX_META_BYTES)
                    if state != "ok":
                        out["skipped_jobs"] += 1
                        continue
                    started = meta.get("started_at")
                    role = meta.get("role")
                    if not isinstance(started, (int, float)) or isinstance(started, bool):
                        out["skipped_jobs"] += 1
                        continue
                    if not cutoff <= started <= now:
                        continue
                    canonical = CANONICAL_ROLES.get(role) if isinstance(role, str) else None
                    if not canonical:
                        out["skipped_jobs"] += 1
                        continue
                    harness = meta.get("harness")
                    if not isinstance(harness, str) or harness not in HARNESSES:
                        harness = "unknown"
                    status, usage = classify_result(child)
                    add_job(out["roles"], canonical, harness, status, usage)
        except OSError:
            out["store_status"] = "unreadable"
    return out


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--days", type=int, default=30)
    parser.add_argument("--runs", action="store_true", help="include opt-in per-run dispatch audits")
    parser.add_argument("--store", type=Path, help="default: current clone's detached job store")
    args = parser.parse_args(argv)
    if args.days <= 0:
        parser.error("--days must be positive")
    try:
        result = report(args.store.expanduser() if args.store else jobs_root(), args.days,
                        include_runs=args.runs)
    except OverflowError:
        parser.error("--days is outside the representable range")
    print(json.dumps(result, indent=2, sort_keys=True, allow_nan=False))
    states = (result["store_status"], result.get("run_audit_status"))
    return 0 if "ok" in states and "unreadable" not in states else 1


if __name__ == "__main__":
    sys.exit(main())
