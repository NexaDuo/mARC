#!/usr/bin/env python3
"""team-toml-dump byte cap self-test (origin: #510).

Stdlib only; run directly:  python3 scripts/test_team_toml_dump_cap.py

The SessionStart hook used to `cat` the consumer's team.toml unbounded; Claude
Code spills hook output over 10,000 characters to a file, and the dump re-enters
context on every startup/resume/clear/compact. The hook now prints at most 8000
bytes, cut at a LINE boundary, then a `[mARC] team.toml truncated at 8000 bytes`
pointer. A file within the budget prints byte for byte as before. A single line
longer than the budget is dropped entirely (only the pointer is emitted).

Runs the real generated command of every harness (Claude Code, Codex, Copilot
hooks.json; Antigravity hooks/agy/team-toml-dump.sh) against scratch workspaces.
Deterministic, offline, zero token cost.
"""
from __future__ import annotations

import atexit
import json
import os
import shutil
import signal
import subprocess
import time
import sys
import tempfile
from pathlib import Path

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
H = os.path.join(REPO, "harnesses")
BUDGET = 8000
HEAD = "=== mARC :: per-repo team.toml (channel topic) ===\n"
FOOT = "\n=== end team.toml ===\n"
failures = []


def check(ok, msg):
    if not ok:
        failures.append(msg)
        print(f"FAIL: {msg}")


def cc_like(name, key):
    d = json.load(open(os.path.join(H, name, "marc/hooks/hooks.json"), encoding="utf-8"))
    if key == "bash":
        for e in d["hooks"]["sessionStart"]:
            if "team.toml" in e["bash"]:
                return e["bash"]
    for g in d["hooks"]["SessionStart"]:
        for e in g["hooks"]:
            if "per-repo team.toml" in e["command"]:
                return e["command"]
    raise SystemExit(f"{name}: no team-toml-dump command")


def variants():
    out = []
    for name, env, key, cfgdir in (
        ("claude-code", "CLAUDE_PROJECT_DIR", "command", ".claude"),
        ("codex", "CODEX_PROJECT_DIR", "command", ".codex"),
        ("copilot", "COPILOT_PROJECT_DIR", "bash", ".github/copilot"),
    ):
        cmd = cc_like(name, key)
        out.append((name, env, cfgdir, ["bash", "-c", cmd]))
    agy = os.path.join(H, "antigravity/marc/hooks/agy/team-toml-dump.sh")
    out.append(("antigravity", "AGY_PROJECT_DIR", ".agents", ["bash", agy]))
    return out


def utf8_locale():
    """A UTF-8 locale installed here, or None. Forcing it makes awk count
    characters unless the hook pins LC_ALL=C, so dropping the pin is caught."""
    try:
        have = subprocess.run(["locale", "-a"], capture_output=True, text=True, timeout=10).stdout.split()
    except (OSError, subprocess.SubprocessError):
        return None
    for want in ("C.UTF-8", "C.utf8", "en_US.UTF-8", "en_US.utf8"):
        if want in have:
            return want
    return None


UTF8 = utf8_locale()
if UTF8 is None:
    print("note: no UTF-8 locale installed; locale-pin check skipped")


def make_gawk_shim():
    """gawk counts characters under a UTF-8 locale, mawk/busybox count bytes, so
    the LC_ALL=C pin is only observable under gawk. When gawk is installed, put
    an `awk` that execs it first on PATH so dropping the pin is caught whatever
    the system default awk is."""
    gawk = shutil.which("gawk")
    if not gawk:
        print("note: gawk not installed; LC_ALL=C pin mutation only caught if the default awk is locale-aware")
        return None
    d = tempfile.mkdtemp(prefix="awkshim-")
    shim = os.path.join(d, "awk")
    with open(shim, "w", encoding="utf-8") as f:
        f.write(f'#!/bin/sh\nexec "{gawk}" "$@"\n')
    os.chmod(shim, 0o755)
    atexit.register(shutil.rmtree, d, True)
    return d


SHIM = make_gawk_shim()


CURRENT = [""]  # variant tag for failure messages (REV-11, #511)


def run(argv, env_name, ws, stdin=None, expect_ok=True, timeout=30, path=None, git_env=None):
    env = dict(os.environ)
    env.pop("LC_ALL", None)
    if path is not None:
        env["PATH"] = str(path)
    if SHIM:
        env["PATH"] = SHIM + os.pathsep + env.get("PATH", "")
    if UTF8:
        env["LC_ALL"] = UTF8
    for k in ("CLAUDE_PROJECT_DIR", "CODEX_PROJECT_DIR", "COPILOT_PROJECT_DIR", "AGY_PROJECT_DIR"):
        env.pop(k, None)
    env[env_name] = ws
    if git_env:
        env.update(git_env)
    # Own process group, killed as a whole on timeout: a regressed hook must not
    # leave an orphaned awk/cat reading a huge file (REV-12, #511).
    p = subprocess.Popen(argv, cwd=ws, env=env, stdin=subprocess.PIPE if stdin is not None else subprocess.DEVNULL,
                         stdout=subprocess.PIPE, stderr=subprocess.PIPE, start_new_session=True)
    try:
        out, err = p.communicate(input=stdin, timeout=timeout)
    except subprocess.TimeoutExpired:
        os.killpg(p.pid, signal.SIGKILL)
        p.communicate()
        raise
    p = subprocess.CompletedProcess(argv, p.returncode, out, err)
    check(p.returncode == 0, f"{CURRENT[0]} exit {p.returncode}")
    # REV-9 (#511): the hook must never leak stderr noise (e.g. "Broken pipe").
    check(p.stderr == b"", f"{CURRENT[0]} no stderr: {p.stderr[:200]!r}")
    return p.stdout


def body_of(out):
    """Strip header/footer; return (content bytes, pointer-or-None)."""
    h, f = HEAD.encode(), FOOT.encode()
    check(out.startswith(h) and out.endswith(f), "header/footer intact")
    mid = out[len(h):len(out) - len(f)]
    ptr = None
    marker = b"[mARC] team.toml truncated"
    i = mid.find(marker)
    if i >= 0:
        ptr, mid = mid[i:], mid[:i]
    return mid, ptr


def fixture_git(root, *args, stdin=None):
    env = dict(os.environ, GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1")
    return subprocess.run(["git", "-C", str(root), *args], env=env, input=stdin,
                          check=True, capture_output=True, timeout=10).stdout.strip()


def track(root, *paths):
    if not (root / ".git").exists():
        fixture_git(root, "init", "-q", "--template=")
    fixture_git(root, "--literal-pathspecs", "add", "-f", "--", *paths)
    fixture_git(root, "-c", "user.name=mARC fixture", "-c", "user.email=fixture@example.invalid",
                "commit", "-qm", "Fixture")


def check_link_containment(argv, env, cfgdir, tag):
    content = b'marc_fixture = "contained"\n'
    outside_content = b'marc_fixture = "outside"\n'
    for cfg in dict.fromkeys((".agents", cfgdir)):
        for link_parent in (False, True):
            with tempfile.TemporaryDirectory() as tmp:
                # Similar prefixes ensure a plain startswith check is insufficient.
                root = Path(tmp) / "repo with spaces\n"
                external = root.with_name(f"{root.name}-other")
                root.mkdir()
                external.mkdir()
                (external / "team.toml").write_bytes(outside_content)
                relative = Path(cfg) / "team.toml"
                link = root / (cfg if link_parent else relative)
                link.parent.mkdir(parents=True, exist_ok=True)
                link.symlink_to(external if link_parent else external / "team.toml",
                                target_is_directory=link_parent)
                out = run(argv, env, root)
                check(out.startswith(f"[mARC] refusing to dump {relative}:".encode())
                      and b"target is outside the project" in out
                      and outside_content not in out and HEAD.encode() not in out,
                      f"{tag} rejects external {'parent' if link_parent else 'file'} at {relative}")

                link.unlink()
                actual = root / "actual config"
                actual.mkdir()
                (actual / "team.toml").write_bytes(content)
                track(root, "actual config/team.toml")
                target = actual if link_parent else actual / "team.toml"
                link.symlink_to(os.path.relpath(target, link.parent), target_is_directory=link_parent)
                body, footer, trailing = run(argv, env, root).partition(FOOT.encode())
                check(body == HEAD.encode() + content and footer == FOOT.encode()
                      and (cfg == ".agents" or trailing.startswith(b"[mARC] DEPRECATED path:")),
                      f"{tag} accepts contained {'parent' if link_parent else 'file'} at {relative}")

        with tempfile.TemporaryDirectory() as ws:
            relative = Path(cfg) / "team.toml"
            path = Path(ws) / relative
            path.parent.mkdir(parents=True)
            path.symlink_to(path.name)  # Resolution failure must not print a dump.
            out = run(argv, env, ws)
            check(out.startswith(f"[mARC] refusing to dump {relative}:".encode())
                  and b"could not resolve symlink" in out and HEAD.encode() not in out,
                  f"{tag} fails closed on cyclic link at {relative}")


def check_project_aliases(argv, env, cfgdir, tag):
    content = b'marc_fixture = "contained"\n'
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp) / "workspace"
        alias = root.with_name("project link")
        cfg = root / ".agents/team.toml"
        cfg.parent.mkdir(parents=True)
        cfg.write_bytes(content)
        alias.symlink_to(root, target_is_directory=True)
        check(run(argv, env, alias) == HEAD.encode() + content + FOOT.encode(),
              f"{tag} accepts config when the project root is a symlink")

        if cfgdir == ".github/copilot":
            cfg.unlink()
            inside = root / "alternate config"
            outside = root.with_name("workspace-other")
            for parent in (inside, outside):
                fallback = parent / "copilot/team.toml"
                fallback.parent.mkdir(parents=True)
                fallback.write_bytes(content)

            track(root, "alternate config/copilot/team.toml")
            ancestor = root / ".github"
            ancestor.symlink_to(inside.name, target_is_directory=True)
            body, footer, trailing = run(argv, env, root).partition(FOOT.encode())
            check(body == HEAD.encode() + content and footer == FOOT.encode()
                  and trailing.startswith(b"[mARC] DEPRECATED path:"),
                  f"{tag} accepts nested fallback through an internal ancestor symlink")

            ancestor.unlink()
            ancestor.symlink_to(outside, target_is_directory=True)
            out = run(argv, env, root)
            check(out.startswith(b"[mARC] refusing to dump .github/copilot/team.toml:")
                  and HEAD.encode() not in out and b"DEPRECATED" not in out,
                  f"{tag} refuses nested fallback through an external ancestor symlink")


def check_portability(argv, env, cfgdir, tag):
    content = b'marc_fixture = "contained"\n'
    with tempfile.TemporaryDirectory() as tmp:
        ws = Path(tmp) / "workspace"
        ws.mkdir()
        bindir = Path(tmp) / "bin"
        bindir.mkdir()
        for tool in ("awk", "bash", "head", "sh"):
            (bindir / tool).symlink_to(shutil.which(tool))
        cfg = ws / ".agents/team.toml"
        cfg.parent.mkdir()
        cfg.write_bytes(content)
        check(run(argv, env, ws, path=bindir) == HEAD.encode() + content + FOOT.encode(),
              f"{tag} accepts ordinary config without realpath or Python 3")

        target = ws / "linked.toml"
        cfg.rename(target)
        cfg.symlink_to(os.path.relpath(target, cfg.parent))
        out = run(argv, env, ws, path=bindir)
        check(b"resolving symlinks requires realpath or Python 3" in out and HEAD.encode() not in out,
              f"{tag} refuses leaf symlink without a resolver")
        (bindir / "python3").symlink_to(sys.executable)
        track(ws, target.name)
        out = run(argv, env, ws, path=bindir)
        check(b"verifying a symlink target requires Git" in out and HEAD.encode() not in out,
              f"{tag} refuses tracked leaf symlink without Git")
        (bindir / "git").symlink_to(shutil.which("git"))
        check(run(argv, env, ws, path=bindir) == HEAD.encode() + content + FOOT.encode(),
              f"{tag} accepts internal leaf symlink using Python 3 fallback")
        cfg.unlink()
        outside = Path(tmp) / "outside.toml"
        outside.write_bytes(content)
        cfg.symlink_to(outside)
        out = run(argv, env, ws, path=bindir)
        check(b"target is outside the project" in out and HEAD.encode() not in out,
              f"{tag} rejects external leaf symlink using Python 3 fallback")

        prefix = b"[mARC] refusing to dump .agents/team.toml: "
        for target, message in (
            (cfg.parent / "missing.toml", b"target does not exist"),
            (outside.with_name("external-missing.toml"), b"target is outside the project"),
            (cfg, b"could not resolve symlink"),
        ):
            cfg.unlink()
            cfg.symlink_to(target)
            for resolver_path in (bindir, None):
                out = run(argv, env, ws, path=resolver_path)
                check(out == prefix + message + b"\n",
                      f"{tag} rejects {target.name} with a consistent diagnostic (PATH={resolver_path})")

        if cfgdir != ".agents":
            fallback = ws / cfgdir / "team.toml"
            fallback.parent.mkdir(parents=True)
            fallback.write_bytes(content)
            cfg.unlink()
            for target in (outside, cfg.parent / "missing.toml", cfg):
                cfg.symlink_to(target)
                out = run(argv, env, ws)
                check(out.startswith(b"[mARC] refusing to dump .agents/team.toml:")
                      and HEAD.encode() not in out and b"DEPRECATED" not in out,
                      f"{tag} never reads a fallback after refusing primary target {target.name}")
                cfg.unlink()
            body, footer, trailing = run(argv, env, ws).partition(FOOT.encode())
            check(body == HEAD.encode() + content and footer == FOOT.encode()
                  and trailing.startswith(b"[mARC] DEPRECATED path:"),
                  f"{tag} reads ordinary fallback when primary is absent")


def check_git_destinations(argv, env, tag):
    content = b'marc_fixture = "synthetic destination"\n'
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp) / "project"
        root.mkdir()
        cfg = root / ".agents/team.toml"
        cfg.parent.mkdir()
        fixtures = ("plain.toml", "file1.toml", "file[1].toml", ".env", "staged.toml",
                    "index-link.toml", "unmerged.toml", "removed-index.toml")
        for name in fixtures:
            (root / name).write_bytes(content)
        (root / ".gitignore").write_text("/.env\n", encoding="utf-8")
        track(root, ".gitignore", "plain.toml", "file1.toml", ".env", "index-link.toml",
              "unmerged.toml", "removed-index.toml")
        fixture_git(root, "add", "--", "staged.toml")
        fixture_git(root, "rm", "--cached", "--", "removed-index.toml")
        blob = fixture_git(root, "rev-parse", "HEAD:plain.toml").decode("ascii")
        fixture_git(root, "update-index", "--cacheinfo", f"120000,{blob},index-link.toml")
        fixture_git(root, "update-index", "--index-info", stdin=(
            f"0 {'0' * len(blob)}\tunmerged.toml\n"
            f"100644 {blob} 1\tunmerged.toml\n"
            f"100644 {blob} 2\tunmerged.toml\n"
        ).encode("ascii"))
        (root / ".git/local-fixture").write_bytes(content)

        # One variable really is a committed ordinary config. Keep a genuine
        # positive case beside the policy rejections.
        cfg.symlink_to("../plain.toml")
        check(run(argv, env, root) == HEAD.encode() + content + FOOT.encode(),
              f"{tag} accepts a committed, indexed and non-ignored destination")
        cfg.unlink()

        for name in fixtures[2:] + (".git/local-fixture",):
            cfg.symlink_to(f"../{name}")
            out = run(argv, env, root)
            check(b"symlink target must be a tracked, non-ignored project file" in out
                  and HEAD.encode() not in out and content not in out,
                  f"{tag} refuses Git-ineligible destination {name}")
            cfg.unlink()

        # An inherited Git directory or alternate index must not certify a
        # file untracked by the project that owns the config.
        foreign = Path(tmp) / "foreign"
        foreign.mkdir()
        (foreign / "file[1].toml").write_bytes(content)
        track(foreign, "file[1].toml")
        cfg.symlink_to("../file[1].toml")
        out = run(argv, env, root, git_env={
            "GIT_DIR": str(foreign / ".git"), "GIT_WORK_TREE": str(root),
            "GIT_INDEX_FILE": str(foreign / ".git/index"),
        })
        check(b"symlink target must be a tracked, non-ignored project file" in out
              and HEAD.encode() not in out and content not in out,
              f"{tag} ignores inherited Git repository and index overrides")

        cfg.unlink()
        cfg.parent.rmdir()
        local_dir = root / "local-config"
        local_dir.mkdir()
        (local_dir / "team.toml").write_bytes(content)
        cfg.parent.symlink_to(local_dir.name, target_is_directory=True)
        out = run(argv, env, root)
        check(b"symlink target must be a tracked, non-ignored project file" in out
              and HEAD.encode() not in out and content not in out,
              f"{tag} applies the versioning policy to a symlinked config directory")


def check_git_boundary(argv, env, tag):
    content = b'marc_fixture = "project git boundary"\n'
    with tempfile.TemporaryDirectory() as tmp:
        parent = Path(tmp) / "parent"
        project = parent / "package"
        config = project / ".agents/team.toml"
        config.parent.mkdir(parents=True)
        target = project / "tracked.toml"
        target.write_bytes(content)
        config.symlink_to("../tracked.toml")
        out = run(argv, env, project)
        check(out == b"[mARC] refusing to dump .agents/team.toml: Git could not verify the project root\n",
              f"{tag} diagnoses a project without a Git root")
        track(parent, "package/tracked.toml")
        out = run(argv, env, project)
        check(out == b"[mARC] refusing to dump .agents/team.toml: "
                     b"a linked config requires the project directory to be the Git top level\n",
              f"{tag} refuses a linked config when only the parent directory is a Git root")
        config.unlink()
        config.write_bytes(content)
        check(run(argv, env, project) == HEAD.encode() + content + FOOT.encode(),
              f"{tag} accepts an ordinary config inside a parent repo")

        track(project, "tracked.toml")
        config.unlink()
        config.symlink_to("../tracked.toml")
        bindir = Path(tmp) / "bin"
        bindir.mkdir()
        log = Path(tmp) / "git-argv"
        for tool in ("awk", "bash", "head", "sh", "realpath"):
            source = shutil.which(tool)
            if source:
                (bindir / tool).symlink_to(source)
        (bindir / "python3").symlink_to(sys.executable)
        wrapper = bindir / "git"
        wrapper.write_text(
            '#!/bin/sh\n'
            '[ "$1" = -c ] && [ "$2" = core.fsmonitor=false ] && '
            '[ "$3" = -c ] && [ "$4" = core.untrackedCache=false ] || exit 9\n'
            'printf "%s\\n" "$*" >> "$MARC_FIXTURE_GIT_LOG"\n'
            'exec "$MARC_FIXTURE_REAL_GIT" "$@"\n',
            encoding="utf-8",
        )
        wrapper.chmod(0o755)
        out = run(argv, env, project, path=bindir, git_env={
            "MARC_FIXTURE_REAL_GIT": shutil.which("git"),
            "MARC_FIXTURE_GIT_LOG": str(log),
        })
        args = log.read_text(encoding="utf-8").splitlines() if log.exists() else []
        check(out == HEAD.encode() + content + FOOT.encode()
              and all(any(command in line for line in args) for command in
                      ("--local-env-vars", "--show-toplevel", "ls-tree", "ls-files", "check-ignore")),
              f"{tag} disables Git fsmonitor and untracked cache in all Git checks")


def main():
    for name, env, cfgdir, argv in variants():
        CURRENT[0] = f"[{name}]"
        # REV-10 (#511): behavioural bounded-read check. A 32 GiB sparse file is
        # instant to create; a hook that reads it whole (cat, < redirect, ...)
        # cannot finish within the timeout, a bounded read finishes at once.
        with tempfile.TemporaryDirectory() as ws:
            big_path = os.path.join(ws, ".agents/team.toml")
            os.makedirs(os.path.dirname(big_path))
            with open(big_path, "wb") as f:
                f.truncate(32 * 1024 ** 3)
            try:
                t0 = time.monotonic()
                big_out = run(argv, env, ws, timeout=10)
                took = time.monotonic() - t0
                check(big_out.startswith(HEAD.encode()) and len(big_out) < 9000,
                      f"[{name}] 32 GiB sparse file: bounded read and output")
                # REV-13 (#511): any extra full read (even to /dev/null) takes far longer.
                check(took < 5, f"[{name}] 32 GiB sparse file read in {took:.1f}s (expected < 5s)")
            except subprocess.TimeoutExpired:
                check(False, f"[{name}] 32 GiB sparse file: hook did not finish (unbounded read?)")
        # REV-8 (#511): the read itself is bounded, not just the output.
        src = argv[-1] if name != "antigravity" else open(argv[-1], encoding="utf-8").read()
        check('head -c 8001 "$1"' in src and "cat \"$1\"" not in src, f"[{name}] bounded read (head -c 8001)")
        def case(content, rel=".agents/team.toml"):
            with tempfile.TemporaryDirectory() as ws:
                path = os.path.join(ws, rel)
                os.makedirs(os.path.dirname(path), exist_ok=True)
                with open(path, "wb") as f:
                    f.write(content)
                return run(argv, env, ws)

        tag = f"[{name}]"
        check_link_containment(argv, env, cfgdir, tag)
        check_project_aliases(argv, env, cfgdir, tag)
        check_portability(argv, env, cfgdir, tag)
        check_git_destinations(argv, env, tag)
        check_git_boundary(argv, env, tag)
        if name in ("claude-code", "codex"):
            sh_argv = ["sh", "-c", argv[-1]]
            check_link_containment(sh_argv, env, cfgdir, f"{tag} POSIX shell")
            check_portability(sh_argv, env, cfgdir, f"{tag} POSIX shell")
            check_git_destinations(sh_argv, env, f"{tag} POSIX shell")
            check_git_boundary(sh_argv, env, f"{tag} POSIX shell")
        # small: byte for byte, no pointer (also a file with no trailing newline)
        for small in (b'a = 1\nb = "x"\n', b"a = 1\nlast = 2", b"x" * BUDGET, b"x" * (BUDGET - 1) + b"\n",
                      b"", b"\n", b"\n\n", b"a\n\nb"):
            out = case(small)
            check(out == HEAD.encode() + small + FOOT.encode(), f"{tag} small file unchanged ({len(small)}B)")
        # large multi-line
        lines = [f'key_{i:04d} = "{"v" * 40}"\n'.encode() for i in range(400)]
        big = b"".join(lines)
        check(len(big) > 10000, "fixture > 10000B")
        out = case(big)
        mid, ptr = body_of(out)
        check(ptr == f"[mARC] team.toml truncated at {BUDGET} bytes; read the full file at .agents/team.toml\n".encode(),
              f"{tag} pointer present and exact: {ptr!r}")
        check(0 < len(mid) <= BUDGET, f"{tag} content <= budget ({len(mid)})")
        check(mid.endswith(b"\n") and big.startswith(mid), f"{tag} cut at a line boundary, prefix of file")
        check(mid.count(b"\n") == len(mid.split(b"\n")) - 1 and
              len(mid) + len(lines[len(mid.splitlines())]) > BUDGET, f"{tag} cut is the greedy maximum")
        # multibyte UTF-8 near the boundary: no split sequence, valid UTF-8
        row = ("ключ = \"" + "é€😀" * 12 + "\"\n").encode()
        mb = row * (BUDGET // len(row) + 50)
        for pad in range(len(row)):  # slide so some run lands the budget mid-sequence
            out = case(b"#" * pad + b"\n" + mb)
            mid, ptr = body_of(out)
            try:
                mid.decode("utf-8")
            except UnicodeDecodeError:
                check(False, f"{tag} multibyte pad={pad}: invalid UTF-8 emitted")
                break
            check(ptr is not None and len(mid) <= BUDGET and mid.endswith(b"\n"),
                  f"{tag} multibyte pad={pad}: bounded, whole lines, pointer")
        # whole lines summing to exactly the budget, then more lines: the cut
        # keeps all of them (an off-by-one `>=` would drop the last whole line)
        pre = [b"k%03d = " % i + b"v" * 91 + b"\n" for i in range(79)]
        last = b"z" * (BUDGET - sum(map(len, pre)) - 1) + b"\n"
        exact = b"".join(pre) + last
        check(len(exact) == BUDGET, f"fixture exact prefix is {BUDGET}B (got {len(exact)})")
        out = case(exact + b"tail = 1\nmore = 2\n")
        mid, ptr = body_of(out)
        check(mid == exact and ptr is not None, f"{tag} 8000-byte whole-line prefix kept in full, pointer present")
        # unreadable (exists, mode 000): one clear line, no truncation pointer, exit 0
        if os.geteuid() != 0:
            with tempfile.TemporaryDirectory() as ws:
                path = os.path.join(ws, ".agents/team.toml")
                os.makedirs(os.path.dirname(path))
                with open(path, "wb") as f:
                    f.write(big)
                os.chmod(path, 0)
                out = run(argv, env, ws)
                mid, ptr = body_of(out)
                check(mid == b"[mARC] .agents/team.toml exists but is not readable\n" and ptr is None,
                      f"{tag} unreadable file: clear line, no truncation pointer: {mid!r}")
        # a single line longer than the budget: nothing of it, pointer only
        out = case(b'a = 1\n' + b"z" * (BUDGET + 500) + b"\n")
        mid, ptr = body_of(out)
        check(mid == b"a = 1\n" and ptr is not None, f"{tag} overlong line dropped, earlier lines kept")
        out = case(b"z" * (BUDGET + 500) + b"\n")
        mid, ptr = body_of(out)
        check(mid == b"" and ptr is not None, f"{tag} lone overlong line: only pointer")
        # 200 KB single line, no newline: only the pointer (read is capped at 8001B)
        out = case(b"z" * 200_000)
        mid, ptr = body_of(out)
        check(mid == b"" and ptr is not None and len(out) < 600, f"{tag} 200KB newline-less line: only pointer")
        # 8001 bytes (one over budget) truncates; 8000 stays byte-identical (above)
        for over in (b"x" * (BUDGET + 1), b"x" * BUDGET + b"\n"):
            out = case(over)
            mid, ptr = body_of(out)
            check(ptr is not None and mid == b"", f"{tag} {len(over)}B single line truncates")
        # deprecated fallback path is capped too, keeps the deprecation notice
        if name != "antigravity":
            out = case(big, rel=f"{cfgdir}/team.toml")
            head_foot, _, dep = out.partition(FOOT.encode())
            check(dep.startswith(b"[mARC] DEPRECATED path:"), f"{tag} fallback keeps deprecation notice")
            check(f"read the full file at {cfgdir}/team.toml\n".encode() in head_foot and len(head_foot) <= BUDGET + 400,
                  f"{tag} fallback capped with its own path in pointer")
        # no file: message unchanged and nothing dumped
        with tempfile.TemporaryDirectory() as ws:
            out = run(argv, env, ws)
            check(out.startswith(b"[mARC] no ") and b"team.toml" in out, f"{tag} no-file message")

    # end to end through the Antigravity dispatcher (cwd = plugin root, workspace in stdin JSON)
    agy_root = os.path.join(H, "antigravity/marc")
    with tempfile.TemporaryDirectory() as ws:
        os.makedirs(os.path.join(ws, ".agents"))
        with open(os.path.join(ws, ".agents/team.toml"), "wb") as f:
            f.write(big)
        env = dict(os.environ)
        for k in ("AGY_PROJECT_DIR", "AGY_PLUGIN_ROOT"):
            env.pop(k, None)
        if UTF8:
            env["LC_ALL"] = UTF8
        stdin = json.dumps({"workspacePaths": [ws]}).encode()
        p = subprocess.run(["bash", "hooks/agy-hook.sh", "team-toml-dump", "SessionStart"], cwd=agy_root,
                           env=env, input=stdin, capture_output=True, timeout=30)
        check(p.returncode == 0, f"agy dispatcher exit {p.returncode}")
        try:
            msg = json.loads(p.stdout)["injectSteps"][0]["systemMessage"]["systemMessage"]
        except (ValueError, KeyError, IndexError):
            msg = ""
            check(False, f"agy dispatcher emitted unexpected JSON: {p.stdout[:200]!r}")
        check(f"truncated at {BUDGET} bytes; read the full file at .agents/team.toml" in msg
              and len(msg.encode()) <= BUDGET + 600 and "key_0000" in msg and "key_0399" not in msg,
              "agy dispatcher: large team.toml capped end to end")

    if failures:
        print(f"{len(failures)} failure(s)")
        return 1
    print("team-toml-dump cap: OK (4 harness variants)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
