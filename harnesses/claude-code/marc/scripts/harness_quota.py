#!/usr/bin/env python3
"""Read-only cross-harness quota table (issue #485). Stdlib only: no network, no
model calls, never runs a harness CLI. Prints JSON (or --text). Unreadable
quota is `unknown`, never zero. `--imbalance` only PROPOSES; it changes no
config or route.

  harness_quota.py [--harness H ...] [--max-age HOURS] [--imbalance]
      [--band PCT] [--codex-home DIR] [--claude-statusline-json FILE]
      [--reading HARNESS=FILE] [--text]
"""
import argparse
import datetime as dt
import json
import math
import os
import sys

HARNESSES = ("claude", "codex", "antigravity", "copilot")
WINDOW_KEYS = {"primary": None, "secondary": None, "five_hour": 300, "seven_day": 10080}
MAX_FILES = 60  # newest rollout files to scan before giving up


SKEW_S = 300  # tolerated clock skew for "observed in the future"
MS_CUTOFF = 1e11  # epoch numbers above this are milliseconds (seconds stay < 1e11 until year 5138)


def iso(ts):
    try:
        return dt.datetime.fromtimestamp(ts, dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    except (ValueError, OverflowError, OSError):
        return None


def parse_ts(v):
    """epoch seconds (>1e11 read as milliseconds) or ISO string -> finite epoch seconds, else None."""
    try:
        if isinstance(v, (int, float)) and not isinstance(v, bool):
            f = float(v)
            if not math.isfinite(f):
                return None
            f = f / 1000.0 if abs(f) > MS_CUTOFF else f
        elif isinstance(v, str):
            f = dt.datetime.fromisoformat(v.replace("Z", "+00:00")).timestamp()
        else:
            return None
        return f if iso(f) else None
    except (ValueError, OverflowError, OSError):
        return None


def redact(path, home):
    """Render a path without the local home: $CODEX_HOME/..., ~/..., else the basename."""
    ap = os.path.abspath(path)
    for prefix, label in ((os.path.abspath(home), "$CODEX_HOME"), (os.path.expanduser("~"), "~")):
        if ap == prefix or ap.startswith(prefix.rstrip(os.sep) + os.sep):
            return label + ap[len(prefix.rstrip(os.sep)):]
    return os.path.basename(ap)


def num(v):
    return not isinstance(v, bool) and isinstance(v, (int, float)) and math.isfinite(v)


def windows_from(rl):
    """Normalize a rate_limits object to [(window_minutes, used_percent, resets_at_epoch)]."""
    out = []
    if not isinstance(rl, dict):
        return out
    for key, default_win in WINDOW_KEYS.items():
        w = rl.get(key)
        if not isinstance(w, dict):
            continue
        used = w.get("used_percent", w.get("used_percentage"))
        if not num(used) or not 0 <= used <= 100:
            continue
        win = w.get("window_minutes", default_win)
        win = int(win) if num(win) and win > 0 and win == int(win) else default_win
        out.append((win, float(used), parse_ts(w.get("resets_at"))))
    return out


def reading(harness, path, rl, observed, now, max_age_h):
    wins = windows_from(rl)
    if not wins:
        return [unknown(harness, "no usable rate_limits in reading", path)]
    rows = []
    for win, used, resets in wins:
        if observed is None:
            why = "stale"
        elif observed > now + SKEW_S:
            why = "future"
        elif resets is not None and resets <= now:
            why = "window_reset"  # the window rolled over after this reading
        elif now - observed > max_age_h * 3600:
            why = "stale"
        else:
            why = None
        rows.append({
            "harness": harness, "window": win, "used_percent": used,
            "resets_at": iso(resets) if resets else None, "source": path,
            "observed_at": iso(observed) if observed else None,
            "status": "unknown" if why else "ok",
            **({"reason": why} if why else {}),
        })
    return rows


def unknown(harness, reason, source="none"):
    return {"harness": harness, "window": None, "used_percent": None, "resets_at": None,
            "source": source, "observed_at": None, "status": "unknown", "reason": reason}


def codex_rows(home, now, max_age_h):
    root = os.path.join(home, "sessions")
    files = []
    for d, _, names in os.walk(root):
        for n in names:
            if n.endswith(".jsonl"):
                p = os.path.join(d, n)
                try:
                    files.append((os.stat(p).st_mtime, p))
                except OSError:
                    pass
    if not files:
        return [unknown("codex", "no local reading")]
    files.sort(reverse=True)
    for mtime, p in files[:MAX_FILES]:
        found = None
        try:
            with open(p, encoding="utf-8", errors="replace") as fh:
                for line in fh:
                    if '"rate_limits"' not in line:
                        continue
                    try:
                        obj = json.loads(line)
                    except (ValueError, RecursionError):
                        continue  # malformed line: skip
                    payload = obj.get("payload") if isinstance(obj, dict) else None
                    rl = payload.get("rate_limits") if isinstance(payload, dict) else None
                    if windows_from(rl):
                        # a present-but-unparseable timestamp is unknown, not silently the file mtime
                        found = (rl, parse_ts(obj["timestamp"]) if "timestamp" in obj else mtime)
        except OSError:
            continue
        if found:
            return reading("codex", redact(p, home), found[0], found[1], now, max_age_h)
    return [unknown("codex", "no rate_limits reading in recent sessions")]


def file_rows(harness, path, now, max_age_h, home):
    src = redact(path, home)
    try:
        with open(path, encoding="utf-8") as fh:
            obj = json.load(fh)
        mtime = os.stat(path).st_mtime
    except (OSError, ValueError, RecursionError) as e:
        return [unknown(harness, f"unreadable source: {type(e).__name__}", src)]
    rl = obj.get("rate_limits") if isinstance(obj, dict) else None
    return reading(harness, src, rl, mtime, now, max_age_h)


def imbalance(rows, band):
    """('yes'|'no'|'unknown', levels, unknown_harnesses). Level = max used across a harness's
    windows. Only harnesses with all-ok rows are compared; the rest are listed, never idle."""
    per = {}
    for r in rows:
        per.setdefault(r["harness"], []).append(r)
    level, unk = {}, []
    for h, rs in per.items():
        if all(r["status"] == "ok" for r in rs):
            level[h] = max(r["used_percent"] for r in rs)
        else:
            unk.append(h)
    if len(level) < 2:
        return "unknown", level, unk
    cool_below = 50  # --band is >= 50, so hot (>= band) and cool (< 50) never overlap
    hot = [h for h, v in level.items() if v >= band]
    cool = [h for h, v in level.items() if v < cool_below]
    return ("yes" if hot and cool else "no"), level, unk


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--harness", action="append", choices=HARNESSES)
    ap.add_argument("--max-age", type=float, default=6.0, help="hours before a reading is stale")
    ap.add_argument("--imbalance", action="store_true")
    ap.add_argument("--band", type=float, default=80.0, help="first containment band, percent")
    ap.add_argument("--codex-home")
    ap.add_argument("--claude-statusline-json")
    ap.add_argument("--reading", action="append", default=[], metavar="HARNESS=FILE")
    ap.add_argument("--text", action="store_true")
    a = ap.parse_args(argv)
    if not 50 <= a.band <= 100:
        ap.error("--band must be within 50..100 (the cool threshold is 50)")

    now = dt.datetime.now(dt.timezone.utc).timestamp()
    files = {}
    for spec in a.reading:
        h, _, p = spec.partition("=")
        if h not in HARNESSES or not p:
            ap.error("--reading expects HARNESS=FILE with HARNESS in " + ",".join(HARNESSES))
        files[h] = p
    if a.claude_statusline_json:
        files["claude"] = a.claude_statusline_json
    home = a.codex_home or os.environ.get("CODEX_HOME") or os.path.join(os.path.expanduser("~"), ".codex")

    rows = []
    for h in a.harness or HARNESSES:
        if h in files:
            rows += file_rows(h, files[h], now, a.max_age, home)
        elif h == "codex":
            rows += codex_rows(home, now, a.max_age)
        else:
            rows.append(unknown(h, "no local reading"))
    result = {"harnesses": rows}
    if a.imbalance:
        state, levels, unk = imbalance(rows, a.band)
        result["imbalance"] = state
        result["detail"] = levels  # always a dict (empty when nothing comparable)
        result["unknown_harnesses"] = unk
        result["band_percent"] = a.band
        result["proposal_scope"] = (
            "proposal only: read-only analysis, cross-validation evidence, roles the "
            "consumer's routes allow; security-review routing and pinned routes need the owner")
    if a.text:
        for r in rows:
            u = "unknown" if r["used_percent"] is None else f"{r['used_percent']:.1f}%"
            print(f"{r['harness']:<12} win={r['window']} used={u} resets={r['resets_at']} "
                  f"status={r['status']}{' (' + r['reason'] + ')' if r.get('reason') else ''} "
                  f"src={r['source']}")
        if a.imbalance:
            print(f"imbalance: {result['imbalance']}")
            print("unknown_harnesses: " + (", ".join(result["unknown_harnesses"]) or "none"))
            if result["imbalance"] == "yes":
                print(result["proposal_scope"])
    else:
        print(json.dumps(result, indent=2, allow_nan=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
