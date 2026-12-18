"""Read-only owner decision queue; no decision is posted by this command."""
from __future__ import annotations

from datetime import datetime, timezone
import json
import re
import time
from urllib.parse import quote

import merge_gate
from workflow_lint import Snapshot, api, identifier, REPO, READ_ERRORS
from board_claim import normalize_comments

NEEDED = "## marc:decision-needed"
ANSWER = "## marc:decision"
ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}")
LOGIN = re.compile(r"[A-Za-z0-9][A-Za-z0-9-]{0,38}")


def ts(value):
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def retry_read(run, command):
    """Bound transient retries to three attempts; never retries permission errors."""
    for attempt in range(3):
        try:
            return run(command)
        except RuntimeError as error:
            if attempt == 2 or not re.search(r"network is unreachable|connection reset|temporary failure|timed out|timeout",
                                             str(error), re.I):
                raise
            time.sleep(attempt + 1)

def owner_login(run, repo):
    data = api(run, f"repos/{repo}")
    if data["owner"]["type"] == "User":
        return data["owner"]["login"]
    # Never read policy from the checkout or a PR head.
    branch = quote(data["default_branch"], safe="/")
    ref = api(run, f"repos/{repo}/git/ref/heads/{branch}")["object"]["sha"]
    raw = Snapshot(run, repo, ref).read(".agents/team.toml")
    if raw is None:
        return None
    try:
        import tomllib
    except ImportError:
        raise ValueError("owner decision policy requires Python 3.11 or later") from None
    section = tomllib.loads(raw.decode("utf-8")).get("decision_queue", {})
    if not isinstance(section, dict):
        raise ValueError("invalid decision_queue configuration")
    login = section.get("owner_login")
    if login is not None and (not isinstance(login,str) or not LOGIN.fullmatch(login)):
        raise ValueError("decision_queue.owner_login must be a human GitHub login")
    return login


def fields(body, marker, names):
    lines = body.replace("\r\n","\n").rstrip("\n").split("\n")
    if len(lines) != len(names)+1 or lines[0] != marker:
        return None
    out = {}
    for line, name in zip(lines[1:],names):
        prefix = name+": "
        if not line.startswith(prefix) or not line[len(prefix):].strip() or not line.isprintable():
            return None
        out[name] = line[len(prefix):]
    return out if ID.fullmatch(out["id"]) else None


def pending(comments, owner, number, verified_answers=()):
    requests, answers = {}, {}
    for comment in normalize_comments(comments):
        if comment.association not in merge_gate.TRUSTED:
            continue
        # The REST body is the current revision, not the original body.
        # An edited answer has no provable editor identity here, so reject it.
        updated = comments[comment.index].get("updated_at")
        created = ts(comment.created_at)
        changed = ts(updated) if updated else created
        known = bool(updated)
        request = fields(comment.body, NEEDED, ("id","question","options","recommendation","parked"))
        if request:
            key = (max(created, changed), comment.index)
            old = requests.get(request["id"])
            if old is None or key > old[0]:
                row = {**request,"number":number,"since":updated or comment.created_at,
                       "url":comment.url,"revision_verified":known}
                requests[request["id"]] = (key, row)
        answer = fields(comment.body, ANSWER, ("id","answer"))
        if (answer and owner and comment.login.casefold()==owner.casefold()
                and known and updated == comment.created_at and comment.index in verified_answers):
            key = (created, comment.index)
            answers[answer["id"]] = max(key, answers.get(answer["id"], key))
    pending_rows = []
    for identifier, (key, row) in requests.items():
        answer = answers.get(identifier)
        # API timestamps have second resolution. An answer must be strictly
        # later even if the request looks unedited.
        if not row["revision_verified"] or answer is None or answer[0] <= key[0]:
            pending_rows.append(row)
    return pending_rows


def verify_answers(run, comments, owner):
    """REST timestamps cannot detect edits within a second; check GraphQL edit provenance."""
    verified = set()
    if not owner:
        return verified
    query = ("query($id:ID!){node(id:$id){... on IssueComment"
             "{body createdAt updatedAt lastEditedAt includesCreatedEdit editor{login} author{login} authorAssociation}}}")
    for comment in normalize_comments(comments):
        raw = comments[comment.index]
        if (comment.association not in merge_gate.TRUSTED or comment.login.casefold()!=owner.casefold()
                or raw.get("updated_at")!=comment.created_at or not raw.get("node_id")
                or not fields(comment.body, ANSWER, ("id","answer"))):
            continue
        node = json.loads(run(["gh","api","graphql","-f",f"query={query}","-f",f"id={raw['node_id']}"]))
        node = (node.get("data") or {}).get("node") or {}
        if (node.get("authorAssociation") in merge_gate.TRUSTED
                and (node.get("author") or {}).get("login","").casefold()==owner.casefold()
                and node.get("body")==comment.body and node.get("createdAt")==comment.created_at
                and node.get("updatedAt")==comment.created_at
                and node.get("includesCreatedEdit") is False
                and "lastEditedAt" in node and node["lastEditedAt"] is None
                and "editor" in node and node["editor"] is None):
            verified.add(comment.index)
    return verified


def pages(run,path):
    text=run(["gh","api","--paginate",path]).strip()
    decoder=json.JSONDecoder()
    while text:
        page,end=decoder.raw_decode(text)
        yield from page
        text=text[end:].lstrip()


def green(checks):
    return bool(checks) and all((c.get("status")=="COMPLETED" and c.get("conclusion")=="SUCCESS")
                                or c.get("state")=="SUCCESS" for c in checks)


def ready_pr(run, repo, number):
    data=json.loads(run(["gh","pr","view",str(number),"--repo",repo,"--json",
                         "headRefOid,createdAt,state,isDraft,mergeStateStatus,statusCheckRollup"]))
    if data["state"]!="OPEN" or data["isDraft"] or data["mergeStateStatus"]!="CLEAN" or not green(data["statusCheckRollup"]):
        return None
    payload,threads=merge_gate.fetch(run,number,repo)
    res=merge_gate.adjudicate(payload,threads)
    if not res["ok"] or res["head"] != data["headRefOid"] or res["merge_state_status"]!="CLEAN":
        return None
    lint=merge_gate.workflow_lint.check(run,repo,number,res["head"])
    evidence=merge_gate.execution_evidence.check(run,repo,number,res["head"],
                  payload.get("comments") or [],merge_gate.TRUSTED,expected_base=lint.get("base_sha"))
    if lint["blocking"] or evidence["blocking"]:
        return None
    times=[data["createdAt"]]
    times.extend(v["created_at"] for v in res["verdicts"].values() if v.get("created_at"))
    times.extend(c["completedAt"] for c in data["statusCheckRollup"] if c.get("completedAt"))
    # Recheck current head and checks before reporting ready.
    after=json.loads(run(["gh","pr","view",str(number),"--repo",repo,"--json",
                          "headRefOid,state,isDraft,mergeStateStatus,statusCheckRollup"]))
    if (after["headRefOid"]!=data["headRefOid"] or after["mergeStateStatus"]!="CLEAN"
            or after["state"]!="OPEN" or after["isDraft"] or not green(after["statusCheckRollup"])):
        return None
    return {"number":number,"head":res["head"],"since":max(times,key=ts),
            "url":f"https://github.com/{repo}/pull/{number}",
            "review_verdicts":{k:v["verdict"] for k,v in res["verdicts"].items()},
            "workflow_lint":lint["state"],"execution_evidence":evidence["state"]}


def collect(run, config, now):
    repo=identifier(config.gh_repo, REPO)
    owner=owner_login(run,repo)
    requests, ready, warnings=[],[],[]
    if owner is None:
        warnings.append("Organization owner login is unconfigured on the trusted base; no answers are accepted")
    open_rows=list(pages(run,f"repos/{repo}/issues?state=open&per_page=100"))
    open_numbers={row["number"] for row in open_rows}
    if len(open_numbers)!=len(open_rows):
        raise ValueError("duplicate open issue/PR inventory")
    for row in open_rows:
        number=row["number"]
        if row["comments"]:
            records=list(pages(run,f"repos/{repo}/issues/{number}/comments?per_page=100"))
            try:
                verified = verify_answers(run,records,owner)
            except READ_ERRORS as error:
                warnings.append(f"#{number}: owner answer edit provenance unverified: {error}")
                verified = set()
            requests.extend(pending(records,owner,number,verified))
        if "pull_request" in row:
            try:
                candidate=ready_pr(run,repo,number)
                if candidate:
                    ready.append(candidate)
            except READ_ERRORS as error:
                warnings.append(f"PR #{number}: readiness unverified: {error}")
    blocked=[]
    if config.project_number and config.gh_org:
        project=json.loads(run(["gh","project","item-list",str(config.project_number),"--owner",
                                config.gh_org,"--limit","1000","--format","json"]))
        if project["totalCount"]!=len(project["items"]):
            raise ValueError("incomplete board inventory")
        request_numbers={r["number"] for r in requests}
        for item in project["items"]:
            content=item.get("content") or {}
            number=content.get("number")
            if (item.get("status")=="Blocked" and content.get("repository")==repo
                    and number not in request_numbers):
                blocked.append({"number":number,"title":content.get("title",""),
                                "url":content.get("url",""),"state":"open" if number in open_numbers else "not open",
                                "reason":"blocked, reason unknown"})
    else:
        warnings.append("Board unconfigured; blocked items unavailable")
    for row in requests+ready:
        row["age_hours"]=round(max(0,(now-ts(row["since"])).total_seconds()/3600),2)
    return {"repo":repo,"owner_login":owner,"pending":sorted(requests,key=lambda r:ts(r["since"])),
            "ready_prs":sorted(ready,key=lambda r:ts(r["since"])),
            "blocked_unknown":sorted(blocked,key=lambda r:r["number"]),"warnings":warnings,
            "ready_age_basis":"latest counted review or completed check (estimate)"}


def render(result):
    lines=[f"Decision queue — {result['repo']} (owner: {result['owner_login'] or 'unconfigured'})"]
    for title,rows in (("Pending decisions",result["pending"]),("PRs ready for owner merge",result["ready_prs"]),
                       ("Blocked, reason unknown",result["blocked_unknown"])):
        lines.append("\n"+title)
        for row in rows:
            detail=row.get("question") or row.get("title") or "ready"
            age=f" ({row['age_hours']}h)" if "age_hours" in row else ""
            lines.append(f"- #{row['number']}{age}: {detail!r} {row['url']}")
            if "question" in row:
                lines.append(f"  Options: {row['options']!r}; recommendation: {row['recommendation']!r}; parked: {row['parked']!r}")
    lines.extend("! "+w for w in result["warnings"])
    return "\n".join(lines)
