#!/usr/bin/env python3
"""Combine factory scorecard and owner decision JSON snapshots on stdout only."""
from __future__ import annotations

import argparse
import json
import math
from pathlib import Path
import re
import unicodedata

REPO = re.compile(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+")
METRICS = (
    ("rounds", "Review rounds"), ("blocked_rounds", "Blocked rounds"),
    ("sec_blocked_rounds", "Security BLOCK rounds"), ("rev_blocked_rounds", "Correctness BLOCK rounds"),
    ("attempts_until_green", "CI attempts to green"), ("owner_touches", "Owner touches (proxy)"),
    ("lead_hours", "Claim-to-merge hours"), ("task_tokens", "Task ledger tokens"),
    ("claude_tokens", "Claude telemetry tokens"), ("reverts", "Reverts (proxy)"),
    ("reopens", "Reopen events"), ("final_dual_pass", "Dual PASS PRs"),
    ("green_before_merge", "Green-before-merge PRs"), ("followup_complete", "Complete follow-up windows"),
)


def text(value, limit=240):
    if value is None:
        return "unavailable"
    if not isinstance(value, str):
        raise ValueError("expected text in snapshot")
    # Input fields are external text, never terminal control instructions.
    value = "".join(" " if unicodedata.category(char).startswith("C") or unicodedata.category(char) in {"Zl", "Zp"}
                    else char for char in value)
    return value if len(value)<=limit else value[:limit-1]+"…"


def scalar(value):
    if value is None:
        return "unavailable"
    if isinstance(value,bool):
        return "yes" if value else "no"
    if not isinstance(value,(int,float)) or not math.isfinite(value):
        raise ValueError("invalid numerical metric in snapshot")
    return str(value)


def number(value):
    if type(value) is not int or value < 1:
        raise ValueError("invalid issue or PR number")
    return value


def link(repo, kind, value):
    return f"https://github.com/{repo}/{kind}/{number(value)}"


def item_link(repo, row, kind):
    fallback = link(repo,kind,row["number"])
    url = row.get("url")
    # Keep a comment link only when it belongs to the same work item/repo.
    if isinstance(url,str) and re.fullmatch(
            re.escape(f"https://github.com/{repo}/")+rf"(?:issues|pull)/{row['number']}(?:#issuecomment-[0-9]+)?",url):
        return url
    return fallback


def rows(data, key):
    value = data[key]
    if not isinstance(value,list) or not all(isinstance(row,dict) for row in value):
        raise ValueError(f"{key} must be an array of objects")
    return value


def report(score, queue):
    repo=score["repo"]
    if (not isinstance(repo,str) or not REPO.fullmatch(repo)
            or any(part in {".",".."} for part in repo.split("/")) or queue["repo"]!=repo):
        raise ValueError("scorecard and decision queue must identify the same OWNER/REPO")
    prs=rows(score,"prs")
    pending,ready,blocked=(rows(queue,key) for key in ("pending","ready_prs","blocked_unknown"))
    dates=score["range"]
    if not isinstance(dates,list) or len(dates)!=2:
        raise ValueError("scorecard range must contain two dates")
    lines=[f"mARC factory snapshot — {repo}",
           f"Merge range: {text(dates[0])} to {text(dates[1])}; observed: {text(score.get('observed_at'))}",
           f"Queue owner: {text(queue.get('owner_login'))}; age values from supplied queue snapshot",
           "Live agent activity, cancellation and refresh are unavailable in this read-only snapshot.",
           "",f"Delivered PRs ({len(prs)})"]
    for row in prs:
        tokens=row.get("tokens") or {}
        issue_links=", ".join(link(repo,"issues",issue) for issue in row.get("issues",[])) or "unavailable"
        lines += [f"- PR #{number(row['pr'])} {link(repo,'pull',row['pr'])}",
                  f"  Merged: {text(row.get('merged_at'))}; issues: {issue_links}",
                  f"  Review rounds {scalar(row.get('rounds'))}; BLOCK rounds {scalar(row.get('blocked_rounds'))}"
                  f" (sec {scalar(row.get('sec_blocked_rounds'))}, rev {scalar(row.get('rev_blocked_rounds'))}); "
                  f"dual PASS {scalar(row.get('final_dual_pass'))}",
                  f"  CI to green {scalar(row.get('attempts_until_green'))}; owner touches (proxy) "
                  f"{scalar(row.get('owner_touches'))}; lead hours {scalar(row.get('lead_hours'))}",
                  f"  Tokens: task {scalar(tokens.get('task'))}; Claude {scalar(tokens.get('claude'))} (separate, may overlap)",
                  f"  Reverts (proxy) {scalar(row.get('reverts'))}; reopens {scalar(row.get('reopens'))}; "
                  f"follow-up complete {scalar(row.get('followup_complete'))}"]
    lines.append("\nAggregate (sum; coverage = PRs with data / total)")
    aggregate=score.get("aggregate") or {}
    for key,label in METRICS:
        value=aggregate.get(key) or {}
        lines.append(f"  {label}: {scalar(value.get('sum'))} ({scalar(value.get('coverage'))}/{len(prs)})")
    lines.append(f"\nPending decisions ({len(pending)})")
    for row in pending:
        lines += [f"- #{number(row['number'])} ({scalar(row.get('age_hours'))} h) {item_link(repo,row,'issues')}",
                  f"  Question: {text(row.get('question'))}",
                  f"  Options: {text(row.get('options'))}",
                  f"  Recommendation: {text(row.get('recommendation'))}",
                  f"  Parked: {text(row.get('parked'))}"]
    lines.append(f"\nPRs ready for owner merge ({len(ready)})")
    for row in ready:
        verdicts=row.get("review_verdicts") or {}
        lines.append(f"- #{number(row['number'])} ({scalar(row.get('age_hours'))} h) {item_link(repo,row,'pull')}"
                     f" | sec {text(verdicts.get('sec'))}; rev {text(verdicts.get('rev'))}; "
                     f"lint {text(row.get('workflow_lint'))}; evidence {text(row.get('execution_evidence'))}")
    lines.append(f"\nBlocked, reason unknown ({len(blocked)})")
    for row in blocked:
        lines.append(f"- #{number(row['number'])} {item_link(repo,row,'issues')} | {text(row.get('title'))}"
                     f" | {text(row.get('state'))}")
    warnings=queue.get("warnings") or []
    if not isinstance(warnings,list):
        raise ValueError("queue warnings must be an array")
    if warnings:
        lines.append("\nQueue diagnostics")
        lines.extend("- "+text(warning) for warning in warnings)
    return "\n".join(lines)


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--scorecard",required=True,type=Path,help="factory_scorecard.py --json output")
    p.add_argument("--decisions",required=True,type=Path,help="board.py decisions --json output")
    args=p.parse_args()
    try:
        score=json.loads(args.scorecard.read_text(encoding="utf-8"))
        queue=json.loads(args.decisions.read_text(encoding="utf-8"))
        if not isinstance(score,dict) or not isinstance(queue,dict):
            raise ValueError("snapshots must be JSON objects")
        output=report(score,queue)
    except (OSError,ValueError,KeyError,TypeError,AttributeError,OverflowError) as error:
        p.exit(2,f"factory snapshot error: {text(str(error))}\n")
    print(output)


if __name__=="__main__":
    main()
