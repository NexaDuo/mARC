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
import os
import sys

HARNESSES = ("claude", "codex", "antigravity", "copilot")
WINDOW_KEYS = {"primary": None, "secondary": None, "five_hour": 300, "seven_day": 10080}
MAX_FILES = 60  # newest rollout files to scan before giving up


def iso(ts):
    return dt.datetime.fromtimestamp(ts, dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def parse_ts(v):
    """epoch seconds or ISO string -> epoch float, else None."""
    try:
        if isinstance(v, (int, float)) and not isinstance(v, bool):
            return float(v)
        if isinstance(v, str):
            return dt.datetime.fromisoformat(v.replace("Z", "+00:00")).timestamp()
    except ValueError:
        pass
    return None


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
        if isinstance(used, bool) or not isinstance(used, (int, float)):
            continue
        win = w.get("window_minutes", default_win)
        out.append((win, float(used), parse_ts(w.get("resets_at"))))
    return out


def reading(harness, path, rl, observed, now, max_age_h):
    wins = windows_from(rl)
    if not wins:
        return [unknown(harness, "no usable rate_limits in reading", path)]
    stale = observed is None or now - observed > max_age_h * 3600
    rows = []
    for win, used, resets in wins:
        rows.append({
            "harness": harness, "window": win, "used_percent": used,
            "resets_at": iso(resets) if resets else None, "source": path,
            "observed_at": iso(observed) if observed else None,
            "status": "unknown" if stale else "ok",
            **({"reason": "stale"} if stale else {}),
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
                    except ValueError:
                        continue  # malformed line: skip
                    rl = (obj.get("payload") or {}).get("rate_limits") if isinstance(obj, dict) else None
                    if windows_from(rl):
                        found = (rl, parse_ts(obj.get("timestamp")) or mtime)
        except OSError:
            continue
        if found:
            return reading("codex", p, found[0], found[1], now, max_age_h)
    return [unknown("codex", "no rate_limits reading in recent sessions")]


def file_rows(harness, path, now, max_age_h):
    try:
        with open(path, encoding="utf-8") as fh:
            obj = json.load(fh)
        mtime = os.stat(path).st_mtime
    except (OSError, ValueError) as e:
        return [unknown(harness, f"unreadable source: {type(e).__name__}", path)]
    rl = obj.get("rate_limits") if isinstance(obj, dict) else None
    return reading(harness, path, rl, mtime, now, max_age_h)


def imbalance(rows, band):
    """('yes'|'no'|'unknown', detail). Harness level = max used across windows."""
    per = {}
    for r in rows:
        per.setdefault(r["harness"], []).append(r)
    if len(per) < 2:
        return "unknown", "fewer than two harnesses compared"
    level = {}
    for h, rs in per.items():
        if any(r["status"] != "ok" for r in rs):
            return "unknown", f"{h} reading unknown"
        level[h] = max(r["used_percent"] for r in rs)
    hot = [h for h, v in level.items() if v >= band]
    cool = [h for h, v in level.items() if v < 50]
    return ("yes" if hot and cool else "no"), level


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
            rows += file_rows(h, files[h], now, a.max_age)
        elif h == "codex":
            rows += codex_rows(home, now, a.max_age)
        else:
            rows.append(unknown(h, "no local reading"))
    result = {"harnesses": rows}
    if a.imbalance:
        state, detail = imbalance(rows, a.band)
        result["imbalance"] = state
        result["detail"] = detail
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
            if result["imbalance"] == "yes":
                print(result["proposal_scope"])
    else:
        print(json.dumps(result, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
