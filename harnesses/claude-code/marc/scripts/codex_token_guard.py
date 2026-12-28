#!/usr/bin/env python3
"""Advisory-only Codex PostToolUse hook. Reads usage from the active rollout."""
import contextlib
import json
import os
from pathlib import Path
import re
import stat
import sys
import tempfile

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
HOOK_BYTES = 4 * 1024 * 1024
SESSION_ID = re.compile(r"[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}")
OPEN_FLAGS = getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)


def _rollout(payload, session):
    raw = payload.get("transcript_path")
    if not isinstance(raw, str) or not Path(raw).is_absolute():
        return None
    home = Path(os.environ.get("CODEX_HOME") or (Path.home() / ".codex")).resolve()
    path = Path(raw)
    root = home / "sessions"
    # Require the current session's standard filename under CODEX_HOME.
    # Resolving the parent separately also works when CODEX_HOME itself is an alias.
    parent = path.parent.resolve(strict=True)
    if not parent.is_relative_to(root) or not re.fullmatch(
            rf"rollout-\d{{4}}-\d{{2}}-\d{{2}}T\d{{2}}-\d{{2}}-\d{{2}}-{session}\.jsonl", path.name):
        return None
    return parent / path.name


@contextlib.contextmanager
def _regular(path, flags=os.O_RDONLY):
    fd = os.open(path, flags | OPEN_FLAGS, 0o600)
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
    if b'"token_count"' not in line:
        return None
    try:
        event = json.loads(line)
        payload = event["payload"]
        if event["type"] != "event_msg" or payload["type"] != "token_count":
            return None
        info = payload["info"]
        total = info["total_token_usage"]["input_tokens"]
        cache = info["total_token_usage"]["cached_input_tokens"]
        current = info["last_token_usage"]["input_tokens"]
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
    return len(raw) < SCAN_BYTES or state["offset"] >= size


def _update_state(path, rollout, threshold):
    with _regular(rollout) as (fd, info):
        fresh = {"file": [info.st_dev, info.st_ino], "offset": 0, "peak": 0}
        try:
            with _regular(path) as (state_fd, _):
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
        caught_up = _scan(fd, info.st_size, state)
    advice = None
    if caught_up and state["peak"] >= threshold:
        advice = (
            f"[mARC token-guard] Codex session input {state['input']:,} tokens "
            f"({state['cache']:,} cache-read); peak input per call {state['peak']:,} "
            f"(threshold {threshold:,}). End this session at the next work-item boundary "
            "and keep progress and the next step on the board and issues."
        )
        state["warned"] = True
    # Replace atomically while the separate session lock is held.
    with tempfile.NamedTemporaryFile(mode="w", dir=path.parent, delete=False) as fh:
        pending = Path(fh.name)
        try:
            json.dump(state, fh)
            fh.close()
            os.replace(pending, path)
        finally:
            pending.unlink(missing_ok=True)
    if advice:
        print(json.dumps({"systemMessage": advice, "hookSpecificOutput": {
            "hookEventName": "PostToolUse", "additionalContext": advice}}))


def run_hook(payload):
    if (fcntl is None or not getattr(os, "O_NOFOLLOW", 0) or not isinstance(payload, dict)
            or payload.get("hook_event_name") != "PostToolUse"):
        return
    session = payload.get("session_id")
    if not isinstance(session, str) or not SESSION_ID.fullmatch(session):
        return
    rollout = _rollout(payload, session)
    if rollout is None:
        return
    directory = Path(tempfile.gettempdir()).resolve() / f"marc-codex-guard-{os.getuid()}"
    directory.mkdir(mode=0o700, exist_ok=True)
    info = directory.lstat()
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
        return
    with _regular(directory / f"{session}.lock", os.O_RDWR | os.O_CREAT) as (fd, _):
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        _update_state(directory / f"{session}.json", rollout, _session_threshold(payload))


def main():
    try:
        raw = sys.stdin.buffer.read(HOOK_BYTES + 1)
        if len(raw) <= HOOK_BYTES:
            run_hook(json.loads(raw))
    except (OSError, ValueError, RuntimeError):
        pass
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
