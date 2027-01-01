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
SMALL_FILES = 5
SMALL_LINES = 60

# Conservative, stack-agnostic floors. Reviewers may always expand to full.
# Identifier fragments intentionally match without word boundaries. (origin: #602 · 2027-01-01)
ACCESS_WORDS = (
    r"secret|password|passwd|pwd|credential|token|(?:api|access|private)[_ -]?key|"
    r"auth(?!or(?:s|ed|ing)?(?:\b|_))|bearer|cookie|session|permission|permit|role|admin|privilege|login|"
    r"owner[_ -]?check|(?:allow|deny)[_ -]?list|csrf|cors|encrypt|decrypt|"
    r"signature|hmac|certificate|tls|ssl"
)
SENSITIVE_PATH = re.compile(
    rf"(?i)(?:{ACCESS_WORDS})|(?:^|/)\.[^/]+|"
    r"(?:^|/)(?:codeowners|[^/]*compose[^/]*\.y[^/]*ml|"
    r"[^/]*(?:(?<!navi)gate|marker_detection|hook|guard|dispatch|trust|claim|release)[^/]*)$|pipeline|"
    r"\.(?:pem|key|crt|p12|conf)$|"
    r"(?:^|/)(?:\.github|\.gitlab|\.circleci|\.buildkite|\.agents|\.claude|"
    r"\.codex|\.vscode|ci|automation|skills?|agents?|hooks?|migrations?|"
    r"terraform|ansible|containers?|helm|k8s|kubernetes)(?:/|$)|"
    r"(?:session|secret|credential|token|crypto|permission|security)|"
    r"(?:^|/)(?:agents\.md|claude\.md|team\.toml|\.gitattributes|\.gitmodules|"
    r"action\.ya?ml|dockerfile[^/]*|compose[^/]*|makefile|jenkinsfile|install[^/]*|"
    r"\.travis\.yml|\.gitlab-ci\.yml|(?:azure|bitbucket)-pipelines\.ya?ml|"
    r"[^/]*(?:mcp|plugin|settings)[^/]*|"
    r"(?:merge_gate|ff_gate|review_checks|release_gate)(?:\.[^/]*)?|"
    r"package(?:-lock)?\.json|npm-shrinkwrap\.json|yarn\.lock|pnpm-lock\.yaml|"
    r"bun\.lockb?|deno\.(?:jsonc?|lock)|requirements[^/]*|pyproject\.toml|"
    r"setup\.(?:py|cfg)|pipfile(?:\.lock)?|poetry\.lock|uv\.lock|"
    r"cargo\.(?:toml|lock)|go\.(?:mod|sum)|gemfile(?:\.lock)?|"
    r"composer\.(?:json|lock)|pom\.xml|build\.gradle[^/]*|"
    r"package\.swift|package\.resolved|podfile(?:\.lock)?|packages\.lock\.json|"
    r"[^/]+\.(?:csproj|fsproj|vbproj|lock))$|"
    r"\.(?:sh|bash|zsh|fish|ps1|bat|cmd|nsi|iss|sql|tf|tfvars|hcl)$"
)
SENSITIVE_CONTENT = re.compile(
    rf"(?i)(?:{ACCESS_WORDS})|privileged|hostPath|hostNetwork|cap_add|docker\.sock|"
    r"\bnetwork_mode\s*:\s*['\"]?host\b|\bnew\s+Function\b|"
    r"\b(?:innerHTML|dangerouslySetInnerHTML|sudo|chmod)\b|"
    r"\b(?:subprocess\w*|popen\w*|system\w*|spawn\w*|exec\w*|eval|pickle|unpickle|"
    r"deserialize\w*|marshal|unsafe_load|child_process|posix_spawn|fork|"
    r"curl|wget|fetch|requests|urllib|httpx|aiohttp|axios|https?|socket|"
    r"HttpClient|WebClient|password|passwd|secret\w*|credential\w*|token\w*|"
    r"authorization|bearer|(?:api|private|access)[_-]?key)\b|"
    r"\b(?:yaml|json)\.(?:load\w*|parse)\b|"
    r"(?:verify|verification|validate|ssl_verify|check_hostname)\s*[:=]\s*(?:false|0|off|no)\b|"
    r"(?:skip|disable)[_-]?(?:verify|verification|validation)\s*[:=]\s*true|"
    r"--(?:no-verify|insecure|dangerously-)|\b(?:shell\s*=\s*true|rejectUnauthorized\s*:\s*false)|"
    r"^#!.*\b(?:sh|bash|zsh|fish|pwsh)\b|\b(?:CERT_NONE|_create_unverified_context)\b"
)


def git(*args: str) -> subprocess.CompletedProcess:
    # No implicit fetch in a partial clone, and no replace objects.
    result = subprocess.run(
        ["git", "--no-pager", "--no-optional-locks", "--no-replace-objects", *args],
        env=dict(os.environ, GIT_NO_LAZY_FETCH="1", GIT_GRAFT_FILE=os.devnull), capture_output=True,
        timeout=15, check=False,
    )
    # Preserve CR bytes in NUL-delimited paths and changed line sequences.
    result.stdout = result.stdout.decode("utf-8")
    result.stderr = result.stderr.decode("utf-8")
    return result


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


def checked_git(*args: str) -> str:
    # Path arguments always refer to the repository root. (origin: #602 · 2027-01-01)
    top = git("rev-parse", "--path-format=absolute", "--show-toplevel")
    if top.returncode:
        raise ValueError("git inspection failed")
    result = git("-C", top.stdout.removesuffix("\n"), *args)
    if result.returncode:
        raise ValueError("git inspection failed")
    return result.stdout


def hot_pattern(value: str) -> re.Pattern:
    """Reject invalid component globs. (origin: #602 · 2027-01-01)"""
    if (any(not (c.isalnum() or c in "_./*?-@ []") for c in value)
            or ".." in value):
        raise ValueError("base review config has invalid hot_surfaces")
    anchored = "/" in value
    components = value.strip("/").split("/") if value.strip("/") else []
    if any(not p or ("**" in p and p != "**") for p in components):
        raise ValueError("base review config has invalid hot_surfaces")
    components = [p for p in components if p != "."]
    if not components:
        return re.compile(r"^.*$", re.DOTALL)
    if len(components) > 1 and components[-1] == "*":
        components.pop()
    # The descendant suffix below also covers zero trailing components.
    while len(components) > 1 and components[-1] == "**":
        components.pop()
    expression = "" if anchored else r"(?:[^/]+/)*"
    for index, component in enumerate(components):
        last = index == len(components) - 1
        if component == "**":
            expression += r"(?:[^/]+(?:/[^/]+)*)?" if last else r"(?:[^/]+/)*"
        else:
            expression += re.escape(component).replace(r"\*", "[^/]*").replace(r"\?", "[^/]")
            if not last:
                expression += "/"
    return re.compile("^" + expression + r"(?:/.*)?$", re.IGNORECASE | re.DOTALL)


def hot_surfaces(base_sha: str) -> list[re.Pattern]:
    """Read only the first existing base-commit config, never workspace TOML."""
    for path in (".agents/team.toml", ".claude/team.toml"):
        tree = checked_git("--literal-pathspecs", "ls-tree", "-z", "--full-tree",
                           base_sha, "--", path)
        if not tree:
            continue
        if not re.fullmatch(r"100(?:644|755) blob [0-9a-f]+\t" + re.escape(path) + r"\0", tree):
            raise ValueError("base review config is not a regular blob")
        import tomllib
        config = tomllib.loads(checked_git("show", f"{base_sha}:{path}"))
        review = config.get("review", {})
        if not isinstance(review, dict):
            raise ValueError("base review config has invalid review table")
        entries = review.get("hot_surfaces", [])
        if not isinstance(entries, list) or any(not isinstance(p, str) for p in entries):
            raise ValueError("base review config has invalid hot_surfaces")
        return [hot_pattern(p) for p in entries]
    return []


def nul_records(output: str) -> list[str]:
    if output and not output.endswith("\0"):
        raise ValueError("unreadable NUL-delimited git output")
    return output[:-1].split("\0") if output else []


def range_metrics(start: str, head: str, hot: list[re.Pattern]) -> dict:
    """Collapse small mirror groups; inspect every path, blob and diff side."""
    if checked_git("rev-list", "--merges", f"{start}..{head}").strip():
        raise ValueError("merge commit in review range")
    flags = ("--literal-pathspecs", "diff", "--no-ext-diff", "--no-textconv",
             "--no-relative", "--ignore-submodules=none", "--submodule=short",
             "--no-color", "--no-renames", "-z")
    span = f"{start}..{head}"
    raw = nul_records(checked_git(*flags, "--raw", "--no-abbrev", span, "--"))
    stats = nul_records(checked_git(*flags, "--numstat", span, "--"))
    if len(raw) != 2 * len(stats):
        raise ValueError("unreadable diff inventory")
    if not raw and start != head:
        raise ValueError("empty range with different SHAs")
    signatures = {}
    sensitive = False
    for index, stat_line in enumerate(stats):
        added, removed, path = stat_line.split("\t", 2)
        header, raw_path = raw[2 * index:2 * index + 2]
        match = re.fullmatch(r":([0-7]{6}) ([0-7]{6}) ([0-9a-f]+) ([0-9a-f]+) [AMDT]", header)
        if not match or path != raw_path or not path:
            raise ValueError("unreadable diff entry")
        if not added.isdecimal() or not removed.isdecimal():
            raise ValueError("binary or unreadable diff")
        old_mode, new_mode, old_oid, new_oid = match.groups()
        # Attributes cannot make a NUL-containing blob safe to route as text. (origin: #602 · 2027-01-01)
        for mode, oid in ((old_mode, old_oid), (new_mode, new_oid)):
            if mode not in {"000000", "160000"} and "\0" in checked_git("cat-file", "blob", oid):
                raise ValueError("binary or unreadable diff")
        modes = {old_mode, new_mode} - {"000000"}
        if (modes - {"100644", "100755"} or len(modes) > 1
                or (old_mode == "000000" and new_mode == "100755")):
            sensitive = True
        lower = path.lower()
        sensitive |= bool(SENSITIVE_PATH.search(lower)) or any(p.fullmatch(path) for p in hot)
        patch_text = checked_git(*flags, "--unified=0", "--inter-hunk-context=0",
                                 span, "--", path)
        additions, removals = [], []
        in_hunk = False
        for line in patch_text.split("\n"):
            if line.startswith("@@ "):
                in_hunk = True
            elif in_hunk and line.startswith(("+", "-")):
                if "\0" in line:
                    raise ValueError("binary or unreadable diff")
                (additions if line[0] == "+" else removals).append(line[1:])
                content = line[1:]
                # Only a standalone Markdown link exempts its HTTPS scheme.
                if (Path(path).suffix.lower() in {".md", ".markdown"}
                        and re.fullmatch(r"\s*https://[^\s`<>\"']+\s*", content)):
                    content = content.replace("https://", "", 1)
                sensitive |= bool(SENSITIVE_CONTENT.search(content))
        if (len(additions), len(removals)) != (int(added), int(removed)):
            raise ValueError("unreadable diff lines")
        signature = (path.rsplit("/", 1)[-1], tuple(additions), tuple(removals))
        signatures[signature] = signatures.get(signature, 0) + 1
    # Only matching basenames in groups of at most six can be mirrors. (origin: #602 · 2027-01-01)
    files = sum(1 if n <= 6 else n for n in signatures.values())
    lines = sum((len(a) + len(r)) * (1 if n <= 6 else n)
                for (_, a, r), n in signatures.items())
    return {"files": files, "lines": lines, "sensitive": sensitive,
            "small": files <= SMALL_FILES and lines <= SMALL_LINES}


def route_check(base_ref: str, base_sha: str, head_sha: str, **reviews) -> dict:
    """Routing is a floor, never permission to reuse an older verdict."""
    result = {"status": "computed", "head_sha": head_sha, "small": False,
              "sensitive": True, "counts": {"files": 0, "lines": 0}}
    for kind in ("sec", "rev"):
        result[kind] = {"route": "full", "reasons": [], "delta_from": reviews[f"{kind}_last"],
                        "small": False, "sensitive": True, "counts": {"files": 0, "lines": 0}}
    try:
        if commit_sha("HEAD") != head_sha:
            raise ValueError("checkout HEAD differs from head-sha")
        if commit_sha(base_ref) != base_sha:
            raise ValueError("base-ref differs from base-sha")
        hot = hot_surfaces(base_sha)
        metrics = []
        for kind in ("sec", "rev"):
            full, last = reviews[f"{kind}_full"], reviews[f"{kind}_last"]
            for earlier, later in ((full, head_sha), (last, head_sha), (full, last)):
                ancestry = git("merge-base", "--is-ancestor", earlier, later)
                if ancestry.returncode == 1:
                    raise ValueError("review SHAs are not in ancestor order")
                if ancestry.returncode:
                    raise ValueError("git inspection failed")
            metrics.append(range_metrics(full, head_sha, hot))
        small = all(m["small"] for m in metrics)
        sensitive = any(m["sensitive"] for m in metrics)
        result.update(small=small, sensitive=sensitive,
                      counts={key: max(m[key] for m in metrics) for key in ("files", "lines")})
        for kind, metric in zip(("sec", "rev"), metrics):
            result[kind].update(small=metric["small"], sensitive=metric["sensitive"],
                                counts={key: metric[key] for key in ("files", "lines")})
            reasons = result[kind]["reasons"]
            if not metric["small"]:
                reasons.append("cumulative change since last full review exceeds small limits")
            elif kind == "sec" and metric["sensitive"]:
                reasons.append("sensitive cumulative change")
            elif reviews[f"{kind}_verdict"] == "BLOCK":
                reasons.append("reviewer's last verdict was BLOCK")
            else:
                result[kind]["route"] = "delta"
                reasons.append("small cumulative change; reviewer may always expand to full")
    except Exception as exc:
        result["status"] = "fail_closed"
        # Fixed diagnostics avoid emitting repository-controlled exception text.
        reason = str(exc) if type(exc) is ValueError and str(exc) in {
            "checkout HEAD differs from head-sha", "base-ref differs from base-sha",
            "merge commit in review range", "empty range with different SHAs",
            "binary or unreadable diff", "base review config is not a regular blob",
            "review SHAs are not in ancestor order",
            "base review config has invalid review table", "base review config has invalid hot_surfaces",
        } else "could not verify routing inputs or inspect review range"
        for kind in ("sec", "rev"):
            result[kind].update(route="full", reasons=[reason])
    return result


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
    route = sub.add_parser("route", help="choose full or delta review; reviewers may expand to full")
    route.add_argument("--base-ref", required=True)
    def sha_arg(value):
        if not SHA.fullmatch(value):
            raise argparse.ArgumentTypeError("expected a complete commit SHA")
        return value
    for name in ("base-sha", "head-sha", "sec-full", "sec-last", "rev-full", "rev-last"):
        route.add_argument("--" + name, required=True, type=sha_arg)
    for kind in ("sec", "rev"):
        route.add_argument(f"--{kind}-verdict", required=True, choices=("PASS", "ADVISE", "BLOCK"))
    lines = sub.add_parser("lines", help="measure logical lines without displaying contents")
    lines.add_argument("file", type=Path)
    lines.add_argument("--json-out", type=Path, help="operator-only scratch copy; must not exist")
    args = parser.parse_args(argv)
    if args.command == "route":
        print(json.dumps(route_check(**{k: v for k, v in vars(args).items() if k != "command"})))
        return 0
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
