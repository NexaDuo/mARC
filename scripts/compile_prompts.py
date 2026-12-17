#!/usr/bin/env python3
import argparse
import contextlib
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile

# Python program that reads a plugin list (JSON) on stdin and prints the
# installed plugin's absolute `scripts/` directory. It is emitted as
# `python3 -I -c 'exec("<this source, JSON-escaped>")'`, so it must not
# contain `'`, and `-I` keeps a workspace `json.py`/`json/` from shadowing
# the stdlib import (#364 @sec SEC-1). Accepted list shapes, one per harness
# CLI (origin: #367):
#   * `agy plugin list --json`: a list, or {"imports": [...]}, of
#     {"name", "path", "enabled"};
#   * `claude plugin list --json`: a list of {"id": "marc@<mkt>", "scope",
#     "projectPath", "installPath", "enabled"} covering EVERY scope: user,
#     managed, synced (installPath ""), and project/local entries for every
#     project on the machine, each reporting enabled=true wherever you are;
#   * `codex plugin list --json`: {"installed": [{"name", "marketplaceName",
#     "version", "enabled", "installed"}]}; the root is Codex's install cache,
#     ${CODEX_HOME:-~/.codex}/plugins/cache/<mkt>/marc/<version>;
#   * Copilot's own `config.json` (`//` comment lines, then
#     {"installedPlugins": [{"name", "marketplace", "cache_path", "enabled"}]}),
#     since `copilot plugin list` prints no paths.
# Scope (#371 REV-1): an entry carrying a projectPath (or a project/local
# scope) only counts when that path is the current project: the nearest
# ancestor of the cwd holding `.git` (found on the filesystem, never by
# running git inside an untrusted repo), or the cwd itself. Among what is
# left the most specific scope wins, as in Claude Code's documented settings
# precedence: managed > local > project > user. Only a tie of distinct roots
# at the winning level is "ambiguous".
# Unparseable input, no usable root, or a tie all print a `[mARC]` error to
# stderr and an absolute sentinel path on stdout, so the calling
# `python3 "<dir>/<name>.py"` fails with "can't open file" instead of
# resolving against the workspace (origin: #364).
_PLUGIN_LIST_RESOLVER_SRC = """\
import json, os, sys
j = os.path.join
try:
    d = json.loads("\\n".join(x for x in sys.stdin.read().splitlines() if not x.lstrip().startswith("//")))
except Exception:
    d = []
if isinstance(d, dict):
    d = d.get("imports") or d.get("installed") or d.get("installedPlugins") or []
cwd = os.path.realpath(os.getcwd())
top = cwd
while not os.path.exists(j(top, ".git")) and os.path.dirname(top) != top:
    top = os.path.dirname(top)
here = {cwd, top if os.path.exists(j(top, ".git")) else cwd}
rank = {"managed": 4, "local": 3, "project": 2}
levels = {}
for p in d if isinstance(d, list) else []:
    if not isinstance(p, dict) or p.get("enabled") is False or p.get("installed") is False:
        continue
    if (p.get("name") or str(p.get("id") or "").split("@")[0]) != "marc":
        continue
    scope, pp = p.get("scope"), p.get("projectPath")
    if pp or scope in ("local", "project"):
        if not isinstance(pp, str) or not os.path.isabs(pp) or os.path.realpath(pp) not in here:
            continue
    r = p["path"] if "path" in p else p.get("installPath", p.get("cache_path"))
    m, v = p.get("marketplaceName"), p.get("version")
    if r is None and all(isinstance(x, str) and x and x.strip(".") and "/" not in x for x in (m, v)):
        r = j(os.environ.get("CODEX_HOME") or os.path.expanduser("~/.codex"), "plugins", "cache", m, "marc", v)
    if isinstance(r, str) and os.path.isabs(r) and os.path.isdir(j(r, "scripts")):
        levels.setdefault(rank.get(scope, 2 if pp else 1), set()).add(os.path.realpath(r))
roots = levels[max(levels)] if levels else set()
if len(roots) != 1:
    why = "ambiguous: several enabled marc plugin roots at the same scope" if roots else "no installed marc plugin root"
    sys.stderr.write("[mARC] " + why + " in the plugin list; refusing to fall back to the workspace\\n")
print(j(roots.pop(), "scripts") if len(roots) == 1 else "/marc-plugin-root-unresolved")
"""
_PLUGIN_LIST_RESOLVER = "exec(" + json.dumps(_PLUGIN_LIST_RESOLVER_SRC) + ")"


def apply_derived_defaults(config):
    """Fill compile keys derived from other compile.json fields.

    `bundled_scripts_dir` is the shell expression for the directory holding
    the plugin's bundled scripts. By default it is `${<plugin_root_env>:-.}/scripts`.
    A harness that exports NO plugin-root variable to the model's shell
    (`:-.` then silently resolves to the workspace's ./scripts) sets
    `"bundled_scripts_resolver": "plugin-list"`, which resolves the installed
    copy at run time from `bundled_scripts_list_command` (default:
    `plugin_list_command`) and fails closed. Probed without a model
    (scripts/probe_shell_env.py, #367): none of Antigravity (#364), Claude
    Code, Codex or Copilot exports one, so every shipped harness uses it.

    `hook_entrypoint_pin` names what pins hook entrypoints to the installed
    copy; harnesses whose hooks are not launched via the plugin-root
    variable override it in compile.json.
    """
    config = dict(config)
    env = config["plugin_root_env"]
    config.setdefault("hook_entrypoint_pin", f"`${{{env}}}`")
    resolver = config.get("bundled_scripts_resolver")
    if "bundled_scripts_dir" in config:
        pass
    elif resolver is None:
        config["bundled_scripts_dir"] = f"${{{env}:-.}}/scripts"
    elif resolver == "plugin-list":
        if "'" in _PLUGIN_LIST_RESOLVER:
            raise ValueError("plugin-list resolver must not contain a single quote")
        list_command = config.get("bundled_scripts_list_command", config["plugin_list_command"])
        config["bundled_scripts_dir"] = (
            f"$({list_command} | python3 -I -c '{_PLUGIN_LIST_RESOLVER}')"
        )
    else:
        raise ValueError(f"unknown bundled_scripts_resolver {resolver!r}")
    return config


def compile_file(source_path, dest_path, config):
    with open(source_path, "r", encoding="utf-8") as sf:
        content = sf.read()

    # Replace all {{ key }} placeholders
    for key, value in config.items():
        placeholder = f"{{{{ {key} }}}}"
        content = content.replace(placeholder, str(value))

    # Ensure output directory exists
    os.makedirs(os.path.dirname(dest_path), exist_ok=True)

    with open(dest_path, "w", encoding="utf-8") as df:
        df.write(content)
    print(f"Compiled: {source_path} -> {dest_path}")

AGENT_CONFIG_SUBDIRS = ("codex", "antigravity")


def mirror_agent_configs(src_cfg, dest_cfg):
    """Mirror core/agent-configs/{codex,antigravity}/*.toml into a plugin (#385).

    Copies only regular `*.toml` files from the known subdirectories and
    refuses symlinks (file or directory) with a warning, so a link under
    core/ can never pull an outside file into a shipped plugin (PR #387
    SEC-1). The destination is rebuilt from scratch, so stale files go.
    Returns the list of skipped symlink paths.
    """
    skipped = []
    if os.path.isdir(dest_cfg) and not os.path.islink(dest_cfg):
        shutil.rmtree(dest_cfg)
    elif os.path.lexists(dest_cfg):
        os.unlink(dest_cfg)
    if os.path.islink(src_cfg) or not os.path.isdir(src_cfg):
        if os.path.islink(src_cfg):
            skipped.append(src_cfg)
        return skipped
    for sub in AGENT_CONFIG_SUBDIRS:
        src_sub = os.path.join(src_cfg, sub)
        if os.path.islink(src_sub):
            skipped.append(src_sub)
            continue
        if not os.path.isdir(src_sub):
            continue
        for name in sorted(os.listdir(src_sub)):
            src = os.path.join(src_sub, name)
            if not name.endswith(".toml"):
                continue
            if os.path.islink(src):
                skipped.append(src)
                continue
            if not os.path.isfile(src):
                continue
            os.makedirs(os.path.join(dest_cfg, sub), exist_ok=True)
            shutil.copyfile(src, os.path.join(dest_cfg, sub, name))
    for path in skipped:
        print(f"Warning: refusing to copy symlink {path} into {dest_cfg} (#385)", file=sys.stderr)
    return skipped


def sync_scripts(core_scripts_dir, dest_scripts_dir):
    """Mirror core/scripts/ into a harness's marc/scripts/ verbatim (no
    templating — unlike the .md prose, scripts are byte-identical across
    harnesses, origin: #128). Idempotent: removes stale files in the
    destination that no longer exist in core/scripts/ (ignoring
    __pycache__), then copies every source file byte-for-byte, preserving
    mode (executable bit) and mtime via shutil.copy2."""
    if not os.path.isdir(core_scripts_dir):
        return

    source_names = {
        f for f in os.listdir(core_scripts_dir)
        if os.path.isfile(os.path.join(core_scripts_dir, f))
    }

    os.makedirs(dest_scripts_dir, exist_ok=True)

    # Remove stale files (present in dest, absent from source), ignoring
    # generated artifacts like __pycache__.
    for existing in os.listdir(dest_scripts_dir):
        if existing == "__pycache__":
            continue
        existing_path = os.path.join(dest_scripts_dir, existing)
        if existing not in source_names and os.path.isfile(existing_path):
            os.remove(existing_path)
            print(f"Removed stale script: {existing_path}")

    for name in sorted(source_names):
        source_file = os.path.join(core_scripts_dir, name)
        dest_file = os.path.join(dest_scripts_dir, name)
        shutil.copy2(source_file, dest_file)
        print(f"Copied script: {source_file} -> {dest_file}")

# Characters that would let a spec/config value break out of the shell
# contexts these values are interpolated into (bash variable *names* in
# `${{{...}}}`, and path segments inside an already-double-quoted string).
# Rejecting these outright (fail-closed) rather than `shlex.quote()`-ing them
# is deliberate: quoting a bash variable *name* is a syntax error, not a fix,
# and quoting a path segment that's already inside a double-quoted string
# just relocates the metacharacter rather than neutralizing it. Every value
# reaching a hook command comes from `core/hooks/hooks.spec.json` or a
# harness's `compile.json` — repo-controlled today, but this is the sole
# compiler for the shipped `hooks.json`, so it must refuse to emit broken or
# splice-able shell rather than rely on reviewer discipline over raw JSON
# diffs (origin: #173, flagged by `@sec` on PR #189).
_UNSAFE_SHELL_CHARS = set('"\'`$;&|<>\n\r\\')


def _assert_shell_safe(value, context):
    value = str(value)
    bad = _UNSAFE_SHELL_CHARS & set(value)
    if bad:
        raise ValueError(
            f"unsafe shell metacharacter(s) {sorted(bad)!r} found in {context} ({value!r}) "
            "— refusing to compile a hooks.json that splices this into a shell command"
        )


def _substitute(text, config):
    for key, value in config.items():
        placeholder = f"{{{{ {key} }}}}"
        if placeholder in text:
            _assert_shell_safe(value, f"compile.json field {key!r}")
            text = text.replace(placeholder, str(value))
    return text


# `sed` pattern that pulls the `session_id` or `conversationId` field out of a hook's stdin JSON
# payload without a `jq` dependency (single quotes below are the shell's, so
# the literal double quotes inside don't need JSON/shell escaping here).
_SESSION_ID_SED = (
    "-e 's/.*\"session_id\"[[:space:]]*:[[:space:]]*\"\\([^\"]*\\)\".*/\\1/p' "
    "-e 's/.*\"conversationId\"[[:space:]]*:[[:space:]]*\"\\([^\"]*\\)\".*/\\1/p'"
)


def _report_once_fragment(marker_key, message_cmd):
    """Shell fragment: run `message_cmd` (a full statement, semicolon-
    terminated) at most once per session instead of once per invocation.

    `token-guard`/`outdated-recheck` are `PostToolUse` hooks, so a genuinely
    broken install (missing script) previously repeated its stderr line on
    every single tool call — flooding the transcript and burning context on
    exactly the kind of diagnostic that's supposed to be cheap (origin: #170
    AC#2, dedup gap flagged by `@rev` on PR #189). This stays visible (never
    silent — that was the #170 bug) but reports once per session by keying a
    state-file marker off the hook's own stdin `session_id` or `conversationId`
    (falling back to ANTIGRAVITY_CONVERSATION_ID, then PPID — still reported
    at least once per session, never permanently silent across new sessions,
    origin: #221). `marker_key` must already be shell-safe (validated via
    `_assert_shell_safe`, or a literal drawn from one)."""
    return (
        'st="${MARC_STATE_DIR:-$HOME/.claude/marc-state}/hook-missing"; '
        'mkdir -p "$st" 2>/dev/null; '
        f'sid="$(cat 2>/dev/null | LC_ALL=C sed -n {_SESSION_ID_SED} | head -n1)"; '
        'sid="${sid:-${ANTIGRAVITY_CONVERSATION_ID:-$PPID}}"; '
        'mk="$st/$(printf \'%s\' "${sid:-nosession}_' + marker_key + '" '
        '| LC_ALL=C tr -c \'A-Za-z0-9_.-\' \'_\')"; '
        'if [ ! -f "$mk" ]; then ' + message_cmd + ' touch "$mk" 2>/dev/null; fi'
    )


def _script_hook_command(hook, config):
    """Render a 'kind': 'script' hook entry into a shell command that:
      * resolves the script under THIS harness's own plugin_root_env (fixing
        the #170 root cause: no more hardcoded CLAUDE_PLUGIN_ROOT shared
        across harnesses via a symlink),
      * translates that value into CLAUDE_PLUGIN_ROOT/CLAUDE_PROJECT_DIR
        (exported, harness-local) when the harness declares different env var
        names, so the shipped .sh scripts (which read those two names) work
        unmodified on every harness — one script body, every harness,
      * and — the #170 AC#2 fix — reports ONCE, visibly, on stderr, if the
        script itself cannot be found, instead of the old blanket
        `2>/dev/null; exit 0` that made a resolution failure indistinguishable
        from "ran, nothing to report". A hook's own internal quiet no-ops
        (e.g. "no team.toml in this repo") are untouched by this — they still
        go through the script's own `2>/dev/null` and stay quiet.
    """
    plugin_root_env = config["plugin_root_env"]
    project_dir_env = config["project_dir_env"]
    script_name = hook["script"]

    _assert_shell_safe(plugin_root_env, "compile.json field 'plugin_root_env'")
    _assert_shell_safe(project_dir_env, "compile.json field 'project_dir_env'")
    _assert_shell_safe(script_name, f"hooks.spec.json hook {hook.get('id')!r} field 'script'")

    is_native = plugin_root_env == "CLAUDE_PLUGIN_ROOT" and project_dir_env == "CLAUDE_PROJECT_DIR"
    prefix = ""
    if not is_native:
        prefix = (
            f'export CLAUDE_PLUGIN_ROOT="${{{plugin_root_env}:-$PWD}}"; '
            f'export CLAUDE_PROJECT_DIR="${{{project_dir_env}:-$PWD}}"; '
        )

    not_found_msg = (
        f'echo "[mARC] hook script not found: $script (is {plugin_root_env} set for this harness?)" >&2; '
    )
    not_found_branch = _report_once_fragment(script_name, not_found_msg)

    return (
        f'{prefix}script="${{{plugin_root_env}:-$PWD}}/hooks/{script_name}"; '
        'if [ -f "$script" ]; then bash "$script" 2>/dev/null; '
        f'else {not_found_branch}; fi; '
        'exit 0'
    )


def _build_command(hook, config):
    if hook["kind"] == "inline":
        return _substitute(hook["command"], config)
    if hook["kind"] == "script":
        return _script_hook_command(hook, config)
    raise ValueError(f"unknown hook kind: {hook['kind']!r} (id={hook.get('id')!r})")


_CC_EVENT_MAP = {
    "session_start": "SessionStart",
    "session_start_compact": "SessionStart",
    "pre_tool_use": "PreToolUse",
    "post_tool_use": "PostToolUse",
    "stop": "Stop",
}
_CC_MATCHER_MAP = {
    "session_start": "*",
    "session_start_compact": "compact",
    "pre_tool_use": "*",
    "post_tool_use": "*",
    "stop": "*",
}
_COPILOT_EVENT_MAP = {
    "session_start": "sessionStart",
    "post_tool_use": "postToolUse",
}
_AGY_EVENT_MAP = {
    # SessionStart fires once per conversation (PreInvocation fires before
    # every model call, which re-injected session-start text every turn).
    # No session_start_compact: Antigravity has no compaction event, and the
    # post-compaction card would tell every new conversation it was compacted.
    "session_start": "SessionStart",
    "pre_invocation": "PreInvocation",
    "post_invocation": "PostInvocation",
    "pre_tool_use": "PreToolUse",
    "post_tool_use": "PostToolUse",
    "stop": "Stop",
}

_CODEX_EVENT_MAP = {
    "session_start": "SessionStart",
    "session_start_compact": "SessionStart",
    "pre_tool_use": "PreToolUse",
    "post_tool_use": "PostToolUse",
    "stop": "Stop",
}


def render_claude_code_hooks(selected_hooks, config):
    """Claude Code dialect: {"hooks": {EventName: [{"matcher", "hooks":
    [{"type": "command", "command": ...}]}]}}."""
    out = {"hooks": {}}
    for hook in selected_hooks:
        event_name = _CC_EVENT_MAP[hook["event"]]
        matcher = hook.get("claude_code_matcher", _CC_MATCHER_MAP[hook["event"]])
        command = _build_command(hook, config)
        out["hooks"].setdefault(event_name, []).append({
            "matcher": matcher,
            "hooks": [{"type": "command", "command": command}],
        })
    return out


def render_copilot_hooks(selected_hooks, config):
    """Copilot dialect: {"version": 1, "hooks": {eventName: [{"type":
    "command", "timeoutSec": N, "bash": ...}]}} — a structurally different
    schema from Claude Code's (flat entries, no matcher, lowerCamel event
    names), so it gets its own renderer rather than forcing one template over
    both shapes."""
    out = {"version": 1, "hooks": {}}
    for hook in selected_hooks:
        event_name = _COPILOT_EVENT_MAP[hook["event"]]
        command = _build_command(hook, config)
        out["hooks"].setdefault(event_name, []).append({
            "type": "command",
            "timeoutSec": hook.get("copilot_timeout_sec", 10),
            "bash": command,
        })
    return out


AGY_DISPATCHER = "agy-hook.sh"


def agy_dispatch_command(hook_id, event_name):
    """The whole hooks.json command for one Antigravity hook (origin: #343).

    Antigravity runs a hook as `cmd /c "<command>"` on Windows, escaping inner
    double quotes as `\"` (Go's default), which cmd.exe does not understand,
    and as `sh -c` elsewhere. It exports no plugin-root/project variable and
    does not substitute `${...}`; the working directory is the plugin root.
    So the command is a fixed word list with no quote, `$`, pipe or
    redirection, and the real body lives in hooks/agy/<id>.sh, run by
    hooks/agy-hook.sh (see that file for the probe results)."""
    _assert_shell_safe(hook_id, "hooks.spec.json hook 'id'")
    return f"bash hooks/{AGY_DISPATCHER} {hook_id} {event_name}"


def render_antigravity_hooks(selected_hooks, config):
    """Antigravity dialect: top-level map of hook-id -> event map.
    PreInvocation, PostInvocation, Stop use a flat list of handler objects:
      {"<hook_id>": {"PreInvocation": [{"type": "command", "command": ...}]}}
    PreToolUse, PostToolUse use a grouped list with matcher:
      {"<hook_id>": {"PostToolUse": [{"matcher": "*", "hooks": [{"type": "command", "command": ...}]}]}}
    """
    out = {}
    for hook in selected_hooks:
        hook_id = hook["id"]
        event_name = _AGY_EVENT_MAP[hook["event"]]
        handler = {"type": "command", "command": agy_dispatch_command(hook_id, event_name)}
        if event_name in ("PreToolUse", "PostToolUse"):
            event_val = [{
                "matcher": "*",
                "hooks": [handler],
            }]
        else:
            event_val = [handler]

        out.setdefault(hook_id, {})[event_name] = event_val
    return out


def render_codex_hooks(selected_hooks, config):
    """Codex uses the Claude-compatible grouped hook schema, while commands
    resolve the Codex plugin root through PLUGIN_ROOT. Keep this renderer
    separate so future Codex-specific fields (timeout/statusMessage) do not
    leak into other harnesses."""
    out = {"hooks": {}}
    for hook in selected_hooks:
        event_name = _CODEX_EVENT_MAP[hook["event"]]
        command = _build_command(hook, config)
        matcher = _CC_MATCHER_MAP.get(hook["event"], "*")
        out["hooks"].setdefault(event_name, []).append({
            "matcher": matcher,
            "hooks": [{"type": "command", "command": command}],
        })
    return out


_HOOK_DIALECT_RENDERERS = {
    "antigravity": render_antigravity_hooks,
    "claude-code": render_claude_code_hooks,
    "copilot": render_copilot_hooks,
    "codex": render_codex_hooks,
}


def get_hooks_json_path(harness_marc_path, config):
    """Return the destination path for hooks.json for the given harness config.
    Antigravity emits hooks.json at the plugin root; Claude Code and Copilot emit to hooks/hooks.json."""
    hooks_path = config.get("hooks_path")
    if hooks_path:
        return os.path.join(harness_marc_path, hooks_path)
    dialect = config.get("hook_dialect")
    if dialect == "antigravity":
        return os.path.join(harness_marc_path, "hooks.json")
    return os.path.join(harness_marc_path, "hooks", "hooks.json")


def agy_hook_bodies(selected_hooks, config):
    """{"<id>.sh": full file text} for Antigravity's hooks/agy/ bodies. Shared
    with core/scripts/test_hooks_parity.py so the parity gate compares the
    committed bodies byte for byte (origin: #367)."""
    return {
        f"{h['id']}.sh": "#!/usr/bin/env bash\n# Generated by scripts/compile_prompts.py from "
        "core/hooks/hooks.spec.json; do not edit.\n" + _build_command(h, config) + "\n"
        for h in selected_hooks
    }


def compile_hooks(core_dir, harness_marc_path, config):
    """Compile core/hooks/hooks.spec.json into this harness's native
    hooks.json (at plugin root for Antigravity, or hooks/hooks.json for Claude
    Code / Copilot) + the .sh scripts it actually references (origin: #173,
    #170, #197). A harness with no 'hook_dialect' in its compile.json is left
    alone (no hooks/ directory is asserted or written) — hooks are opt-in per
    harness via that explicit capability declaration, not an accident of
    what a prior hand-edit happened to include."""
    dialect = config.get("hook_dialect")
    if not dialect:
        return

    renderer = _HOOK_DIALECT_RENDERERS.get(dialect)
    if renderer is None:
        raise ValueError(f"unknown hook_dialect: {dialect!r} in {harness_marc_path}")

    spec_path = os.path.join(core_dir, "hooks", "hooks.spec.json")
    with open(spec_path, "r", encoding="utf-8") as f:
        spec = json.load(f)

    hook_ids = set(config.get("hook_ids", []))
    # Preserve the spec's own declared order (single source of truth for
    # ordering), not whatever order hook_ids happens to be listed in.
    selected_hooks = [h for h in spec["hooks"] if h["id"] in hook_ids]

    rendered = renderer(selected_hooks, config)

    dest_hooks_dir = os.path.join(harness_marc_path, "hooks")
    # Replace a committed symlink (e.g. the old Antigravity `hooks -> ../../
    # claude-code/marc/hooks`, origin #170) with a real, self-contained,
    # compiled directory.
    if os.path.islink(dest_hooks_dir):
        os.unlink(dest_hooks_dir)
    os.makedirs(dest_hooks_dir, exist_ok=True)

    dest_hooks_json = get_hooks_json_path(harness_marc_path, config)

    # Clean up any stale hooks.json in alternative locations
    subfolder_hooks_json = os.path.join(dest_hooks_dir, "hooks.json")
    root_hooks_json = os.path.join(harness_marc_path, "hooks.json")

    if dest_hooks_json != subfolder_hooks_json and os.path.isfile(subfolder_hooks_json):
        os.remove(subfolder_hooks_json)
        print(f"Removed stale hooks/hooks.json: {subfolder_hooks_json}")

    if dest_hooks_json != root_hooks_json and os.path.isfile(root_hooks_json):
        os.remove(root_hooks_json)
        print(f"Removed stale root hooks.json: {root_hooks_json}")

    # Only ship the .sh scripts this harness's OWN selected hooks actually
    # reference (a harness that declares no "script"-kind hooks, e.g.
    # Copilot today, ships none — do not silently expand its coverage by
    # dropping unused scripts on it).
    needed_scripts = {h["script"] for h in selected_hooks if h["kind"] == "script"}
    if dialect == "antigravity":
        needed_scripts.add(AGY_DISPATCHER)
    core_hooks_dir = os.path.join(core_dir, "hooks")

    # Antigravity: each hook's body as its own file, run by the dispatcher.
    dest_agy_dir = os.path.join(dest_hooks_dir, "agy")
    if dialect == "antigravity":
        os.makedirs(dest_agy_dir, exist_ok=True)
        bodies = agy_hook_bodies(selected_hooks, config)
        for existing in os.listdir(dest_agy_dir):
            if existing not in bodies:
                os.remove(os.path.join(dest_agy_dir, existing))
        for name, body in sorted(bodies.items()):
            with open(os.path.join(dest_agy_dir, name), "w", encoding="utf-8", newline="\n") as f:
                f.write(body)
    elif os.path.isdir(dest_agy_dir):
        shutil.rmtree(dest_agy_dir)

    for existing in os.listdir(dest_hooks_dir):
        existing_path = os.path.join(dest_hooks_dir, existing)
        if existing == "hooks.json":
            continue
        if existing in ("lib", "agy"):
            continue
        if os.path.isfile(existing_path) and existing not in needed_scripts:
            os.remove(existing_path)
            print(f"Removed stale hook script: {existing_path}")

    for name in sorted(needed_scripts):
        src = os.path.join(core_hooks_dir, name)
        dst = os.path.join(dest_hooks_dir, name)
        shutil.copy2(src, dst)
        print(f"Copied hook script: {src} -> {dst}")

    # lib/ (shared version-check helper) is needed only when at least one of
    # outdated-check.sh/outdated-recheck.sh is shipped.
    lib_needed = bool({"outdated-check.sh", "outdated-recheck.sh"} & needed_scripts)
    dest_lib_dir = os.path.join(dest_hooks_dir, "lib")
    if lib_needed:
        core_lib_dir = os.path.join(core_hooks_dir, "lib")
        os.makedirs(dest_lib_dir, exist_ok=True)
        lib_names = {f for f in os.listdir(core_lib_dir) if os.path.isfile(os.path.join(core_lib_dir, f))}
        for existing in os.listdir(dest_lib_dir):
            if existing not in lib_names and os.path.isfile(os.path.join(dest_lib_dir, existing)):
                os.remove(os.path.join(dest_lib_dir, existing))
        for name in sorted(lib_names):
            shutil.copy2(os.path.join(core_lib_dir, name), os.path.join(dest_lib_dir, name))
    elif os.path.isdir(dest_lib_dir):
        shutil.rmtree(dest_lib_dir)
        print(f"Removed stale hooks/lib/: {dest_lib_dir}")

    with open(dest_hooks_json, "w", encoding="utf-8") as f:
        json.dump(rendered, f, indent=2)
        f.write("\n")
    print(f"Compiled hooks: {spec_path} -> {dest_hooks_json}")


def compile_all(base_dir):
    """Compile core/ into every harness under `base_dir` (writes in place)."""
    core_dir = os.path.join(base_dir, "core")
    harnesses_dir = os.path.join(base_dir, "harnesses")

    if not os.path.exists(core_dir):
        print(f"Error: core/ directory not found at {core_dir}", file=sys.stderr)
        sys.exit(1)

    if not os.path.exists(harnesses_dir):
        print(f"Error: harnesses/ directory not found at {harnesses_dir}", file=sys.stderr)
        sys.exit(1)

    # Walk through each harness folder
    for harness in sorted(os.listdir(harnesses_dir)):
        harness_marc_path = os.path.join(harnesses_dir, harness, "marc")
        compile_config_path = os.path.join(harness_marc_path, "compile.json")

        if not os.path.exists(compile_config_path):
            continue

        print(f"\n--- Loading config and compiling prompts for: {harness} ---")
        try:
            with open(compile_config_path, "r", encoding="utf-8") as cf:
                config = json.load(cf)
        except Exception as e:
            print(f"Error loading {compile_config_path}: {e}", file=sys.stderr)
            sys.exit(1)
        try:
            config = apply_derived_defaults(config)
        except (KeyError, ValueError) as e:
            print(f"Error in {compile_config_path}: {e}", file=sys.stderr)
            sys.exit(1)

        # Harnesses whose native role resolution does not load agent personas
        # (e.g. Antigravity) set `agents_as_skills: true` in compile.json: each
        # core/agents/<name>.md compiles to skills/<name>/SKILL.md instead.
        agents_as_skills = config.get("agents_as_skills") is True
        core_skill_names = set()
        core_skills_dir = os.path.join(core_dir, "skills")
        if os.path.isdir(core_skills_dir):
            core_skill_names = {
                d for d in os.listdir(core_skills_dir)
                if os.path.isdir(os.path.join(core_skills_dir, d))
            }

        # Walk through the core/ template files
        for root, _, files in os.walk(core_dir):
            for file in files:
                if not file.endswith(".md"):
                    continue
                source_file = os.path.join(root, file)
                rel_path = os.path.relpath(source_file, core_dir)

                if agents_as_skills and os.path.dirname(rel_path) == "agents":
                    base_name = os.path.splitext(file)[0]
                    if base_name in core_skill_names:
                        print(
                            f"Error: {harness}: agent '{rel_path}' would compile to "
                            f"skills/{base_name}/SKILL.md, colliding with core skill "
                            f"'core/skills/{base_name}/'. Rename one of them.",
                            file=sys.stderr,
                        )
                        sys.exit(1)
                    dest_file = os.path.join(harness_marc_path, "skills", base_name, "SKILL.md")
                else:
                    dest_file = os.path.join(harness_marc_path, rel_path)

                compile_file(source_file, dest_file, config)

        # Native descriptors are source inputs too, never hand-maintained output.
        if config.get("agent_config_source"):
            descriptor_dir = os.path.join(core_dir, config["agent_config_source"])
            dest_dir = os.path.join(harness_marc_path, "agents")
            for name in sorted(os.listdir(descriptor_dir)):
                if name.endswith(".toml"):
                    os.makedirs(dest_dir, exist_ok=True)
                    shutil.copy2(os.path.join(descriptor_dir, name), os.path.join(dest_dir, name))

        # Per-harness model descriptors (origin: #385): dispatch_agent.py runs
        # from whichever plugin hosts the operator and reads
        # `agent-configs/<target>/<agent>.toml` next to its scripts/, so every
        # plugin ships the whole tree. Mirrored exactly (stale files removed).
        mirror_agent_configs(os.path.join(core_dir, "agent-configs"),
                             os.path.join(harness_marc_path, "agent-configs"))

        # Mirror core/scripts/ verbatim (byte-identical, no templating).
        core_scripts_dir = os.path.join(core_dir, "scripts")
        dest_scripts_dir = os.path.join(harness_marc_path, "scripts")
        sync_scripts(core_scripts_dir, dest_scripts_dir)

        # Compile core/hooks/hooks.spec.json into this harness's native
        # hooks/hooks.json (origin: #173, #170).
        compile_hooks(core_dir, harness_marc_path, config)

    print("\nPrompt compilation complete.")


def _tree_files(root):
    """{relative path: (kind, content, executable)} under `root`: bytes for a
    file, link target for a symlink (file or directory, recorded not
    followed). Ignores generated __pycache__."""
    out = {}
    for dirpath, dirnames, filenames in os.walk(root):
        keep = []
        for d in dirnames:
            path = os.path.join(dirpath, d)
            if os.path.islink(path):
                out[os.path.relpath(path, root)] = ("link", os.readlink(path), False)
            elif d != "__pycache__":
                keep.append(d)
        dirnames[:] = keep
        for name in filenames:
            path = os.path.join(dirpath, name)
            rel = os.path.relpath(path, root)
            if os.path.islink(path):
                out[rel] = ("link", os.readlink(path), False)
            else:
                with open(path, "rb") as f:
                    out[rel] = ("file", f.read(), bool(os.stat(path).st_mode & 0o111))
    return out


def _git_ignored(base_dir):
    """Set of git-ignored paths (relative to base_dir) under harnesses/, or an
    empty set when git is unavailable / not a checkout."""
    try:
        r = subprocess.run(
            ["git", "-C", base_dir, "ls-files", "--others", "--ignored",
             "--exclude-standard", "-z", "--", "harnesses"],
            capture_output=True, check=True)
    except (OSError, subprocess.CalledProcessError):
        return set()
    return {os.path.normpath(p) for p in r.stdout.decode("utf-8", "replace").split("\0") if p}


def check_all(base_dir):
    """Compile into a scratch copy and return the sorted list of files under
    harnesses/*/marc/ that differ from what core/ produces. Never writes to
    `base_dir` (#417). Stale-file detection only covers the trees the compiler
    cleans (harnesses/*/marc/ with a compile.json); extra files or symlinks
    elsewhere are not reported, same as the old gate."""
    harnesses_dir = os.path.join(base_dir, "harnesses")
    with tempfile.TemporaryDirectory(prefix="marc-compile-check-") as tmp:
        for name in ("core", "harnesses"):
            src = os.path.join(base_dir, name)
            if os.path.isdir(src):
                shutil.copytree(src, os.path.join(tmp, name), symlinks=True,
                                ignore=shutil.ignore_patterns("__pycache__"))
        with contextlib.redirect_stdout(io.StringIO()):
            compile_all(tmp)
        ignored = _git_ignored(base_dir)
        diffs = []
        for harness in sorted(os.listdir(harnesses_dir)):
            if not os.path.exists(os.path.join(harnesses_dir, harness, "marc", "compile.json")):
                continue
            rel_root = os.path.join("harnesses", harness, "marc")
            have = _tree_files(os.path.join(base_dir, rel_root))
            want = _tree_files(os.path.join(tmp, rel_root))
            # git-ignored local files (not in what core/ produces) are not drift
            have = {k: v for k, v in have.items()
                    if k in want or os.path.join(rel_root, k) not in ignored}
            for rel in sorted(set(have) | set(want)):
                if have.get(rel) != want.get(rel):
                    kind = "missing" if rel not in have else "stale" if rel not in want else "differs"
                    diffs.append(f"{os.path.join(rel_root, rel)} ({kind})")
        return diffs


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="Compile core/ templates into harnesses/*/marc/. With no "
                    "arguments, rewrites the compiled outputs in place.")
    parser.add_argument(
        "--check", action="store_true",
        help="compile into a temporary copy and exit 1 listing out-of-sync "
             "files; never writes to the tree")
    args = parser.parse_args(argv)
    base_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    if not args.check:
        compile_all(base_dir)
        return 0
    diffs = check_all(base_dir)
    if diffs:
        print("Compiled prompts are out of sync with core/ templates:", file=sys.stderr)
        for d in diffs:
            print(f"  {d}", file=sys.stderr)
        print("Run 'python3 scripts/compile_prompts.py' and commit the changes.", file=sys.stderr)
        return 1
    print("Compiled prompts are up to date.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
