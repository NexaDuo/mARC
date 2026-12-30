#!/usr/bin/env python3
"""Inject a capped, project-local team.toml into the SessionStart context."""
from __future__ import annotations

import argparse
import os
from pathlib import Path
import shutil
import stat
import subprocess
import sys

LIMIT = 8000
HEADER = b"=== mARC :: per-repo team.toml (channel topic) ===\n"
FOOTER = b"\n=== end team.toml ===\n"
UNTRACKED = "symlink target must be a tracked, non-ignored project file outside Git metadata"


class Refusal(Exception):
    pass


def tracked_destination(root: Path, target: Path) -> None:
    relative = target.relative_to(root).as_posix()
    if any(part.casefold() == ".git" for part in target.relative_to(root).parts):
        raise Refusal(UNTRACKED)
    git = shutil.which("git")
    if not git:
        raise Refusal("verifying a symlink target requires Git")
    git = Path(git).resolve()
    if not git.is_absolute() or root in git.parents:
        raise Refusal("verifying a symlink target requires Git outside the project")
    env = {key: value for key, value in os.environ.items() if not key.upper().startswith("GIT_")}
    env.update(GIT_NO_REPLACE_OBJECTS="1", GIT_ALLOW_PROTOCOL="", GIT_NO_LAZY_FETCH="1")

    def run(*args, literal=False):
        pathspec = ["--literal-pathspecs"] if literal else []
        return subprocess.run(
            [str(git), "-c", "core.fsmonitor=false", "-c", "core.untrackedCache=false",
             "-C", str(root), *pathspec, *args], env=env,
            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=3,
        )

    try:
        top = run("rev-parse", "--show-toplevel")
        if top.returncode:
            raise Refusal("Git could not verify the project root")
        if Path(os.fsdecode(top.stdout.removesuffix(b"\n"))).resolve() != root:
            raise Refusal("a linked config requires the project directory to be the Git top level")
        tree = run("ls-tree", "-z", "HEAD", "--", relative, literal=True)
        index = run("ls-files", "--stage", "-z", "--error-unmatch", "--", relative, literal=True)
        if tree.returncode or index.returncode:
            raise Refusal(UNTRACKED)
        tree_meta, _, tree_name = tree.stdout.removesuffix(b"\0").partition(b"\t")
        index_meta, _, index_name = index.stdout.removesuffix(b"\0").partition(b"\t")
        name = os.fsencode(relative)
        if (tree_name != name or index_name != name
                or tree_meta.split()[:2] not in ([b"100644", b"blob"], [b"100755", b"blob"])
                or index_meta.split()[:1] not in ([b"100644"], [b"100755"])
                or index_meta.split()[-1:] != [b"0"]
                or run("check-ignore", "--no-index", "-q", "--", "./" + relative).returncode != 1):
            raise Refusal(UNTRACKED)
    except (OSError, subprocess.SubprocessError) as error:
        raise Refusal("Git could not verify the project root") from error


def config_bytes(root: Path, path: Path) -> bytes:
    try:
        resolved = path.resolve()
    except (OSError, RuntimeError) as error:
        raise Refusal("could not resolve symlink") from error
    if root not in resolved.parents:
        raise Refusal("target is outside the project")
    try:
        expected = resolved.lstat()
    except FileNotFoundError as error:
        raise Refusal("target does not exist") from error
    if stat.S_ISLNK(expected.st_mode):
        raise Refusal("could not resolve symlink")
    if not stat.S_ISREG(expected.st_mode):
        raise Refusal("target is not a regular file")
    if resolved != path:
        tracked_destination(root, resolved)
    flags = (os.O_RDONLY | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_NOFOLLOW", 0)
             | getattr(os, "O_BINARY", 0))
    with os.fdopen(os.open(resolved, flags), "rb") as stream:
        actual = os.fstat(stream.fileno())
        if (not stat.S_ISREG(actual.st_mode) or actual.st_nlink != 1
                or not os.path.samestat(expected, actual) or resolved.resolve() != resolved):
            raise Refusal("target changed before it could be read or has another link")
        return stream.read(LIMIT + 1)


def emit(text: str) -> None:
    sys.stdout.buffer.write((text + "\n").encode("utf-8"))


def dump(project: Path, agents_dir: str, config_dir: str) -> None:
    root = project.resolve(strict=True)
    primary = Path(agents_dir) / "team.toml"
    fallback = Path(config_dir) / "team.toml"
    legacy = Path(config_dir) / "team.config"
    for rel in dict.fromkeys((primary, fallback)):
        path = root / rel
        if not path.is_symlink() and not path.is_file():
            continue
        name = rel.as_posix()
        try:
            data = config_bytes(root, path)
        except Refusal as error:
            emit(f"[mARC] refusing to dump {name}: {error}")
            return
        except (OSError, RuntimeError):
            sys.stdout.buffer.write(HEADER + f"[mARC] {name} exists but is not readable\n".encode() + FOOTER)
            return
        marker = b""
        if len(data) > LIMIT:
            prefix = data[:LIMIT]
            data = prefix[:prefix.rfind(b"\n") + 1]
            marker = f"[mARC] team.toml truncated at 8000 bytes; read the full file at {name}\n".encode()
        sys.stdout.buffer.write(HEADER + data + marker + FOOTER)
        sys.stdout.buffer.flush()
        if rel != primary:
            emit(f"[mARC] DEPRECATED path: {name} — re-run /marc:init to migrate to "
                  f"{primary.as_posix()} (it will offer to remove the old file).")
        return
    if (root / legacy).is_file():
        emit(f"[mARC] DEPRECATED: {legacy.as_posix()} found but mARC now reads "
              f"{primary.as_posix()} (or {fallback.as_posix()} as a fallback) — re-run /marc:init "
              "or convert by hand from docs/team.toml.example.")
    else:
        emit(f"[mARC] no {primary.as_posix()} (or {fallback.as_posix()}) in this repo — "
              "@techlead will fall back to runtime discovery (gh repo view / gh project list). "
              "Add one from docs/team.toml.example to pin repo/project facts.")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("project_env")
    parser.add_argument("agents_dir")
    parser.add_argument("config_dir")
    args = parser.parse_args()
    try:
        dump(Path(os.environ.get(args.project_env) or os.getcwd()), args.agents_dir, args.config_dir)
    except (OSError, RuntimeError):
        emit("[mARC] refusing to dump team.toml: could not resolve the configuration directory")
    return 0


if __name__ == "__main__":
    sys.exit(main())
