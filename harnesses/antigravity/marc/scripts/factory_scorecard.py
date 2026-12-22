#!/usr/bin/env python3
"""Read-only, UTC date-range factory metrics from GitHub and explicitly mapped ledgers."""
from __future__ import annotations

import argparse
from datetime import date, datetime, timedelta, timezone
import json
from pathlib import Path
import re
import subprocess
from urllib.parse import urlencode

from board_claim import normalize_comments, parse_marker
from merge_gate import TRUSTED, classify, marker_kind

SOURCE = {
    "review": "trusted PR review comments; rounds grouped by reviewed SHA (proxy); unavailable if historical bodies cannot be recovered",
    "ci": "Actions PR-event runs of selected workflow at final head; individual attempts until merge",
    "owner_touches": "PR and linked issue comments by repository owner login or OWNER association (proxy)",
    "lead_hours": "first trusted, well-formed linked issue claim comment to merge, server timestamps",
    "tokens": "explicit local task/session ledger mapping; recorded coverage only",
    "reverts": "canonical This reverts commit messages on PR base branch (proxy)",
    "reopens": "linked issue timeline reopened events after merge",
    "edited_comments": "trusted comments created before merge but edited later or missing edit timestamp; historical bodies unavailable",
}


def gh(args):
    result = subprocess.run(["gh", "api", *args], capture_output=True, text=True, timeout=90)
    if result.returncode:
        raise ValueError("GitHub API request failed: " + result.stderr.strip())
    return result.stdout


def pages(run, endpoint):
    text = run(["--paginate", endpoint]).strip()
    decoder = json.JSONDecoder()
    while text:
        item, end = decoder.raw_decode(text)
        yield item
        text = text[end:].lstrip()


def endpoint(path, **params):
    return path + "?" + urlencode({"per_page": 100, **params})


def stamp(text):
    return datetime.fromisoformat(text.replace("Z", "+00:00"))


def utc(dt):
    return dt.isoformat().replace("+00:00", "Z")


def array(run, path):
    return [row for page in pages(run, path) for row in page]


def edited_after_merge(comments, merged):
    # Historical bodies are unavailable via the current comments endpoint.
    return sum(c.get("author_association") in TRUSTED and stamp(c["created_at"]) <= merged
               and (not c.get("updated_at") or stamp(c["updated_at"]) > merged) for c in comments)


def reviews(comments, head, merged):
    if edited_after_merge(comments, merged):
        return dict.fromkeys(("rounds", "blocked_rounds", "sec_blocked_rounds",
                              "rev_blocked_rounds", "final_dual_pass"))
    history = []
    final = {}
    for comment in sorted(normalize_comments(comments), key=lambda c: c.created_at):
        if stamp(comment.created_at) > merged or comment.association not in TRUSTED:
            continue
        role = marker_kind(comment.body)
        if not role:
            continue
        value = classify(comment.body, role)
        if value["header_error"] or value["problem"]:
            continue
        sha, verdict = value["reviewed_sha"], value["verdict"]
        history.append((sha, role, verdict, stamp(comment.created_at)))
        if sha == head:
            final[role] = (verdict, stamp(comment.created_at))
    dual_pass = all(final.get(role, ("", None))[0] == "PASS" for role in ("sec", "rev"))
    cutoff = max(final[role][1] for role in ("sec", "rev")) if dual_pass else merged
    rounds = {}
    for sha, role, verdict, created in history:
        if created <= cutoff:
            rounds.setdefault(sha, set())
            if verdict == "BLOCK":
                rounds[sha].add(role)
    return {"rounds": len(rounds), "blocked_rounds": sum(bool(v) for v in rounds.values()),
            "sec_blocked_rounds": sum("sec" in v for v in rounds.values()),
            "rev_blocked_rounds": sum("rev" in v for v in rounds.values()),
            "final_dual_pass": dual_pass}


def claim_time(issue, comments, merged):
    candidates = []
    for comment in normalize_comments(comments):
        marker = parse_marker(comment, issue)
        if marker and marker.kind == "claim" and marker.trusted and marker.well_formed:
            created = stamp(comment.created_at)
            if created <= merged:
                candidates.append(created)
    return min(candidates, default=None)


def linked_issues(run, repo, number):
    owner, name = repo.split("/")
    query = """query($owner:String!,$repo:String!,$n:Int!,$after:String){
      repository(owner:$owner,name:$repo){pullRequest(number:$n){
        closingIssuesReferences(first:100,after:$after){pageInfo{hasNextPage endCursor}
        nodes{number repository{nameWithOwner}}}}}}"""
    result = set()
    cursor = None
    while True:
        args = ["graphql", "-f", f"query={query}", "-f", f"owner={owner}", "-f",
                f"repo={name}", "-F", f"n={number}"]
        if cursor:
            args += ["-f", f"after={cursor}"]
        obj = json.loads(run(args))
        conn = obj["data"]["repository"]["pullRequest"]["closingIssuesReferences"]
        # The requested repo is the report's boundary.
        result.update(row["number"] for row in conn["nodes"]
                      if row["repository"]["nameWithOwner"].lower() == repo.lower())
        page = conn["pageInfo"]
        if not page["hasNextPage"]:
            return sorted(result)
        if not page.get("endCursor") or page["endCursor"] == cursor:
            raise ValueError("incomplete linked issue pagination")
        cursor = page["endCursor"]


def ci_runs(run, prefix, head, merged, workflow):
    rows = list(pages(run, endpoint(f"{prefix}/actions/runs", head_sha=head,
                                    event="pull_request")))
    runs = [r for page in rows for r in page["workflow_runs"]]
    if rows and len(runs) != rows[0]["total_count"]:
        raise ValueError("incomplete Actions run list")
    attempts = []
    for row in runs:
        if row["name"] != workflow or row["head_sha"] != head:
            continue
        for attempt in range(1, row["run_attempt"] + 1):
            detail = row if attempt == row["run_attempt"] else json.loads(run([
                f"{prefix}/actions/runs/{row['id']}/attempts/{attempt}"]))
            if stamp(detail["run_started_at"]) <= merged:
                attempts.append(detail)
    green = min((stamp(a["updated_at"]) for a in attempts
                 if a["conclusion"] == "success" and stamp(a["updated_at"]) <= merged), default=None)
    if green is not None:
        return {"attempts_until_green": sum(stamp(a["run_started_at"]) <= green for a in attempts),
                "green_before_merge": True}
    return {"attempts_until_green": None, "green_before_merge": False, "observed_attempts": len(attempts)}


def count_owner(comments, owner, merged):
    return sum(stamp(c.created_at) <= merged and
               (c.association == "OWNER" or c.login.casefold() == owner.casefold())
               for c in normalize_comments(comments))


def ledger_totals(mappings, number):
    output = {}
    for source, entries in mappings.items():
        totals = []
        for pr, key, filename in entries:
            if int(pr) != number:
                continue
            path = Path(filename)
            data = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
            if source == "task":
                records = [r for r in data if r.get("task") == key]
                values = [r.get("input_tokens", 0) + r.get("output_tokens", 0)
                          + (r.get("cache_read_input_tokens", 0) + r.get("cache_creation_input_tokens", 0)
                             if r.get("harness") == "claude" else 0)
                          for r in records if "input_tokens" in r and "output_tokens" in r]
            else:
                records = {r["turn_index"]: r for r in data if r.get("session_id") == key}
                values = [r["input"] + r["output"] + r["cache_read"] + r["cache_write"]
                          for r in records.values()]
            if values:
                totals.append(sum(values))
        output[source] = sum(totals) if totals else None
    return output


def metric(run, repo, number, days, workflow, mappings, now):
    prefix = f"repos/{repo}"
    pr = json.loads(run([f"{prefix}/pulls/{number}"]))
    merged, head = stamp(pr["merged_at"]), pr["head"]["sha"]
    until = min(now, merged + timedelta(days=days))
    comments = array(run, endpoint(f"{prefix}/issues/{number}/comments"))
    issues = linked_issues(run, repo, number)
    claims, reopen, edited_claim_comments = [], 0, 0
    owner = count_owner(comments, repo.split("/")[0], merged)
    for issue in issues:
        records = array(run, endpoint(f"{prefix}/issues/{issue}/comments"))
        edited_claim_comments += edited_after_merge(records, merged)
        claim = claim_time(issue, records, merged)
        if claim:
            claims.append(claim)
        owner += count_owner(records, repo.split("/")[0], merged)
        timeline = array(run, endpoint(f"{prefix}/issues/{issue}/timeline"))
        reopen += sum(row.get("event") == "reopened" and merged < stamp(row["created_at"]) <= until
                      for row in timeline)
    commits = array(run, endpoint(f"{prefix}/commits", sha=pr["base"]["ref"],
                                  since=utc(merged), until=utc(until)))
    canonical = re.compile(r"(?im)^This reverts commit " + re.escape(pr["merge_commit_sha"]) + r"(?:\.?$|, reversing\nchanges made to [0-9a-f]{40}\.?$)")
    reverts = sum(merged < stamp(row["commit"]["committer"]["date"]) <= until and
                  bool(canonical.search(row["commit"]["message"])) for row in commits)
    return {"pr": number, "head": head, "merged_at": utc(merged), "issues": issues,
            **reviews(comments, head, merged), **ci_runs(run, prefix, head, merged, workflow),
            "owner_touches": owner, "lead_hours": round((merged-min(claims)).total_seconds()/3600, 2)
            if claims and not edited_claim_comments else None,
            "edited_pr_comments": edited_after_merge(comments, merged),
            "edited_claim_comments": edited_claim_comments,
            "tokens": ledger_totals(mappings, number), "reverts": reverts, "reopens": reopen,
            "followup_complete": now >= merged + timedelta(days=days)}


def report(run, repo, start, end, days, workflow, mappings, now):
    if not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", repo) or any(
            part in {".", ".."} for part in repo.split("/")):
        raise ValueError("expected OWNER/REPO")
    search = list(pages(run, endpoint("search/issues", q=f"repo:{repo} is:pr is:merged merged:{start}..{end}")))
    hits = [r for page in search for r in page["items"]]
    if not search or any(p["incomplete_results"] for p in search) or len(hits) != search[0]["total_count"]:
        raise ValueError("incomplete PR search; use a smaller date range")
    if len({r["number"] for r in hits}) != len(hits):
        raise ValueError("duplicate PR search rows; retry")
    rows = [metric(run, repo, hit["number"], days, workflow, mappings, now)
            for hit in sorted(hits, key=lambda r: r["number"])]
    aggregate = {}
    for key in ("rounds", "blocked_rounds", "sec_blocked_rounds", "rev_blocked_rounds",
                "attempts_until_green", "owner_touches", "lead_hours", "reverts", "reopens",
                "edited_pr_comments", "edited_claim_comments"):
        values = [row[key] for row in rows if row[key] is not None]
        aggregate[key] = {"sum": sum(values) if values else None, "coverage": len(values)}
    for key in ("final_dual_pass", "green_before_merge", "followup_complete"):
        values = [row[key] for row in rows if row[key] is not None]
        aggregate[key] = {"sum": sum(values) if values else None, "coverage": len(values)}
    for source in mappings:
        values = [row["tokens"][source] for row in rows if row["tokens"][source] is not None]
        aggregate[source + "_tokens"] = {"sum": sum(values) if values else None, "coverage": len(values)}
    return {"repo": repo, "range": [str(start), str(end)], "ci_workflow": workflow,
            "followup_days": days, "observed_at": utc(now), "sources": SOURCE,
            "prs": rows, "aggregate": aggregate}


def shown(value):
    return "unavailable" if value is None else str(value)


def markdown(result):
    lines = ["| PR | Rounds | Blocked | Sec | Rev | Dual PASS | CI to green | Owner touches* | Lead h | Task tokens | Claude tokens | Reverts* | Reopens | Window complete |",
             "|---|---:|---:|---:|---:|---|---:|---:|---:|---:|---:|---:|---:|---|"]
    for row in result["prs"]:
        cells = [row[k] for k in ("pr","rounds","blocked_rounds","sec_blocked_rounds","rev_blocked_rounds",
                                  "final_dual_pass","attempts_until_green","owner_touches","lead_hours")]
        cells += [row["tokens"].get("task"), row["tokens"].get("claude"), row["reverts"], row["reopens"],
                  row["followup_complete"]]
        lines.append("| " + " | ".join(map(shown,cells)) + " |")
    lines += ["", "Aggregate (sum; PRs with data / total):"]
    for key, value in result["aggregate"].items():
        lines.append(f"- {key}: {shown(value['sum'])}; {value['coverage']}/{len(result['prs'])}")
    lines += ["", "Sources and proxies:"] + [f"- {k}: {v}" for k,v in result["sources"].items()]
    return "\n".join(lines)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--repo", required=True)
    p.add_argument("--from", dest="start", type=date.fromisoformat, required=True)
    p.add_argument("--to", dest="end", type=date.fromisoformat, required=True)
    p.add_argument("--followup-days", type=int, default=14)
    p.add_argument("--ci-workflow", default="CI")
    p.add_argument("--task-ledger", nargs=3, action="append", metavar=("PR","TASK","PATH"), default=[])
    p.add_argument("--claude-ledger", nargs=3, action="append", metavar=("PR","SESSION","PATH"), default=[])
    p.add_argument("--json", action="store_true")
    a = p.parse_args()
    for entries in (a.task_ledger, a.claude_ledger):
        selectors = [(key, str(Path(filename).resolve())) for _, key, filename in entries]
        if len(set(selectors)) != len(selectors):
            p.error("a ledger selector can be attributed to only one PR")
    if a.end < a.start or a.followup_days < 0:
        p.error("invalid range or follow-up window")
    try:
        result = report(gh, a.repo, a.start, a.end, a.followup_days, a.ci_workflow,
                        {"task": a.task_ledger, "claude": a.claude_ledger}, datetime.now(timezone.utc))
    except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError) as e:
        p.exit(2, f"scorecard error: {e}\n")
    print(json.dumps(result, indent=2, sort_keys=True) if a.json else markdown(result))


if __name__ == "__main__":
    main()
