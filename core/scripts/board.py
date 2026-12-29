#!/usr/bin/env python3
"""Board operator script (origin: #103, extended #105, #113).

ONE-call replacement for the `@techlead` skill's hand-rolled `gh` board
sequences. Three subcommands:

  * `reconcile`   — replaces the `gh issue list` / `gh pr list` /
                    `gh release view` / `git fetch` reconciliation snippets.
                    Reads every repo fact from `team.toml` at runtime
                    (org/repo/board number, using the skill's own
                    zero-dependency extraction fallbacks — no hardcoded
                    slugs) and prints a normalized, PROVIDER-AGNOSTIC digest
                    of board/PR/release/drift state:
                      - open board items — id/title/status/assignee/linked_pr
                      - recent merges
                      - release state (does the plugin manifest version match
                        the latest tag/release?)
                      - local <-> remote `main` drift
  * `set-status`  — replaces the inline `gh project view` / `field-list` /
                    `item-list` / `item-edit` sequence the skill embedded for
                    moving a board item's Status. One call: issue number +
                    target status name in, the item's Status field mutated.
  * `create`      — replaces the `gh issue create` / `gh project item-add` /
                    set-status sequence the skill hand-rolled to file a new
                    tracked issue. One call: title (+ body/labels) in, an
                    issue created, best-effort added to the configured board,
                    and (if `--status` given) its initial Status set — reusing
                    the same `team.toml` resolution and `set_status` code as
                    above. Degrades gracefully: a missing `project` scope or
                    unconfigured board never loses the created issue, it only
                    surfaces a `warnings` entry with `board_added=False`.
                    Before opening the issue, `create` runs a lightweight
                    dedup scan (origin: #135): the new title's keywords are
                    matched against currently OPEN issues, and if likely
                    duplicates are found the issue is NOT created — the
                    candidates are surfaced and `--force`/`--allow-duplicate`
                    is required to proceed anyway. Non-blocking by design (a
                    failed/unauthorized scan never blocks creation, it just
                    warns), but a found duplicate forces an explicit decision.

  * `claim-status` / `claim` / `withdraw` / `worktrees` (origin: #378) —
                    the concurrent-operator claim protocol from
                    `references/concurrent-operators.md`, implemented in
                    `board_claim.py`. Exit codes: 0 own/free, 1 taken/lost,
                    2 error, 3 escalate to the user (suspected forgery or
                    dead worktree).

Usage:
    python3 board.py claim-status --issue N [--operator H/S] [--json]
    python3 board.py claim --issue N --operator H/S [--note TEXT] [--json]
    python3 board.py withdraw --issue N --operator H/S [--json]
    python3 board.py worktrees [--branch B] [--base origin/main] [--json]
    python3 board.py reconcile [--json] [--team-toml PATH]
                                [--repo-root PATH]
                                [--merges-limit N] [--open-limit N]
    python3 board.py set-status --issue N --status NAME
                                [--team-toml PATH] [--repo-root PATH]
                                [--json]
    python3 board.py create --title TITLE
                                [--body TEXT | --body-file PATH]
                                [--labels a,b,c] [--status NAME]
                                [--force | --allow-duplicate]
                                [--team-toml PATH] [--repo-root PATH]
                                [--json]

    (no subcommand defaults to `reconcile` for backward compatibility with
    existing callers.)

    Renamed from `board_reconcile.py` (origin: #128). A `board_reconcile.py`
    shim in this same directory delegates to this module for one release so
    existing callers (including bare `board_reconcile.py --json`) keep
    working unchanged.

    --json           machine-readable output on stdout. Default is a short
                      human-readable summary.
    --team-toml PATH override the team.toml path (default:
                      <repo-root>/.agents/team.toml).
    --repo-root PATH  override the repo root used for git/manifest lookups
                      (default: current working directory).
    --issue N         (set-status only) the issue/PR number the board item is
                      linked to.
    --status NAME     (set-status only) target status name, validated against
                      the project's actual Status field options (e.g. Todo,
                      "In Progress", Blocked, Done — exact match required).
    --force, --allow-duplicate
                      (create only) create the issue even if the dedup scan
                      finds likely duplicate OPEN issues.

Unbound board notice (origin: #136): every board-touching subcommand
(`reconcile`, `set-status`, `create`) prints a one-line proactive notice to
stderr the moment `team.toml`'s `project_number` is missing/unresolved (e.g.
left as the `TODO` placeholder) — status tracking is disabled and it says how
to bind it (`gh auth refresh -s project` + set `project_number`). This keeps
degradation honest instead of silently running Issues-only for a whole
session.

`reconcile` degrades gracefully: a missing `project` scope, a missing/
ambiguous board, no `gh` auth, or no releases/tags never crashes the script —
each gap surfaces as a `warnings` entry and the corresponding digest section
reports what it can (never guesses, never auto-picks an untitled board — same
rule the skill enforces at dispatch time).

`set-status` is the opposite by design: it never degrades quietly. If the
board can't be resolved (missing `project_number`/`gh_org`, missing `project`
scope, project/field/item lookup failure) or the requested status isn't one of
the project's actual Status options, it FAILS LOUDLY (raises `BoardError`,
exits non-zero with a clear message) rather than silently no-op'ing a status
change.

Provider architecture: `BoardProvider` is the abstract contract; `GitHubProvider`
is the only concrete implementation today. A future Azure DevOps / Jira
provider plugs in by implementing the same methods (including `set_status`)
and emitting the same normalized shapes — nothing downstream (this CLI, the
skill, tests) needs to change.
"""
from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from abc import ABC, abstractmethod
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Callable, Optional

SCHEMA_VERSION = 1


class BoardError(Exception):
    """Raised by `set_status` (and friends) when the board/status can't be
    resolved unambiguously. Callers MUST surface this loudly (never catch and
    silently no-op) — carries the #103 safety into status mutation (#105)."""

# --- team.toml zero-dependency extraction (mirrors the skill's `toml_get`) --
# Same discipline as the shell `sed` pattern the skill uses: key names are
# unique across the whole file (CI enforces this, see
# ".github/workflows/ci.yml" team.toml schema contract), so a single
# key-anchored regex is safe without a TOML parser dependency on the consumer
# machine. Call with LITERAL key names only.
_TOML_KEY_RE_TEMPLATE = r'^[ \t]*{key}[ \t]*=[ \t]*"?([^"#\n]*)"?'


def toml_get(text: str, key: str) -> Optional[str]:
    pattern = re.compile(_TOML_KEY_RE_TEMPLATE.format(key=re.escape(key)), re.MULTILINE)
    m = pattern.search(text)
    if not m:
        return None
    val = m.group(1).strip()
    return val or None


# --- create-time dedup scan (origin: #135) ----------------------------------
# Zero-dependency keyword-overlap heuristic: no embeddings/NLP, just enough to
# flag an obviously-repeated title before a duplicate issue gets filed. It is
# deliberately conservative (Jaccard overlap on a stopword-stripped keyword
# set) — false negatives (missed duplicates) are fine, this is a nudge, not a
# guarantee; false positives just cost one extra `--force`.
_DEDUP_STOPWORDS = {
    "a", "an", "the", "and", "or", "for", "to", "of", "in", "on", "with",
    "is", "are", "be", "this", "that", "as", "at", "by", "from", "it",
    "fix", "add", "feat", "feature", "bug", "issue", "issues", "support",
    "when", "into", "not", "should",
}


def _dedup_keywords(title: str) -> set[str]:
    words = re.findall(r"[a-z0-9]+", title.lower())
    return {w for w in words if len(w) > 2 and w not in _DEDUP_STOPWORDS}


def _title_similarity(a: str, b: str) -> float:
    ka, kb = _dedup_keywords(a), _dedup_keywords(b)
    if not ka or not kb:
        return 0.0
    union = ka | kb
    if not union:
        return 0.0
    return len(ka & kb) / len(union)


@dataclass
class RepoConfig:
    gh_org: Optional[str] = None
    gh_repo: Optional[str] = None
    project_number: Optional[int] = None
    project_title: Optional[str] = None
    provider: str = "github"
    plugin_manifest_path: Optional[str] = None

    @classmethod
    def from_team_toml(cls, path: Path) -> "RepoConfig":
        if not path.is_file():
            return cls()
        text = path.read_text(encoding="utf-8")
        proj_raw = toml_get(text, "project_number")
        project_number = int(proj_raw) if proj_raw and proj_raw.isdigit() else None
        return cls(
            gh_org=toml_get(text, "gh_org"),
            gh_repo=toml_get(text, "gh_repo"),
            project_number=project_number,
            project_title=toml_get(text, "project_title"),
            provider=toml_get(text, "provider") or "github",
            plugin_manifest_path=toml_get(text, "agents_doc"),
        )


def unbound_board_notice(config: "RepoConfig") -> Optional[str]:
    """One-line proactive notice (origin: #136). `team.toml`'s
    `project_number` left as the `TODO` placeholder (or any other
    non-numeric/missing value) resolves to `None` in `RepoConfig` — same as
    no board configured at all. Every board-touching subcommand calls this
    at the top so the operator sees, at the FIRST board-touching action, that
    status tracking is disabled for the whole session and how to bind it —
    instead of the convention silently no-op'ing until someone notices."""
    if config.project_number and config.gh_org:
        return None
    return (
        "notice: board is unbound (project_number not set in team.toml) — "
        "status tracking is disabled this session; run `gh auth refresh -s "
        "project` and set project_number in team.toml to enable it"
    )


# --- normalized, provider-agnostic digest shapes ----------------------------

@dataclass
class BoardItem:
    id: str
    title: str
    status: str
    assignee: Optional[str]
    linked_pr: Optional[int]


@dataclass
class RecentMerge:
    number: int
    title: str
    merged_at: Optional[str]
    url: str


@dataclass
class ReleaseState:
    manifest_version: Optional[str]
    latest_tag: Optional[str]
    latest_release_tag: Optional[str]
    match: Optional[bool]
    notes: str


@dataclass
class StatusResult:
    item_id: str
    issue_number: int
    previous_status: Optional[str]
    status: str
    field_id: str
    option_id: str
    warnings: list = field(default_factory=list)

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class CreateResult:
    issue_number: Optional[int]
    issue_url: Optional[str]
    board_added: bool
    board_item_id: Optional[str]
    status: Optional[str]
    created: bool = True
    duplicates: list = field(default_factory=list)
    warnings: list = field(default_factory=list)

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class MainDrift:
    local_sha: Optional[str]
    remote_sha: Optional[str]
    ahead: Optional[int]
    behind: Optional[int]
    in_sync: Optional[bool]
    notes: str


@dataclass
class NormalizedDigest:
    schema_version: int
    provider: str
    repo: Optional[str]
    board_configured: bool
    board_number: Optional[int]
    board_title: Optional[str]
    items: list = field(default_factory=list)
    recent_merges: list = field(default_factory=list)
    release: Optional[dict] = None
    main_drift: Optional[dict] = None
    warnings: list = field(default_factory=list)

    def to_dict(self) -> dict:
        return asdict(self)


# --- provider interface -----------------------------------------------------

class BoardProvider(ABC):
    """Provider-agnostic contract. A future Azure/Jira provider implements
    these four methods and returns the same normalized shapes; nothing else
    in the digest pipeline changes."""

    @abstractmethod
    def list_open_items(self, limit: int) -> tuple[list[BoardItem], bool, Optional[int], Optional[str], list[str]]:
        """Returns (items, board_configured, board_number, board_title, warnings)."""

    @abstractmethod
    def list_recent_merges(self, limit: int) -> tuple[list[RecentMerge], list[str]]:
        ...

    @abstractmethod
    def get_release_state(self, manifest_path: Optional[Path]) -> ReleaseState:
        ...

    @abstractmethod
    def get_main_drift(self, repo_root: Path) -> MainDrift:
        ...

    @abstractmethod
    def set_status(self, issue_number: int, status: str,
                    item_id: Optional[str] = None,
                    project_id: Optional[str] = None) -> StatusResult:
        """Resolve the board item linked to `issue_number` and move it to
        `status` (must exactly match one of the project's Status field
        options). MUST raise `BoardError` — never silently no-op — if the
        board can't be resolved, the item isn't found, or `status` isn't a
        valid option."""

    @abstractmethod
    def create_issue(self, title: str, body: str, labels: list[str],
                      status: Optional[str], force: bool = False) -> CreateResult:
        """Create an issue, best-effort add it to the configured board, and
        best-effort set its initial `status` (reusing `set_status`). MUST
        raise `BoardError` only if issue CREATION itself fails — a missing
        `project` scope, an unconfigured board, or a `set_status` failure
        must degrade to a `warnings` entry with `board_added=False`, never
        lose the created issue.

        Before creating, runs a best-effort dedup scan (origin: #135)
        matching `title`'s keywords against currently OPEN issues. If likely
        duplicates are found and `force` is False, the issue is NOT created:
        `created=False` and `duplicates` carries the candidates — the caller
        must pass `force=True` to create anyway. A failed/unauthorized scan
        never blocks creation, it only adds a `warnings` entry."""


Runner = Callable[[list], str]


def _default_runner(cmd: list) -> str:
    result = subprocess.run(cmd, capture_output=True, text=True, timeout=30)
    if result.returncode != 0:
        raise RuntimeError(result.stderr.strip() or f"command failed: {' '.join(cmd)}")
    return result.stdout


class GitHubProvider(BoardProvider):
    """Concrete provider backed by the `gh` CLI + local `git`. Every external
    call is routed through `self._run` so tests can inject fixture output
    without a network call or `gh` install."""

    def __init__(self, config: RepoConfig, run: Runner = _default_runner):
        self.config = config
        self._run = run

    def _repo_flag(self) -> list:
        return ["--repo", self.config.gh_repo] if self.config.gh_repo else []

    def list_open_items(self, limit: int = 50):
        warnings: list[str] = []
        items: list[BoardItem] = []
        board_configured = bool(self.config.project_number and self.config.gh_org)

        if not board_configured:
            warnings.append(
                "no board configured (missing project_number/gh_org in team.toml) "
                "— falling back to open issues, Status is the raw issue state"
            )
            try:
                raw = self._run(
                    ["gh", "issue", "list", "--state", "open", "--limit", str(limit),
                     "--json", "number,title,assignees"] + self._repo_flag()
                )
                for it in json.loads(raw):
                    assignees = it.get("assignees") or []
                    items.append(BoardItem(
                        id=f"issue-{it['number']}",
                        title=it["title"],
                        status="open",
                        assignee=assignees[0]["login"] if assignees else None,
                        linked_pr=None,
                    ))
            except Exception as e:  # noqa: BLE001 - degrade, never crash
                warnings.append(f"gh issue list failed: {e}")
            return items, board_configured, self.config.project_number, self.config.project_title, warnings

        try:
            raw = self._run(
                ["gh", "project", "item-list", str(self.config.project_number),
                 "--owner", self.config.gh_org, "--format", "json", "--limit", str(limit + 1)]
            )
            payload = json.loads(raw)
        except Exception as e:  # noqa: BLE001
            warnings.append(f"gh project item-list failed (missing `project` scope? run "
                             f"`gh auth refresh -s project,read:project`): {e}")
            return items, board_configured, self.config.project_number, self.config.project_title, warnings

        listed = payload.get("items", [])
        if len(listed) > limit:  # fetched limit+1: more exist than we show
            warnings.append(
                f"board listing truncated at {limit} items (--open-limit); items beyond "
                f"the first {limit} are not shown"
            )
            listed = listed[:limit]
        for it in listed:
            content = it.get("content", {})
            number = content.get("number")
            linked_pr = self._linked_pr(number) if number else None
            items.append(BoardItem(
                id=it.get("id", f"item-{number}"),
                title=content.get("title", ""),
                status=it.get("status", "Unknown"),
                assignee=None,  # gh project item-list does not expose assignees.
                linked_pr=linked_pr,
            ))
        return items, board_configured, self.config.project_number, self.config.project_title, warnings

    def _linked_pr(self, issue_number: int) -> Optional[int]:
        if not self.config.gh_repo or "/" not in self.config.gh_repo:
            return None
        owner, repo = self.config.gh_repo.split("/", 1)
        query = (
            "query($owner:String!,$repo:String!,$n:Int!) { repository(owner:$owner, name:$repo) "
            "{ issue(number:$n) { closedByPullRequestsReferences(first:1) { nodes { number } } } } }"
        )
        try:
            raw = self._run([
                "gh", "api", "graphql",
                "-f", f"query={query}",
                "-f", f"owner={owner}",
                "-f", f"repo={repo}",
                "-F", f"n={issue_number}",
            ])
            data = json.loads(raw)
            nodes = (data.get("data", {}).get("repository", {}).get("issue") or {}) \
                .get("closedByPullRequestsReferences", {}).get("nodes", [])
            return nodes[0]["number"] if nodes else None
        except Exception:  # noqa: BLE001 - linked-PR lookup is best-effort
            return None

    def list_recent_merges(self, limit: int = 10):
        warnings: list[str] = []
        merges: list[RecentMerge] = []
        try:
            raw = self._run(
                ["gh", "pr", "list", "--state", "merged", "--limit", str(limit),
                 "--json", "number,title,mergedAt,url"] + self._repo_flag()
            )
            for pr in json.loads(raw):
                merges.append(RecentMerge(
                    number=pr["number"], title=pr["title"],
                    merged_at=pr.get("mergedAt"), url=pr["url"],
                ))
        except Exception as e:  # noqa: BLE001
            warnings.append(f"gh pr list --state merged failed: {e}")
        return merges, warnings

    def get_release_state(self, manifest_path: Optional[Path]) -> ReleaseState:
        manifest_version = None
        if manifest_path and manifest_path.is_file():
            try:
                manifest_version = json.loads(manifest_path.read_text(encoding="utf-8")).get("version")
            except Exception:  # noqa: BLE001
                pass

        latest_tag = None
        try:
            raw = self._run(["git", "describe", "--tags", "--abbrev=0"])
            latest_tag = raw.strip() or None
        except Exception:  # noqa: BLE001
            pass

        latest_release_tag = None
        try:
            raw = self._run(
                ["gh", "release", "view", "--json", "tagName"] + self._repo_flag()
            )
            latest_release_tag = json.loads(raw).get("tagName")
        except Exception:  # noqa: BLE001
            pass

        reference_tag = latest_release_tag or latest_tag
        match = None
        notes = ""
        if manifest_version is None:
            notes = "no manifest version found (plugin.json missing or unreadable)"
        elif reference_tag is None:
            notes = "no git tag / GitHub release found to compare against"
        else:
            normalized_tag = reference_tag.lstrip("v")
            match = normalized_tag == manifest_version
            notes = "manifest version matches latest tag/release" if match \
                else f"manifest version {manifest_version} != latest tag/release {reference_tag}"

        return ReleaseState(
            manifest_version=manifest_version,
            latest_tag=latest_tag,
            latest_release_tag=latest_release_tag,
            match=match,
            notes=notes,
        )

    def get_main_drift(self, repo_root: Path) -> MainDrift:
        try:
            self._run(["git", "-C", str(repo_root), "fetch", "origin", "main", "--quiet"])
        except Exception as e:  # noqa: BLE001
            return MainDrift(None, None, None, None, None, f"git fetch origin main failed: {e}")

        try:
            local_sha = self._run(["git", "-C", str(repo_root), "rev-parse", "main"]).strip()
        except Exception:  # noqa: BLE001
            local_sha = None
        try:
            remote_sha = self._run(["git", "-C", str(repo_root), "rev-parse", "origin/main"]).strip()
        except Exception:  # noqa: BLE001
            remote_sha = None

        ahead = behind = None
        in_sync = None
        notes = ""
        if local_sha and remote_sha:
            if local_sha == remote_sha:
                ahead = behind = 0
                in_sync = True
                notes = "local main == origin/main"
            else:
                try:
                    counts = self._run(
                        ["git", "-C", str(repo_root), "rev-list", "--left-right", "--count",
                         "origin/main...main"]
                    ).strip().split()
                    behind, ahead = int(counts[0]), int(counts[1])
                    in_sync = ahead == 0 and behind == 0
                    notes = f"local main is {ahead} ahead / {behind} behind origin/main"
                except Exception as e:  # noqa: BLE001
                    notes = f"could not compute ahead/behind: {e}"
        else:
            notes = "no local `main` branch checked out — cannot compute drift"

        return MainDrift(local_sha, remote_sha, ahead, behind, in_sync, notes)

    def _lookup_project_item(self, issue_number: int, project_id: str) -> dict:
        """Resolve the project item for one issue/PR by direct GraphQL lookup
        (`projectItems` filtered to the configured project), never by scanning
        the board: cost is constant as the board grows (origin: #467)."""
        gh_repo = self.config.gh_repo
        if not gh_repo or "/" not in gh_repo:
            raise BoardError(
                "cannot resolve the board item without a repo (missing gh_repo "
                "in team.toml / origin remote) — refusing to guess"
            )
        owner, repo = gh_repo.split("/", 1)
        frag = ("projectItems(first:100) { pageInfo { hasNextPage } nodes { id isArchived "
                "project { id number } "
                "fieldValueByName(name:\"Status\") { ... on ProjectV2ItemFieldSingleSelectValue { name } } } }")
        query = (
            "query($owner:String!,$repo:String!,$n:Int!) { repository(owner:$owner, name:$repo) "
            "{ issueOrPullRequest(number:$n) { ... on Issue { " + frag + " } "
            "... on PullRequest { " + frag + " } } } }"
        )
        try:
            raw = self._run([
                "gh", "api", "graphql",
                "-f", f"query={query}",
                "-f", f"owner={owner}",
                "-f", f"repo={repo}",
                "-F", f"n={issue_number}",
            ])
            data = json.loads(raw)
        except Exception as e:  # noqa: BLE001
            raise BoardError(f"gh api graphql (projectItems lookup) failed: {e}") from e
        node = ((data.get("data") or {}).get("repository") or {}).get("issueOrPullRequest") or {}
        pitems = node.get("projectItems") or {}
        for it in pitems.get("nodes") or []:
            proj = (it or {}).get("project") or {}
            # Match on the project node id (what `gh project view` returned),
            # not just the number: numbers are only unique per owner.
            if proj.get("id") == project_id and proj.get("number") == self.config.project_number:
                sv = it.get("fieldValueByName") or {}
                return {"id": it["id"], "status": sv.get("name"),
                        "archived": bool(it.get("isArchived"))}
        if (pitems.get("pageInfo") or {}).get("hasNextPage"):
            raise BoardError(
                f"issue #{issue_number} is on more than 100 projects and none of the first "
                f"100 is project #{self.config.project_number}; cannot resolve the item "
                f"without pagination — refusing to report it as absent"
            )
        raise BoardError(
            f"issue #{issue_number} was not found on project #{self.config.project_number} "
            f"— has it been added to the board? (`gh project item-add`)"
        )

    def set_status(self, issue_number: int, status: str,
                    item_id: Optional[str] = None,
                    project_id: Optional[str] = None) -> StatusResult:
        if not (self.config.project_number and self.config.gh_org):
            raise BoardError(
                "no board configured (missing project_number/gh_org in team.toml) "
                "— cannot set status without a resolvable project; refusing to "
                "guess or auto-bind an untitled/ambiguous board"
            )

        if not project_id:  # caller may pass an already-resolved id (origin: #478)
            try:
                project_raw = self._run(
                    ["gh", "project", "view", str(self.config.project_number),
                     "--owner", self.config.gh_org, "--format", "json"]
                )
                project = json.loads(project_raw)
                project_id = project.get("id")
            except Exception as e:  # noqa: BLE001
                raise BoardError(
                    f"gh project view failed (missing `project` scope? run "
                    f"`gh auth refresh -s project,read:project`): {e}"
                ) from e
        if not project_id:
            raise BoardError(
                f"gh project view returned no project id for #{self.config.project_number} "
                f"(owner {self.config.gh_org}) — cannot resolve board unambiguously"
            )

        try:
            fields_raw = self._run(
                ["gh", "project", "field-list", str(self.config.project_number),
                 "--owner", self.config.gh_org, "--format", "json"]
            )
            fields = json.loads(fields_raw).get("fields", [])
        except Exception as e:  # noqa: BLE001
            raise BoardError(f"gh project field-list failed: {e}") from e

        status_field = next((f for f in fields if f.get("name") == "Status"), None)
        if not status_field:
            raise BoardError(
                f"project #{self.config.project_number} has no 'Status' field — "
                f"cannot set status"
            )
        options = status_field.get("options", [])
        option = next((o for o in options if o.get("name") == status), None)
        if not option:
            valid = ", ".join(o.get("name", "") for o in options) or "(none)"
            raise BoardError(
                f"unknown status '{status}' — valid options for this project's "
                f"Status field are: {valid}"
            )

        if item_id:
            # Caller already holds the item id (e.g. `item-add` just returned
            # it): no lookup at all (origin: #467).
            item = {"id": item_id, "status": None, "archived": False}
        else:
            item = self._lookup_project_item(issue_number, project_id)

        previous_status = item.get("status")
        try:
            self._run([
                "gh", "project", "item-edit",
                "--id", item["id"],
                "--project-id", project_id,
                "--field-id", status_field["id"],
                "--single-select-option-id", option["id"],
            ])
        except Exception as e:  # noqa: BLE001
            raise BoardError(f"gh project item-edit failed: {e}") from e

        return StatusResult(
            item_id=item["id"],
            issue_number=issue_number,
            previous_status=previous_status,
            status=status,
            field_id=status_field["id"],
            option_id=option["id"],
            warnings=([f"issue #{issue_number}'s board item is archived (hidden from the "
                       f"board); its status was set anyway"] if item.get("archived") else []),
        )

    def find_similar_open_issues(self, title: str, limit: int = 100,
                                  threshold: float = 0.4) -> tuple[list[dict], list[str]]:
        """Best-effort dedup scan (origin: #135): match `title`'s keywords
        against currently OPEN issues. Returns (candidates, warnings) sorted
        by score descending — never raises, a failed/unauthorized `gh issue
        list` degrades to ([], [warning]) so it never blocks `create_issue`
        on its own."""
        warnings: list[str] = []
        try:
            raw = self._run(
                ["gh", "issue", "list", "--state", "open", "--limit", str(limit),
                 "--json", "number,title,url"] + self._repo_flag()
            )
            open_issues = json.loads(raw)
        except Exception as e:  # noqa: BLE001 - dedup scan is best-effort, never blocks create
            warnings.append(f"dedup scan skipped: gh issue list failed ({e})")
            return [], warnings

        candidates = []
        for it in open_issues:
            score = _title_similarity(title, it.get("title", ""))
            if score >= threshold:
                candidates.append({
                    "number": it["number"],
                    "title": it.get("title", ""),
                    "url": it.get("url", ""),
                    "score": round(score, 2),
                })
        candidates.sort(key=lambda c: c["score"], reverse=True)
        return candidates, warnings

    def create_issue(self, title: str, body: str, labels: list[str],
                      status: Optional[str] = None, force: bool = False) -> CreateResult:
        duplicates, dup_warnings = self.find_similar_open_issues(title)
        if duplicates and not force:
            summary = "; ".join(f"#{d['number']} {d['title']!r} (score {d['score']})" for d in duplicates[:5])
            return CreateResult(
                issue_number=None,
                issue_url=None,
                board_added=False,
                board_item_id=None,
                status=None,
                created=False,
                duplicates=duplicates,
                warnings=dup_warnings + [
                    f"found {len(duplicates)} likely duplicate open issue(s) — not created: "
                    f"{summary} — pass --force/--allow-duplicate to create anyway"
                ],
            )

        cmd = ["gh", "issue", "create", "--title", title, "--body", body] + self._repo_flag()
        for label in labels:
            cmd += ["--label", label]

        try:
            raw = self._run(cmd)
        except Exception as e:  # noqa: BLE001 - issue creation itself must fail loudly
            raise BoardError(f"gh issue create failed: {e}") from e

        lines = [ln.strip() for ln in raw.strip().splitlines() if ln.strip()]
        url = lines[-1] if lines else ""
        m = re.search(r"/issues/(\d+)", url)
        if not m:
            raise BoardError(f"gh issue create succeeded but returned no parseable issue URL: {raw!r}")
        issue_number = int(m.group(1))

        warnings: list[str] = []
        board_added = False
        board_item_id: Optional[str] = None
        result_status: Optional[str] = None
        project_id: Optional[str] = None

        if not (self.config.project_number and self.config.gh_org):
            warnings.append(
                "no board configured (missing project_number/gh_org in team.toml) "
                f"— issue #{issue_number} created but not added to any board"
            )
        else:
            try:
                add_raw = self._run([
                    "gh", "project", "item-add", str(self.config.project_number),
                    "--owner", self.config.gh_org, "--url", url, "--format", "json",
                ])
                item = json.loads(add_raw)
                board_item_id = item.get("id")
                board_added = True
            except Exception as e:  # noqa: BLE001 - board add is best-effort, never lose the issue
                if "content already exists in this project" in str(e).lower():
                    # The project's auto-add workflow beat us to it: the issue IS
                    # on the board. Resolve its item id directly (origin: #478).
                    board_added = True  # GitHub's error is authoritative
                    try:
                        pv = json.loads(self._run([
                            "gh", "project", "view", str(self.config.project_number),
                            "--owner", self.config.gh_org, "--format", "json"]))
                        project_id = pv.get("id")
                        board_item_id = self._lookup_project_item(
                            issue_number, project_id)["id"]
                    except Exception as e2:  # noqa: BLE001 - best-effort
                        warnings.append(
                            f"issue #{issue_number} is already on the board; item id not "
                            f"resolved: {e2}")
                elif re.search(r"scope|could not resolve to a projectv2|resource not accessible|insufficient|\b403\b", str(e), re.I):
                    warnings.append(
                        f"gh project item-add failed (missing `project` scope? run "
                        f"`gh auth refresh -s project,read:project`) — issue #{issue_number} was "
                        f"created but NOT added to the board: {e}"
                    )
                else:
                    warnings.append(
                        f"gh project item-add failed — issue #{issue_number} was created "
                        f"but NOT added to the board: {e}"
                    )

            if board_added and status:
                try:
                    status_result = self.set_status(issue_number, status, item_id=board_item_id,
                                                    project_id=project_id)
                    result_status = status_result.status
                    warnings.extend(status_result.warnings)
                except BoardError as e:
                    warnings.append(
                        f"issue #{issue_number} was added to the board but setting status "
                        f"{status!r} failed: {e}"
                    )

        if duplicates and force:
            summary = "; ".join(f"#{d['number']}" for d in duplicates[:5])
            warnings.append(
                f"created despite {len(duplicates)} likely duplicate open issue(s) ({summary}) "
                f"— --force/--allow-duplicate was passed"
            )

        return CreateResult(
            issue_number=issue_number,
            issue_url=url,
            board_added=board_added,
            board_item_id=board_item_id,
            status=result_status,
            created=True,
            duplicates=duplicates,
            warnings=dup_warnings + warnings,
        )


# --- digest assembly ---------------------------------------------------------

PROVIDERS = {"github": GitHubProvider}


def build_digest(config: RepoConfig, repo_root: Path, open_limit: int, merges_limit: int,
                  provider: Optional[BoardProvider] = None) -> NormalizedDigest:
    warnings: list[str] = []
    if provider is None:
        provider_cls = PROVIDERS.get(config.provider)
        if provider_cls is None:
            warnings.append(f"unknown board provider '{config.provider}', falling back to github")
            provider_cls = GitHubProvider
        provider = provider_cls(config)

    items, board_configured, board_number, board_title, w1 = provider.list_open_items(open_limit)
    merges, w2 = provider.list_recent_merges(merges_limit)

    manifest_path = None
    default_manifest = repo_root / "harnesses" / "claude-code" / "marc" / ".claude-plugin" / "plugin.json"
    root_manifest = repo_root / ".claude-plugin" / "plugin.json"
    if default_manifest.is_file():
        manifest_path = default_manifest
    elif root_manifest.is_file():
        manifest_path = root_manifest
    release = provider.get_release_state(manifest_path)
    drift = provider.get_main_drift(repo_root)

    return NormalizedDigest(
        schema_version=SCHEMA_VERSION,
        provider=config.provider,
        repo=config.gh_repo,
        board_configured=board_configured,
        board_number=board_number,
        board_title=board_title,
        items=[asdict(i) for i in items],
        recent_merges=[asdict(m) for m in merges],
        release=asdict(release),
        main_drift=asdict(drift),
        warnings=warnings + w1 + w2,
    )


def render_human(digest: NormalizedDigest) -> str:
    lines = [
        f"board ({digest.provider}) — {digest.repo or '(repo unknown)'}",
        f"board: {'#' + str(digest.board_number) + ' ' + (digest.board_title or '') if digest.board_configured else 'not configured'}",
        "",
        f"open items ({len(digest.items)}):",
    ]
    for it in digest.items[:20]:
        pr = f" -> PR #{it['linked_pr']}" if it.get("linked_pr") else ""
        assignee = f" [{it['assignee']}]" if it.get("assignee") else ""
        lines.append(f"  - [{it['status']}] {it['title']}{assignee}{pr}")
    lines.append("")
    lines.append(f"recent merges ({len(digest.recent_merges)}):")
    for m in digest.recent_merges[:10]:
        lines.append(f"  - #{m['number']} {m['title']} ({m.get('merged_at') or 'unknown date'})")
    lines.append("")
    rel = digest.release or {}
    lines.append(f"release: manifest={rel.get('manifest_version')} tag={rel.get('latest_tag')} "
                 f"release={rel.get('latest_release_tag')} match={rel.get('match')} — {rel.get('notes')}")
    drift = digest.main_drift or {}
    lines.append(f"main drift: ahead={drift.get('ahead')} behind={drift.get('behind')} "
                 f"in_sync={drift.get('in_sync')} — {drift.get('notes')}")
    if digest.warnings:
        lines.append("")
        lines.append("warnings:")
        for w in digest.warnings:
            lines.append(f"  ! {w}")
    return "\n".join(lines)


def _resolve_config(args: argparse.Namespace) -> RepoConfig:
    repo_root = Path(args.repo_root).resolve()
    team_toml = Path(args.team_toml) if args.team_toml else repo_root / ".agents" / "team.toml"
    if not args.team_toml and not team_toml.exists():
        fallback = repo_root / ".claude" / "team.toml"
        if fallback.exists():
            team_toml = fallback
    config = RepoConfig.from_team_toml(team_toml)

    if not config.gh_repo:
        # Zero-config fallback, same as the skill: discover from the checked-out repo.
        try:
            config.gh_repo = _default_runner(
                ["gh", "repo", "view", "--json", "nameWithOwner", "-q", ".nameWithOwner"]
            ).strip()
        except Exception:  # noqa: BLE001
            pass
    if not config.gh_org and config.gh_repo and "/" in config.gh_repo:
        config.gh_org = config.gh_repo.split("/", 1)[0]
    return config


def _make_provider(config: RepoConfig) -> BoardProvider:
    provider_cls = PROVIDERS.get(config.provider, GitHubProvider)
    return provider_cls(config)


def _print_unbound_notice(config: RepoConfig) -> None:
    """origin #136 — surface the proactive one-liner to stderr so it never
    pollutes --json stdout, but is still seen at every board-touching CLI
    invocation while the board is unbound."""
    notice = unbound_board_notice(config)
    if notice:
        print(notice, file=sys.stderr)


def _cmd_reconcile(args: argparse.Namespace) -> int:
    repo_root = Path(args.repo_root).resolve()
    config = _resolve_config(args)
    _print_unbound_notice(config)
    digest = build_digest(config, repo_root, args.open_limit, args.merges_limit)

    if args.json:
        print(json.dumps(digest.to_dict(), indent=2, sort_keys=True))
    else:
        print(render_human(digest))
    return 0


def _cmd_decisions(args: argparse.Namespace) -> int:
    from datetime import datetime, timezone
    import board_decisions

    config = _resolve_config(args)
    _print_unbound_notice(config)
    try:
        result = board_decisions.collect(lambda cmd: board_decisions.retry_read(_default_runner, cmd),
                                         config, datetime.now(timezone.utc))
    except Exception as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    print(json.dumps(result, indent=2, sort_keys=True) if args.json else board_decisions.render(result))
    return 0


def _cmd_set_status(args: argparse.Namespace) -> int:
    config = _resolve_config(args)
    _print_unbound_notice(config)
    provider = _make_provider(config)
    try:
        result = provider.set_status(args.issue, args.status)
    except BoardError as e:
        print(f"error: {e}", file=sys.stderr)
        return 1

    if args.json:
        print(json.dumps(result.to_dict(), indent=2, sort_keys=True))
    else:
        print(f"issue #{result.issue_number}: {result.previous_status!r} -> {result.status!r} "
              f"(item {result.item_id})")
        for w in result.warnings:
            print(f"warning: {w}", file=sys.stderr)
    return 0


def _cmd_create(args: argparse.Namespace) -> int:
    config = _resolve_config(args)
    _print_unbound_notice(config)
    provider = _make_provider(config)

    if args.body_file:
        body = Path(args.body_file).read_text(encoding="utf-8")
    elif args.body is not None:
        body = args.body
    else:
        body = ""
    labels = [l.strip() for l in args.labels.split(",") if l.strip()] if args.labels else []

    try:
        result = provider.create_issue(args.title, body, labels, args.status, force=args.force)
    except BoardError as e:
        print(f"error: {e}", file=sys.stderr)
        return 1

    if args.json:
        print(json.dumps(result.to_dict(), indent=2, sort_keys=True))
        return 0 if result.created else 1

    if not result.created:
        print(f"NOT created — {len(result.duplicates)} likely duplicate open issue(s) found:")
        for d in result.duplicates:
            print(f"  - #{d['number']} {d['title']} (score {d['score']}) {d['url']}")
        for w in result.warnings:
            print(f"  ! {w}")
        print("pass --force/--allow-duplicate to create anyway")
        return 1

    print(f"created issue #{result.issue_number}: {result.issue_url}")
    print(f"  board_added={result.board_added} board_item_id={result.board_item_id} "
          f"status={result.status!r}")
    for w in result.warnings:
        print(f"  ! {w}")
    return 0


def _claim_lib():
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import board_claim  # noqa: PLC0415
    return board_claim


def _emit(payload: dict, as_json: bool) -> None:
    if as_json:
        print(json.dumps(payload, indent=2, sort_keys=True))
        return
    st = payload.get("status", payload)
    for a in payload.get("actions", []):
        print(f"  + {a}")
    if "decision" in st:
        print(f"issue #{st['issue']}: decision={st['decision']} owner={st['owner']!r}")
        if st.get("advice"):
            print(f"  {st['advice']}")
        for f in st.get("suspected_forgeries", []):
            print(f"  ! suspected forgery: {f['operator']!r} by {f['login']} ({f['reason']}) {f['url']}")


def _cmd_claim_status(args: argparse.Namespace) -> int:
    """origin #378: claim resolution per references/concurrent-operators.md."""
    lib = _claim_lib()
    config = _resolve_config(args)
    try:
        status = lib.evaluate(lib.fetch_comments(_default_runner, args.issue, config.gh_repo),
                              args.issue, args.operator)
    except Exception as e:  # noqa: BLE001 - fail loudly, never guess "unclaimed"
        print(f"error: {e}", file=sys.stderr)
        return 2
    _emit({"status": status.to_dict(), "actions": []}, args.json)
    return claim_exit_code(status.to_dict())


def claim_exit_code(status: dict) -> int:
    """REV-1 (#382): 0 own/unclaimed, 1 taken or lost, 3 escalate (suspected
    forgery). Errors exit 2 before this is reached."""
    if status.get("decision") == "escalate" or status.get("suspected_forgeries"):
        return 3
    if status.get("decision") in ("own", "unclaimed"):
        return 0
    return 1  # claimed-by-other, withdraw, withdrew, claimed (no --operator)


def _cmd_claim(args: argparse.Namespace) -> int:
    lib = _claim_lib()
    config = _resolve_config(args)
    try:
        out = lib.do_claim(_default_runner, args.issue, args.operator, config.gh_repo, args.note or "")
    except Exception as e:  # noqa: BLE001
        print(f"error: {e}", file=sys.stderr)
        return 2
    _emit(out, args.json)
    # After posting, "unclaimed" means our claim did not land: not ours (1).
    return 1 if out["status"]["decision"] == "unclaimed" else claim_exit_code(out["status"])


def _cmd_withdraw(args: argparse.Namespace) -> int:
    lib = _claim_lib()
    config = _resolve_config(args)
    try:
        out = lib.do_withdraw(_default_runner, args.issue, args.operator, config.gh_repo)
    except Exception as e:  # noqa: BLE001
        print(f"error: {e}", file=sys.stderr)
        return 2
    _emit(out, args.json)
    return 0 if out["status"]["decision"] == "withdrawn" else claim_exit_code(out["status"])


def _cmd_worktrees(args: argparse.Namespace) -> int:
    lib = _claim_lib()
    config = _resolve_config(args)
    try:
        out = lib.worktrees(_default_runner, args.base, args.branch, config.gh_repo,
                            str(Path(args.repo_root).resolve()))
    except Exception as e:  # noqa: BLE001
        print(f"error: {e}", file=sys.stderr)
        return 2
    if args.json:
        print(json.dumps(out, indent=2, sort_keys=True))
    else:
        if args.branch is not None:
            state = ("TAKEN at " + out["branch_path"] + (" (dead worktree: escalate to the user)"
                                                         if out.get("branch_holder_dead") else "")
                     if out["branch_taken"]
                     else "free (checked out in this worktree)" if out.get("branch_is_current") else "free")
            print(f"branch {args.branch}: {state}")
        for d in out["dead"]:
            print(f"  dead worktree {d['path']} -> ask the user to run: {d['remedy']}")
        if out["advice"]:
            print(f"  {out['advice']}")
        print(f"  {out['freshness_advice']}")
        for w in out["warnings"]:
            print(f"  ! {w}")
    if args.branch is not None and out.get("branch_taken"):
        return 3 if out.get("branch_holder_dead") else 1
    return 3 if out["dead"] else 0


def _add_common_args(p: argparse.ArgumentParser) -> None:
    p.add_argument("--json", action="store_true", help="machine-readable output on stdout")
    p.add_argument("--team-toml", default=None, help="override team.toml path")
    p.add_argument("--repo-root", default=".", help="repo root for git/manifest lookups")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    subparsers = parser.add_subparsers(dest="command")

    reconcile_p = subparsers.add_parser("reconcile", help="print the normalized board/PR/release/drift digest")
    _add_common_args(reconcile_p)
    reconcile_p.add_argument("--merges-limit", type=int, default=10)
    reconcile_p.add_argument("--open-limit", type=int, default=50)
    reconcile_p.set_defaults(func=_cmd_reconcile)

    decisions_p = subparsers.add_parser(
        "decisions", help="list owner decisions and ready PRs (read-only)",
        description="Requests: ## marc:decision-needed, then id:, question:, options:, "
                    "recommendation:, parked: (one line each). Owner answers: "
                    "## marc:decision, then id:, answer:. Agents never post owner answers.")
    _add_common_args(decisions_p)
    decisions_p.set_defaults(func=_cmd_decisions)

    set_status_p = subparsers.add_parser("set-status", help="move a board item's Status in one call")
    _add_common_args(set_status_p)
    set_status_p.add_argument("--issue", type=int, required=True, help="issue/PR number linked to the board item")
    set_status_p.add_argument("--status", required=True, help="target status name (e.g. Todo, 'In Progress', Blocked, Done)")
    set_status_p.set_defaults(func=_cmd_set_status)

    create_p = subparsers.add_parser(
        "create", help="create an issue, add it to the board, and set its initial Status — one call"
    )
    _add_common_args(create_p)
    create_p.add_argument("--title", required=True, help="issue title")
    create_p.add_argument("--body-file", default=None, help="path to a file containing the issue body")
    create_p.add_argument("--body", default=None, help="inline issue body (use --body-file for longer text)")
    create_p.add_argument("--labels", default=None, help="comma-separated label names")
    create_p.add_argument(
        "--status", default=None,
        help="initial Status to set after adding to the board (requires a configured board; "
             "skipped with a warning if the board add fails or no board is configured)",
    )
    create_p.add_argument(
        "--force", "--allow-duplicate", dest="force", action="store_true",
        help="create the issue even if the dedup scan (origin: #135) finds likely duplicate "
             "OPEN issues; without this flag a found duplicate blocks creation",
    )
    create_p.set_defaults(func=_cmd_create)

    # Concurrent-operator claim protocol (origin #378; rules #205/#213/#214/#216).
    cs_p = subparsers.add_parser("claim-status", help="resolve who holds an issue's `## marc:techlead claim`")
    _add_common_args(cs_p)
    cs_p.add_argument("--issue", type=int, required=True)
    cs_p.add_argument("--operator", default=None, help="your <harness>/<session-id>, to get a decision")
    cs_p.set_defaults(func=_cmd_claim_status)

    claim_p = subparsers.add_parser("claim", help="post a claim, re-read, tie-break, withdraw on a trusted loss")
    _add_common_args(claim_p)
    claim_p.add_argument("--issue", type=int, required=True)
    claim_p.add_argument("--operator", required=True, help="<harness>/<session-id>")
    claim_p.add_argument("--note", default=None, help="free text appended after the marker fields")
    claim_p.set_defaults(func=_cmd_claim)

    wd_p = subparsers.add_parser("withdraw", help="post `## marc:techlead withdraw` for your own claim")
    _add_common_args(wd_p)
    wd_p.add_argument("--issue", type=int, required=True)
    wd_p.add_argument("--operator", required=True, help="the <harness>/<session-id> that claimed it")
    wd_p.set_defaults(func=_cmd_withdraw)

    wt_p = subparsers.add_parser("worktrees", help="branch-taken check + dead-worktree detection")
    _add_common_args(wt_p)
    wt_p.add_argument("--branch", default=None, help="branch you are about to cut/check out")
    wt_p.add_argument("--base", default="origin/main", help="base ref a dead worktree sits at")
    wt_p.set_defaults(func=_cmd_worktrees)

    # Backward compatibility: no subcommand -> default to `reconcile` so
    # existing callers (`board.py --json`, or the `board_reconcile.py` shim)
    # keep working unchanged.
    argv = sys.argv[1:]
    if not argv or argv[0] not in ("reconcile", "set-status", "create", "claim-status", "claim",
                                   "withdraw", "worktrees", "decisions", "-h", "--help"):
        argv = ["reconcile"] + argv

    args = parser.parse_args(argv)
    if not hasattr(args, "func"):
        parser.print_help()
        return 1
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
