#!/usr/bin/env python3
"""Python entrypoints for advisory, telemetry and plugin-data hooks."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

SCRIPTS = Path(__file__).resolve().parent
MANIFEST_CAP = 64 * 1024


def project_dir(env_name: str) -> Path:
    return Path(os.environ.get(env_name) or os.getcwd())


def copilot_manifest(path: Path) -> bool:
    if not path.is_file() or path.is_symlink():
        return False
    try:
        with path.open("rb") as stream:
            raw = stream.read(MANIFEST_CAP + 1)
        if len(raw) > MANIFEST_CAP:
            return False
        doc = json.loads(raw)
        official = {"https://github.com/NexaDuo/mARC", "https://github.com/NexaDuo/mARC.git", "NexaDuo/mARC"}
        return doc.get("name") == "marc" and any(doc.get(key) in official for key in ("repository", "homepage"))
    except (OSError, AttributeError, ValueError, TypeError):
        return False


def copilot_sync() -> None:
    root = SCRIPTS.parent
    if not copilot_manifest(root / "plugin.json"):
        raise OSError("Copilot hook is outside the official plugin copy")
    data = Path(os.environ.get("COPILOT_PLUGIN_DATA") or Path.home() / ".copilot" / "plugin-data" / "marc")
    output = data / "scripts"
    workspace = project_dir("COPILOT_PROJECT_DIR").resolve()
    destination = output.resolve()
    home = Path.home().resolve()
    managed = home / ".copilot" / "plugin-data"
    if destination == workspace or workspace in destination.parents:
        if workspace != home or managed not in destination.parents:
            raise OSError("Copilot plugin data cannot point inside the project")
    output.mkdir(mode=0o700, parents=True, exist_ok=True)
    for source in SCRIPTS.glob("*.py"):
        if not source.is_file() or source.is_symlink():
            continue
        with tempfile.NamedTemporaryFile(dir=output, prefix=".marc-hook-", delete=False) as stream:
            temp = Path(stream.name)
            try:
                with source.open("rb") as body:
                    shutil.copyfileobj(body, stream)
                stream.close()
                os.replace(temp, output / source.name)
            finally:
                temp.unlink(missing_ok=True)


def missing_script(path: Path) -> None:
    first = sys.stdin.buffer.read(64 * 1024)
    try:
        body = json.loads(first)
    except (ValueError, RecursionError):
        body = {}
    session = (body.get("session_id") or body.get("conversationId")) if isinstance(body, dict) else None
    key = hashlib.sha256(f"{session or os.getppid()}:{path.name}".encode()).hexdigest()[:24]
    state = Path(os.environ.get("MARC_STATE_DIR") or Path.home() / ".claude" / "marc-state") / "hook-missing"
    try:
        state.mkdir(mode=0o700, parents=True, exist_ok=True)
        (state / key).touch(exist_ok=False)
    except FileExistsError:
        return
    except OSError:
        pass
    print(f"[mARC] hook script not found: {path}", file=sys.stderr)


def invoke_script(name: str, args: list[str], cwd: Path | None = None, timeout: float | None = None) -> None:
    path = SCRIPTS / name
    if not path.is_file():
        missing_script(path)
        return
    subprocess.run(
        [sys.executable, "-I", str(path), *args], cwd=cwd,
        stderr=subprocess.DEVNULL, timeout=timeout, check=False,
    )


def legacy_telemetry_opt_in(text: str) -> bool:
    """Recognize only an unquoted true in one literal telemetry table."""
    if chr(34) * 3 in text or chr(39) * 3 in text:
        return False
    in_telemetry = False
    tables = 0
    enabled = []
    for line in text.splitlines():
        stripped = line.split("#", 1)[0].strip()
        if stripped.startswith("["):
            in_telemetry = stripped == "[telemetry]"
            tables += in_telemetry
        elif in_telemetry and re.match(r"(?:enabled|['\"]enabled['\"])\s*=", stripped):
            enabled.append(bool(re.fullmatch(r"enabled\s*=\s*true", stripped)))
    return tables == 1 and enabled == [True]


def telemetry_opt_in(project: Path) -> bool:
    try:
        import tomllib
    except ImportError:
        tomllib = None
    root = project.resolve()
    for directory in (".agents", ".claude"):
        config = root / directory / "team.toml"
        if not config.exists():
            continue
        if root not in config.resolve().parents:
            return False
        with config.open("rb") as stream:
            raw = stream.read(MANIFEST_CAP + 1)
        if len(raw) > MANIFEST_CAP:
            return False
        text = raw.decode("utf-8")
        if tomllib is None:
            return legacy_telemetry_opt_in(text)
        values = tomllib.loads(text).get("telemetry")
        return isinstance(values, dict) and values.get("enabled") is True
    return False


def run(hook: str, project_env: str) -> None:
    if hook == "copilot-plugin-data-sync":
        copilot_sync()
    elif hook == "harness-detect":
        invoke_script("dispatch_agent.py", ["harnesses", "--line"], project_dir(project_env), timeout=3)
    elif hook == "token-telemetry":
        if telemetry_opt_in(project_dir(project_env)):
            invoke_script("token_telemetry.py", ["--hook"])
    elif hook == "codex-token-guard":
        invoke_script("codex_token_guard.py", [])
    else:
        invoke_script("token_sentinel.py", ["--hook"])


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("hook", choices=("copilot-plugin-data-sync", "harness-detect", "token-telemetry",
                                        "codex-token-guard", "token-guard", "token-sentinel-post-tool-use"))
    parser.add_argument("project_env", nargs="?", default="CLAUDE_PROJECT_DIR")
    args = parser.parse_args()
    try:
        run(args.hook, args.project_env)
    except (OSError, ValueError, subprocess.SubprocessError):
        if args.hook == "copilot-plugin-data-sync":
            print("[mARC] Copilot could not update its managed plugin data directory.", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
