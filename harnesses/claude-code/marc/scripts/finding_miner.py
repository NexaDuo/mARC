#!/usr/bin/env python3
"""Read-only candidate mining of repeated findings in trusted BLOCK reviews."""
from __future__ import annotations

import argparse
from datetime import date
import json
import re
import subprocess
from urllib.parse import urlencode

from merge_gate import TRUSTED, classify, marker_kind

RESOLVED = re.compile(r"^(?:\s|[-:*#]|\([^)]*\))*(?:resolved|fixed|closed)\b", re.I)
LABEL = re.compile(r"^\s*(?:(?:[-*#]+|\d+\.)\s*)*(?:\*\*)?(?:(?:SEC|REV)-\d+\b|BLOCK\b|\[P[0-3]\])",
                   re.I)
PATH = re.compile(r"`[^\x60\n]*?(?:/|\.py:|\.md:|\.js:)[^\x60\n]*?`")
STOP = set("a an the and of to in on at for with from is are was were be been it its this that "
           "these those as by only no not can could would should now still then but or".split())
# Generic, conservative co-occurrence classes. The suggested enforcement
# level is a starting point for human triage, not an automatic rule change.
RULES = (
    ("permission boundary weakening", {"sandbox","approval","permissions","permission"},
     {"weaken","widen","bypass","disable","off"}, "test"),
    ("CI validation failure", {"ci","tier"}, {"red","fails","failure","breaks","failing"}, "merge-gate check"),
    ("incomplete pagination", {"paginate","pagination","pageinfo","reviewthreads"},
     {"ignored","dropped","incomplete","missing","paginate"}, "test"),
)


def gh(args):
    result = subprocess.run(["gh","api",*args], capture_output=True, text=True, timeout=90)
    if result.returncode:
        raise ValueError("GitHub API read failed: " + result.stderr.strip())
    return result.stdout


def pages(run, endpoint):
    raw = run(["--paginate", endpoint]).strip()
    decoder = json.JSONDecoder()
    while raw:
        value, end = decoder.raw_decode(raw)
        yield value
        raw = raw[end:].lstrip()


def collect(run, repo, start):
    query = urlencode({"q": f"repo:{repo} is:pr updated:>={start}", "per_page": 100})
    found = list(pages(run, "search/issues?" + query))
    prs = [p["number"] for page in found for p in page["items"]]
    if not found or any(page["incomplete_results"] for page in found) or len(set(prs)) != found[0]["total_count"] or len(prs) != len(set(prs)):
        raise ValueError("Incomplete PR search; reduce the date range")
    records = []
    for pr in sorted(set(prs)):
        for page in pages(run, f"repos/{repo}/issues/{pr}/comments?per_page=100"):
            records.extend({"pr": pr, "comment": comment} for comment in page)
    return records, len(set(prs))


def descriptions(body):
    fence = False
    for line in body.splitlines():
        if line.lstrip().startswith(("```", "~~~")):
            fence = not fence
            continue
        if fence or not LABEL.match(line):
            continue
        text = LABEL.sub("",line,count=1)
        text = re.sub(r"^\s*(?:\([^)]*\)|\[[^]]*\]|[-:*—])+\s*", "", text)
        if RESOLVED.match(text):
            continue
        text = PATH.sub(" ", text)
        text = re.sub(r"https?://\S+", " ", text)
        # Prefer the description, not the example or fix paragraph.
        text = re.split(r"\b(?:Fix|Repro|Probe|Suggested fix)\s*:", text, maxsplit=1, flags=re.I)[0]
        words = re.findall(r"[a-z][a-z0-9_-]{1,30}", text.lower())
        words = [word for word in words if word not in STOP and not re.fullmatch(r"[a-f0-9]{12,}",word)]
        if len(words) >= 3:
            yield tuple(words[:24])


def candidate_class(words):
    terms = set(words)
    path_terms = {"path", "paths", "symlink", "ancestor", "directory"}
    if (path_terms.intersection(terms) or any(w.endswith("_path") or w.endswith("-path") for w in terms)):
        if "traversal" in terms or "outside" in terms or (
                "validation" in terms and {"before", "rejects", "incomplete", "escape"}.intersection(terms)):
            return "unsafe path validation", "test"
    for label, a, b, level in RULES:
        if a.intersection(terms) and b.intersection(terms):
            return label, level
    return None


def mine(records, repo, start, end):
    findings, accepted = [], 0
    for record in records:
        comment = record["comment"]
        created = date.fromisoformat(comment["created_at"][:10])
        if not start <= created <= end or comment.get("author_association") not in TRUSTED:
            continue
        body = comment.get("body") or ""
        kind = marker_kind(body)
        if not kind:
            continue
        result = classify(body,kind)
        if result["header_error"] or result["problem"] or result["verdict"] != "BLOCK":
            continue
        accepted += 1
        for words in descriptions(body):
            findings.append((words, record["pr"], comment["id"], kind))
    clusters = []
    for words, pr, comment, kind in sorted(set(findings)):
        matched = candidate_class(words)
        if matched:
            label, level = matched
            group = next((c for c in clusters if c["label"] == label), None)
        else:
            # Non-transitive lexical grouping against a stable representative.
            terms = set(words)
            group = next((c for c in clusters if c["representative"] and
                          len(terms & c["representative"]) >= 4 and
                          len(terms & c["representative"]) / len(terms | c["representative"]) >= 0.65), None)
            label, level = " ".join(words[:12]), "test"
        if group is None:
            group = {"label": label, "suggested_level": level,
                     "representative": None if matched else set(words), "evidence": []}
            clusters.append(group)
        group["evidence"].append({"pr": pr, "review": kind, "description":" ".join(words),
                                  "url": f"https://github.com/{repo}/pull/{pr}#issuecomment-{comment}"})
    result = []
    for group in clusters:
        prs = sorted({e["pr"] for e in group["evidence"]})
        if len(prs) >= 2:
            result.append({"class":group["label"],"suggested_level":group["suggested_level"],
                           "count":len(prs),"prs":prs,"evidence":group["evidence"]})
    return {"repo": repo, "from":str(start),"to":str(end),"block_reviews":accepted,
            "parsed_findings":len(findings),
            "classes":sorted(result,key=lambda c:(-c["count"],c["class"])),
            "method":"current trusted BLOCK review comments by creation date; labelled co-occurrence or lexical similarity; count is distinct PRs; suggestions need triage"}


def markdown(result):
    lines=["| Candidate class | Distinct PRs | Suggested level | Evidence |",
           "|---|---:|---|---|"]
    for group in result["classes"]:
        links = {}
        for item in group["evidence"]:
            links.setdefault(item["pr"],item["url"])
        lines.append("| "+group["class"]+" | "+str(group["count"])+" | "+group["suggested_level"]+
                     " | "+", ".join(f"[#{pr}]({url})" for pr,url in sorted(links.items()))+" |")
    return "\n".join([*lines,"",f"BLOCK reviews: {result['block_reviews']}; parsed findings: {result['parsed_findings']}.",
                        result["method"]])


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo",required=True)
    parser.add_argument("--from",dest="start",type=date.fromisoformat,required=True)
    parser.add_argument("--to",dest="end",type=date.fromisoformat,required=True)
    parser.add_argument("--json",action="store_true")
    args=parser.parse_args()
    if (not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+",args.repo)
            or any(x in {".",".."} for x in args.repo.split("/")) or args.end<args.start):
        parser.error("expected OWNER/REPO and a valid date range")
    try:
        records, count = collect(gh,args.repo,args.start)
        result=mine(records,args.repo,args.start,args.end)
        result["prs_scanned"]=count
    except (ValueError, KeyError, TypeError, OSError, subprocess.SubprocessError) as error:
        parser.exit(2,f"miner error: {error}\n")
    print(json.dumps(result,indent=2,sort_keys=True) if args.json else markdown(result))


if __name__=="__main__":
    main()
