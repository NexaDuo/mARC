#!/usr/bin/env python3
"""Bounded scheduled-review adapter for the engineering director (issue #487).

The OS clock (cron / systemd timer / schtasks) runs `fire`; this script never
loops, never starts a daemon and never installs a schedule: `plan` only PRINTS
the backend entry. One `fire` is one short run that sends at most one
coordination message and records `enqueued` at most. Delivery, start and
completion are advanced only by `observe`, from transcript evidence carrying the
request ref. Exit 0 from a send, a PID or a created schedule is never proof.

States: scheduled > send_attempted > enqueued > received > review_started >
completed | failed | expired | ambiguous | coalesced | target_changed | unsupported.

State lives in `--state-dir` (no default; refused inside the plugin tree or the
~/.claude/plugins cache; dirs 0700, files 0600, symlinks refused). Stored: the
plan (prompt, scope, binding, sha256 of the message template), refs and states.
Never stored or printed: transcripts, secrets. `fire` re-checks the template
hash and refuses (`plan_changed`) on mismatch. Outstanding requests (enqueued,
received, review_started, ambiguous, blocked_authorization) never expire on
their own: they block new sends until `observe` or an explicit owner
`cancel-request` / `reconcile --resolve`. Test hook: `--now ISO` / MARC_SCHEDULE_NOW.
"""
import argparse
import hashlib
import datetime as dt
import json
import os
import re
import shlex
import subprocess
import sys
import uuid
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import director_contact_probe as probe  # noqa: E402  (read-only helpers, reused)

SCRIPT = os.path.abspath(__file__)
PLUGIN_ROOT = os.path.dirname(os.path.dirname(os.path.realpath(__file__)))
ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
THREAD_RE = re.compile(r"^(?!-)(?!\.+$)[A-Za-z0-9._-]{1,128}$")
SERVER_RE = re.compile(r"^(?!-)[A-Za-z0-9._:/@-]{1,200}$")
SPEC_RE = {"cron": re.compile(r"^[A-Za-z0-9*/,@ -]{1,100}$"),
           "systemd": re.compile(r"^[A-Za-z0-9*/,:.~ -]{1,100}$"),
           "schtasks": re.compile(r"^[A-Za-z0-9/:_ -]{1,100}$")}
REF_RE = re.compile(r"^r-[0-9a-f]{12}$")
PENDING_TERMINAL = {"completed", "failed", "expired", "coalesced", "target_changed", "unsupported",
                    "plan_changed", "target_missing"}
OBSERVABLE = ("enqueued", "received", "review_started", "ambiguous", "blocked_authorization")
SENT_EVIDENCE = ("send_attempted", "enqueued", "ambiguous")
ORDER = ["send_attempted", "enqueued", "received", "review_started", "completed"]
MAX_PROMPT = 500
KEEP_REQUESTS = 50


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
    if not isinstance(sid, str) or not ID_RE.match(sid):
        raise Refused(f"bad schedule id {sid!r}")
    return sid


def state_dir(args, create=False):
    if not args.state_dir:
        raise Refused("--state-dir is required")
    p = Path(args.state_dir).expanduser()
    real = os.path.realpath(p)
    plugin_cache = os.path.realpath(os.path.expanduser("~/.claude/plugins"))
    for bad in (PLUGIN_ROOT, plugin_cache):
        if real == bad or real.startswith(bad + os.sep):
            raise Refused("state dir must be a private workspace, not the plugin tree/cache")
    if p.is_symlink() or (p / "schedules").is_symlink():
        raise Refused("state dir or schedules dir is a symlink")
    if create:
        p.mkdir(mode=0o700, parents=True, exist_ok=True)
        (p / "schedules").mkdir(mode=0o700, exist_ok=True)
    return p


def sched_path(sd, sid):
    return sd / "schedules" / f"{check_sid(sid)}.json"


def load(sd, sid):
    p = sched_path(sd, sid)
    if p.is_symlink():
        raise Refused(f"state file is a symlink: {sid}")
    if not p.is_file():
        raise Refused(f"unknown schedule {sid}")
    return json.loads(p.read_text())


def save(sd, rec):
    p = sched_path(sd, rec["id"])
    if p.is_symlink():
        raise Refused("state file is a symlink")
    tmp = p.with_name(f"{p.name}.tmp{os.getpid()}")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    try:
        with os.fdopen(fd, "w") as fh:
            fh.write(json.dumps(rec, indent=2, sort_keys=True))
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, p)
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


class Lock:
    """Non-blocking inter-process lock per schedule (flock; msvcrt on Windows)."""

    def __init__(self, sd, sid):
        check_sid(sid)  # validate BEFORE any filesystem operation
        self.dir = sd / "schedules"
        self.path = self.dir / f"{sid}.lock"
        self.fh = None

    def __enter__(self):
        if self.dir.is_symlink() or not self.dir.is_dir():
            raise Refused("unknown schedule (no schedules dir)")
        fd = os.open(self.path, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
        self.fh = os.fdopen(fd, "a+")
        try:
            try:
                import fcntl
                fcntl.flock(self.fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except ImportError:
                import msvcrt
                msvcrt.locking(self.fh.fileno(), msvcrt.LK_NBLCK, 1)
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
    return req["state"] not in PENDING_TERMINAL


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
def backend_lines(sid, spec, backend, tz, sd, binding_path):
    """Printed only, never executed. POSIX quoting via shlex; the Windows line uses
    list2cmdline plus escaped quotes (best effort, untested here)."""
    if not SPEC_RE[backend].match(spec or ""):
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
    cmd = subprocess.list2cmdline(["python3"] + argv[1:]).replace('"', '\\"')
    return {"install": f'schtasks /Create /TN marc-review-{sid} {spec} /TR "{cmd}"  '
                       f"(runs in the machine's local time; schtasks has no timezone option)",
            "remove": f"schtasks /Delete /TN marc-review-{sid} /F"}


def check_text(name, s, cap):
    if not isinstance(s, str) or not s.strip() or len(s) > cap:
        raise Refused(f"{name} must be 1..{cap} chars")
    if not s.isprintable():
        raise Refused(f"{name} must be one printable line (no newline or control chars)")
    if "[marc-review" in s.lower():
        raise Refused(f"{name} must not contain the [marc-review marker")


def check_bounds(window, attempts, runtime):
    if not (isinstance(window, int) and 60 <= window <= 7 * 86400):
        raise Refused("window_seconds must be 60..604800")
    if not (isinstance(attempts, int) and 1 <= attempts <= 5):
        raise Refused("max_attempts must be 1..5")
    if not (isinstance(runtime, int) and 10 <= runtime <= 600):
        raise Refused("max_runtime must be 10..600")


def template_hash(rec):
    b = rec["binding"]
    payload = json.dumps({"msg": build_message(rec, "<ref>"), "thread": b["thread_id"],
                          "server": b["server"], "harness": b["harness"],
                          "resume": bool(rec.get("resume"))}, sort_keys=True)
    return hashlib.sha256(payload.encode()).hexdigest()


def validate_rec(rec):
    """Plan-time and fire-time content checks (state files are re-validated, not trusted)."""
    check_sid(rec.get("id"))
    b = rec["binding"]
    if not THREAD_RE.match(str(b.get("thread_id"))):
        raise Refused("bad thread id")
    if not SERVER_RE.match(str(b.get("server"))):
        raise Refused("bad server")
    check_text("prompt", rec.get("prompt"), MAX_PROMPT)
    check_text("scope title", title_of(rec.get("scope") or ""), 80)
    check_bounds(rec.get("window_seconds"), rec.get("max_attempts"), rec.get("max_runtime"))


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
    lines = backend_lines(sid, args.backend_spec, args.backend, args.timezone, sd, os.path.abspath(args.binding))
    rec = {
        "id": sid, "schema": 2, "status": "active", "created_at": iso(now),
        "binding": {"harness": args.harness, "thread_id": args.thread_id, "owner": args.owner,
                    "server": args.server},
        "resume": bool(args.resume_flag),
        "scope": args.scope, "prompt": args.prompt, "timezone": args.timezone,
        "cadence": args.cadence, "expires_at": iso(exp), "max_attempts": args.max_attempts,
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
    out({"schedule": rec, "written": bool(args.write), "backend": args.backend,
         "os_entry_install_after_opt_in": lines["install"], "os_entry_remove": lines["remove"],
         "installed": False, "print_only": True,
         "note": "print only; nothing was installed. Re-print after a plugin update (script path may change)."})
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


def send_codex(rec, ref, resume, remote_ok):
    path = probe.find_binary("codex")
    if not path:
        return "failed", "codex_not_on_path"
    b = rec["binding"]
    cmd = [path, "queue", "--thread", b["thread_id"], "--message", build_message(rec, ref)]
    if b["server"] != "local" and remote_ok:  # only a plan-recorded, binding-confirmed server
        cmd += ["--remote", b["server"]]
    if resume:
        cmd.append("--resume")
    try:
        r = subprocess.run(cmd, stdin=subprocess.DEVNULL, capture_output=True, text=True,
                           timeout=rec["max_runtime"], check=False)
    except subprocess.TimeoutExpired:
        return "ambiguous", "send_timeout"
    except OSError as e:
        return "failed", type(e).__name__
    blob = ((r.stdout or "") + "\n" + (r.stderr or "")).lower()
    if any(h in blob for h in AUTH_HINTS):
        return "blocked_authorization", "approval_or_auth_required_never_auto_approved"
    if r.returncode != 0:
        if any(h in blob for h in CONN_HINTS):
            return "failed", "connection"
        return "failed", f"exit_{r.returncode}"
    note = "exit0_enqueue_only"
    if "resume" in (r.stderr or "").lower():
        note += ";resume_warning"
    return "enqueued", note  # stdout is never trusted as delivery evidence


def expire_stale(rec, t):
    """Only never-sent requests age out. A request that may sit in the Codex queue
    (enqueued/received/review_started/ambiguous/blocked_authorization) stays
    outstanding and blocks new sends until observe or an owner resolve."""
    changed = False
    for req in rec["requests"]:
        if req["state"] == "send_attempted":
            set_state(req, "ambiguous", t, "interrupted_send")
            changed = True
        elif req["state"] == "scheduled":
            if (t - parse_ts(req["created_at"])).total_seconds() >= rec["window_seconds"]:
                set_state(req, "expired", t, "never_sent")
                changed = True
    if t >= parse_ts(rec["expires_at"]) and rec["status"] in ("active", "paused"):
        rec["status"] = "expired"
        changed = True
    return changed


def new_request(rec, t):
    ref = "r-" + uuid.uuid4().hex[:12]
    req = {"ref": ref, "created_at": iso(t), "attempts": 0, "attempt_at": iso(t), "history": []}
    set_state(req, "scheduled", t)
    rec["requests"].append(req)
    del rec["requests"][:-KEEP_REQUESTS]
    return req


def cmd_fire(args):
    sd = state_dir(args)
    if not args.binding:
        raise Refused("--binding is required")
    with Lock(sd, args.schedule):
        rec = load(sd, args.schedule)
        t = now_utc(args)
        if expire_stale(rec, t):
            save(sd, rec)
        if rec["status"] != "active":
            out({"result": "refused", "reason": rec["status"], "schedule": rec["id"]})
            return 3
        pend = [r for r in rec["requests"] if is_pending(r) or r["state"] == "blocked_authorization"]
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
        last = rec["requests"][-1] if rec["requests"] else None
        retry = bool(last and last["state"] == "failed" and last["attempts"] < rec["max_attempts"]
                     and (t - parse_ts(last["created_at"])).total_seconds() < rec["window_seconds"])
        req = last if retry else new_request(rec, t)
        # target (harness, thread, owner, server) must still be what the schedule was planned for
        b = rec["binding"]
        try:
            cur = json.loads(Path(args.binding).read_text())
            same = (all(cur.get(k) == b[k] for k in ("harness", "thread_id", "owner"))
                    and cur.get("server", "local") == b["server"])
        except (OSError, ValueError, AttributeError):
            same = False
        if not same:
            set_state(req, "target_changed", t, "binding_mismatch")
            save(sd, rec)
            out({"result": "target_changed", "ref": req["ref"], "sent": False})
            return 1
        if b["harness"] != "codex":
            set_state(req, "unsupported", t, "no_external_sender")
            save(sd, rec)
            out({"result": "unsupported", "ref": req["ref"], "sent": False})
            return 1
        if not find_rollout(b["thread_id"]):
            set_state(req, "target_missing", t, "no_rollout_for_thread")
            save(sd, rec)
            out({"result": "target_missing", "ref": req["ref"], "sent": False})
            return 1
        resume, remote_ok = False, False
        cpath = probe.find_binary("codex")
        if cpath:
            h = probe.cli_help(cpath, "queue") or ""
            resume = bool(rec.get("resume")) and "--resume" in h
            remote_ok = "--remote" in h
        if b["server"] != "local" and not remote_ok:
            set_state(req, "unsupported", t, "remote_flag_not_listed")
            save(sd, rec)
            out({"result": "unsupported", "ref": req["ref"], "sent": False})
            return 1
        req["attempts"] += 1
        req["attempt_at"] = iso(t)
        set_state(req, "send_attempted", t, f"attempt_{req['attempts']}")
        save(sd, rec)  # durable before the send: a crash leaves send_attempted, never silence
        state, note = send_codex(rec, req["ref"], resume, remote_ok)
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
    base = Path(os.environ.get("CODEX_HOME") or os.path.expanduser("~/.codex")) / "sessions"
    if not base.is_dir() or not THREAD_RE.match(thread_id):
        return None
    hits = sorted(base.rglob(f"rollout-*{thread_id}*.jsonl"))
    return hits[-1] if hits else None


def observable(req):
    if req["state"] in OBSERVABLE:
        return True
    # owner-resolved or window-expired, but a send may really have reached the queue
    return req["state"] == "expired" and any(h["state"] in SENT_EVIDENCE for h in req.get("history", []))


def cmd_observe(args):
    sd = state_dir(args)
    with Lock(sd, args.schedule):
        rec = load(sd, args.schedule)
        t = now_utc(args)
        refs = [r["ref"] for r in rec["requests"] if observable(r)]
        path = Path(args.transcript) if args.transcript else (
            find_rollout(rec["binding"]["thread_id"]) if rec["binding"]["harness"] == "codex" else None)
        if not refs or not path or not path.is_file():
            out({"result": "no_evidence", "changed": [], "transcript_found": bool(path and path.is_file())})
            return 0
        with open(path, errors="replace") as fh:
            scan = scan_claude if rec["binding"]["harness"] == "claude-code" else scan_codex
            ev = scan(fh, refs)
        changed = []
        sched_over = t >= parse_ts(rec["expires_at"])
        for req in rec["requests"]:
            new = ev.get(req["ref"])
            if not new or not observable(req):
                continue
            cur = req["state"]
            if cur in ("ambiguous", "expired", "blocked_authorization") or ORDER.index(new) > ORDER.index(cur):
                late = (cur == "expired" or sched_over or
                        (t - parse_ts(req.get("attempt_at", req["created_at"]))).total_seconds()
                        >= rec["window_seconds"])
                set_state(req, new, t, "late_delivered" if late else "transcript_evidence")
                if late:
                    req["late_delivered"] = True
                changed.append({"ref": req["ref"], "state": new, "late_delivered": bool(late)})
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
    return sorted(p.stem for p in d.glob("*.json") if ID_RE.match(p.stem))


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
        rec["status"] = new
        rec.setdefault("status_log", []).append({"at": iso(now_utc(args)), "status": new})
        save(sd, rec)
        out({"schedule": rec["id"], "status": new,
             "next": rec["cancel_procedure"] if new == "cancelled" else None})
    return 0


def resolve_request(sd, sid, ref, t):
    """Explicit owner action: stop blocking on a request. It stays observable, so a
    delivery that shows up later is still recorded (late_delivered)."""
    with Lock(sd, sid):
        rec = load(sd, sid)
        req = next((r for r in rec["requests"] if r["ref"] == ref), None)
        if req is None or not REF_RE.match(ref or ""):
            raise Refused(f"unknown request ref {ref!r}")
        if not (is_pending(req) or req["state"] == "blocked_authorization"):
            raise Refused(f"request is already {req['state']}")
        set_state(req, "expired", t, "owner_resolved")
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
                if expire_stale(rec, t):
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
    p.add_argument("--server", default="local", help="Codex server; default local")
    p.add_argument("--resume", dest="resume_flag", action="store_true",
                   help="opt in to codex queue --resume (only used if discovery lists it)")
    p.add_argument("--backend", default="cron", choices=["cron", "systemd", "schtasks"])
    p.add_argument("--max-attempts", type=int, default=2, help="1..5")
    p.add_argument("--max-runtime", type=int, default=60, help="seconds, 10..600")
    p.add_argument("--window-seconds", type=int, default=3600, help="seconds, 60..604800")
    p.add_argument("--write", action="store_true", help="persist the record (show-then-write)")
    p = add("fire", cmd_fire, sched=True)
    p.add_argument("--binding")
    p = add("observe", cmd_observe, sched=True)
    p.add_argument("--transcript")
    add("list", cmd_list)
    add("show", cmd_show, sched=True)
    add("pause", lambda a: set_status(a, "paused", ("active",)), sched=True)
    add("resume-schedule", lambda a: set_status(a, "active", ("paused",)), sched=True)
    add("cancel", lambda a: set_status(a, "cancelled", ("active", "paused")), sched=True)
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
