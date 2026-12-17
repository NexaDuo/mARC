#!/usr/bin/env python3
"""Resolve the integration profile and verify detached fast-forward reviews.

Run from the trusted target checkout. A valid gate prints only the full
candidate commit ID on stdout. It never integrates, fetches or posts.
"""
from __future__ import annotations

import argparse
import os
from pathlib import Path
import re
import stat
import subprocess
import sys

OID = re.compile(r"[0-9a-f]{40}|[0-9a-f]{64}")
REVIEWER = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,63}/[A-Za-z0-9][A-Za-z0-9_.-]{0,127}")
LEGACY_DIRS = (".agents", ".claude", ".codex", ".github/copilot")
CONFIG_LIMIT = 1024 * 1024
EVIDENCE_LIMIT = 1024
# On older Python, recognize a possible selector without attempting to parse
# TOML or allowing an opt-in. Match simple/quoted keys and escaped basic keys
# which could spell "integration"; require tomllib when any is present.
POSSIBLE_KEY = r"""(?:integration(?![\w-])|["']integration["']|"[^"\\\r\n]*\\[^\r\n](?:[^"\\\r\n]|\\[^\r\n])*")"""
PROFILE_KEY = re.compile(
    rf"^[ \t]*(?:{POSSIBLE_KEY}[ \t]*(?=[.=])|\[\[?[ \t]*{POSSIBLE_KEY}[ \t]*(?=[.\]]))",
    re.MULTILINE | re.ASCII,
)
GIT_REDIRECTS = {
    "GIT_ALTERNATE_OBJECT_DIRECTORIES", "GIT_COMMON_DIR", "GIT_CONFIG", "GIT_CONFIG_COUNT",
    "GIT_CONFIG_PARAMETERS", "GIT_DIR", "GIT_GRAFT_FILE", "GIT_IMPLICIT_WORK_TREE",
    "GIT_INDEX_FILE", "GIT_OBJECT_DIRECTORY", "GIT_PREFIX", "GIT_REPLACE_REF_BASE",
    "GIT_SHALLOW_FILE", "GIT_WORK_TREE",
}


class GateError(Exception):
    """The profile or gate could not be validated."""


def read_regular(path: Path, limit: int) -> bytes:
    # Nonblocking open also avoids waiting on a FIFO swapped in at open time.
    # The descriptor must name a regular file before any bytes are read.
    if not stat.S_ISREG(path.lstat().st_mode):
        raise GateError(f"expected a regular file at {str(path)!r}")
    flags = os.O_RDONLY | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_NOFOLLOW", 0)
    flags |= getattr(os, "O_BINARY", 0)
    with os.fdopen(os.open(path, flags), "rb") as stream:
        if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
            raise GateError(f"expected a regular file at {str(path)!r}")
        data = stream.read(limit + 1)
    if len(data) > limit:
        raise GateError(f"file exceeds {limit} bytes at {str(path)!r}")
    return data


def integration_profile(root: Path, legacy_dir: str) -> str:
    candidates = (root / ".agents" / "team.toml", root / legacy_dir / "team.toml")
    for path in dict.fromkeys(candidates):
        resolved = path.resolve()
        if root not in resolved.parents:
            raise GateError("team.toml resolves outside the trusted checkout")
        try:
            path.lstat()
        except FileNotFoundError:
            continue
        try:
            text = read_regular(resolved, CONFIG_LIMIT).decode("utf-8")
        except UnicodeError:
            raise GateError("team.toml is malformed") from None
        try:
            import tomllib
        except ImportError:
            if PROFILE_KEY.search(text):
                raise GateError("an explicit integration profile requires Python 3.11 or later") from None
            return "pr"
        try:
            config = tomllib.loads(text)
        except ValueError:
            raise GateError("team.toml is malformed") from None
        profile = config.get("integration", "pr")
        if profile not in ("pr", "ff"):
            raise GateError('top-level integration must be "pr" or "ff"')
        return profile
    return "pr"


def git(checkout: Path, *args: str) -> str:
    # In a partial clone even a read may trigger a lazy fetch. Deny Git
    # transports as well, including on versions without GIT_NO_LAZY_FETCH.
    env = {
        **{key: value for key, value in os.environ.items() if key not in GIT_REDIRECTS},
        "GIT_GRAFT_FILE": os.devnull,
        "GIT_ALLOW_PROTOCOL": "",
        "GIT_NO_LAZY_FETCH": "1",
        "GIT_NO_REPLACE_OBJECTS": "1",
        "GIT_OPTIONAL_LOCKS": "0",
    }
    result = subprocess.run(
        ["git", "-C", str(checkout), *args],
        capture_output=True,
        env=env,
        timeout=10,
    )
    if result.returncode != 0:
        raise GateError(f"git {args[0]} failed in {str(checkout)!r} (exit {result.returncode})")
    output = result.stdout
    return os.fsdecode(output[:-1] if output.endswith(b"\n") else output)


def head(checkout: Path) -> str:
    commit = git(checkout, "rev-parse", "--verify", "HEAD^{commit}")
    if not OID.fullmatch(commit):
        raise GateError("Git returned an invalid commit ID")
    return commit


def checked_target_branch(checkout: Path) -> str:
    try:
        branch = git(checkout, "symbolic-ref", "--quiet", "HEAD")
    except GateError as exc:
        raise GateError("the target checkout must be on a named branch") from exc
    if not branch.startswith("refs/heads/"):
        raise GateError("the target checkout must be on a named branch")
    # Do not invoke a configured filesystem-monitor command during the status
    # check. Untracked or ignored owner-managed local settings are allowed.
    if git(checkout, "-c", "core.fsmonitor=false", "status",
           "--porcelain", "--untracked-files=no", "--ignore-submodules=none"):
        raise GateError("the target checkout has tracked changes")
    return branch


def check_record(role: str, path: Path, reviewer: str, commit: str) -> None:
    record = read_regular(path, EVIDENCE_LIMIT)
    # Three complete ASCII lines or the same without the final LF. An exact
    # match rejects a second role/record, continuations and control bytes.
    expected = f"Reviewed: @{role}=PASS\nReviewed-SHA: {commit}\nReviewer: {reviewer}".encode("ascii")
    if record not in (expected, expected + b"\n"):
        raise GateError(f"@{role} evidence must match the role, PASS, candidate SHA and expected reviewer")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--legacy-dir", choices=LEGACY_DIRS, default=".claude")
    parser.add_argument("--profile", action="store_true", help="print the selected profile")
    parser.add_argument("--root", type=Path,
                        help="explicit project root for --profile (as supplied by a hook)")
    parser.add_argument("--candidate", type=Path, help="candidate worktree, separate from the target")
    parser.add_argument("--expect-target", help="full target commit ID from the review handoff")
    for role in ("sec", "rev"):
        parser.add_argument(f"--{role}-evidence", type=Path)
        parser.add_argument(f"--expect-{role}")
    args = parser.parse_args()
    if args.root is not None and not args.profile:
        parser.error("--root is available only with --profile")

    try:
        target = args.root
        if target is None:
            target = Path(git(Path.cwd(), "rev-parse", "--show-toplevel"))
        target = target.resolve(strict=True)
        profile = integration_profile(target, args.legacy_dir)
        if args.profile:
            print(profile)
            return 0
        if profile != "ff":
            raise GateError('the trusted target checkout must opt in with integration = "ff"')
        if None in (args.candidate, args.expect_target, args.sec_evidence, args.rev_evidence,
                    args.expect_sec, args.expect_rev):
            parser.error("gate requires --candidate, --expect-target, both evidence files and both expected reviewer IDs")

        if any(not REVIEWER.fullmatch(r) for r in (args.expect_sec, args.expect_rev)):
            raise GateError("expected reviewer IDs must use ASCII harness/dispatch-id")
        if args.expect_sec.split("/")[1].lower() == args.expect_rev.split("/")[1].lower():
            raise GateError("the security and correctness reviews require distinct dispatch IDs")

        candidate = args.candidate.resolve(strict=True)
        candidate_root = Path(git(candidate, "rev-parse", "--show-toplevel")).resolve(strict=True)
        if candidate_root == target:
            raise GateError("run from the trusted target with a separate candidate worktree")
        common_dir = ("rev-parse", "--path-format=absolute", "--git-common-dir")
        if Path(git(target, *common_dir)).resolve() != Path(git(candidate, *common_dir)).resolve():
            raise GateError("the candidate and target must be worktrees of the same repository")

        target_branch = checked_target_branch(target)
        target_commit = head(target)
        if target_commit != args.expect_target:
            raise GateError("target HEAD does not match the full target SHA in the review handoff")
        commit = head(candidate)
        git(target, "merge-base", "--is-ancestor", target_commit, commit)
        check_record("sec", args.sec_evidence, args.expect_sec, commit)
        check_record("rev", args.rev_evidence, args.expect_rev, commit)
        if (checked_target_branch(target) != target_branch
                or head(candidate) != commit or head(target) != target_commit):
            raise GateError("the candidate or target moved during verification")
        if integration_profile(target, args.legacy_dir) != profile:
            raise GateError("the target integration profile changed during verification")
        print(commit)
        return 0
    except (GateError, OSError, RuntimeError, subprocess.SubprocessError) as exc:
        print(f"[mARC] integration blocked: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
