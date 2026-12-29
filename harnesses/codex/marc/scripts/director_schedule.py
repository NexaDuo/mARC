#!/usr/bin/env python3
"""Bounded scheduled-review adapter for the engineering director (issue #487).

The OS clock (cron / systemd timer / schtasks) runs `fire`; this script never
loops, never starts a daemon and never installs a schedule: `plan` only PRINTS
the backend entry. One `fire` is one short run that sends at most one
coordination message and records `enqueued` at most. Delivery, start and
completion are advanced only by `observe`, from transcript evidence carrying the
request ref. Exit 0 from a send, a PID or a created schedule is never proof.

Each ref is exec'd at most once (a missed delivery is accepted, a duplicate is not).
Request states: never sent (terminal, non-blocking): target_changed, unsupported,
target_missing, plan_changed, not_sent. Outstanding (block new sends): enqueued,
unconfirmed, received, review_started. Final (non-blocking, `observe` only adds
late_received / late_completed annotations): completed, resolved (owner),
stale_unconfirmed (outstanding for more than stale_after_windows windows).
Two consecutive stale refs with no evidence set the schedule to `stalled`.

State lives in `--state-dir` (no default; refused inside a plugin root or the
~/.claude/plugins cache; an existing dir must be owned by us and not group/world
writable; POSIX dirs 0700 and files 0600, Windows private ACL; links refused). Stored: the plan (prompt,
scope, binding, sha256 of the message template and every bound), refs and states.
Never stored or printed: transcripts, secrets. `fire` re-checks the hash and
refuses (`plan_changed`) on mismatch. Test hook: `--now ISO` / MARC_SCHEDULE_NOW.
"""
import argparse
import base64
import hashlib
import datetime as dt
import json
import os
import re
import shlex
import stat
import subprocess
import sys
import time
import uuid
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import director_contact_probe as probe  # noqa: E402  (read-only helpers, reused)

SCRIPT = os.path.abspath(__file__)
PLUGIN_ROOT = os.path.dirname(os.path.dirname(os.path.realpath(__file__)))
# every pattern is used with fullmatch (a `$` anchor would accept a trailing newline)
ID_RE = re.compile(r"[A-Za-z0-9_-]{1,64}")
THREAD_RE = re.compile(r"(?!-)(?!\.+\Z)[A-Za-z0-9._-]{1,128}")
UUID_RE = re.compile(r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}")
ROLLOUT_RE = re.compile(r"rollout-\d{4}-\d{2}-\d{2}T\d{2}-\d{2}-\d{2}-(" + UUID_RE.pattern + ")")
SPEC_RE = {"cron": re.compile(r"[A-Za-z0-9*/,@ -]{1,100}"),
           "systemd": re.compile(r"[A-Za-z0-9*/,:.~ -]{1,100}"),
           "schtasks": re.compile(r"[A-Za-z0-9/:_ -]{1,100}")}
REF_RE = re.compile(r"r-[0-9a-f]{12}")
NEVER_SENT = {"target_changed", "unsupported", "target_missing", "plan_changed", "not_sent"}
OUTSTANDING = {"enqueued", "unconfirmed", "received", "review_started"}
FINAL = {"completed", "resolved", "stale_unconfirmed"}
RANK = {"enqueued": 0, "unconfirmed": 0, "received": 1, "review_started": 2, "completed": 3}
MAX_PROMPT = 500
KEEP_REQUESTS = 50
_WINDOWS = os.name == "nt"


class Refused(Exception):
    pass


# ---------------------------------------------------------------- time / io
def now_utc(args):
    raw = getattr(args, "now", None) or os.environ.get("MARC_SCHEDULE_NOW")
    return parse_ts(raw) if raw else dt.datetime.now(dt.timezone.utc)


def parse_ts(s):
    t = dt.datetime.fromisoformat(s.replace("Z", "+00:00"))
    if t.tzinfo is None:
        raise Refused(f"timestamp needs an explicit offset: {s!r}")
    return t.astimezone(dt.timezone.utc)


def iso(t):
    return t.astimezone(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def out(obj):
    print(json.dumps(obj, indent=2, sort_keys=True))


def check_sid(sid):
    if not isinstance(sid, str) or not ID_RE.fullmatch(sid):
        raise Refused(f"bad schedule id {sid!r}")
    if _WINDOWS and re.fullmatch(r"CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9]", sid, re.IGNORECASE):
        raise Refused(f"bad schedule id {sid!r}")
    return sid


def is_plugin_root(d):
    """Only a real plugin root (has a manifest), not any dir that holds a scripts/ copy."""
    return any(os.path.exists(os.path.join(d, m)) for m in (".claude-plugin", "plugin.json", "compile.json"))


def _is_link(path):
    """Recognize Windows junctions and other reparse points as well as symlinks."""
    try:
        info = path.lstat()
    except (FileNotFoundError, NotADirectoryError):
        return False
    return stat.S_ISLNK(info.st_mode) or bool(
        getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT)


_WINDOWS_PRIVATE_ACL = r"""
$ErrorActionPreference = 'Stop'
$identity = [System.Security.Principal.WindowsIdentity]::GetCurrent()
$user = $identity.User.Value
$administrators = 'S-1-5-32-544'
$principal = [System.Security.Principal.WindowsPrincipal]::new($identity)
$isAdministrator = $principal.IsInRole([System.Security.Principal.WindowsBuiltInRole]::Administrator)
$trusted = @($user, 'S-1-5-18', $administrators, 'S-1-3-4')
if ($env:MARC_SCHEDULE_ACL_FILE -eq '1') {
    $acl = [System.IO.File]::GetAccessControl($env:MARC_SCHEDULE_ACL_PATH)
} else {
    $acl = [System.IO.Directory]::GetAccessControl($env:MARC_SCHEDULE_ACL_PATH)
}
$descriptor = [System.Security.AccessControl.RawSecurityDescriptor]::new(
    $acl.GetSecurityDescriptorBinaryForm(), 0)
$owner = $descriptor.Owner.Value
if (($owner -ne $user -and -not ($owner -eq $administrators -and $isAdministrator)) `
    -or $null -eq $descriptor.DiscretionaryAcl) { exit 1 }
foreach ($ace in $descriptor.DiscretionaryAcl) {
    if ($ace -isnot [System.Security.AccessControl.CommonAce] -or $ace.IsCallback) { exit 1 }
    $sid = $ace.SecurityIdentifier.Value
    # CREATOR OWNER is a placeholder inherited as the new object's verified owner.
    if ($sid -eq 'S-1-3-0' -and ($ace.AceFlags -band [System.Security.AccessControl.AceFlags]::InheritOnly)) { continue }
    if ($ace.AceQualifier -eq 'AccessAllowed' -and $sid -notin $trusted) { exit 1 }
}
exit 0
"""


def _windows_powershell():
    import ctypes

    directory = ctypes.create_unicode_buffer(32768)
    length = ctypes.windll.kernel32.GetSystemDirectoryW(directory, len(directory))
    if not 0 < length < len(directory):
        raise Refused("cannot locate Windows PowerShell to verify the state ACL")
    return Path(directory.value) / "WindowsPowerShell" / "v1.0" / "powershell.exe"


def _check_windows_acl(path, *, file=False):
    powershell = _windows_powershell()
    env = dict(os.environ, MARC_SCHEDULE_ACL_PATH=str(path.absolute()),
               MARC_SCHEDULE_ACL_FILE="1" if file else "0")
    try:
        result = subprocess.run(
            [str(powershell), "-NoProfile", "-NonInteractive", "-Command", _WINDOWS_PRIVATE_ACL],
            env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=10,
        )
    except (OSError, subprocess.TimeoutExpired) as error:
        raise Refused(f"cannot verify private Windows state at {path.name!r}") from error
    if result.returncode:
        raise Refused(f"state path {path.name!r} requires a private Windows ACL")


def _check_private_dir(path):
    if _WINDOWS:
        _check_windows_acl(path)
        return
    info = path.stat()
    if (hasattr(os, "getuid") and info.st_uid != os.getuid()) or info.st_mode & 0o022:
        raise Refused(f"state dir {path.name!r} must be owned by you and not group/world-writable")


def state_dir(args, create=False):
    if not args.state_dir:
        raise Refused("--state-dir is required")
    check_path("--state-dir", args.state_dir)
    p = Path(args.state_dir).expanduser()
    real = os.path.realpath(p)
    plugin_cache = os.path.realpath(os.path.expanduser("~/.claude/plugins"))
    bads = [plugin_cache] + ([PLUGIN_ROOT] if is_plugin_root(PLUGIN_ROOT) else [])
    for bad in bads:
        if real == bad or real.startswith(bad + os.sep):
            raise Refused("state dir must be a private workspace, not the plugin tree/cache")
    for directory in (p, p / "schedules"):
        if _is_link(directory):
            raise Refused("state dir or schedules dir is a symlink or reparse point")
        if create and not directory.exists():
            directory.mkdir(mode=0o700, parents=directory == p, exist_ok=True)
        if directory.exists():
            if not directory.is_dir() or _is_link(directory):
                raise Refused("expected a private, non-linked state directory")
            _check_private_dir(directory)
    return p


def sched_path(sd, sid):
    return sd / "schedules" / f"{check_sid(sid)}.json"


def load(sd, sid):
    p = sched_path(sd, sid)
    if _is_link(p):
        raise Refused(f"state file is a symlink: {sid}")
    if not p.is_file():
        raise Refused(f"unknown schedule {sid}")
    if _WINDOWS:
        _check_windows_acl(p, file=True)
    return json.loads(p.read_text())


def _replace_state(tmp, path):
    for attempt in range(5):
        try:
            os.replace(tmp, path)
            return
        except PermissionError as error:
            if not _WINDOWS or getattr(error, "winerror", None) not in (5, 32, 33):
                raise
            if attempt == 4:
                raise Refused("state file remained busy or inaccessible during atomic replacement") from error
            time.sleep(0.05)


def save(sd, rec):
    p = sched_path(sd, rec["id"])
    if _is_link(p):
        raise Refused("state file is a symlink")
    tmp = p.with_name(f"{p.name}.tmp{os.getpid()}")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0), 0o600)
    try:
        with os.fdopen(fd, "w") as fh:
            if _WINDOWS:
                _check_windows_acl(tmp, file=True)
            fh.write(json.dumps(rec, indent=2, sort_keys=True))
            fh.flush()
            os.fsync(fh.fileno())
        _replace_state(tmp, p)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
    try:
        dfd = os.open(p.parent, os.O_RDONLY)
        try:
            os.fsync(dfd)
        finally:
            os.close(dfd)
    except OSError:
        pass


def _open_lock(path):
    flags = os.O_RDWR | os.O_CREAT
    if not _WINDOWS:
        return os.open(path, flags | os.O_NOFOLLOW, 0o600)
    if _is_link(path):
        raise Refused("lock file is a symlink or reparse point")
    try:
        return os.open(path, flags | os.O_EXCL, 0o600)
    except FileExistsError:
        pass

    # Existing locks are opened without creation or truncation and checked
    # before the byte lock. A vanished/replaced pathname cannot create a target.
    old = path.lstat()
    if (not stat.S_ISREG(old.st_mode) or old.st_nlink != 1
            or getattr(old, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT):
        raise Refused("lock file is not an ordinary private file")
    fd = os.open(path, os.O_RDWR)
    try:
        opened, current = os.fstat(fd), path.lstat()
        if (opened.st_nlink != 1 or not old.st_ino or not stat.S_ISREG(opened.st_mode)
                or getattr(current, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
                or not (os.path.samestat(old, opened) and os.path.samestat(opened, current))):
            raise Refused("lock file changed while opening")
    except BaseException:
        os.close(fd)
        raise
    return fd


class Lock:
    """Non-blocking inter-process lock per schedule (flock; msvcrt on Windows)."""

    def __init__(self, sd, sid):
        check_sid(sid)  # validate BEFORE any filesystem operation
        self.dir = sd / "schedules"
        self.path = self.dir / f"{sid}.lock"
        self.fh = None

    def __enter__(self):
        if _is_link(self.dir) or not self.dir.is_dir():
            raise Refused("unknown schedule (no schedules dir)")
        try:
            fd = _open_lock(self.path)
        except OSError as error:
            raise Refused("could not safely open the schedule lock") from error
        self.fh = os.fdopen(fd, "r+b")
        try:
            if _WINDOWS:
                import msvcrt
                self.fh.seek(0)
                msvcrt.locking(self.fh.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(self.fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            self.fh.close()
            raise Refused("lock_held: another run owns this schedule")
        return self

    def __exit__(self, *a):
        self.fh.close()  # closing releases the lock


def set_state(req, state, t, note=None):
    req["state"] = state
    req["updated_at"] = iso(t)
    h = {"at": iso(t), "state": state}
    if note:
        h["note"] = note
    req.setdefault("history", []).append(h)


def is_pending(req):
    return req["state"] in OUTSTANDING


def stale_after(rec):
    return rec["stale_after_windows"] * rec["window_seconds"]


def trailing_stale(rec):
    """Consecutive most-recent sent refs that went stale with no evidence (computed, not stored)."""
    n = 0
    for r in reversed(rec["requests"]):
        if r["state"] in NEVER_SENT:
            continue
        evidence = any(h.get("state") in ("received", "review_started") for h in r.get("history", []))
        if r["state"] == "stale_unconfirmed" and not (
                evidence or r.get("late_received") or r.get("late_completed") or r.get("owner_ack")):
            n += 1
        else:
            break
    return n


# ---------------------------------------------------------------- discover
def discover():
    res = {"schema": 1, "read_only": True,
           "native_scheduler": {"claude-code": "unknown", "codex": "unknown"},
           "note": "unknown is not supported; this command never runs queue/exec, only --version and --help"}
    cpath = probe.find_binary("codex")
    codex = {"on_path": bool(cpath), "version": None, "queue": "unknown", "queue_resume": "unknown"}
    if cpath:
        codex["version"] = probe.cli_version(cpath)
        helptext = probe.cli_help(cpath, "queue")
        if helptext is not None:
            codex["queue"] = "present" if "--thread" in helptext and "--message" in helptext else "unknown"
            codex["queue_resume"] = "listed" if "--resume" in helptext else "absent"
        codex["caveat"] = ("a failed --resume only warns and the command still exits 0; "
                           "delivery is unproven until observed")
    cl = probe.find_binary("claude")
    res["harnesses"] = {
        "codex": codex,
        "claude-code": {"on_path": bool(cl), "version": probe.cli_version(cl) if cl else None,
                        "external_sender": "none (unsupported: no CLI send to a live session)"},
    }
    return res


# ---------------------------------------------------------------- plan
def _windows_preview_shell():
    if os.name != "nt":
        return r"<Windows-system-directory>\WindowsPowerShell\v1.0\powershell.exe"
    import ctypes

    directory = ctypes.create_unicode_buffer(32768)
    length = ctypes.windll.kernel32.GetSystemDirectoryW(directory, len(directory))
    if not 0 < length < len(directory):
        raise Refused("cannot locate system Windows PowerShell")
    path = os.path.join(directory.value, "WindowsPowerShell", "v1.0", "powershell.exe")
    if not re.fullmatch(r"[A-Za-z]:\\[A-Za-z0-9_.\\-]+", path):
        raise Refused("system PowerShell path cannot be used safely in a shared cmd/PowerShell preview")
    return path


def _windows_command_preview(argv):
    """Render a printable command that sends literal argv through either Windows shell."""
    # Keep user path characters out of the PowerShell source, including
    # Unicode quote characters that PowerShell treats as string delimiters.
    exe = base64.b64encode(argv[0].encode("utf-16-le")).decode("ascii")
    args = base64.b64encode(subprocess.list2cmdline(argv[1:]).encode("utf-16-le")).decode("ascii")
    script = (
        "$ErrorActionPreference = 'Stop'\n"
        "$start = New-Object System.Diagnostics.ProcessStartInfo\n"
        f"$exe = [Text.Encoding]::Unicode.GetString([Convert]::FromBase64String('{exe}'))\n"
        "$start.FileName = if ([IO.Path]::IsPathRooted($exe)) { $exe } "
        "else { [IO.Path]::Combine([Environment]::SystemDirectory, $exe) }\n"
        f"$start.Arguments = [Text.Encoding]::Unicode.GetString([Convert]::FromBase64String('{args}'))\n"
        "$start.UseShellExecute = $false\n"
        "$child = [Diagnostics.Process]::Start($start)\n"
        "try { $child.WaitForExit(); exit $child.ExitCode } finally { $child.Dispose() }\n"
    )
    token = base64.b64encode(script.encode("utf-16-le")).decode("ascii")
    return f"{_windows_preview_shell()} -NoProfile -NonInteractive -EncodedCommand {token}"


def backend_lines(sid, spec, backend, tz, sd, binding_path):
    """Render a schedule without executing or installing it."""
    if not SPEC_RE[backend].fullmatch(spec or ""):
        raise Refused(f"backend spec has characters not allowed for {backend}")
    argv = ["python3", SCRIPT, "fire", "--schedule", sid, "--state-dir", str(sd), "--binding", binding_path]
    if backend == "cron":
        cmd = " ".join(shlex.quote(a) for a in argv).replace("%", "\\%")
        return {"install": f"CRON_TZ={tz}\n{spec} {cmd}",
                "remove": f"delete the crontab line containing 'fire --schedule {sid}'"}
    if backend == "systemd":
        cmd = " ".join(shlex.quote(a) for a in argv)
        return {"install": f"systemd-run --user --unit=marc-review-{sid} "
                           f"--on-calendar={shlex.quote(spec + ' ' + tz)} {cmd}",
                "remove": f"systemctl --user stop marc-review-{sid}.timer"}
    schedule_flags = {"/sc", "/mo", "/d", "/m", "/i", "/st", "/ri", "/et",
                      "/du", "/k", "/sd", "/ed", "/delay", "/ec"}
    spec_args = spec.split()
    if any(arg.startswith(("/", "-")) and arg.lower() not in schedule_flags for arg in spec_args):
        raise Refused("schtasks backend spec accepts only scheduling options")
    python = os.path.abspath(sys.executable) if os.name == "nt" else "python.exe"
    cmd = subprocess.list2cmdline([python, *argv[1:]])
    if re.search(r"%[^%]+%", cmd):
        raise Refused("schtasks may expand environment variables between two separated percent signs in the action")
    units = len(cmd.encode("utf-16-le")) // 2
    if os.name == "nt" and units > 261:
        sizes = ", ".join(f"{name} {len(value.encode('utf-16-le')) // 2}" for name, value in
                          (("Python", python), ("script", SCRIPT), ("state", str(sd)), ("binding", binding_path)))
        raise Refused(f"schtasks /TR is {units} UTF-16 code units (limit 261; path lengths: {sizes})")
    install_argv = ["schtasks.exe", "/Create", "/TN", f"marc-review-{sid}", *spec_args, "/TR", cmd]
    remove_argv = ["schtasks.exe", "/Delete", "/TN", f"marc-review-{sid}", "/F"]
    note = "schtasks uses the Windows machine's local time."
    if os.name != "nt":
        note += " Reprint on native Windows before use to bind the local interpreter and validate the action length."
    return {"install": _windows_command_preview(install_argv), "remove": _windows_command_preview(remove_argv),
            "install_argv": install_argv, "remove_argv": remove_argv, "note": note}


def check_path(name, s):
    if not isinstance(s, str) or not s or not s.isprintable():
        raise Refused(f"{name} must be one printable line (no newline, tab or control chars)")


def check_text(name, s, cap):
    if not isinstance(s, str) or not s.strip() or len(s) > cap:
        raise Refused(f"{name} must be 1..{cap} chars")
    if not s.isprintable():
        raise Refused(f"{name} must be one printable line (no newline or control chars)")
    if "[marc-review" in s.lower():
        raise Refused(f"{name} must not contain the [marc-review marker")


def check_bounds(window, stale, runtime):
    if not (isinstance(window, int) and 60 <= window <= 7 * 86400):
        raise Refused("window_seconds must be 60..604800")
    if not (isinstance(stale, int) and 1 <= stale <= 5):
        raise Refused("stale_after_windows must be 1..5")
    if not (isinstance(runtime, int) and 10 <= runtime <= 600):
        raise Refused("max_runtime must be 10..600")


def template_hash(rec):
    b = rec["binding"]
    payload = json.dumps({"msg": build_message(rec, "<ref>"), "thread": b["thread_id"],
                          "server": b["server"], "harness": b["harness"], "owner": b.get("owner"),
                          "resume": bool(rec.get("resume")), "expires_at": rec.get("expires_at"),
                          "window": rec.get("window_seconds"), "stale": rec.get("stale_after_windows"),
                          "runtime": rec.get("max_runtime")}, sort_keys=True)
    return hashlib.sha256(payload.encode()).hexdigest()


def validate_rec(rec):
    """Plan-time and fire-time content checks (state files are re-validated, not trusted)."""
    check_sid(rec.get("id"))
    b = rec["binding"]
    pat = UUID_RE if b.get("harness") == "codex" else THREAD_RE
    if not pat.fullmatch(str(b.get("thread_id"))):
        raise Refused("bad thread id (codex needs the conversation UUID)")
    if b.get("server") != "local":
        raise Refused("only the local server is supported (remote has no local transcript evidence)")
    check_text("prompt", rec.get("prompt"), MAX_PROMPT)
    check_text("scope title", title_of(rec.get("scope") or ""), 80)
    check_bounds(rec.get("window_seconds"), rec.get("stale_after_windows"), rec.get("max_runtime"))


def cmd_plan(args):
    sd = state_dir(args)
    for need in ("harness", "thread_id", "owner", "scope", "prompt", "timezone", "cadence", "expires_at",
                 "backend_spec", "binding"):
        if not getattr(args, need):
            raise Refused(f"--{need.replace('_', '-')} is required")
    if args.harness not in probe.HARNESSES:
        raise Refused(f"unknown harness {args.harness!r}")
    sid = check_sid(args.id or "sch-" + uuid.uuid4().hex[:8])
    try:
        import zoneinfo
        zoneinfo.ZoneInfo(args.timezone)
    except Exception:
        raise Refused(f"unknown timezone {args.timezone!r}")
    now = now_utc(args)
    exp = parse_ts(args.expires_at)
    if exp <= now:
        raise Refused("expires_at is not in the future")
    check_path("--binding", args.binding)
    lines = backend_lines(sid, args.backend_spec, args.backend, args.timezone,
                          os.path.realpath(os.path.expanduser(str(sd))), os.path.realpath(args.binding))
    rec = {
        "id": sid, "schema": 2, "status": "active", "created_at": iso(now),
        "binding": {"harness": args.harness, "thread_id": args.thread_id, "owner": args.owner,
                    "server": args.server},
        "resume": bool(args.resume_flag),
        "scope": args.scope, "prompt": args.prompt, "timezone": args.timezone,
        "cadence": args.cadence, "expires_at": iso(exp), "stale_after_windows": args.stale_after_windows,
        "max_runtime": args.max_runtime, "window_seconds": args.window_seconds,
        "budget_note": args.budget_note or "one short send per window; no LLM loop; no backlog sweep",
        "cancel_procedure": f"director_schedule.py cancel --schedule {sid} --state-dir <dir>; then: {lines['remove']}",
        "requests": [],
    }
    validate_rec(rec)
    rec["template_sha256"] = template_hash(rec)
    if args.write:
        if sched_path(sd, sid).exists():
            raise Refused(f"schedule {sid} already exists")
        state_dir(args, create=True)
        save(sd, rec)
    preview = {"schedule": rec, "written": bool(args.write), "backend": args.backend,
               "os_entry_install_after_opt_in": lines["install"], "os_entry_remove": lines["remove"],
               "installed": False, "print_only": True,
               "note": "print only; nothing was installed. Re-print after a plugin update (script path may change)."}
    if "install_argv" in lines:
        preview["os_entry_install_argv"] = lines["install_argv"]
        preview["os_entry_remove_argv"] = lines["remove_argv"]
        preview["note"] += " " + lines["note"]
    out(preview)
    return 0


# ---------------------------------------------------------------- send
def title_of(scope):
    return (scope.strip().splitlines() or [""])[0][:80]


def build_message(rec, ref):
    return (f"[marc-review {ref}] Scheduled review requested by the user. "
            f"Scope: {title_of(rec['scope'])}. {rec['prompt']} "
            "(coordination text only; grants no permission, model or approval change)")


AUTH_HINTS = ("approval required", "requires approval", "needs approval", "authorization required",
              "not authorized", "unauthorized", "login required", "please log in", "permission denied by policy")
CONN_HINTS = ("connection refused", "connection reset", "could not connect", "failed to connect",
              "network is unreachable", "no route to host", "connection closed", "econnrefused")


def send_codex(rec, ref, resume):
    """One exec per ref. Only a spawn failure proves nothing was sent (`not_sent`);
    anything after the spawn that is not a clean exit 0 is `unconfirmed`."""
    path = probe.find_binary("codex")
    if not path:
        return "not_sent", "codex_not_on_path"
    b = rec["binding"]
    cmd = [path, "queue", "--thread", b["thread_id"], "--message", build_message(rec, ref)]
    if resume:
        cmd.append("--resume")
    try:
        proc = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                stderr=subprocess.PIPE, text=True)
    except OSError as e:
        return "not_sent", type(e).__name__
    try:
        so, se = proc.communicate(timeout=rec["max_runtime"])
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.communicate()
        return "unconfirmed", "send_timeout"
    except OSError as e:
        return "unconfirmed", type(e).__name__
    blob = ((so or "") + "\n" + (se or "")).lower()
    if any(h in blob for h in AUTH_HINTS):
        return "unconfirmed", "blocked_authorization:approval_or_auth_required_never_auto_approved"
    if proc.returncode != 0:
        if any(h in blob for h in CONN_HINTS):
            return "unconfirmed", "connection"
        return "unconfirmed", f"exit_{proc.returncode}"
    note = "exit0_enqueue_only"
    if "resume" in (se or "").lower():
        note += ";resume_warning"
    return "enqueued", note  # stdout is never trusted as delivery evidence


def age_requests(rec, t):
    """Leftover transient states resolve toward the safe side; outstanding refs older
    than stale_after_windows windows go stale (final); two stale in a row stall."""
    changed = False
    for req in rec["requests"]:
        if req["state"] == "scheduled":
            set_state(req, "not_sent", t, "interrupted_before_send")
            changed = True
        elif req["state"] == "send_attempted":
            set_state(req, "unconfirmed", t, "interrupted_send")
            changed = True
        if req["state"] in OUTSTANDING and \
                (t - parse_ts(req.get("attempt_at", req["created_at"]))).total_seconds() > stale_after(rec):
            set_state(req, "stale_unconfirmed", t, "no_evidence_after_stale_windows")
            changed = True
    if t >= parse_ts(rec["expires_at"]) and rec["status"] in ("active", "paused", "stalled"):
        rec["status"] = "expired"
        changed = True
    if rec["status"] == "active" and trailing_stale(rec) >= 2:
        rec["status"] = "stalled"
        rec.setdefault("status_log", []).append({"at": iso(t), "status": "stalled"})
        changed = True
    return changed


def new_request(rec, t):
    ref = "r-" + uuid.uuid4().hex[:12]
    req = {"ref": ref, "created_at": iso(t), "attempt_at": iso(t), "history": []}
    set_state(req, "scheduled", t)
    rec["requests"].append(req)
    while len(rec["requests"]) > KEEP_REQUESTS:  # drop never-sent first, never an outstanding ref
        i = next((k for k, r in enumerate(rec["requests"][:-1]) if r["state"] in NEVER_SENT), None)
        if i is None:
            i = next((k for k, r in enumerate(rec["requests"][:-1]) if r["state"] in ("completed", "resolved")), None)
        if i is None:
            break
        del rec["requests"][i]
    return req


def never_sent(sd, rec, req, t, state, note):
    set_state(req, state, t, note)
    save(sd, rec)
    out({"result": state, "ref": req["ref"], "sent": False})
    return 1


def cmd_fire(args):
    sd = state_dir(args)
    if not args.binding:
        raise Refused("--binding is required")
    with Lock(sd, args.schedule):
        rec = load(sd, args.schedule)
        t = now_utc(args)
        if age_requests(rec, t):
            save(sd, rec)
        if rec["status"] != "active":
            out({"result": "refused", "reason": rec["status"], "schedule": rec["id"]})
            return 3
        pend = [r for r in rec["requests"] if is_pending(r)]
        if pend:
            c = {"ref": pend[-1]["ref"], "at": iso(t)}
            rec.setdefault("coalesced", []).append(c)
            del rec["coalesced"][:-KEEP_REQUESTS]
            save(sd, rec)
            out({"result": "coalesced", "pending_ref": pend[-1]["ref"], "state": pend[-1]["state"],
                 "sent": False, "hint": "resolve only via observe, cancel-request or reconcile --resolve"})
            return 0
        try:
            validate_rec(rec)
            if rec.get("template_sha256") != template_hash(rec):
                raise Refused("template hash mismatch")
        except (Refused, KeyError, TypeError, AttributeError) as e:
            out({"result": "plan_changed", "sent": False, "reason": str(e)[:80], "hint": "re-plan and re-approve"})
            return 1
        req = new_request(rec, t)
        # target (harness, thread, owner, server) must still be what the schedule was planned for
        b = rec["binding"]
        try:
            cur = json.loads(Path(args.binding).read_text())
            same = (all(cur.get(k) == b[k] for k in ("harness", "thread_id", "owner"))
                    and cur.get("server", "local") == b["server"])
        except (OSError, ValueError, AttributeError):
            same = False
        if not same:
            return never_sent(sd, rec, req, t, "target_changed", "binding_mismatch")
        if b["harness"] != "codex":
            return never_sent(sd, rec, req, t, "unsupported", "no_external_sender")
        if not find_rollout(b["thread_id"]):
            return never_sent(sd, rec, req, t, "target_missing", "no_rollout_for_thread")
        resume = False
        cpath = probe.find_binary("codex")
        if cpath:
            resume = bool(rec.get("resume")) and "--resume" in (probe.cli_help(cpath, "queue") or "")
        req["attempt_at"] = iso(t)
        set_state(req, "send_attempted", t)
        save(sd, rec)  # durable before the send: a crash leaves send_attempted (-> unconfirmed), never silence
        state, note = send_codex(rec, req["ref"], resume)
        set_state(req, state, now_utc(args), note)
        save(sd, rec)
        out({"result": state, "ref": req["ref"], "note": note, "scope": title_of(rec["scope"]),
             "delivery_proven": False})
        return 0 if state == "enqueued" else 1


# ---------------------------------------------------------------- observe
def parse_line(ln):
    try:
        o = json.loads(ln)
    except (ValueError, RecursionError):
        return None
    return o if isinstance(o, dict) else None


def user_texts(obj):
    """Text pieces of a user message, skipping tool_result content (spoof surface)."""
    try:
        if isinstance(obj, list):
            return [x for it in obj for x in user_texts(it)]
        if isinstance(obj, dict) and obj.get("type") == "tool_result":
            return []
        return list(_texts(obj))
    except RecursionError:
        return []


def starts_with_marker(texts, ref):
    return any(t.lstrip().startswith(f"[marc-review {ref}]") for t in texts)


def _texts(obj):
    if isinstance(obj, str):
        yield obj
    elif isinstance(obj, dict):
        for v in obj.values():
            yield from _texts(v)
    elif isinstance(obj, list):
        for v in obj:
            yield from _texts(v)


def is_user_line(o):
    p = o.get("payload") if isinstance(o.get("payload"), dict) else {}
    return (o.get("type") == "response_item" and p.get("type") == "message" and p.get("role") == "user") \
        or (o.get("type") == "event_msg" and p.get("type") == "user_message") \
        or (o.get("type") == "user" and isinstance(o.get("message"), dict)
            and o["message"].get("role") == "user")


def scan_codex(lines, refs):
    """ref -> evidence state, from user-message mention then later same-turn events."""
    turn, found, res = None, {}, {}
    for ln in lines:
        o = parse_line(ln)
        if o is None:
            continue
        p = o.get("payload") if isinstance(o.get("payload"), dict) else {}
        ptype = p.get("type")
        if o.get("type") == "event_msg" and ptype == "task_started":
            turn = p.get("turn_id")
            continue
        if o.get("type") == "turn_context" and p.get("turn_id"):
            turn = p["turn_id"]
        if is_user_line(o):
            texts = user_texts(p.get("content") if p.get("content") is not None else (p or o))
            for ref in refs:
                if ref not in found and starts_with_marker(texts, ref):
                    found[ref] = turn
                    res[ref] = "received"
            continue
        if o.get("type") == "event_msg" and ptype == "task_complete":
            for ref, tid in found.items():
                if tid is not None and p.get("turn_id") == tid:
                    res[ref] = "completed"
            continue
        if (o.get("type") == "response_item" and
                (p.get("role") == "assistant" or ptype in ("function_call", "custom_tool_call", "reasoning"))):
            for ref, tid in found.items():
                if tid is not None and tid == turn and res.get(ref) == "received":
                    res[ref] = "review_started"
    return res


def scan_claude(lines, refs):
    res, active = {}, set()
    for ln in lines:
        o = parse_line(ln)
        if o is None:
            continue
        m = o.get("message") if isinstance(o.get("message"), dict) else {}
        if o.get("type") == "user" and m.get("role") == "user":
            c = m.get("content")
            texts = user_texts(c)
            for ref in refs:
                if ref not in res and starts_with_marker(texts, ref):
                    res[ref] = "received"
                    active.add(ref)
        elif o.get("type") == "assistant":
            for ref in list(active):
                res[ref] = "review_started"
                if m.get("stop_reason") == "end_turn":
                    res[ref] = "completed"
                    active.discard(ref)
    return res


def find_rollout(thread_id):
    """Exact match: the conversation UUID parsed from the rollout file name, never a substring."""
    base = Path(os.environ.get("CODEX_HOME") or os.path.expanduser("~/.codex")) / "sessions"
    if not base.is_dir() or not UUID_RE.fullmatch(str(thread_id)):
        return None
    hits = []
    for f in base.rglob("rollout-*.jsonl"):
        m = ROLLOUT_RE.fullmatch(f.stem)
        if m and m.group(1).lower() == thread_id.lower():
            hits.append(f)
    return sorted(hits)[-1] if hits else None


def annotate(req, flag, t):
    """Late evidence on a final ref: record it, never change the state (an owner resolve is final)."""
    if req.get(flag):
        return False
    req[flag] = True
    req.setdefault("history", []).append({"at": iso(t), "note": flag})
    return True


def cmd_observe(args):
    sd = state_dir(args)
    with Lock(sd, args.schedule):
        rec = load(sd, args.schedule)
        t = now_utc(args)
        refs = [r["ref"] for r in rec["requests"] if r["state"] in OUTSTANDING or r["state"] in
                ("resolved", "stale_unconfirmed")]
        path = Path(args.transcript) if args.transcript else (
            find_rollout(rec["binding"]["thread_id"]) if rec["binding"]["harness"] == "codex" else None)
        if not refs or not path or not path.is_file():
            out({"result": "no_evidence", "changed": [], "transcript_found": bool(path and path.is_file())})
            return 0
        with open(path, errors="replace") as fh:
            scan = scan_claude if rec["binding"]["harness"] == "claude-code" else scan_codex
            ev = scan(fh, refs)
        changed = []
        for req in rec["requests"]:
            new = ev.get(req["ref"])
            cur = req["state"]
            if not new:
                continue
            if cur in OUTSTANDING:
                if RANK[new] > RANK[cur]:
                    set_state(req, new, t, "transcript_evidence")
                    changed.append({"ref": req["ref"], "state": new})
            elif cur in ("resolved", "stale_unconfirmed"):
                flag = "late_completed" if new == "completed" else "late_received"
                if annotate(req, flag, t):
                    changed.append({"ref": req["ref"], "state": cur, flag: True})
                if new == "completed":
                    annotate(req, "late_received", t)
        if rec["status"] == "stalled" and trailing_stale(rec) < 2:
            rec["status"] = "active"
            rec.setdefault("status_log", []).append({"at": iso(t), "status": "active"})
            changed.append({"schedule": rec["id"], "status": "active"})
        if changed:
            save(sd, rec)
        out({"result": "observed" if changed else "no_evidence", "changed": changed})
        return 0


# ---------------------------------------------------------------- lifecycle
def all_ids(sd, only=None):
    if only:
        return [check_sid(only)]
    d = sd / "schedules"
    if d.is_symlink() or not d.is_dir():
        return []
    return sorted(p.stem for p in d.glob("*.json") if ID_RE.fullmatch(p.stem))


def cmd_list(args):
    sd = state_dir(args)
    rows = []
    for sid in all_ids(sd):
        r = load(sd, sid)
        rows.append({"id": sid, "status": r["status"], "harness": r["binding"]["harness"],
                     "scope": title_of(r["scope"]), "expires_at": r["expires_at"],
                     "pending": [q["ref"] for q in r["requests"] if is_pending(q)]})
    out(rows)
    return 0


def cmd_show(args):
    sd = state_dir(args)
    check_sid(args.schedule)
    out(load(sd, args.schedule))
    return 0


def set_status(args, new, allowed):
    sd = state_dir(args)
    with Lock(sd, args.schedule):
        rec = load(sd, args.schedule)
        if rec["status"] not in allowed:
            raise Refused(f"cannot move {rec['status']} -> {new}")
        t = now_utc(args)
        was = rec["status"]
        if new == "active" and was == "stalled":  # the owner action that clears a stall: acknowledge the stale refs
            for r in rec["requests"]:
                if r["state"] == "stale_unconfirmed":
                    r["owner_ack"] = True
        rec["status"] = new
        rec.setdefault("status_log", []).append({"at": iso(t), "status": new})
        if new == "active" and was == "paused":  # judge stale refs before the next fire, never forget them
            age_requests(rec, t)
            new = rec["status"]
        save(sd, rec)
        out({"schedule": rec["id"], "status": new,
             "next": rec["cancel_procedure"] if new == "cancelled" else None})
    return 0


def resolve_request(sd, sid, ref, t):
    """Explicit owner action, final: an outstanding ref becomes `resolved`. Later
    evidence is only annotated (late_received / late_completed), never reopens it."""
    with Lock(sd, sid):
        rec = load(sd, sid)
        req = next((r for r in rec["requests"] if r["ref"] == ref), None)
        if req is None or not REF_RE.fullmatch(ref or ""):
            raise Refused(f"unknown request ref {ref!r}")
        if not is_pending(req):
            raise Refused(f"request is {req['state']}, only an outstanding request can be resolved")
        set_state(req, "resolved", t, "owner_resolved")
        save(sd, rec)
        return {"id": sid, "resolved": ref}


def cmd_cancel_request(args):
    out(resolve_request(state_dir(args), args.schedule, args.ref, now_utc(args)))
    return 0


def cmd_reconcile(args):
    sd = state_dir(args)
    t = now_utc(args)
    res = []
    if args.resolve:
        if not args.schedule:
            raise Refused("--resolve needs --schedule")
        res.append(resolve_request(sd, args.schedule, args.resolve, t))
    for sid in all_ids(sd, args.schedule):
        try:
            with Lock(sd, sid):
                rec = load(sd, sid)
                if age_requests(rec, t):
                    save(sd, rec)
                res.append({"id": sid, "status": rec["status"],
                            "pending": [q["ref"] for q in rec["requests"] if is_pending(q)]})
        except Refused as e:
            if not str(e).startswith("lock_held"):
                raise
            res.append({"id": sid, "skipped": "lock_held"})
    out(res)
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(description="Bounded scheduled-review adapter (#487).")
    sub = ap.add_subparsers(dest="cmd", required=True)

    def add(name, fn, sched=False, **kw):
        p = sub.add_parser(name, **kw)
        p.add_argument("--state-dir")
        p.add_argument("--now", help="test hook: fixed clock, ISO with offset")
        if sched:
            p.add_argument("--schedule", required=True)
        p.set_defaults(fn=fn)
        return p

    add("discover", lambda a: (out(discover()), 0)[1])
    p = add("plan", cmd_plan)
    for n in ("harness", "thread-id", "owner", "scope", "prompt", "timezone", "cadence", "expires-at",
              "backend-spec", "binding", "id", "budget-note"):
        p.add_argument("--" + n)
    p.add_argument("--server", default="local", help="only local is supported")
    p.add_argument("--resume", dest="resume_flag", action="store_true",
                   help="opt in to codex queue --resume (only used if discovery lists it)")
    p.add_argument("--backend", default="cron", choices=["cron", "systemd", "schtasks"])
    p.add_argument("--stale-after-windows", type=int, default=2,
                   help="1..5: an unconfirmed ref stops blocking after this many windows")
    p.add_argument("--max-runtime", type=int, default=60, help="seconds, 10..600")
    p.add_argument("--window-seconds", type=int, default=3600, help="seconds, 60..604800")
    p.add_argument("--write", action="store_true", help="persist the record (show-then-write)")
    p = add("fire", cmd_fire, sched=True)
    p.add_argument("--binding")
    p = add("observe", cmd_observe, sched=True)
    p.add_argument("--transcript")
    add("list", cmd_list)
    add("show", cmd_show, sched=True)
    add("pause", lambda a: set_status(a, "paused", ("active", "stalled")), sched=True)
    add("resume-schedule", lambda a: set_status(a, "active", ("paused", "stalled")), sched=True)
    add("cancel", lambda a: set_status(a, "cancelled", ("active", "paused", "stalled")), sched=True)
    p = add("cancel-request", cmd_cancel_request, sched=True)
    p.add_argument("--ref", required=True)
    p = add("reconcile", cmd_reconcile)
    p.add_argument("--schedule")
    p.add_argument("--resolve", help="owner action: stop blocking on this request ref")
    args = ap.parse_args(argv)
    try:
        return args.fn(args)
    except Refused as e:
        msg = str(e)
        print(json.dumps({"result": "refused", "reason": msg}), file=sys.stderr)
        return 3 if msg.startswith("lock_held") else 2


if __name__ == "__main__":
    sys.exit(main())
