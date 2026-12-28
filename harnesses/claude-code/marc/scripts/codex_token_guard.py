#!/usr/bin/env python3
"""Advisory-only Codex PostToolUse hook. Reads usage from the active rollout."""
import contextlib
import json
import os
from pathlib import Path
import re
import secrets
import stat
import sys
import tempfile
import time

try:
    import fcntl
except ImportError:
    fcntl = None
try:
    import tomllib
except ImportError:
    tomllib = None

DEFAULT_PEAK = 100_000
SCAN_BYTES = 8 * 1024 * 1024
SCAN_SECONDS = 0.5
HOOK_BYTES = 4 * 1024 * 1024
SESSION_ID = re.compile(r"[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}")
OPEN_FLAGS = getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)


@contextlib.contextmanager
def _rollout(payload, session):
    raw = payload.get("transcript_path")
    if not isinstance(raw, str) or not Path(raw).is_absolute():
        raise ValueError("missing rollout path")
    home = Path(os.environ.get("CODEX_HOME") or (Path.home() / ".codex")).absolute()
    path = Path(raw)
    for root in (home, home.resolve()):
        try:
            relative = path.relative_to(root / "sessions")
        except ValueError:
            continue
        break
    else:
        raise ValueError("rollout outside sessions")
    if ".." in relative.parts or not re.fullmatch(
            rf"rollout-\d{{4}}-\d{{2}}-\d{{2}}T\d{{2}}-\d{{2}}-\d{{2}}-{session}\.jsonl", relative.name):
        raise ValueError("invalid rollout name")

    # Pin the Codex home and every descendant directory before opening the
    # leaf, so swaps or symlinks below the configured home cannot escape it.
    flags = os.O_RDONLY | os.O_DIRECTORY | OPEN_FLAGS
    with contextlib.ExitStack() as stack:
        fd = os.open(home.resolve(), flags)
        stack.callback(os.close, fd)
        for part in ("sessions", *relative.parts[:-1]):
            fd = os.open(part, flags, dir_fd=fd)
            stack.callback(os.close, fd)
        with _regular(relative.name, dir_fd=fd) as source:
            yield source


@contextlib.contextmanager
def _regular(path, flags=os.O_RDONLY, *, dir_fd=None):
    fd = os.open(path, flags | OPEN_FLAGS, 0o600, dir_fd=dir_fd)
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_nlink != 1:
            raise OSError("unsafe token guard file")
        yield fd, info
    finally:
        os.close(fd)


def _session_threshold(payload):
    if tomllib is None:
        return DEFAULT_PEAK
    cwd = payload.get("cwd")
    if not isinstance(cwd, str) or not Path(cwd).is_absolute():
        return DEFAULT_PEAK
    for parent in (Path(cwd), *Path(cwd).parents):
        for relative in (".agents/team.toml", ".codex/team.toml", "team.toml"):
            try:
                with _regular(parent / relative) as (fd, info):
                    if info.st_size > 65_536:
                        return DEFAULT_PEAK
                    cfg = tomllib.loads(os.read(fd, 65_537).decode("utf-8")).get("token_guard", {})
                value = cfg.get("codex_peak_input_tokens") if isinstance(cfg, dict) else None
                return value if type(value) is int and 0 < value <= (1 << 63) - 1 else DEFAULT_PEAK
            except FileNotFoundError:
                continue
            except (OSError, ValueError):
                return DEFAULT_PEAK
        if (parent / ".git").exists():
            break
    return DEFAULT_PEAK


def _usage(line):
    if b'"token_count"' not in line and b'"token_usage_record"' not in line:
        return None
    try:
        event = json.loads(line)
        payload = event["payload"]
        if event["type"] == "token_usage_record":
            # Modern Codex appends this before PostToolUse. The public
            # token_count event can arrive after the hook for the same call.
            cumulative, call = payload["thread_token_usage"], payload["usage"]
        elif event["type"] == "event_msg" and payload["type"] == "token_count":
            info = payload["info"]
            cumulative, call = info["total_token_usage"], info["last_token_usage"]
        else:
            return None
        total, cache, current = cumulative["input_tokens"], cumulative["cached_input_tokens"], call["input_tokens"]
        if (all(type(n) is int and 0 <= n < (1 << 63) for n in (total, cache, current))
                and cache <= total):
            return total, cache, current
    except (KeyError, TypeError, ValueError, RecursionError):
        pass
    return None


def _scan(fd, size, state):
    """Advance by one bounded prefix of the unread append-only JSONL."""
    raw = os.read(fd, min(SCAN_BYTES, size - state["offset"]))
    complete, sep, _tail = raw.rpartition(b"\n")
    if sep:
        state["offset"] += len(complete) + 1
        lines = complete.split(b"\n")
        if state.pop("discard", False):
            lines = lines[1:]
        for line in lines:
            usage = _usage(line)
            if usage is not None:
                state["input"], state["cache"], current = usage
                state["peak"] = max(state["peak"], current)
    elif len(raw) == SCAN_BYTES:
        # Skip an oversized line without keeping text or rereading its prefix.
        state["offset"] += len(raw)
        state["discard"] = True


def _update_state(directory_fd, name, fd, info, threshold):
    fresh = {"file": [info.st_dev, info.st_ino], "offset": 0, "peak": 0}
    try:
        with _regular(name, dir_fd=directory_fd) as (state_fd, _):
            state = json.loads(os.read(state_fd, 4096))
    except (FileNotFoundError, ValueError, RecursionError):
        state = fresh
    if not isinstance(state, dict):
        state = fresh
    if state.get("warned") is True:
        return
    offset = state.get("offset")
    if (state.get("file") != fresh["file"] or type(offset) is not int
            or not 0 <= offset <= info.st_size or type(state.get("peak")) is not int):
        state = fresh
    os.lseek(fd, state["offset"], os.SEEK_SET)
    deadline = time.monotonic() + SCAN_SECONDS
    while state["offset"] < info.st_size and state["peak"] < threshold:
        previous = state["offset"]
        _scan(fd, info.st_size, state)
        if state["offset"] == previous or time.monotonic() >= deadline:
            break
    advice = None
    if state["peak"] >= threshold:
        advice = (
            f"[mARC token-guard] Codex session input {state['input']:,} tokens "
            f"({state['cache']:,} cache-read); peak input per call {state['peak']:,} "
            f"(threshold {threshold:,}). End this session at the next work-item boundary "
            "and keep progress and the next step on the board and issues."
        )
        state["warned"] = True
    # All state operations stay in the checkpoint directory validated by fd.
    temporary = f".{name}.{secrets.token_hex(8)}"
    pending = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL | OPEN_FLAGS,
                      0o600, dir_fd=directory_fd)
    try:
        with os.fdopen(pending, "w") as fh:
            json.dump(state, fh)
        os.replace(temporary, name, src_dir_fd=directory_fd, dst_dir_fd=directory_fd)
    finally:
        try:
            os.unlink(temporary, dir_fd=directory_fd)
        except FileNotFoundError:
            pass
    if advice:
        print(json.dumps({"systemMessage": advice, "hookSpecificOutput": {
            "hookEventName": "PostToolUse", "additionalContext": advice}}))



def _lock(fd):
    deadline = time.monotonic() + 1.0
    while True:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return True
        except BlockingIOError:
            if time.monotonic() >= deadline:
                return False
            time.sleep(0.025)

def run_hook(payload):
    if (fcntl is None or not getattr(os, "O_NOFOLLOW", 0) or os.open not in os.supports_dir_fd
            or not isinstance(payload, dict)
            or payload.get("hook_event_name") != "PostToolUse"):
        return
    session = payload.get("session_id")
    if not isinstance(session, str) or not SESSION_ID.fullmatch(session):
        return
    directory = Path(tempfile.gettempdir()).resolve() / f"marc-codex-guard-{os.getuid()}"
    directory.mkdir(mode=0o700, exist_ok=True)
    directory_fd = os.open(directory, os.O_RDONLY | os.O_DIRECTORY | OPEN_FLAGS)
    try:
        info = os.fstat(directory_fd)
        if info.st_uid != os.getuid() or info.st_mode & 0o077:
            return
        with _regular(f"{session}.lock", os.O_RDWR | os.O_CREAT, dir_fd=directory_fd) as (fd, _):
            if not _lock(fd):
                return
            with _rollout(payload, session) as (source_fd, info):
                _update_state(directory_fd, f"{session}.json", source_fd, info, _session_threshold(payload))
    finally:
        os.close(directory_fd)


def _hook_input(stream):
    raw = stream.read(HOOK_BYTES + 1)
    if len(raw) <= HOOK_BYTES:
        return json.loads(raw)
    # Drain the sender without storing tool output or closing its pipe early.
    while stream.read(64 * 1024):
        pass
    # Codex puts the common fields before the tool-specific data. Decode
    # top-level values in the bounded prefix and do not decode tool output.
    text = raw.decode("utf-8", errors="ignore").lstrip()
    if not text.startswith("{"):
        return {}
    decoder = json.JSONDecoder()
    required = {"session_id", "transcript_path", "cwd", "hook_event_name"}
    result = {}
    rest = text[1:].lstrip()
    while rest:
        key, end = decoder.raw_decode(rest)
        if not isinstance(key, str):
            return {}
        rest = rest[end:].lstrip()
        if not rest.startswith(":"):
            return {}
        value, end = decoder.raw_decode(rest[1:].lstrip())
        if key in required:
            result[key] = value
            if result.keys() >= required:
                return result
        rest = rest[1:].lstrip()[end:].lstrip()
        if not rest.startswith(","):
            return {}
        rest = rest[1:].lstrip()
    return {}


def main():
    try:
        run_hook(_hook_input(sys.stdin.buffer))

    except (OSError, ValueError, RuntimeError):
        pass
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
