#!/usr/bin/env python3
"""Cross-harness hooks-parity self-test (origin: #173, #170, #197, #220, #221).

Stdlib only (no pytest); run directly: python3 test_hooks_parity.py

`hooks.json` used to be the one load-bearing plugin component NOT compiled
from `core/` (issue #173): each harness hand-maintained its own copy, and
`harnesses/antigravity/marc/hooks` was a bare symlink to Claude Code's
`hooks/` that hardcoded `CLAUDE_PLUGIN_ROOT` with no fallback, so every
Antigravity hook silently no-op'd (issue #170). This test closes the gap the
same way `test_script_parity.py` already closes it for `scripts/`:

  * DRIFT: recompute what `scripts/compile_prompts.py` would emit for every
    harness's native `hooks.json` (at plugin root for Antigravity, or
    `hooks/hooks.json` for Claude Code / Copilot) from `core/hooks/hooks.spec.json`
    and assert it is byte-identical to the committed file. A hand-edit to a
    harness's `hooks.json` (bypassing `core/`) fails this check.
  * EXISTENCE: for every harness, every hook-script reference embedded in its
    compiled `hooks.json` must resolve to a real, executable-looking `.sh`
    file physically present under that harness's own `marc/hooks/` — no
    symlink required, no cross-harness reach-through.
  * NOT-A-SYMLINK: no harness's `marc/hooks/` may be a symlink (the exact
    shape of the #170 defect) — it must be a real, self-contained, compiled
    directory, because a subpath-only checkout of one harness's tree (e.g. a
    `owner/repo:harnesses/copilot/marc` install) cannot follow a symlink that
    points outside that subtree.

Deterministic, offline, zero token cost. No real repo, no network, no `gh`/
`git` calls.
"""
from __future__ import annotations

import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))


def _find_repo_root(start: str) -> str:
    d = start
    for _ in range(8):
        if os.path.isdir(os.path.join(d, "core")) and os.path.isdir(os.path.join(d, "harnesses")):
            return d
        parent = os.path.dirname(d)
        if parent == d:
            break
        d = parent
    return os.path.abspath(os.path.join(start, "..", ".."))


REPO_ROOT = _find_repo_root(HERE)
HARNESSES_DIR = os.path.join(REPO_ROOT, "harnesses")
CORE_DIR = os.path.join(REPO_ROOT, "core")

sys.path.insert(0, os.path.join(REPO_ROOT, "scripts"))
import compile_prompts  # noqa: E402

_failures: list[str] = []


def check(cond: bool, msg: str) -> None:
    print(("PASS" if cond else "FAIL") + f": {msg}")
    if not cond:
        _failures.append(msg)


def find_hook_script_refs(hooks_json_text: str) -> set[str]:
    """Return the set of hooks/<name>.sh basenames referenced anywhere in the
    compiled hooks.json text (covers both the Claude Code/Antigravity
    `${VAR}/hooks/<name>.sh` shape and any future dialect using the same
    convention)."""
    return set(re.findall(r"/hooks/([A-Za-z0-9_.\-]+\.sh)", hooks_json_text))


def validate_hook_schema(harness: str, dialect: str, hooks_obj: dict) -> None:
    """Validate that the compiled hooks_obj conforms to the dialect's structural schema."""
    if dialect == "antigravity":
        check(isinstance(hooks_obj, dict), f"{harness}: antigravity hooks.json is a dict")
        check("hooks" not in hooks_obj, f"{harness}: antigravity hooks.json does not use top-level 'hooks' key")
        for hook_id, events in hooks_obj.items():
            check(isinstance(events, dict), f"{harness}: hook '{hook_id}' maps to an event dict")
            for event_name, handlers in events.items():
                check(
                    event_name in {"SessionStart", "PreInvocation", "PostInvocation", "PreToolUse", "PostToolUse", "Stop"},
                    f"{harness}: hook '{hook_id}' event '{event_name}' is a valid Antigravity event",
                )
                check(isinstance(handlers, list), f"{harness}: hook '{hook_id}' event '{event_name}' is a list")
                if event_name in {"PreToolUse", "PostToolUse"}:
                    for entry in handlers:
                        check(
                            isinstance(entry, dict) and "matcher" in entry and "hooks" in entry,
                            f"{harness}: hook '{hook_id}' event '{event_name}' handler has matcher and hooks list",
                        )
                        check(isinstance(entry.get("hooks"), list), f"{harness}: hook '{hook_id}' hooks is a list")
                        for h in entry.get("hooks", []):
                            check(
                                h.get("type") == "command" and bool(h.get("command")),
                                f"{harness}: hook '{hook_id}' command handler is valid",
                            )
                else:
                    for h in handlers:
                        check(
                            isinstance(h, dict) and h.get("type") == "command" and bool(h.get("command")),
                            f"{harness}: hook '{hook_id}' event '{event_name}' command handler is valid",
                        )
    elif dialect == "claude-code":
        check(
            isinstance(hooks_obj, dict) and "hooks" in hooks_obj,
            f"{harness}: claude-code hooks.json has top-level 'hooks' key",
        )
    elif dialect == "codex":
        check(
            isinstance(hooks_obj, dict) and "hooks" in hooks_obj,
            f"{harness}: codex hooks.json has top-level 'hooks' key",
        )
        for event_name, entries in hooks_obj.get("hooks", {}).items():
            check(event_name in {"SessionStart", "PostToolUse"}, f"{harness}: supported startup or advisory event")
            check(isinstance(entries, list), f"{harness}: codex event '{event_name}' is a list")
            for entry in entries:
                check(
                    isinstance(entry, dict) and "matcher" in entry and isinstance(entry.get("hooks"), list),
                    f"{harness}: codex event '{event_name}' entry has matcher and hooks list",
                )
                for handler in entry.get("hooks", []):
                    check(handler.get("type") == "command" and bool(handler.get("command")),
                          f"{harness}: command handler has executable command")
        check("read-guard" not in json.dumps(hooks_obj), f"{harness}: unverified read-guard is unwired")
        session_entries = hooks_obj.get("hooks", {}).get("SessionStart", [])
        compact = [e for e in session_entries if isinstance(e, dict) and e.get("matcher") == "compact"]
        check(bool(compact), f"{harness}: codex SessionStart preserves compact matcher")
    elif dialect == "copilot":
        check(
            isinstance(hooks_obj, dict) and hooks_obj.get("version") == 1 and "hooks" in hooks_obj,
            f"{harness}: copilot hooks.json has version: 1 and 'hooks' key",
        )

    else:
        check(False, f"{harness}: unknown hook dialect {dialect!r}")



def check_session_id_extraction() -> None:
    """Regression test for #221: verify that session/conversation ID extraction
    correctly parses 'session_id' (Claude Code), 'conversationId' (Antigravity),
    falls back to $ANTIGRAVITY_CONVERSATION_ID, and falls back to $PPID (parent PID)
    when no ID is present, ensuring anti-nag deduplication does not permanently
    suppress errors across distinct sessions."""
    import subprocess

    fragment = (
        'sid="$(cat 2>/dev/null | LC_ALL=C sed -n ' + compile_prompts._SESSION_ID_SED + ' | head -n1)"; '
        'sid="${sid:-${ANTIGRAVITY_CONVERSATION_ID:-$PPID}}"; '
        'printf "%s" "$sid"'
    )

    test_cases = [
        ('{"session_id": "sess-cc-123"}', {}, "sess-cc-123", "Claude Code session_id parsed"),
        ('{"conversationId": "conv-agy-456"}', {}, "conv-agy-456", "Antigravity conversationId parsed"),
        ('{"other": 1}', {"ANTIGRAVITY_CONVERSATION_ID": "env-conv-789"}, "env-conv-789", "ANTIGRAVITY_CONVERSATION_ID env fallback"),
        ('{}', {}, None, "no session/conv ID falls back to non-empty PPID"),
        ('', {}, None, "empty stdin falls back to non-empty PPID"),
    ]

    for stdin_input, env_overrides, expected_sid, desc in test_cases:
        env = os.environ.copy()
        env.pop("ANTIGRAVITY_CONVERSATION_ID", None)
        env.update(env_overrides)
        res = subprocess.run(
            ["bash", "-c", fragment],
            input=stdin_input.encode("utf-8"),
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            env=env,
        )
        check(res.returncode == 0, f"session extraction ({desc}): exit 0")
        output = res.stdout.decode("utf-8").strip()
        if expected_sid is not None:
            check(output == expected_sid, f"session extraction ({desc}): got {output!r} == {expected_sid!r}")
        else:
            check(bool(output) and output.isdigit(), f"session extraction ({desc}): got non-empty numeric PID ({output!r})")


def check_every_spec_hook_is_shipped(spec: dict, all_hook_ids_by_harness: dict[str, set[str]]) -> None:
    """Regression test for #287: every hook declared in hooks.spec.json must
    be shipped (present in 'hook_ids') by at least one harness that declares
    a 'hook_dialect'. A hook can be declared-but-shipped-by-nobody without
    any compiler error — compile_hooks() simply selects the intersection of
    the spec and each harness's hook_ids, so an id present in the spec but
    absent from every harness's hook_ids list compiles into nothing,
    anywhere, silently (issue #287: 'read-guard' shipped in the spec and in
    core/scripts/ but wired into zero harnesses, making four merged PRs and
    a release benchmark's guarded arm dead code). This check closes that gap
    at the spec level, independent of any single harness's hook_ids."""
    spec_ids = {h["id"] for h in spec["hooks"]}
    shipped_ids: set[str] = set()
    for ids in all_hook_ids_by_harness.values():
        shipped_ids |= ids

    unshipped = sorted(spec_ids - shipped_ids)
    check(
        not unshipped,
        f"every hooks.spec.json hook id is shipped by >=1 harness's hook_ids "
        f"(unshipped: {unshipped!r})",
    )


def check_command_env_fallbacks(harness: str, marc_dir: str, config: dict, hooks_obj: dict) -> None:
    """Regression test for #220: verify that every script-backed hook command and inline
    command in compiled hooks.json has robust fallbacks for unset environment variables
    (${VAR:-$PWD} for both plugin root and project dir)."""
    import subprocess

    plugin_root_env = config["plugin_root_env"]
    project_dir_env = config["project_dir_env"]

    # Extract all command strings from hooks_obj
    commands = []
    if config.get("hook_dialect") == "antigravity":
        # hooks.json only holds `bash hooks/agy-hook.sh <id> <Event>`; the
        # real commands are the hooks/agy/<id>.sh bodies (#343). Check those,
        # or this whole function is vacuous for Antigravity (origin: #367).
        for hook_id, events in hooks_obj.items():
            body = os.path.join(marc_dir, "hooks", "agy", f"{hook_id}.sh")
            if not os.path.isfile(body):
                check(False, f"{harness} ({hook_id}): hooks/agy/{hook_id}.sh body is shipped")
                continue
            with open(body, encoding="utf-8") as f:  # minus the generated `#` header
                text = "".join(ln for ln in f if not ln.startswith("#"))
            for event_name in events:
                commands.append((f"{hook_id}:{event_name}", text))
    elif config.get("hook_dialect") in {"claude-code", "codex"}:
        for event_name, handlers in hooks_obj.get("hooks", {}).items():
            for entry in handlers:
                for h in entry.get("hooks", []):
                    if "command" in h:
                        commands.append((f"{event_name}", h["command"]))
    elif config.get("hook_dialect") == "copilot":
        for event_name, handlers in hooks_obj.get("hooks", {}).items():
            for h in handlers:
                if "bash" in h:
                    commands.append((f"{event_name}", h["bash"]))

    check(bool(commands), f"{harness}: extracted commands for env validation")

    for label, cmd in commands:
        check("OLDPWD" not in cmd, f"{harness} ({label}): ignores the shell's OLDPWD (#370)")
        if "/hooks/" in cmd:
            # Script command: must use ${VAR:-$PWD}/hooks/
            check(
                f"${{{plugin_root_env}:-$PWD}}/hooks/" in cmd,
                f"{harness} ({label}): script path uses ${{{plugin_root_env}:-$PWD}} fallback",
            )
            # If not native, export both Claude variables with :-$PWD fallbacks.
            if plugin_root_env != "CLAUDE_PLUGIN_ROOT":
                check(
                    f'export CLAUDE_PLUGIN_ROOT="${{{plugin_root_env}:-$PWD}}"' in cmd,
                    f"{harness} ({label}): exports CLAUDE_PLUGIN_ROOT with :-$PWD fallback",
                )
                check(
                    f'export CLAUDE_PROJECT_DIR="${{{project_dir_env}:-$PWD}}"' in cmd,
                    f"{harness} ({label}): exports CLAUDE_PROJECT_DIR with :-$PWD fallback",
                )
        if "team.toml" in cmd:
            check(
                f"${{{project_dir_env}:-$PWD}}" in cmd,
                f"{harness} ({label}): team.toml path uses ${{{project_dir_env}:-$PWD}} fallback",
            )
        if "hook-missing" in cmd:
            check(
                "conversationId" in cmd,
                f"{harness} ({label}): hook-missing dedup parses conversationId",
            )
            check(
                'sid="${sid:-${ANTIGRAVITY_CONVERSATION_ID:-$PPID}}"' in cmd,
                f"{harness} ({label}): hook-missing dedup falls back to ANTIGRAVITY_CONVERSATION_ID / PPID",
            )

    # Test actual resolution in subshell with unset env vars from marc_dir
    refs = find_hook_script_refs(json.dumps(hooks_obj) + "".join(c for _, c in commands))
    if config.get("hook_dialect") == "antigravity":
        check(bool(refs), f"{harness}: hooks/agy bodies reference >=1 hook script (non-vacuity)")
    for name in sorted(refs):
        res = subprocess.run(
            ["bash", "-c", f'script="${{{plugin_root_env}:-$PWD}}/hooks/{name}"; test -f "$script"'],
            cwd=marc_dir,
            env={k: v for k, v in os.environ.items() if k not in {plugin_root_env, "CLAUDE_PLUGIN_ROOT"}},
        )
        check(
            res.returncode == 0,
            f"{harness}: '${{{plugin_root_env}:-$PWD}}/hooks/{name}' resolves with unset {plugin_root_env} (cwd={marc_dir})",
        )


def main() -> int:
    if not os.path.isdir(HARNESSES_DIR):
        print(f"::error::harnesses/ directory not found at {HARNESSES_DIR}")
        return 1

    spec_path = os.path.join(CORE_DIR, "hooks", "hooks.spec.json")
    check(os.path.isfile(spec_path), f"core/hooks/hooks.spec.json exists at {spec_path}")
    if not os.path.isfile(spec_path):
        return 1

    harnesses = sorted(
        d for d in os.listdir(HARNESSES_DIR)
        if os.path.isdir(os.path.join(HARNESSES_DIR, d, "marc"))
    )
    check(len(harnesses) >= 2, f"discovered >=2 harnesses: {harnesses}")

    hook_dialect_harnesses = 0
    total_script_refs = 0
    all_hook_ids_by_harness: dict[str, set[str]] = {}

    with open(spec_path, "r", encoding="utf-8") as f:
        top_level_spec = json.load(f)

    for harness in harnesses:
        marc_dir = os.path.join(HARNESSES_DIR, harness, "marc")
        compile_json_path = os.path.join(marc_dir, "compile.json")
        if not os.path.isfile(compile_json_path):
            check(False, f"{harness}: missing compile.json at {compile_json_path}")
            continue

        with open(compile_json_path, "r", encoding="utf-8") as f:
            config = json.load(f)

        dialect = config.get("hook_dialect")
        if not dialect:
            print(f"SKIP: {harness} declares no 'hook_dialect' in compile.json (opt-out of hooks entirely)")
            continue
        hook_dialect_harnesses += 1
        all_hook_ids_by_harness[harness] = set(config.get("hook_ids", []))

        dest_hooks_dir = os.path.join(marc_dir, "hooks")

        check(
            not os.path.islink(dest_hooks_dir),
            f"{harness}: marc/hooks is a real directory, not a symlink (the exact #170 defect shape)",
        )
        check(os.path.isdir(dest_hooks_dir), f"{harness}: marc/hooks/ exists as a directory")

        dest_hooks_json = compile_prompts.get_hooks_json_path(marc_dir, config)
        rel_hooks_json = os.path.relpath(dest_hooks_json, marc_dir)
        check(os.path.isfile(dest_hooks_json), f"{harness}: {rel_hooks_json} exists at {dest_hooks_json}")
        if not os.path.isfile(dest_hooks_json):
            continue

        if rel_hooks_json == "hooks.json":
            stale_hooks_json = os.path.join(dest_hooks_dir, "hooks.json")
            check(
                not os.path.isfile(stale_hooks_json),
                f"{harness}: no stale hooks/hooks.json present (hooks.json is at plugin root)",
            )
        elif rel_hooks_json == os.path.join("hooks", "hooks.json"):
            stale_hooks_json = os.path.join(marc_dir, "hooks.json")
            check(
                not os.path.isfile(stale_hooks_json),
                f"{harness}: no stale root hooks.json present (hooks.json is at hooks/hooks.json)",
            )

        with open(spec_path, "r", encoding="utf-8") as f:
            spec = json.load(f)
        hook_ids = set(config.get("hook_ids", []))
        check(len(hook_ids) > 0, f"{harness}: compile.json declares >=1 'hook_ids' entry")
        selected_hooks = [h for h in spec["hooks"] if h["id"] in hook_ids]

        renderer = compile_prompts._HOOK_DIALECT_RENDERERS.get(dialect)
        check(renderer is not None, f"{harness}: hook_dialect {dialect!r} has a known renderer")
        if renderer is None:
            continue
        try:
            expected = renderer(selected_hooks, config)
        except ValueError as e:
            # The compiler's own fail-closed shell-safety validator
            # (`_assert_shell_safe`, origin: #173) rejected a spec/config
            # value — a quote/backtick/`$`/`;`/newline that would splice
            # unescaped shell into hooks.json. Surface it as a normal gate
            # failure rather than an uncaught traceback.
            check(False, f"{harness}: hooks.spec.json/compile.json value is not shell-safe: {e}")
            continue

        with open(dest_hooks_json, "r", encoding="utf-8") as f:
            actual = json.load(f)

        check(
            expected == actual,
            f"{harness}: committed {rel_hooks_json} matches what core/hooks/hooks.spec.json compiles to "
            "(no hand-edit drift)",
        )

        validate_hook_schema(harness, dialect, actual)

        raw_extra = ""
        if dialect == "antigravity":
            # Byte-compare every committed hooks/agy/<id>.sh body with what
            # the spec compiles to; before #367 nothing read these files.
            want = compile_prompts.agy_hook_bodies(selected_hooks, config)
            agy_dir = os.path.join(dest_hooks_dir, "agy")
            have = sorted(os.listdir(agy_dir)) if os.path.isdir(agy_dir) else []
            check(have == sorted(want), f"{harness}: hooks/agy/ ships exactly {sorted(want)} (got {have})")
            for name, body in sorted(want.items()):
                path = os.path.join(agy_dir, name)
                got = open(path, encoding="utf-8").read() if os.path.isfile(path) else None
                check(got == body, f"{harness}: committed hooks/agy/{name} matches what the spec compiles to")
                raw_extra += got or ""
        check_command_env_fallbacks(harness, marc_dir, config, actual)

        with open(dest_hooks_json, "r", encoding="utf-8") as f:
            raw_text = f.read() + raw_extra
        refs = find_hook_script_refs(raw_text)
        for name in sorted(refs):
            total_script_refs += 1
            resolved = os.path.join(dest_hooks_dir, name)
            check(
                os.path.isfile(resolved),
                f"{harness}: hook script '{name}' referenced from {rel_hooks_json} resolves to a real file ({resolved})",
            )

    check(hook_dialect_harnesses >= 1, f"found >=1 harness declaring hook_dialect (got {hook_dialect_harnesses})")
    check(total_script_refs > 0, f"scanned >=1 hook-script reference across all harnesses (got {total_script_refs})")
    check_every_spec_hook_is_shipped(top_level_spec, all_hook_ids_by_harness)
    check_session_id_extraction()

    if _failures:
        print(f"\n{len(_failures)} failure(s):")
        for f in _failures:
            print(f"  - {f}")
        return 1

    print(
        f"\nCross-harness hooks-parity gate: OK ({hook_dialect_harnesses} harness(es) with hooks, "
        f"{total_script_refs} hook-script reference(s) verified)."
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
