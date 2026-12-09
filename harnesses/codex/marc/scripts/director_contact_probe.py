#!/usr/bin/env python3
"""Read-only contact discovery for the engineering director (issue #433).

Run on every resume and before contacting a team; stored bindings are caches.

Reports which harness CLIs are on PATH (with `--version`), which terminal
multiplexer is in use (environment markers; binaries on PATH or ~/.local/bin), whether Claude Code
cross-session messaging is available (CLI >= 2.1.224; >= 2.1.234 on native Windows), and proposes an ordered
contact-adapter list per harness plus an optional per-team binding.

Read-only by construction: it writes no file, opens no socket or network
connection, and runs no command except `<cli> --version` for the four harness
CLIs and, for a codex on PATH, `codex app-server --help` and `codex --help`, plus
`claude agents --help` and `agy --help` for capability flags (timeout 10s, no stdin, captured output; override with the env var
MARC_PROBE_TIMEOUT, a finite number in (0, 60] seconds, for tests). Only with the opt-in `--list-sessions`
it also runs the read-only `tmux ls` / `zellij list-sessions` (timeout 5s, no
stdin). It never sends a message. Pane-id environment values are reported as present/absent
only. It always exits 0, except 2 for an unknown harness in `--team`, or for a malformed
--team-domain / one naming a team not given via `--team`.
A binary found only in ~/.local/bin (not on PATH) is reported as `on_path: false,
found_in_user_bin: true` and is never executed: no `--version`, no session listing.
`send-message` is dropped when claude is not on PATH or is older than 2.1.224 (2.1.234 on native Windows); when
claude is on PATH but its version is unknown or unparsable (`claude_cross_session:
null`) it is kept as UNVERIFIED and the director must confirm with `ListAgents`.
Persisting a proposal is a separate, opt-in step done by the director.
"""
import argparse
import json
import math
import os
import re
import subprocess
import sys

SCHEMA = 3  # additive fields only (os_domain, capabilities, ...): schema stays 3
CROSS_SESSION_MIN = (2, 1, 224)
CROSS_SESSION_MIN_WINDOWS = (2, 1, 234)  # native Windows needs a newer claude (#507)
NOTIFY_WHEN_IDLE_MIN = (2, 1, 236)
OS_DOMAINS = ("linux", "wsl", "windows", "macos")
# adapters not documented to work across OS domains. SendMessage does not cross a
# WSL 2 <-> native Windows boundary on the same computer (documented). A pane is
# local to its domain and resume/steer read per-domain session stores or unix
# sockets (inferred, unverified): all are dropped for a cross-domain team, so
# only the inbox remains.
SAME_DOMAIN_ONLY = ("send-message", "multiplexer-interactive", "resume", "exec-resume",
                    "conversation-resume", "app-server-steer")

# harness name -> CLI binary
HARNESSES = {
    "claude-code": "claude",
    "codex": "codex",
    "copilot": "copilot",
    "antigravity": "agy",
}

# multiplexer name -> (activity env markers, binary, pane-id env)
MULTIPLEXERS = {
    "tmux": (("TMUX",), "tmux", "TMUX_PANE"),
    "zellij": (("ZELLIJ", "ZELLIJ_SESSION_NAME"), "zellij", "ZELLIJ_PANE_ID"),
    "screen": (("STY",), "screen", "WINDOW"),
    "wezterm": (("WEZTERM_PANE",), "wezterm", "WEZTERM_PANE"),
    "kitty": (("KITTY_WINDOW_ID",), "kitty", "KITTY_WINDOW_ID"),
}

LIST_SESSIONS_CMDS = {
    "tmux": ["tmux", "ls", "-F", "#{session_name}"],
    "zellij": ["zellij", "list-sessions", "--short", "--no-formatting"],
}
# exit-1 messages that mean "none running", not a failure (tmux, zellij)
# "error connecting to" counts only with "no such file or directory" (a missing
# socket); other causes such as "Permission denied" are real failures.
NO_SESSIONS = ("no server running", "no active zellij sessions")


ANSI = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")

ADAPTER_ORDER = {
    "claude-code": ["send-message", "multiplexer-interactive", "resume", "inbox"],
    "codex": ["multiplexer-interactive", "exec-resume", "inbox"],
    "copilot": ["multiplexer-interactive", "resume", "inbox"],
    "antigravity": ["multiplexer-interactive", "conversation-resume", "inbox"],
}

ADAPTER_HELP = {
    "app-server-steer": "techlead must run `codex --remote <restricted unix socket, or ws served with codex app-server --listen ... --ws-auth ...>` (client token: --remote-auth-token-env); MESSAGE-ONLY: record the techlead threadId in the binding, verify it via thread/loaded/list, then turn/steer {threadId, expectedTurnId (observed in-progress turn), input} or turn/start {threadId, input}; allowed/forbidden fields: see eng-director operations.md; answer server requests only with deny/decline or error, never a grant; only turn/steer is verified live (turn/start, approval routing unverified); no recorded threadId = do not send; experimental",
    "send-message": "ListAgents/SendMessage to a session addressed by display name (cross-session messaging; needs claude >= 2.1.224, >= 2.1.234 on native Windows; if claude_cross_session is null the version is unknown, so unverified: confirm with ListAgents)",
    "multiplexer-interactive": "start the harness interactively in a detected multiplexer pane (claude: add --name <team>); type-in only to an explicit, verified pane id",
    "resume": "claude --resume <name|id>  |  copilot --resume <id>  (only after verified exit)",
    "exec-resume": 'codex exec resume <id> "<prompt>"  (only after verified exit)',
    "conversation-resume": "agy --conversation <id>  (only after verified exit)",
    "inbox": "file or tracker-comment inbox; durable record, never wakes an idle session",
}

# Capability notes (reported under `capabilities`; not contact adapters).
CAPABILITY_HELP = {
    "codex_queue": "codex queue --thread <uuid|name> --message <text> [--resume]: exit 0 is NOT an ACK (--resume failure is only a warning); read completion from the rollout (#487). Gated by the Delivery and idle sessions rules in the eng-director operations reference and a verified thread id. `codex mcp-server` was removed upstream (replaced by app-server): never a channel",
    "claude_agents_json": "claude agents --json: verifiable inventory of active sessions (add --all for completed); SendMessage gives the sender no ACK, so confirm via this inventory or the receiver's reply",
    "claude_notify_when_idle": "notify_when_idle (claude >= 2.1.236): the only documented peer-completion signal; one-shot, local to the same OS domain; not verifiable from --help, version-gated only",
    "agy_stream_json": "agy -p --output-format/--input-format stream-json (conversation_id on every event), `agy acp` and hooks carrying conversationId: only for agy processes mARC itself starts; an already-running interactive agy techlead has no documented native contact (use multiplexer or inbox)",
}


def none_running(msg):
    msg = msg.lower()
    return (any(m in msg for m in NO_SESSIONS)
            or ("error connecting to" in msg and "no such file or directory" in msg))


def probe_timeout():
    try:
        t = float(os.environ.get("MARC_PROBE_TIMEOUT", "10"))
    except ValueError:
        return 10.0
    return t if math.isfinite(t) and 0 < t <= 60 else 10.0


def find_binary(name):
    """PATH only: the sole kind of binary this probe ever executes.

    Walks only absolute PATH entries, never the cwd: an empty or relative entry
    would resolve there, where an untrusted checkout could plant a binary, and
    `shutil.which` on Windows implicitly tries the cwd first. On Windows only
    .COM/.EXE/.BAT/.CMD from PATHEXT count. Returns the first regular file that
    is executable (POSIX) or exists (Windows).
    """
    entries = [e for e in os.environ.get("PATH", os.defpath).split(os.pathsep)
               if e and os.path.isabs(e)]
    win = sys.platform == "win32"
    names = [name]
    if win:
        # Never the bare name on Windows: npm installs an extensionless shell
        # script next to `<name>.cmd`, which Windows cannot run (REV-9/SEC-7, #512).
        allowed = (".COM", ".EXE", ".BAT", ".CMD")
        if os.path.splitext(name)[1].upper() in allowed:
            names = [name]
        else:
            pathext = os.environ.get("PATHEXT") or ";".join(allowed)
            names = [name + x.lower() for x in pathext.split(";") if x.upper() in allowed]
    for d in entries:
        for n in names:
            c = os.path.join(d, n)
            if os.path.isfile(c) and (win or os.access(c, os.X_OK)):
                return c
    return None


def _local_bin(name):
    p = os.path.join(os.path.expanduser("~/.local/bin"), name)
    return p if os.path.isfile(p) and os.access(p, os.X_OK) else None


def parse_version(text):
    m = re.search(r"(\d+)\.(\d+)\.(\d+)", text or "")
    return tuple(int(x) for x in m.groups()) if m else None


def cli_version(path):
    try:
        r = RUNNER(
            [path, "--version"], stdin=subprocess.DEVNULL, capture_output=True,
            text=True, timeout=probe_timeout(), check=False,
        )
    except Exception:
        return None
    if r.returncode != 0:
        return None
    out = (r.stdout or r.stderr or "").strip().splitlines()
    return out[0].strip() if out else None


# Injectable for tests; every command this probe runs goes through it.
RUNNER = subprocess.run
_HELP_CACHE = {}


def cli_help(path, *args):
    """Help text of `<path> <args> --help`, or None on any failure. Read-only.

    Cached per (path, args): each `<cli> --help` runs at most once per process.
    """
    key = (path, args)
    if key not in _HELP_CACHE:
        _HELP_CACHE[key] = _run_help(path, args)
    return _HELP_CACHE[key]


def _run_help(path, args):
    try:
        r = RUNNER(
            [path, *args, "--help"], stdin=subprocess.DEVNULL, capture_output=True,
            text=True, timeout=probe_timeout(), check=False,
        )
    except Exception:
        return None
    return (r.stdout + r.stderr) if r.returncode == 0 else None


def codex_app_server(path):
    """True/False from help text only (never starts or connects); None on failure."""
    server = cli_help(path, "app-server")
    if server is None:
        return None
    top = cli_help(path)
    if top is None:
        return None
    return "--listen" in server and "--remote" in top


def detect_os_domain(env, platform_name=None, proc_version=None):
    """linux | wsl | windows | macos (None if unrecognised). Pure; no commands run.

    WSL: WSL env vars (preferred), else a Linux kernel whose /proc/version mentions
    "microsoft". Known limit: a container on a WSL 2 kernel (e.g. Docker Desktop)
    has no WSL env vars but reads "microsoft" there, so it reports `wsl` though it
    is its own domain for SendMessage; set `--team-domain` explicitly in that case.
    """
    plat = sys.platform if platform_name is None else platform_name
    if plat.startswith(("win", "cygwin", "msys")):
        return "windows"
    if plat == "darwin":
        return "macos"
    if plat.startswith("linux"):
        if env.get("WSL_DISTRO_NAME") or env.get("WSL_INTEROP"):
            return "wsl"
        if proc_version is None:
            try:
                with open("/proc/version", encoding="utf-8", errors="replace") as f:
                    proc_version = f.read(4096)
            except OSError:
                proc_version = ""
        return "wsl" if "microsoft" in proc_version.lower() else "linux"
    return None


def help_has(path, args, pattern):
    """True/False from help text only; None when help is unavailable.

    `pattern` is a multiline regex, so callers anchor on usage lines, subcommand
    rows and whole-word flags (an unknown subcommand makes some CLIs fall back to
    their top-level help with exit 0, which must not count as a match).
    """
    text = cli_help(path, *args)
    return None if text is None else re.search(pattern, text, re.M) is not None


def build_capabilities(harnesses, claude_version):
    """Help/version-derived capability flags; True/False/None (unknown)."""
    caps = {}
    codex, claude, agy = harnesses["codex"], harnesses["claude-code"], harnesses["antigravity"]
    cp, clp, ap = find_binary("codex"), find_binary("claude"), find_binary("agy")
    caps["codex_queue"] = help_has(cp, (), r"^\s+queue\s") if codex["on_path"] and cp else None
    caps["claude_agents_json"] = ((help_has(clp, ("agents",), r"^Usage: claude agents\b")
                                  and help_has(clp, ("agents",), r"^\s+--json(?![\w-])"))
                                  if claude["on_path"] and clp else None)
    caps["claude_notify_when_idle"] = (None if claude_version is None
                                       else claude_version >= NOTIFY_WHEN_IDLE_MIN)
    caps["agy_stream_json"] = (help_has(ap, (), r"(?<![\w-])stream-json(?![\w-])")
                               if agy["on_path"] and ap else None)
    caps["agy_acp"] = help_has(ap, (), r"^\s+acp\s") if agy["on_path"] and ap else None
    return caps


def host_harness(env):
    if env.get("CODEX_PROJECT_DIR") or env.get("CODEX_THREAD_ID"):
        return "codex"
    if env.get("CLAUDECODE") or env.get("CLAUDE_CODE_ENTRYPOINT"):
        return "claude-code"
    return None


def detect_multiplexer(env):
    active = None
    available = []
    pane = False
    for name, (markers, binary, pane_env) in MULTIPLEXERS.items():
        if find_binary(binary) or _local_bin(binary):
            available.append(name)
        if active is None and any(env.get(m) for m in markers):
            active = name
            pane = bool(env.get(pane_env))
    return active, available, pane


def list_sessions(available):
    out = {}
    for name, cmd in LIST_SESSIONS_CMDS.items():
        if name not in available:
            continue
        path = find_binary(name)
        if not path:  # user-bin-only binaries are never executed
            continue
        cmd = [path] + cmd[1:]
        try:
            r = RUNNER(cmd, stdin=subprocess.DEVNULL, capture_output=True,
                       text=True, timeout=5, check=False)
        except Exception as e:
            out[name] = {"sessions": [], "error": type(e).__name__}
            continue
        if r.returncode != 0:
            msg = r.stderr + r.stdout
            if none_running(msg):
                out[name] = {"sessions": []}
                continue
            out[name] = {"sessions": [], "error": f"exit {r.returncode}"}
            continue
        lines = [ANSI.sub("", ln).strip() for ln in r.stdout.splitlines()]
        out[name] = {"sessions": [ln for ln in lines if ln]}
    return out


def team_entry(name, harness, adapters, own_domain, team_domain):
    """Per-team binding; drops same-domain-only adapters across OS domains."""
    entry = {"name": name, "harness": harness, "adapters": adapters[harness]}
    if team_domain is not None:
        entry["domain"] = team_domain
        # fail closed: an unknown own domain counts as cross-domain
        if own_domain is None or team_domain != own_domain:
            entry["adapters"] = [a for a in adapters[harness] if a not in SAME_DOMAIN_ONLY]
            entry["cross_domain"] = True
            entry["note"] = ("different OS domain: Claude SendMessage, pane type-in and resume/steer "
                             "do not cross it; use the inbox")
            if own_domain is None:
                entry["warning"] = "probe OS domain unknown: team treated as cross-domain"
    return entry


def build(teams, with_sessions=False, team_domains=None):
    env = os.environ
    team_domains = team_domains or {}
    os_domain = detect_os_domain(env)
    harnesses = {}
    for name, binary in HARNESSES.items():
        path = find_binary(binary)
        harnesses[name] = {"on_path": bool(path), "version": cli_version(path) if path else None}
        if not path and _local_bin(binary):
            harnesses[name]["found_in_user_bin"] = True
    codex = harnesses["codex"]
    codex["app_server"] = codex_app_server(find_binary("codex")) if codex["on_path"] else None
    active, available, pane = detect_multiplexer(env)
    parsed = parse_version(harnesses["claude-code"]["version"])
    cross_min = CROSS_SESSION_MIN_WINDOWS if os_domain == "windows" else CROSS_SESSION_MIN
    cross = None if parsed is None else parsed >= cross_min
    use_mux = bool(active or available)
    adapters = {}
    for name, order in ADAPTER_ORDER.items():
        adapters[name] = [a for a in order
                          if not (a == "send-message" and (cross is False or not harnesses["claude-code"]["on_path"]))
                          and not (a == "multiplexer-interactive" and not use_mux)]
    if codex["app_server"] is True:
        adapters["codex"].insert(0, "app-server-steer")
    caps = build_capabilities(harnesses, parsed)
    sessions = None
    if with_sessions:
        res = list_sessions(available)
        sessions = {n: res.get(n, {}).get("sessions", []) for n in LIST_SESSIONS_CMDS}
        errs = {n: v["error"] for n, v in res.items() if "error" in v}
        if errs:
            sessions["error"] = "; ".join(f"{n}: {e}" for n, e in errs.items())
    return {
        "schema": SCHEMA,
        "host_harness": host_harness(env),
        "harnesses": harnesses,
        "multiplexer": {"active": active, "available": available, "pane_id_env_present": pane,
                        "sessions": sessions},
        "claude_cross_session": cross,
        "adapters": adapters,
        "adapter_help": ADAPTER_HELP,
        "claude_address_hint": "address = session display name (--name / /rename), not the --remote-control name",
        "rediscover": "re-run on every resume and before contact; stored bindings are caches",
        "os_domain": os_domain,
        "capabilities": caps,
        "capability_help": CAPABILITY_HELP,
        "domain_note": "Claude SendMessage and pane type-in never cross OS domains (WSL 2 <-> native Windows on one computer): use the inbox instead",
        "teams": [team_entry(n, h, adapters, os_domain, team_domains.get(n)) for n, h in teams],
        "persist": {
            "written": False,
            "note": "proposal only; persist via opt-in after showing content and destination",
        },
    }


def main(argv=None):
    ap = argparse.ArgumentParser(description="Read-only contact-adapter discovery (#433).")
    ap.add_argument("--team", action="append", default=[], metavar="NAME=HARNESS",
                    help="propose a binding for a team (repeatable)")
    ap.add_argument("--team-domain", action="append", default=[], metavar="NAME=DOMAIN",
                    help="OS domain of a team (linux|wsl|windows|macos); cross-domain drops send-message")
    ap.add_argument("--list-sessions", action="store_true",
                    help="opt-in: run read-only tmux/zellij session listing")
    ap.add_argument("--json", action="store_true", help="JSON output (default)")
    args = ap.parse_args(argv)
    teams = []
    for spec in args.team:
        name, sep, harness = spec.partition("=")
        if not sep or not name or harness not in HARNESSES:
            print(f"error: --team expects NAME=HARNESS with HARNESS in {sorted(HARNESSES)}: {spec!r}",
                  file=sys.stderr)
            return 2
        teams.append((name, harness))
    team_domains = {}
    for spec in args.team_domain:
        name, sep, dom = spec.partition("=")
        if not sep or not name or dom not in OS_DOMAINS:
            print(f"error: --team-domain expects NAME=DOMAIN with DOMAIN in {list(OS_DOMAINS)}: {spec!r}",
                  file=sys.stderr)
            return 2
        if name not in {n for n, _ in teams}:
            print(f"error: --team-domain names a team not given via --team: {name!r}", file=sys.stderr)
            return 2
        team_domains[name] = dom
    print(json.dumps(build(teams, args.list_sessions, team_domains), indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
