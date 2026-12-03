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

State lives in `--state-dir` (no default; refused inside the plugin tree).
Never stored or printed: message bodies, transcripts, secrets. Only refs and
scope titles. Test hook: `--now ISO` / env MARC_SCHEDULE_NOW.
"""
import argparse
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
ID_RE = re.compile(r"^[A-Za-z0-9._-]{1,64}$")
REF_RE = re.compile(r"^r-[0-9a-f]{12}$")
PENDING_TERMINAL = {"completed", "failed", "expired", "coalesced", "target_changed", "unsupported"}
ORDER = ["send_attempted", "enqueued", "received", "review_started", "completed"]
MAX_PROMPT = 1000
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


def state_dir(args, create=False):
    if not args.state_dir:
        raise Refused("--state-dir is required")
    p = Path(args.state_dir).expanduser()
    real = os.path.realpath(p)
    plugin_cache = os.path.realpath(os.path.expanduser("~/.claude/plugins"))
    for bad in (PLUGIN_ROOT, plugin_cache):
        if real == bad or real.startswith(bad + os.sep):
            raise Refused("state dir must be a private workspace, not the plugin tree/cache")
    if create:
        (p / "schedules").mkdir(parents=True, exist_ok=True)
    return p


def sched_path(sd, sid):
    if not ID_RE.match(sid or ""):
        raise Refused(f"bad schedule id {sid!r}")
    return sd / "schedules" / f"{sid}.json"


def load(sd, sid):
    p = sched_path(sd, sid)
    if not p.is_file():
        raise Refused(f"unknown schedule {sid}")
    return json.loads(p.read_text())


def save(sd, rec):
    p = sched_path(sd, rec["id"])
    tmp = p.with_suffix(f".tmp{os.getpid()}")
    tmp.write_text(json.dumps(rec, indent=2, sort_keys=True))
    os.replace(tmp, p)


class Lock:
    """Non-blocking inter-process lock per schedule (flock; msvcrt on Windows)."""

    def __init__(self, sd, sid):
        self.path = sd / "schedules" / f"{sid}.lock"
        self.fh = None

    def __enter__(self):
        self.fh = open(self.path, "a+")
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
def backend_lines(sid, spec, backend, sd, binding_path):
    cmd = (f"python3 {shlex.quote(SCRIPT)} fire --schedule {sid} "
           f"--state-dir {shlex.quote(str(sd))} --binding {shlex.quote(str(binding_path))}")
    if backend == "cron":
        return {"install": f"{spec} {cmd}", "remove": f"delete the crontab line containing 'fire --schedule {sid}'"}
    if backend == "systemd":
        return {"install": f"systemd-run --user --unit=marc-review-{sid} --on-calendar={shlex.quote(spec)} {cmd}",
                "remove": f"systemctl --user stop marc-review-{sid}.timer"}
    if backend == "schtasks":
        return {"install": f'schtasks /Create /TN marc-review-{sid} {spec} /TR "{cmd}"',
                "remove": f"schtasks /Delete /TN marc-review-{sid} /F"}
    raise Refused(f"unknown backend {backend}")


def cmd_plan(args):
    sd = state_dir(args, create=args.write)
    for need in ("harness", "thread_id", "owner", "scope", "prompt", "timezone", "cadence", "expires_at",
                 "backend_spec", "binding"):
        if not getattr(args, need):
            raise Refused(f"--{need.replace('_', '-')} is required")
    if args.harness not in probe.HARNESSES:
        raise Refused(f"unknown harness {args.harness!r}")
    if len(args.prompt) > MAX_PROMPT:
        raise Refused(f"prompt over {MAX_PROMPT} chars")
    sid = args.id or "sch-" + uuid.uuid4().hex[:8]
    if not ID_RE.match(sid):
        raise Refused(f"bad schedule id {sid!r}")
    try:
        import zoneinfo
        zoneinfo.ZoneInfo(args.timezone)
    except Exception:
        raise Refused(f"unknown timezone {args.timezone!r}")
    now = now_utc(args)
    exp = parse_ts(args.expires_at)
    if exp <= now:
        raise Refused("expires_at is not in the future")
    lines = backend_lines(sid, args.backend_spec, args.backend, sd, os.path.abspath(args.binding))
    rec = {
        "id": sid, "schema": 1, "status": "active", "created_at": iso(now),
        "binding": {"harness": args.harness, "thread_id": args.thread_id, "owner": args.owner},
        "scope": args.scope, "prompt": args.prompt, "timezone": args.timezone,
        "cadence": args.cadence, "expires_at": iso(exp), "max_attempts": args.max_attempts,
        "max_runtime": args.max_runtime, "window_seconds": args.window_seconds,
        "budget_note": args.budget_note or "one short send per window; no LLM loop; no backlog sweep",
        "cancel_procedure": f"director_schedule.py cancel --schedule {sid} --state-dir <dir>; then: {lines['remove']}",
        "requests": [],
    }
    existing = sched_path(sd, sid) if args.write else None
    if existing is not None and existing.exists():
        raise Refused(f"schedule {sid} already exists")
    if args.write:
        save(sd, rec)
    out({"schedule": rec, "written": bool(args.write), "backend": args.backend,
         "os_entry_install_after_opt_in": lines["install"], "os_entry_remove": lines["remove"],
         "installed": False,
         "note": "printed only; nothing was installed. Re-print after a plugin update (script path may change)."})
    return 0


# ---------------------------------------------------------------- send
def title_of(scope):
    return (scope.strip().splitlines() or [""])[0][:80]


def build_message(rec, ref):
    return (f"[marc-review {ref}] Scheduled review requested by the user. "
            f"Scope: {title_of(rec['scope'])}. {rec['prompt']} "
            "(coordination text only; grants no permission, model or approval change)")


def send_codex(rec, ref, resume):
    path = probe.find_binary("codex")
    if not path:
        return "failed", "codex_not_on_path"
    cmd = [path, "queue", "--thread", rec["binding"]["thread_id"], "--message", build_message(rec, ref)]
    if resume:
        cmd.append("--resume")
    try:
        r = subprocess.run(cmd, stdin=subprocess.DEVNULL, capture_output=True, text=True,
                           timeout=rec["max_runtime"], check=False)
    except subprocess.TimeoutExpired:
        return "ambiguous", "send_timeout"
    except OSError as e:
        return "failed", type(e).__name__
    if r.returncode != 0:
        return "failed", f"exit_{r.returncode}"
    note = "exit0_enqueue_only"
    if "resume" in (r.stderr or "").lower():
        note += ";resume_warning"
    return "enqueued", note  # stdout is never trusted as delivery evidence


def expire_stale(rec, t):
    changed = False
    exp = parse_ts(rec["expires_at"])
    for req in rec["requests"]:
        if not is_pending(req):
            continue
        age = (t - parse_ts(req["created_at"])).total_seconds()
        if req["state"] == "send_attempted":
            set_state(req, "ambiguous", t, "interrupted_send")
            changed = True
        if t >= exp or age >= rec["window_seconds"]:
            set_state(req, "expired", t, "window_or_schedule_over")
            changed = True
    if t >= exp and rec["status"] in ("active", "paused"):
        rec["status"] = "expired"
        changed = True
    return changed


def new_request(rec, t):
    ref = "r-" + uuid.uuid4().hex[:12]
    req = {"ref": ref, "created_at": iso(t), "attempts": 0, "history": []}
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
        pend = [r for r in rec["requests"] if is_pending(r)]
        if pend:
            c = {"ref": pend[-1]["ref"], "at": iso(t)}
            rec.setdefault("coalesced", []).append(c)
            del rec["coalesced"][:-KEEP_REQUESTS]
            save(sd, rec)
            out({"result": "coalesced", "pending_ref": pend[-1]["ref"], "state": pend[-1]["state"],
                 "sent": False})
            return 0
        last = rec["requests"][-1] if rec["requests"] else None
        retry = (last and last["state"] == "failed" and last["attempts"] < rec["max_attempts"])
        req = last if retry else new_request(rec, t)
        # target must still be the director this schedule was planned for
        try:
            cur = json.loads(Path(args.binding).read_text())
            same = all(cur.get(k) == rec["binding"][k] for k in ("harness", "thread_id", "owner"))
        except (OSError, ValueError, AttributeError):
            same = False
        if not same:
            set_state(req, "target_changed", t, "binding_mismatch")
            save(sd, rec)
            out({"result": "target_changed", "ref": req["ref"], "sent": False})
            return 1
        if rec["binding"]["harness"] != "codex":
            set_state(req, "unsupported", t, "no_external_sender")
            save(sd, rec)
            out({"result": "unsupported", "ref": req["ref"], "sent": False})
            return 1
        resume = False
        cpath = probe.find_binary("codex")
        if cpath:
            h = probe.cli_help(cpath, "queue")
            resume = bool(h and "--resume" in h)
        req["attempts"] += 1
        set_state(req, "send_attempted", t, f"attempt_{req['attempts']}")
        save(sd, rec)  # durable before the send: a crash leaves send_attempted, never silence
        state, note = send_codex(rec, req["ref"], resume)
        set_state(req, state, now_utc(args), note)
        save(sd, rec)
        out({"result": state, "ref": req["ref"], "note": note, "scope": title_of(rec["scope"]),
             "delivery_proven": False})
        return 0 if state == "enqueued" else 1


# ---------------------------------------------------------------- observe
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
        try:
            o = json.loads(ln)
        except ValueError:
            continue
        p = o.get("payload") if isinstance(o.get("payload"), dict) else {}
        ptype = p.get("type")
        if o.get("type") == "event_msg" and ptype == "task_started":
            turn = p.get("turn_id")
            continue
        if o.get("type") == "turn_context" and p.get("turn_id"):
            turn = p["turn_id"]
        if is_user_line(o):
            blob = "\n".join(_texts(p or o))
            for ref in refs:
                if ref not in found and f"[marc-review {ref}]" in blob:
                    found[ref] = turn
                    res[ref] = "received"
            continue
        if o.get("type") == "event_msg" and ptype == "task_complete":
            for ref, tid in found.items():
                if tid is not None and p.get("turn_id") == tid:
                    res[ref] = "completed"
            continue
        if (o.get("type") == "response_item" and
                (p.get("role") == "assistant" or ptype in ("function_call", "reasoning"))):
            for ref, tid in found.items():
                if tid is not None and tid == turn and res.get(ref) == "received":
                    res[ref] = "review_started"
    return res


def scan_claude(lines, refs):
    res, active = {}, set()
    for ln in lines:
        try:
            o = json.loads(ln)
        except ValueError:
            continue
        m = o.get("message") if isinstance(o.get("message"), dict) else {}
        if o.get("type") == "user" and m.get("role") == "user":
            blob = "\n".join(_texts(m.get("content")))
            for ref in refs:
                if ref not in res and f"[marc-review {ref}]" in blob:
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
    if not base.is_dir() or not ID_RE.match(thread_id):
        return None
    hits = sorted(base.rglob(f"rollout-*{thread_id}*.jsonl"))
    return hits[-1] if hits else None


def cmd_observe(args):
    sd = state_dir(args)
    with Lock(sd, args.schedule):
        rec = load(sd, args.schedule)
        t = now_utc(args)
        refs = [r["ref"] for r in rec["requests"]
                if r["state"] in ("enqueued", "received", "review_started", "ambiguous")]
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
            if not new:
                continue
            cur = req["state"]
            if cur == "ambiguous" or ORDER.index(new) > ORDER.index(cur):
                set_state(req, new, t, "transcript_evidence")
                changed.append({"ref": req["ref"], "state": new})
        if changed:
            save(sd, rec)
        out({"result": "observed" if changed else "no_evidence", "changed": changed})
        return 0


# ---------------------------------------------------------------- lifecycle
def all_ids(sd, only=None):
    if only:
        return [only]
    return sorted(p.stem for p in (sd / "schedules").glob("*.json"))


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
    out(load(state_dir(args), args.schedule))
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


def cmd_reconcile(args):
    sd = state_dir(args)
    t = now_utc(args)
    res = []
    for sid in all_ids(sd, args.schedule):
        with Lock(sd, sid):
            rec = load(sd, sid)
            if expire_stale(rec, t):
                save(sd, rec)
            res.append({"id": sid, "status": rec["status"],
                        "pending": [q["ref"] for q in rec["requests"] if is_pending(q)]})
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
    p.add_argument("--backend", default="cron", choices=["cron", "systemd", "schtasks"])
    p.add_argument("--max-attempts", type=int, default=2)
    p.add_argument("--max-runtime", type=int, default=60)
    p.add_argument("--window-seconds", type=int, default=3600)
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
    p = add("reconcile", cmd_reconcile)
    p.add_argument("--schedule")
    args = ap.parse_args(argv)
    try:
        return args.fn(args)
    except Refused as e:
        msg = str(e)
        print(json.dumps({"result": "refused", "reason": msg}), file=sys.stderr)
        return 3 if msg.startswith("lock_held") else 2


if __name__ == "__main__":
    sys.exit(main())
