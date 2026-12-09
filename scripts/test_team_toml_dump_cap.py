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

import json
import os
import subprocess
import sys
import tempfile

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


def run(argv, env_name, ws):
    env = dict(os.environ)
    for k in ("CLAUDE_PROJECT_DIR", "CODEX_PROJECT_DIR", "COPILOT_PROJECT_DIR", "AGY_PROJECT_DIR"):
        env.pop(k, None)
    env[env_name] = ws
    p = subprocess.run(argv, cwd=ws, env=env, capture_output=True, timeout=30)
    check(p.returncode == 0, f"exit {p.returncode}")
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


def main():
    for name, env, cfgdir, argv in variants():
        def case(content, rel=".agents/team.toml"):
            with tempfile.TemporaryDirectory() as ws:
                path = os.path.join(ws, rel)
                os.makedirs(os.path.dirname(path), exist_ok=True)
                with open(path, "wb") as f:
                    f.write(content)
                return run(argv, env, ws)

        tag = f"[{name}]"
        # small: byte for byte, no pointer (also a file with no trailing newline)
        for small in (b'a = 1\nb = "x"\n', b"a = 1\nlast = 2", b"x" * BUDGET):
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
        # a single line longer than the budget: nothing of it, pointer only
        out = case(b'a = 1\n' + b"z" * (BUDGET + 500) + b"\n")
        mid, ptr = body_of(out)
        check(mid == b"a = 1\n" and ptr is not None, f"{tag} overlong line dropped, earlier lines kept")
        out = case(b"z" * (BUDGET + 500) + b"\n")
        mid, ptr = body_of(out)
        check(mid == b"" and ptr is not None, f"{tag} lone overlong line: only pointer")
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

    if failures:
        print(f"{len(failures)} failure(s)")
        return 1
    print("team-toml-dump cap: OK (4 harness variants)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
