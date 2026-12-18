"""Adjudicate a trusted, SHA-bound execution record without running its command."""

from __future__ import annotations

import re

from workflow_lint import READ_ERRORS, Snapshot, api, identifier, required_policy, revision, REPO

HEADER = "## marc:evidence"
SHA_FIELD = re.compile(r"sha: ([0-9a-f]{40})")


def record(comments, head, trusted):
    """The last trusted marker is authoritative, including malformed records."""
    result = {"state": "MISSING", "sha": None, "url": "", "message": "no trusted evidence record"}
    for comment in comments:
        if comment.get("authorAssociation") not in trusted:
            continue
        lines = (comment.get("body") or "").replace("\r\n", "\n").rstrip("\n").split("\n")
        if not lines or lines[0] != HEADER:
            continue
        result = {"state": "MISSING", "sha": None, "url": comment.get("url", ""),
                  "message": "malformed execution evidence"}
        if any(not line.isprintable() for line in lines):
            continue
        match = SHA_FIELD.fullmatch(lines[1]) if len(lines) > 1 else None
        if not match:
            continue
        result["sha"] = match.group(1)
        if result["sha"] != head:
            result.update(state="STALE", message="evidence refers to another SHA")
            continue
        if len(lines) == 4 and lines[2] == "kind: n/a":
            if lines[3].startswith("reason: ") and lines[3][8:].strip():
                result.update(state="N/A", message=lines[3][8:])
        elif len(lines) == 6 and lines[2] in ("kind: repro", "kind: acceptance"):
            allowed_before = ("before: FAIL ",) if lines[2] == "kind: repro" else (
                "before: FAIL ", "before: ABSENT ")
            if (lines[3].startswith("command: ") and lines[3][9:].strip()
                    and any(lines[4].startswith(prefix) and lines[4][len(prefix):].strip()
                            for prefix in allowed_before)
                    and lines[5].startswith("after: PASS ") and lines[5][12:].strip()):
                result.update(state="PRESENT", message="before and after outcomes recorded at HEAD")
    return result


def check(run, repo, number, head, comments, trusted, expected_base=None):
    result = record(comments, head, trusted)
    result["blocking"] = True
    try:
        endpoint = f"repos/{identifier(repo, REPO)}/pulls/{number}"
        before = revision(api(run, endpoint))
        if before[0] != head:
            raise ValueError("PR HEAD differs from reviewed HEAD; rerun the gate")
        if expected_base is not None and before[1] != expected_base:
            raise ValueError("PR base changed since workflow lint; rerun the gate")
        required = required_policy(Snapshot(run, repo, before[1]), "execution_evidence")
        if revision(api(run, endpoint)) != before:
            raise ValueError("PR head or base changed; rerun the gate")
        result["blocking"] = required and result["state"] not in ("PRESENT", "N/A")
    except READ_ERRORS as error:
        result["policy_error"] = str(error)
    return result
