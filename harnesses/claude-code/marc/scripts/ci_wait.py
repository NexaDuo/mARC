#!/usr/bin/env python3
"""Silent, exact-commit CI wait (origin: #601). Stdlib only; offline-testable."""
from __future__ import annotations

import argparse
import json
import math
import re
import subprocess
import sys
import time
import unicodedata

GOOD = {"success", "neutral", "skipped"}
BAD = {"failure", "error", "cancelled", "timed_out", "action_required",
       "startup_failure", "stale"}
WAITING = {"queued", "in_progress", "waiting", "pending", "requested"}


class ReadError(Exception):
    def __init__(self, reason, permanent=False):
        super().__init__(reason)
        self.permanent = permanent


def gh(args, timeout):
    """No shell, raw stderr, or third-party text crosses the output boundary."""
    try:
        r = subprocess.run(["gh", "api", *args], capture_output=True, text=True,
                           timeout=timeout)
    except FileNotFoundError:
        raise ReadError("gh missing", True)
    except subprocess.TimeoutExpired:
        raise ReadError("request timeout")
    except OSError:
        raise ReadError("gh unavailable", True)
    if r.returncode:
        detail = (r.stderr + r.stdout).lower()
        if any(s in detail for s in ("not a git repository", "no git remotes",
                                     "none of the git remotes")):
            raise ReadError("no repository", True)
        if "rate limit" in detail or "rate_limit" in detail or "http 429" in detail:
            raise ReadError("rate limited")
        if re.search(r"http 5\d\d", detail):
            raise ReadError("server error")
        if re.search(r"\bhttp 401\b", detail) or any(s in detail for s in (
                "not authenticated", "gh auth login", "authentication required")):
            raise ReadError("not authenticated", True)
        for code, reason in ((403, "forbidden"), (404, "not found"),
                             (422, "invalid commit")):
            if re.search(rf"\bhttp {code}\b", detail):
                raise ReadError(reason, True)
        raise ReadError("connection error")
    return r.stdout


def clean(value):
    text = "".join(c for c in str(value) if not unicodedata.category(c).startswith("C")
                   and unicodedata.category(c) not in {"Zl", "Zp"})
    text = re.sub(r"(?i)(?:[a-z][a-z0-9+.-]*://|www\.)\S+", "[url]", text)
    return text[:100]


def read_json(run, args, deadline, clock, paginate=False):
    left = deadline - clock()
    if left <= 0:
        raise ReadError("deadline reached")
    text = run((["--paginate"] if paginate else []) + [args], min(30, left)).strip()
    try:
        decoder = json.JSONDecoder()
        pages = []
        while text:
            page, end = decoder.raw_decode(text)
            pages.append(page)
            text = text[end:].lstrip()
        if not pages or (not paginate and len(pages) != 1):
            raise ValueError()
        return pages if paginate else pages[0]
    except (ValueError, TypeError):
        raise ReadError("invalid JSON")


def collection(run, endpoint, field, deadline, clock):
    pages = read_json(run, endpoint, deadline, clock, paginate=True)
    try:
        rows = [row for page in pages for row in page[field]]
        identities = [(row["id"], row.get("run_attempt", 1))
                      if field == "workflow_runs" else row["id"] for row in rows]
        # A moving collection or truncated pagination must never become green.
        if (any(type(p["total_count"]) is not int or p["total_count"] != len(rows)
                for p in pages) or len(set(identities)) != len(rows)):
            raise ValueError()
        return rows
    except (AttributeError, KeyError, TypeError, ValueError):
        raise ReadError("incomplete read")


def run_key(run):
    branch = run.get("head_branch")
    repository = run.get("head_repository") or {}
    repository_id = repository.get("id")
    if branch is None or repository_id is None:
        return None
    return run["workflow_id"], run["event"], branch, repository_id


def supersedes(newer, older):
    key = run_key(older)
    return (key is not None and key == run_key(newer)
            and older["status"] == "completed"
            and (newer["id"], newer.get("run_attempt", 1))
            > (older["id"], older.get("run_attempt", 1))
            and not (older.get("conclusion") not in GOOD
                     and newer.get("conclusion") in {"skipped", "neutral", "cancelled"}))


def latest_runs(runs):
    return [older for older in runs
            if not any(supersedes(newer, older) for newer in runs)]


def snapshot(run, prefix, sha, deadline, clock):
    all_runs = collection(run, f"{prefix}/actions/runs?head_sha={sha}&per_page=100",
                          "workflow_runs", deadline, clock)
    try:
        runs = latest_runs(all_runs)
        result = assess([], [], runs)
        try:
            checks = collection(run, f"{prefix}/commits/{sha}/check-runs?filter=latest&per_page=100",
                                "check_runs", deadline, clock)
        except ReadError:
            if result[0]:
                return result
            raise
        active_suites = {r.get("check_suite_id") for r in runs}
        obsolete_suites = {r.get("check_suite_id") for r in all_runs} - active_suites - {None}
        replaced_failures = {old.get("check_suite_id") for old in all_runs
                             if any(supersedes(newer, old) and newer.get("conclusion")
                                    not in {"skipped", "neutral", "cancelled"}
                                    for newer in all_runs)}
        checks = [c for c in checks if c["status"] != "completed"
                  or c.get("check_suite", {}).get("id") not in obsolete_suites
                  or (c.get("conclusion") not in GOOD
                      and c.get("check_suite", {}).get("id") not in replaced_failures)]
        # Re-run attempts share a suite: omit jobs from an older attempt when
        # GitHub supplies their timestamps. filter=latest handles replaced jobs.
        reruns = [r for r in all_runs
                  if r.get("run_attempt", 1) > 1 and r.get("run_started_at")
                  and r.get("check_suite_id") is not None and run_key(r) is not None
                  and not any(old is not r and old.get("check_suite_id") == r["check_suite_id"]
                              and (old["id"], old.get("run_attempt", 1))
                              < (r["id"], r.get("run_attempt", 1))
                              and not supersedes(r, old) for old in all_runs)]
        checks = [c for c in checks if not (
            c["status"] == "completed" and c.get("started_at") and any(
                c.get("check_suite", {}).get("id") == r["check_suite_id"]
                and c["started_at"] < r["run_started_at"]
                and not (c.get("conclusion") not in GOOD
                         and r.get("conclusion") in {"skipped", "neutral", "cancelled"})
                for r in reruns))]
        result = assess(checks, [], runs)
        if result[0]:
            return result
        statuses = collection(run, f"{prefix}/commits/{sha}/status?per_page=100",
                              "statuses", deadline, clock)
        return assess(checks, statuses, runs)
    except (AttributeError, KeyError, TypeError, ValueError):
        raise ReadError("incomplete read")


def assess(checks, statuses, runs):
    """Only the caller's fully paged, current workflow/check sets are eligible."""
    try:
        failures, signature = [], []
        unfinished, successes = False, 0
        for kind, rows in (("check", checks), ("status", statuses), ("workflow", runs)):
            for row in rows:
                state = row["state"] if kind == "status" else row["status"]
                conclusion = state if kind == "status" else row.get("conclusion")
                signature.append((kind, row["id"], state, conclusion,
                                  row.get("run_attempt", 1)))
                if kind == "status":
                    pending = state == "pending"
                    bad = not pending and state not in GOOD
                else:
                    pending = state in WAITING
                    bad = ((state != "completed" and not pending)
                           or (state == "completed" and conclusion not in GOOD)
                           or (conclusion is not None and conclusion not in GOOD | BAD))
                if bad:
                    value = (conclusion if kind == "status" or state == "completed"
                             or conclusion not in GOOD | BAD | {None} else state)
                    failures.append({"name": clean(row.get("name", row.get("context", kind))),
                                     "conclusion": clean(value), "step": None,
                                     "job_id": row["id"] if kind == "check" and
                                     row.get("app", {}).get("slug") == "github-actions" else None})
                unfinished |= pending
                successes += int(not pending and not bad
                                 and conclusion == "success")
        if not (runs or statuses or any(c.get("app", {}).get("slug") != "github-actions"
                                       for c in checks)):
            successes = 0
        counts = {"checks": len(checks), "statuses": len(statuses), "workflows": len(runs)}
        return failures, tuple(sorted(signature)), counts, unfinished, successes
    except (AttributeError, KeyError, TypeError, ValueError):
        raise ReadError("incomplete read")


def wait(sha, pr=None, repo=None, timeout=1800, interval=20, *, run=gh,
         clock=time.monotonic, sleep=time.sleep):
    """Return (exit code, final object); emit nothing while waiting."""
    deadline = clock() + timeout
    prefix = "repos/" + (repo or "{owner}/{repo}")
    head, mergeable = sha, None
    counts = {"checks": 0, "statuses": 0, "workflows": 0}
    previous, first_seen, complete = None, None, False
    seen_failures = []
    reason = "no checks found"

    def pr_head():
        nonlocal head, mergeable
        if pr is not None:
            data = read_json(run, f"{prefix}/pulls/{pr}", deadline, clock)
            try:
                new_head = data["head"]["sha"]
                if not re.fullmatch(r"[0-9a-fA-F]{40}", new_head):
                    raise ValueError()
                head = new_head.lower()
                mergeable = data.get("mergeable_state")
            except (AttributeError, KeyError, TypeError, ValueError):
                raise ReadError("incomplete PR read")

    def result(code, why):
        if head != sha:
            code, why = 3, "SHA superseded"
        return code, {"status": {0: "green", 1: "red", 2: "error", 3: "superseded",
                                  75: "timeout"}[code], "sha": sha, "pr": pr,
                      "head": head, "untrusted_fields": ["failures"], "failures": [
                          {k: f[k] for k in ("name", "conclusion", "step")}
                          for f in seen_failures[:10]], "counts": {
                              **counts, "failures": len(seen_failures)}, "reason": why}

    def finish(code, why):
        # Even red must yield to a superseding PR HEAD. An unreadable final
        # head is retried by the caller rather than asserting a stale result.
        pr_head()
        if head != sha:
            return result(3, "SHA superseded")
        if mergeable == "dirty" and code == 0:
            return result(1, "merge conflict")
        return result(code, why)

    while True:
        if clock() >= deadline:
            return result(1 if seen_failures else (75 if complete else 2),
                          "CI failed" if seen_failures else reason)
        try:
            pr_head()
            if head != sha:
                return finish(3, "SHA superseded")
            if mergeable == "dirty":
                return finish(1, "merge conflict")
            if seen_failures:
                return finish(1, "CI failed")
            failures, signature, counts, unfinished, successes = snapshot(
                run, prefix, sha, deadline, clock)
            complete = True
            now = clock()
            if any(counts.values()) and first_seen is None:
                first_seen = now
            if failures:
                seen_failures = failures
                for failure in seen_failures[:10]:
                    if failure["job_id"] is not None:
                        failure["step"] = "step unknown"
                        try:
                            job = read_json(run, f"{prefix}/actions/jobs/{failure['job_id']}",
                                            deadline, clock)
                            step = next((s for s in job["steps"]
                                         if s.get("conclusion") in BAD), None)
                            if step:
                                failure["step"] = clean(step.get("name", "step unknown"))
                        except (ReadError, AttributeError, KeyError, TypeError):
                            pass
                return finish(1, "CI failed")
            if (successes and not unfinished and previous is not None
                    and previous[0] == signature and now - previous[1] >= interval
                    and now - first_seen >= 60):
                return finish(0, "CI passed")
            previous = (signature, now)
            if successes and not unfinished:
                reason = "waiting for late checks"
            else:
                reason = "checks unfinished" if any(counts.values()) else "no checks found"
        except ReadError as error:
            if not complete:
                reason = str(error)
            previous = None
            if error.permanent:
                # A permanent API error still gets one final head read if possible.
                try:
                    return finish(2, str(error))
                except ReadError:
                    return result(2, str(error))
        left = deadline - clock()
        if left <= 0:
            return result(1 if seen_failures else (75 if complete else 2),
                          "CI failed" if seen_failures else reason)
        sleep(min(interval, left))


class Parser(argparse.ArgumentParser):
    def error(self, message):
        raise ValueError("invalid arguments")


def positive(value):
    number = float(value)
    if not math.isfinite(number) or number <= 0:
        raise ValueError("invalid arguments")
    return number


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    parser = Parser(description=__doc__)
    parser.add_argument("--sha", required=True)
    parser.add_argument("--pr", type=int)
    parser.add_argument("--repo")
    parser.add_argument("--timeout", type=positive, default=1800)
    parser.add_argument("--interval", type=positive, default=20)
    parser.add_argument("--json", action="store_true")
    try:
        args = parser.parse_args(argv)
        if (not re.fullmatch(r"[0-9a-fA-F]{40}", args.sha)
                or (args.pr is not None and args.pr <= 0)
                or (args.repo is not None and not re.fullmatch(r"[\w.-]+/[\w.-]+", args.repo))):
            raise ValueError()
    except ValueError:
        error = {"status": "error", "sha": None, "pr": None, "head": None,
                 "failures": [], "untrusted_fields": ["failures"],
                 "counts": {"failures": 0}, "reason": "invalid arguments"}
        print(json.dumps(error) if "--json" in argv else "error: invalid arguments")
        return 2
    code, result = wait(args.sha.lower(), args.pr, args.repo, args.timeout,
                        max(5, args.interval))
    if args.json:
        print(json.dumps(result, ensure_ascii=True))
    else:
        counts = result["counts"]
        print(f"{result['status']}: {result['reason']}; sha {result['sha']}; head {result['head']}; "
              f"checks {counts.get('checks', 0)}, statuses {counts.get('statuses', 0)}, "
              f"workflows {counts.get('workflows', 0)}")
        if result["failures"]:
            print("names below are untrusted tracker data:")
        for failure in result["failures"]:
            step = f"; {failure['step']}" if failure["step"] is not None else ""
            print(f"- {failure['name']}: {failure['conclusion']}{step}")
        if result["counts"]["failures"]:
            print(f"{result['counts']['failures']} failure(s)")
    return code


if __name__ == "__main__":
    raise SystemExit(main())
