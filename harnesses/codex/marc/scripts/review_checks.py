#!/usr/bin/env python3
"""Deterministic read-only review checks and explicit JSON scratch copies (#381)."""
from __future__ import annotations

import argparse
from decimal import Decimal, InvalidOperation
import json
import math
import os
from pathlib import Path
import re
import shlex
import stat
import subprocess
import sys

SHA = re.compile(r"(?:[0-9a-f]{40}|[0-9a-f]{64})\Z", re.ASCII)
CHUNK_BYTES = 64 * 1024
MAX_JSON_BYTES = 8 * 1024 * 1024
MAX_COPY_BYTES = 32 * 1024 * 1024


def git(*args: str) -> subprocess.CompletedProcess:
    # No implicit fetch in a partial clone, and no replace objects.
    return subprocess.run(
        ["git", "--no-pager", "--no-optional-locks", "--no-replace-objects", *args],
        env=dict(os.environ, GIT_NO_LAZY_FETCH="1", GIT_GRAFT_FILE=os.devnull), capture_output=True,
        text=True, timeout=15, check=False,
    )


def commit_sha(ref: str) -> str:
    result = git("rev-parse", "--verify", "--end-of-options", f"{ref}^{{commit}}")
    value = result.stdout.strip()
    if result.returncode or not SHA.fullmatch(value):
        raise ValueError("could not resolve commit")
    return value


def base_check(base_ref: str, base_sha: str, head_sha: str) -> dict:
    """Compare the checkout to the operator's freshly fetched base snapshot."""
    result = {"status": "unverified", "base_ref": base_ref, "expected_base": base_sha}
    if not SHA.fullmatch(base_sha) or not SHA.fullmatch(head_sha):
        return dict(result, reason="expected a complete commit SHA")
    try:
        actual_base = commit_sha(base_ref)
        actual_head = commit_sha("HEAD")
        result.update(base_sha=actual_base, head_sha=actual_head)
        if actual_head != head_sha:
            return dict(result, reason="review checkout HEAD differs from target")
        if actual_base != base_sha:
            return dict(result, status="stale", reason="local base differs from operator's fetched SHA")
        ancestor = git("merge-base", "--is-ancestor", actual_base, actual_head)
        if ancestor.returncode not in (0, 1):
            return dict(result, reason="could not verify ancestry")
        top = git("rev-parse", "--path-format=absolute", "--show-toplevel")
        root = top.stdout.removesuffix("\n")
        if top.returncode or not os.path.isabs(root) or not os.path.isdir(root):
            return dict(result, reason="could not resolve repository root")
        prefix = (
            f"GIT_NO_LAZY_FETCH=1 GIT_GRAFT_FILE={shlex.quote(os.devnull)} "
            f"git -C {shlex.quote(root)} --no-pager --no-optional-locks "
            "--no-replace-objects --literal-pathspecs "
            "diff --no-ext-diff --no-textconv --no-relative --ignore-submodules=none "
            "--submodule=short --no-color"
        )
        revision_range = f"{actual_base}...{actual_head}"
        return dict(result, status="fresh" if ancestor.returncode == 0 else "stale",
                    inventory_command=f"{prefix} --numstat --raw --no-abbrev {revision_range}",
                    diff_command=f"{prefix} --text {revision_range}")
    except (OSError, ValueError, subprocess.SubprocessError):
        return dict(result, reason="could not verify checkout")


def open_regular(path: Path):
    # Nonblocking open avoids hanging on a FIFO passed as a file.
    fd = os.open(path, os.O_RDONLY | getattr(os, "O_NONBLOCK", 0))
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise ValueError("input must be a regular file")
        return os.fdopen(fd, "rb")
    except BaseException:
        os.close(fd)
        raise


def line_metrics(path: Path) -> dict:
    """Count logical lines and their maximum byte length with bounded memory."""
    lines = longest = pending = 0
    with open_regular(path) as stream:
        for chunk in iter(lambda: stream.read(CHUNK_BYTES), b""):
            parts = chunk.split(b"\n")
            if len(parts) == 1:
                pending += len(parts[0])
                continue
            longest = max(longest, pending + len(parts[0]),
                          max((len(p) for p in parts[1:-1]), default=0))
            lines += len(parts) - 1
            pending = len(parts[-1])
    if pending:
        lines += 1
        longest = max(longest, pending)
    return {"line_count": lines, "max_line_bytes": longest}


def unique_object(pairs: list[tuple[str, object]]) -> dict:
    obj = {}
    for key, value in pairs:
        if key in obj:
            raise ValueError("duplicate JSON object key")
        obj[key] = value
    return obj


def exact_float(text: str) -> float:
    """Reject numbers whose value would change on JSON re-encoding."""
    value = float(text)
    try:
        if not math.isfinite(value) or Decimal(text) != Decimal(str(value)):
            raise ValueError("JSON number would lose precision")
    except InvalidOperation as exc:
        raise ValueError("invalid JSON number") from exc
    return value


def json_copy(source: Path, dest: Path) -> None:
    """Operator-only explicit copy: cap input/output and never overwrite."""
    with open_regular(source) as stream:
        data = stream.read(MAX_JSON_BYTES + 1)
    if len(data) > MAX_JSON_BYTES:
        raise ValueError("JSON input exceeds scratch-copy byte limit")
    value = json.loads(data, object_pairs_hook=unique_object, parse_float=exact_float)
    encoder = json.JSONEncoder(indent=2, ensure_ascii=True, allow_nan=False)
    created = None
    try:
        with dest.open("xb") as stream:
            created = os.fstat(stream.fileno())
            count = 0
            for piece in encoder.iterencode(value):
                encoded = piece.encode("ascii")
                count += len(encoded)
                if count >= MAX_COPY_BYTES:
                    raise ValueError("JSON copy exceeds byte limit")
                stream.write(encoded)
            stream.write(b"\n")
    except BaseException:
        # Only remove the file created by this invocation, after closing it.
        if created is not None:
            try:
                current = dest.lstat()
                if (current.st_dev, current.st_ino) == (created.st_dev, created.st_ino):
                    dest.unlink()
            except OSError:
                pass
        raise


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    base = sub.add_parser("base", help="compare against a freshly fetched base SHA")
    base.add_argument("--base-ref", default="origin/main")
    base.add_argument("--base-sha", required=True)
    base.add_argument("--head-sha", required=True)
    lines = sub.add_parser("lines", help="measure logical lines without displaying contents")
    lines.add_argument("file", type=Path)
    lines.add_argument("--json-out", type=Path, help="operator-only scratch copy; must not exist")
    args = parser.parse_args(argv)
    if args.command == "base":
        result = base_check(args.base_ref, args.base_sha, args.head_sha)
        print(json.dumps(result))
        return {"fresh": 0, "stale": 1, "unverified": 2}[result["status"]]
    try:
        result = line_metrics(args.file)
        if args.json_out is not None:
            json_copy(args.file, args.json_out)
            result["json_copy"] = True
    except (OSError, ValueError, RecursionError, OverflowError):
        print("review_checks: could not inspect file or create bounded JSON copy", file=sys.stderr)
        return 2
    print(json.dumps(result))
    return 0


if __name__ == "__main__":
    sys.exit(main())
