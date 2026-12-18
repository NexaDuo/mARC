"""Check changed workflow YAML at a PR's reviewed SHA without checking it out."""

from __future__ import annotations

import base64
import json
from pathlib import Path, PureWindowsPath
import re
import shutil
import subprocess
import tempfile
import unicodedata

CONFIG_PATHS = (".github/actionlint.yaml", ".github/actionlint.yml")
WORKFLOWS = ".github/workflows/"
SHA = re.compile(r"[0-9a-f]{40}")
REPO = re.compile(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+")
UNSAFE = frozenset('<>:"\\|?*')
READ_ERRORS = (AttributeError, KeyError, TypeError, ValueError, RuntimeError, OSError,
               subprocess.SubprocessError)
FILE_STATES = {"added", "modified", "removed", "renamed", "copied", "changed", "unchanged"}


def api(run, endpoint):
    return json.loads(run(["gh", "api", endpoint]))


def identifier(value, pattern):
    if not isinstance(value, str) or not pattern.fullmatch(value):
        raise ValueError("invalid repository or commit identifier")
    if any(part in {".", ".."} for part in value.split("/")):
        raise ValueError("invalid repository or commit identifier")
    return value


class Snapshot:
    """Read regular Git blobs by walking trees. Never dereference links."""

    def __init__(self, run, repo, commit):
        self.run = run
        self.repo = identifier(repo, REPO)
        self.commit = identifier(commit, SHA)
        self.trees = {}

    def tree(self, sha):
        sha = identifier(sha, SHA)
        if sha not in self.trees:
            payload = api(self.run, f"repos/{self.repo}/git/trees/{sha}")
            if payload["truncated"] is not False:
                raise ValueError("incomplete Git tree")
            # GitHub attaches repository-specific URLs to otherwise identical
            # entries. Keep only fields that identify the Git object.
            self.trees[sha] = {
                entry["path"]: {key: entry[key] for key in ("sha", "mode", "type")}
                for entry in payload["tree"]
            }
        return self.trees[sha]

    def entry(self, path):
        sha = self.commit
        parts = path.split("/")
        for index, part in enumerate(parts):
            entry = self.tree(sha).get(part)
            if entry is None or index == len(parts) - 1:
                return entry
            if entry["mode"] != "040000" or entry["type"] != "tree":
                raise ValueError(f"{path} has a non-directory parent")
            sha = entry["sha"]

    def read(self, path):
        entry = self.entry(path)
        if entry is None:
            return None
        if entry["mode"] not in {"100644", "100755"} or entry["type"] != "blob":
            raise ValueError(f"{path} is not a regular file")
        sha = identifier(entry["sha"], SHA)
        payload = api(self.run, f"repos/{self.repo}/git/blobs/{sha}")
        if payload["sha"] != sha or payload["encoding"] != "base64":
            raise ValueError(f"unexpected Git blob for {path}")
        content = base64.b64decode("".join(payload["content"].splitlines()), validate=True)
        if len(content) != payload["size"]:
            raise ValueError(f"incomplete Git blob for {path}")
        return content


def required_policy(base, section="workflow_lint"):
    raw = base.read(".agents/team.toml")
    if raw is None:
        return False
    try:
        import tomllib
    except ImportError:
        # As in ff_gate, allow zero-config on older runtimes. A backslash
        # could encode a TOML key, so defer to a real parser in that case.
        if section.encode("ascii") in raw or b"\\" in raw:
            raise ValueError(f"reading {section} policy requires Python 3.11 or later") from None
        return False
    policy = tomllib.loads(raw.decode("utf-8")).get(section, {})
    if not isinstance(policy, dict) or not isinstance(policy.get("required", False), bool):
        raise ValueError(f"base {section}.required must be a boolean")
    return policy.get("required", False)


def safe_path(path):
    for part in path.split("/"):
        if (not part or part[-1] in " ." or part.casefold() == ".git" or
                PureWindowsPath(part).is_reserved() or UNSAFE.intersection(part) or
                any(unicodedata.category(char) in {"Cc", "Cs"} for char in part)):
            raise ValueError("unsafe workflow path in changed-file list")


def workflow_delta(base, head):
    """Find head YAML changes from immutable trees, pruning identical subtrees."""
    pending = [(WORKFLOWS.rstrip("/"), base.entry(WORKFLOWS.rstrip("/")),
                head.entry(WORKFLOWS.rstrip("/")))]
    paths = []
    while pending:
        path, prior, current = pending.pop()
        if current is None or prior == current:
            continue
        if current["type"] == "tree" and current["mode"] == "040000":
            old = base.tree(prior["sha"]) if prior and prior["type"] == "tree" else {}
            pending.extend((f"{path}/{name}", old.get(name), entry)
                           for name, entry in head.tree(current["sha"]).items())
        elif path.lower().endswith((".yml", ".yaml")):
            safe_path(path)
            paths.append(path)
        elif path == WORKFLOWS.rstrip("/"):
            raise ValueError("workflow directory is not a Git tree")
    return sorted(paths)


def changed_paths(run, endpoint, count):
    # gh prints one JSON object per selected row, even on older versions
    # without --slurp. GitHub caps this endpoint at 3,000 files.
    output = run(["gh", "api", "--paginate", f"{endpoint}/files?per_page=100", "--jq", ".[]"])
    rows = [json.loads(line) for line in output.split("\n") if line]
    names = {item["filename"] for item in rows}
    if len(rows) != count or len(names) != count:
        raise ValueError(f"incomplete changed-file list ({len(names)} of {count})")
    destinations = []
    config_changed = False
    for item in rows:
        path = item["filename"]
        status = item["status"]
        if status not in FILE_STATES:
            raise ValueError("unknown changed-file status")
        config_changed |= path in CONFIG_PATHS or item.get("previous_filename") in CONFIG_PATHS
        if status in {"removed", "unchanged"} or not path.startswith(WORKFLOWS):
            continue
        if not path.lower().endswith((".yml", ".yaml")):
            continue
        safe_path(path)
        destinations.append(path)
    return sorted(destinations), config_changed


def actionlint(argv, cwd):
    return subprocess.run(argv, cwd=cwd, stdin=subprocess.DEVNULL, capture_output=True,
                          text=True, encoding="utf-8", errors="replace", timeout=60)


def lint_snapshot(binary, paths, head, base, execute):
    with tempfile.TemporaryDirectory(prefix="marc-workflow-lint-") as tmp:
        root = Path(tmp).resolve()
        # actionlint searches parent directories for project metadata. Do not
        # let TMPDIR inside a checkout opt us into its config or local uses.
        if any((parent / ".git").exists() and (parent / WORKFLOWS).is_dir()
               for parent in root.parents):
            raise ValueError("temporary directory is inside a Git checkout")
        for path in paths:
            content = head.read(path)
            if content is None:
                raise ValueError(f"changed workflow missing at reviewed HEAD: {path}")
            target = root / path
            target.parent.mkdir(parents=True, exist_ok=True)
            with target.open("xb") as stream:
                stream.write(content)
        args = [binary, "-shellcheck=", "-pyflakes=", "-no-color"]
        for path in CONFIG_PATHS:
            config = base.read(path)
            if config is not None:
                target = root / path
                target.write_bytes(config)
                args += ["-config-file", path]
                break
        version = execute([binary, "-version"], root)
        if version.returncode or not version.stdout.strip():
            raise ValueError("actionlint could not report its version")
        result = execute(args + paths, root)
        return result, version.stdout.splitlines()[0]


def revision(pr):
    return pr["head"]["sha"], pr["base"]["sha"], pr["changed_files"]


def check(run, repo, number, reviewed_head, *, find=shutil.which, execute=actionlint):
    """Return a separate status so advisories cannot masquerade as lint success."""
    status = {"state": "UNVERIFIED", "blocking": True, "message": "", "version": None,
              "config_changed": False, "files": []}
    try:
        endpoint = f"repos/{identifier(repo, REPO)}/pulls/{number}"
        before = api(run, endpoint)
        head_sha, base_sha, count = revision(before)
        if head_sha != reviewed_head:
            raise ValueError("PR HEAD differs from reviewed HEAD; rerun the gate")
        if type(count) is not int or count < 0:
            raise ValueError("invalid changed-file count")
        base = Snapshot(run, repo, base_sha)
        status["base_sha"] = base_sha
        identifier(head_sha, SHA)
    except READ_ERRORS as error:
        return {**status, "message": f"workflow lint could not be verified: {error}"}

    try:
        # Read policy first so a required check cannot turn advisory when
        # either inventory is incomplete.
        status["blocking"] = required_policy(base)
        paths, config_changed = changed_paths(run, endpoint, count)
        head_repo = (before["head"].get("repo") or {}).get("full_name") or repo
        head = Snapshot(run, head_repo, head_sha)
        merge_base = run(["gh", "api", f"repos/{repo}/compare/{base_sha}...{head_sha}?per_page=1",
                          "--jq", ".merge_base_commit.sha"]).strip()
        ancestor = base if merge_base == base_sha else Snapshot(run, repo, merge_base)
        if paths != workflow_delta(ancestor, head):
            raise ValueError("changed-file list disagrees with the reviewed workflow trees")
        config_changed |= any(ancestor.entry(path) != head.entry(path) for path in CONFIG_PATHS)
        status.update(files=paths, config_changed=config_changed)
        if not paths:
            status.update(state="SKIPPED", blocking=False, message="no changed workflow YAML to lint")
        else:
            binary = find("actionlint")
            if binary is None:
                status.update(state="UNAVAILABLE", message="actionlint is missing; workflow lint was not run")
            else:
                # Convert PATH results to an absolute path before changing cwd.
                result, version = lint_snapshot(str(Path(binary).absolute()), paths, head, base, execute)
                status["version"] = version
                if result.returncode:
                    status.update(state="FAILED", blocking=True, message="actionlint exited unsuccessfully",
                                  details=(result.stdout + result.stderr)[:4000])
                else:
                    status.update(state="PASSED", blocking=False, message="changed workflows checked at reviewed HEAD")
    except READ_ERRORS as error:
        status.update(state="UNVERIFIED", message=f"workflow lint could not be verified: {error}")

    try:
        # Recheck even if lint was skipped or could not run.
        if revision(api(run, endpoint)) != (head_sha, base_sha, count):
            raise ValueError("PR head, base or changed-file count changed; rerun the gate")
    except READ_ERRORS as error:
        return {**status, "state": "UNVERIFIED", "blocking": True, "details": "",
                "message": f"workflow lint could not be verified: {error}"}
    return status
