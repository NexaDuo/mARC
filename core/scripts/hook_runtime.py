#!/usr/bin/env python3
"""Standard-library hook bodies for version notices and the compaction card."""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import sys
import tempfile
import time
from urllib.request import urlopen

SCRIPTS = Path(__file__).resolve().parent
REMOTE_MANIFEST = (
    "https://raw.githubusercontent.com/NexaDuo/mARC/main/"
    "harnesses/claude-code/marc/.claude-plugin/plugin.json"
)
MAX_MANIFEST_BYTES = 64 * 1024
MAX_EVENT_BYTES = 64 * 1024
MAX_CARD_BYTES = 64 * 1024


def major_minor(version: str) -> tuple[int, int]:
    if not isinstance(version, str) or not re.fullmatch(r"[0-9]{1,9}(?:\.[0-9]{1,9}){0,3}", version):
        raise ValueError("invalid manifest version")
    parts = [*version.split("."), "0"]
    return int(parts[0]), int(parts[1])


def regular_bytes(path: Path, limit: int) -> bytes:
    if not path.is_file():
        raise OSError("hook input must be a regular file")
    flags = os.O_RDONLY | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_BINARY", 0)
    with os.fdopen(os.open(path, flags), "rb") as stream:
        if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
            raise OSError("hook input changed before opening")
        data = stream.read(limit + 1)
    if len(data) > limit:
        raise ValueError("hook input exceeds byte limit")
    return data


def version_value(data: bytes) -> str:
    version = json.loads(data)["version"]
    major_minor(version)
    return version


def manifest_version(stream) -> str:
    data = stream.read(MAX_MANIFEST_BYTES + 1)
    if len(data) > MAX_MANIFEST_BYTES:
        raise ValueError("manifest exceeds byte limit")
    return version_value(data)


def fetch_version() -> str:
    # The child is bounded even if a peer trickles bytes before the socket
    # timeout. Nothing from the response is interpolated as a command.
    result = subprocess.run(
        [sys.executable, "-I", str(Path(__file__).resolve()), "_remote-version"],
        capture_output=True, text=True, timeout=5, check=True,
    )
    return result.stdout.strip()


def write_stamp(stamp: Path, now: int) -> None:
    stamp.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(mode="w", encoding="ascii", dir=stamp.parent,
                                     delete=False, prefix=".outdated-check-") as stream:
        temp = Path(stream.name)
        try:
            stream.write(f"{now}\n")
            stream.close()
            os.replace(temp, stamp)
        finally:
            temp.unlink(missing_ok=True)


def report_version(recheck: bool) -> None:
    plugin = os.environ.get("CLAUDE_PLUGIN_ROOT") or os.environ.get("PLUGIN_ROOT")
    if not plugin:
        return
    root = Path(plugin)
    manifest = root / ".claude-plugin" / "plugin.json"
    if not manifest.is_file():
        manifest = root / "plugin.json"
    installed = version_value(regular_bytes(manifest, MAX_MANIFEST_BYTES))
    state = Path(os.environ.get("MARC_STATE_DIR") or Path.home() / ".claude" / "marc-state")
    stamp = state / "outdated-check-last-run"
    now = int(time.time())
    if recheck:
        interval = int(os.environ.get("MARC_VERSION_CHECK_INTERVAL") or "604800")
        try:
            last = regular_bytes(stamp, 32).decode("ascii").strip()
            if re.fullmatch(r"[0-9]{1,18}", last) and now - int(last) < interval:
                return
        except (OSError, ValueError):
            pass
    try:
        remote = fetch_version()
        if major_minor(remote) > major_minor(installed):
            print(
                f"[mARC] update available: {installed} -> {remote}. "
                "Update: `claude plugin update marc@nexaduo` "
                "(or in-app: `/plugin marketplace update nexaduo` then `/reload-plugins`). "
                "Enable marketplace auto-update to stop seeing this."
            )
    finally:
        write_stamp(stamp, now)


def card_text(path: Path) -> str:
    return regular_bytes(path, MAX_CARD_BYTES).decode("utf-8")


def invariants_card() -> None:
    data = sys.stdin.buffer.read(MAX_EVENT_BYTES + 1)
    try:
        payload = json.loads(data) if len(data) <= MAX_EVENT_BYTES and data.strip() else {}
    except (ValueError, RecursionError):
        payload = {}
    if isinstance(payload, dict) and payload.get("source") not in (None, "", "compact"):
        return
    references = SCRIPTS.parent / "skills" / "tech-lead" / "references"
    override = os.environ.get("MARC_INVARIANTS_CARD")
    card = Path(override) if override else references / "invariants-card.md"
    output = card_text(card)
    if not override:
        codex = bool(os.environ.get("CODEX_PROJECT_DIR") or os.environ.get("PLUGIN_ROOT"))
        try:
            root = os.environ.get("CLAUDE_PROJECT_DIR") or os.environ.get("CODEX_PROJECT_DIR") or str(Path.cwd())
            proc = subprocess.run(
                [sys.executable, "-I", str(SCRIPTS / "ff_gate.py"), "--profile",
                 "--root", root, "--legacy-dir", ".codex" if codex else ".claude"],
                capture_output=True, text=True, timeout=3,
            )
            profile = proc.stdout.strip() if proc.returncode == 0 else ""
            if profile not in ("pr", "ff"):
                raise ValueError("unresolved integration profile")
            output += card_text(references / f"invariants-{profile}.md")
        except (OSError, ValueError, subprocess.SubprocessError):
            output += ("\n[mARC] Integration profile unresolved. Integration is blocked until the trusted "
                       "target configuration resolves. PR prerequisites follow as a reminder.\n")
            try:
                output += card_text(references / "invariants-pr.md")
            except (OSError, ValueError):
                pass
    sys.stdout.buffer.write(output.encode("utf-8"))


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("hook", choices=("outdated-check", "outdated-recheck", "invariants-card", "_remote-version"))
    args = parser.parse_args()
    try:
        if args.hook == "_remote-version":
            with urlopen(os.environ.get("MARC_REMOTE_PLUGIN_JSON_URL") or REMOTE_MANIFEST, timeout=3) as stream:
                print(manifest_version(stream))
        elif args.hook == "invariants-card":
            invariants_card()
        else:
            report_version(recheck=args.hook == "outdated-recheck")
    except (OSError, TypeError, ValueError, KeyError, RecursionError, subprocess.SubprocessError):
        return 1 if args.hook == "_remote-version" else 0
    return 0


if __name__ == "__main__":
    sys.exit(main())
