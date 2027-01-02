#!/usr/bin/env python3
"""python3 selection of the shell hook entrypoints (#609). Stdlib, offline.

Runs on Linux, macOS and Windows (Git Bash, located by explicit path; a missing
Git Bash is a failure, not a skip). Every interpreter is a fake shell script, so
no real Windows Store shortcut is ever involved.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

SCRIPTS = Path(__file__).resolve().parent
CORE_HOOKS = SCRIPTS.parent / "hooks"
REPO = next((p for p in SCRIPTS.parents if (p / "harnesses").is_dir()), None)
WINDOWS = os.name == "nt"
ALIAS_DIR = "AppData/Local/Microsoft/WindowsApps"
PROJECT_VARS = ("CLAUDE_PROJECT_DIR", "CODEX_PROJECT_DIR", "COPILOT_PROJECT_DIR",
                "AGY_PROJECT_DIR")


def git_bash() -> str:
    for name in ("ProgramFiles", "ProgramW6432", "ProgramFiles(x86)"):
        base = os.environ.get(name)
        if base and (Path(base) / "Git/bin/bash.exe").is_file():
            return str(Path(base) / "Git/bin/bash.exe")
    raise RuntimeError("Git Bash not found under Program Files: these tests must run")


def shells() -> list[str]:
    if WINDOWS:
        return [git_bash()]
    found = [shutil.which(name) for name in ("sh", "dash", "bash")]
    return [path for path in found if path]


def posix(path) -> str:
    """The form Git Bash puts on PATH: C:\\a\\b becomes /c/a/b."""
    text = str(path)
    if WINDOWS and text[1:2] == ":":
        return "/" + text[0].lower() + text[2:].replace("\\", "/")
    return text


class Fixture(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        # Spaces in every fixture path.
        self.root = Path(temp.name).resolve() / "tmp with spaces"
        self.log = self.root / "ran.log"
        self.alias_mark = self.root / "alias-ran"
        self.home = self.dir("home")
        self.outside = self.dir("elsewhere")
        tools = self.dir("tools")
        if WINDOWS:
            self.tools = "/usr/bin"  # Git for Windows ships no python3 there.
        else:
            for name in ("dirname", "cat"):
                (tools / name).symlink_to(shutil.which(name))
            self.tools = str(tools)
        self.alias = self.dir(ALIAS_DIR)
        self.write(self.alias / "python3", '#!/bin/sh\n: > "$MARC_ALIAS_MARK"\n')
        self.real = self.python("real")

    def tearDown(self):
        self.assertFalse(self.alias_mark.exists(), "the Store shortcut was executed")

    def dir(self, relative) -> Path:
        path = self.root / relative
        path.mkdir(parents=True, exist_ok=True)
        return path

    def write(self, path: Path, text: str) -> None:
        path.write_bytes(text.encode("utf-8"))
        path.chmod(0o755)

    def python(self, relative, code=0) -> Path:
        """A fake python3 in `relative` that records that it ran."""
        directory = self.dir(relative)
        self.write(directory / "python3",
                   f"#!/bin/sh\nprintf '%s\\n' \"{relative} $*\" >> \"$MARC_LOG\"\nexit {code}\n")
        return directory

    def checkout(self, relative, git_file=False) -> Path:
        directory = self.dir(relative)
        if git_file:
            (directory / ".git").write_text("gitdir: elsewhere\n", encoding="utf-8")
        else:
            (directory / ".git").mkdir()
        return directory

    def symlink(self, link: Path, target: Path):
        if WINDOWS:  # A junction needs no privilege and MSYS resolves it.
            import _winapi
            _winapi.CreateJunction(str(target), str(link))
        else:
            link.symlink_to(target, target_is_directory=True)
        return link

    def path_of(self, *entries) -> str:
        return ":".join([e if isinstance(e, str) else posix(e) for e in entries] + [self.tools])

    def run_shell(self, script, *args, path, shell=None, cwd=None, env=None, home=True,
                  stdin=""):
        """Run `script` with PATH set inside the shell (Git's bash.exe edits it)."""
        clean = {k: v for k, v in os.environ.items()
                 if k not in PROJECT_VARS and k not in (
                     "PWD", "OLDPWD", "HOME", "CDPATH", "CLAUDE_PLUGIN_ROOT", "PLUGIN_ROOT")}
        clean.update(MARC_LOG=self.log.as_posix(), MARC_ALIAS_MARK=self.alias_mark.as_posix())
        if home:
            clean["HOME"] = str(self.home)
        clean.update(env or {})
        return subprocess.run(
            [shell or shells()[0], "-c", 'PATH=$1; export PATH; shift; ' + script, "_", path, *args],
            cwd=cwd or self.outside, env=clean, input=stdin, capture_output=True,
            encoding="utf-8", timeout=60,
        )

    def ran(self) -> list[str]:
        if not self.log.exists():
            return []
        lines = self.log.read_text(encoding="utf-8").splitlines()
        self.log.unlink()
        return lines


class Selection(Fixture):
    def find(self, *entries, path=None, **kwargs):
        """Return the fake that ran, or None when nothing was accepted."""
        results = []
        for shell in shells():
            result = self.run_shell(
                '. "$1"; if marc_find_python; then "$marc_python"; else printf none; fi',
                posix(SCRIPTS / "find-python.sh"), shell=shell,
                path=path if path is not None else self.path_of(*entries), **kwargs)
            self.assertEqual((result.returncode, result.stderr), (0, ""), shell)
            ran = self.ran()
            if result.stdout == "none":
                self.assertEqual(ran, [], shell)
                results.append(None)
            else:
                self.assertEqual(len(ran), 1, (shell, result.stdout, ran))
                results.append(ran[0].strip())
        self.assertEqual(len(set(results)), 1, dict(zip(shells(), results)))
        return results[0]

    def test_store_shortcut_is_passed_over(self):
        self.assertEqual(self.find(self.alias, self.real), "real")
        self.assertIsNone(self.find(self.alias))

    def test_packaged_interpreter_in_program_files_is_accepted(self):
        packaged = self.python("Program Files/WindowsApps/Python")
        self.assertEqual(self.find(packaged), "Program Files/WindowsApps/Python")

    def test_empty_and_relative_entries_are_refused(self):
        session = self.python("session")
        self.python("session/rel")
        for entry in ("", ".", "rel", "./rel"):
            with self.subTest(entry=entry):
                self.assertIsNone(self.find(path=f"{entry}:{self.tools}", cwd=session))
                self.assertEqual(self.find(path=f"{entry}:{self.path_of(self.real)}",
                                           cwd=session), "real")

    def test_checkout_is_refused_for_directory_and_file_git(self):
        for name, git_file in (("repo", False), ("worktree", True)):
            with self.subTest(name=name):
                repo = self.checkout(name, git_file)
                venv = self.python(f"{name}/.venv/bin")
                work = self.dir(f"{name}/src/deep")
                self.assertEqual(self.find(venv, self.real, cwd=work), "real")
                self.assertEqual(self.find(venv, self.real, cwd=repo), "real")

    def test_nested_worktree_refuses_the_outer_checkout(self):
        self.checkout("outer")
        inner = self.checkout("outer/trees/inner", git_file=True)
        outer_bin = self.python("outer/bin")
        self.assertEqual(self.find(outer_bin, self.real, cwd=inner), "real")

    def test_project_variable_of_each_harness_is_honored(self):
        repo = self.checkout("repo")
        venv = self.python("repo/.venv/bin")
        for name in PROJECT_VARS:
            with self.subTest(name=name):
                self.assertEqual(self.find(venv, self.real, env={name: str(repo)}), "real")
        # The cwd still counts when the project variable points elsewhere.
        self.assertEqual(self.find(venv, self.real, cwd=repo,
                                   env={"CLAUDE_PROJECT_DIR": str(self.outside)}), "real")

    def test_start_directory_without_git_refuses_only_itself(self):
        plain = self.python("plain")
        tool = self.python("plain/tools/bin")
        self.assertEqual(self.find(plain, tool, cwd=plain), "plain/tools/bin")
        self.assertEqual(self.find(plain, tool, env={"CLAUDE_PROJECT_DIR": str(plain)}),
                         "plain/tools/bin")

    def test_home_session_with_and_without_git(self):
        self.python("home")
        self.python("home/.local/bin")
        entries = (self.home, self.home / ".local/bin")
        for with_git in (False, True):
            with self.subTest(with_git=with_git):
                if with_git:
                    self.checkout("home")
                self.assertEqual(self.find(*entries, cwd=self.home,
                                           env={"CLAUDE_PROJECT_DIR": str(self.home)}),
                                 "home/.local/bin")
        # A project below a versioned HOME is still a checkout of its own, and a
        # .git above HOME does not swallow HOME.
        self.checkout("home/code/repo")
        venv = self.python("home/code/repo/.venv")
        (self.root / ".git").mkdir()
        self.assertEqual(self.find(venv, entries[1], cwd=self.home / "code/repo"),
                         "home/.local/bin")

    def test_root_session(self):
        anchor = Path(self.root.anchor)
        self.assertEqual(self.find(self.real, cwd=anchor,
                                   env={"CLAUDE_PROJECT_DIR": str(anchor)}), "real")

    def test_unusual_home(self):
        for value in (None, "", "/", "relative", str(self.root / "missing")):
            with self.subTest(home=value):
                env = {} if value is None else {"HOME": value}
                self.assertEqual(self.find(self.real, home=False, env=env), "real")

    def test_symlinked_path_directory_into_the_checkout(self):
        repo = self.checkout("repo")
        inside = self.python("repo/bin")
        link = self.symlink(self.root / "link-in", inside)
        self.assertEqual(self.find(link, self.real, cwd=repo), "real")
        # A directory in the checkout that leads out is refused as written.
        outward = self.symlink(repo / "out", self.python("target"))
        self.assertEqual(self.find(outward, self.real, cwd=repo), "real")
        # The project reached through a symlink covers its physical location.
        project = self.symlink(self.root / "project-link", repo)
        self.assertEqual(self.find(inside, self.real, env={"CLAUDE_PROJECT_DIR": str(project)}),
                         "real")

    def test_symlink_to_the_shortcut_directory_is_refused(self):
        link = self.symlink(self.root / "innocent", self.alias)
        self.assertEqual(self.find(link, self.real), "real")

    def test_dot_dot_after_a_link_is_followed_like_the_system_does(self):
        repo = self.checkout("repo")
        self.python("repo/sub/bin")
        self.python("bin")  # Where link/../bin would be if read as plain text.
        self.symlink(self.root / "jump", self.dir("repo/sub/deep"))
        found = self.find(posix(self.root / "jump") + "/../bin", self.real, cwd=repo)
        self.assertNotEqual(found, "repo/sub/bin")

    def file_link(self, relative, target: Path) -> Path:
        directory = self.dir(relative)
        try:
            (directory / "python3").symlink_to(target / "python3")
        except OSError:
            self.skipTest("this Windows account cannot create file links")
        return directory

    def test_linked_python_is_refused_only_after_the_shortcut(self):
        repo = self.checkout("repo")
        self.python("repo/bin")
        link = self.file_link("linked-python", repo / "bin")
        self.assertIsNone(self.find(self.alias, link, cwd=repo))
        self.assertEqual(self.find(self.alias, link, self.real, cwd=repo), "real")
        innocent = self.symlink(self.root / "innocent", self.alias)
        self.assertIsNone(self.find(innocent, link, cwd=repo))
        # A shortcut that is a link the system cannot follow, as in Git Bash.
        dangling = self.dir("dangling/Microsoft/WindowsApps")
        (dangling / "python3").symlink_to(self.root / "nowhere")
        self.assertIsNone(self.find(dangling, link, cwd=repo))
        # An empty or relative entry whose python3 comes first asked before, too.
        self.python("session")
        self.python("session/rel")
        for first in ("", "rel"):
            with self.subTest(first=first):
                session = self.root / "session"
                self.assertIsNone(self.find(first, link, cwd=session,
                                            env={"CLAUDE_PROJECT_DIR": str(repo)}))
                self.assertEqual(self.find(first, self.real, cwd=session), "real")
        # As before without a shortcut, or with its directory but no python3 in it.
        system = self.file_link("usr-bin", self.real)
        empty = self.dir("other/Microsoft/WindowsApps")
        self.assertEqual(self.find(system), "real")
        self.assertEqual(self.find(empty, system), "real")
        self.assertEqual(self.find("", "missing", system), "real")

    def test_shortcut_path_is_refused_as_written(self):
        # Resolves to an ordinary directory, so only the check of the written
        # path can refuse it.
        self.dir("linked/Microsoft")
        link = self.symlink(self.root / "linked/Microsoft/WindowsApps", self.python("ordinary"))
        self.assertEqual(self.find(link, self.real), "real")

    def test_git_above_the_physical_home_is_not_a_checkout(self):
        base = self.checkout("base")
        user = self.dir("base/user")
        tool = self.python("base/user/.local/bin")
        link = self.symlink(self.root / "home-link", user)
        self.assertEqual(self.find(tool, cwd=user, env={"HOME": str(link)}),
                         "base/user/.local/bin")
        self.assertTrue((base / ".git").is_dir())

    def test_git_above_the_home_as_written_is_not_a_checkout(self):
        self.checkout("homes")
        self.python("data/user/bin")
        home = self.symlink(self.root / "homes" / "user", self.root / "data" / "user")
        env = {"HOME": str(home), "CLAUDE_PROJECT_DIR": str(home)}
        self.assertEqual(self.find(home / "bin", env=env), "data/user/bin")

    def test_checkout_search_skips_a_bare_server(self):
        # Stands in for a server whose every name seems to exist (Git Bash).
        self.checkout("server")
        session = posix(self.dir("server/share/project"))
        script = ('. "$1"; marc_fp_home=; marc_fp_homep=; '
                  'marc_fp_checkout "$2"; echo "[${marc_fp_top##*/}]"; '
                  'marc_fp_bare_server() { case $1 in */server) return 0 ;; esac; return 1; }; '
                  'marc_fp_checkout "$2"; echo "[$marc_fp_top]"')
        for shell in shells():
            result = self.run_shell(script, posix(SCRIPTS / "find-python.sh"), session,
                                    path=self.tools, shell=shell)
            self.assertEqual(result.stdout.splitlines(), ["[server]", "[]"], result.stderr)

    def test_only_a_bare_server_is_not_a_checkout_root(self):
        script = ('. "$1"; shift; for p in "$@"; do '
                  'if marc_fp_bare_server "$p"; then echo yes; else echo no; fi; done')
        cases = {"//marc-no-server": "yes", "//marc-no-server/": "yes",
                 "//marc-no-server/share": "no", "//marc-no-server/share/": "no",
                 "//": "no", "/marc-no-server": "no", "C:/": "no"}
        if not WINDOWS:  # There //usr is /usr, which may well hold a checkout.
            cases["//usr"] = "no"
        for shell in shells():
            result = self.run_shell(script, posix(SCRIPTS / "find-python.sh"), *cases,
                                    path=self.tools, shell=shell,
                                    env={"MSYS_NO_PATHCONV": "1", "MSYS2_ARG_CONV_EXCL": "*"})
            self.assertEqual(dict(zip(cases, result.stdout.splitlines())), cases, result.stderr)

    @unittest.skipUnless(WINDOWS, "UNC paths (real Git Bash only)")
    def test_unc_start_directory(self):
        def unc(path: Path) -> str:
            return f"//localhost/{path.drive[0]}$/" + "/".join(path.parts[1:])

        if not os.path.isdir(unc(self.root)):
            self.skipTest("the administrative share of localhost is not reachable")
        session = unc(self.dir("session"))
        self.assertEqual(self.find(unc(self.real), env={"CLAUDE_PROJECT_DIR": session}), "real")
        repo = self.checkout("repo")
        venv = self.python("repo/bin")
        self.assertEqual(self.find(unc(venv), unc(self.real),
                                   env={"CLAUDE_PROJECT_DIR": unc(repo)}), "real")

    @unittest.skipIf(WINDOWS, "Windows file names cannot contain a newline")
    def test_checkout_name_ending_in_a_newline(self):
        repo = self.checkout("repo\n")
        venv = self.python("repo\n/bin")
        self.assertEqual(self.find(venv, self.real, cwd=repo), "real")

    @unittest.skipUnless(WINDOWS, "Windows path forms (real Git Bash only)")
    def test_windows_project_path_forms_against_posix_entries(self):
        repo = self.checkout("WinRepo")
        venv = self.python("WinRepo/venv")
        self.assertIn("\\", str(repo))
        for form in (str(repo), str(repo).upper(), str(repo).lower(), repo.as_posix(),
                     str(repo) + "\\", posix(repo)):
            with self.subTest(form=form):
                self.assertEqual(self.find(venv, self.real, env={"CLAUDE_PROJECT_DIR": form}),
                                 "real")
        self.assertEqual(self.find(posix(venv).upper(), self.real, cwd=repo), "real")

    def test_parent_walk_terminates_for_every_root_form(self):
        script = ('. "$1"; shift; for p in "$@"; do printf "[%s]" "$p"; '
                  'while marc_fp_parent "$p"; do p=$marc_fp_out; printf " %s" "$p"; done; '
                  'echo; done')
        for shell in shells():
            result = self.run_shell(script, posix(SCRIPTS / "find-python.sh"), "/", "//", "C:",
                                    "C:/", "C:/a/b", "//server/share", "/a/", "word",
                                    path=self.tools, shell=shell)
            self.assertEqual(result.stdout.splitlines(), [
                "[/]", "[//]", "[C:]", "[C:/]", "[C:/a/b] C:/a C:/",
                "[//server/share] //server /", "[/a/] /", "[word]",
            ], result.stderr)

    def test_windows_project_paths_are_rewritten_to_forward_slashes(self):
        script = '. "$1"; shift; for p in "$@"; do marc_fp_slashes "$p"; printf "%s\\n" "$marc_fp_out"; done'
        for shell in shells():
            result = self.run_shell(script, posix(SCRIPTS / "find-python.sh"), "C:\\a\\b",
                                    "\\\\server\\share\\repo", "/a\\b", path=self.tools, shell=shell)
            self.assertEqual(result.stdout.splitlines(),
                             ["C:/a/b", "//server/share/repo", "/a\\b"], result.stderr)

    def test_caller_variables_and_directory_survive(self):
        self.checkout("repo")
        result = self.run_shell(
            '. "$1"; root=a dir=b refs=c f=d; before=$PWD; marc_find_python; '
            'printf "%s%s%s%s" "$root" "$dir" "$refs" "$f"; [ "$PWD" = "$before" ] && printf ok',
            posix(SCRIPTS / "find-python.sh"), path=self.path_of(self.real),
            cwd=self.root / "repo")
        self.assertEqual(result.stdout, "abcdok", result.stderr)


class Entrypoints(Fixture):
    HOOKS = {
        "agy-hook.sh": (("team-toml-dump", "SessionStart"), "agy_hook.py"),
        "invariants-card.sh": ((), "hook_runtime.py"),
        "outdated-check.sh": ((), "hook_runtime.py"),
        "outdated-recheck.sh": ((), "hook_runtime.py"),
        "token-guard.sh": ((), "hook_support.py"),
        "token-telemetry.sh": ((), "hook_support.py"),
    }

    def plugin(self, helper=True) -> Path:
        plugin = self.dir("plugin" if helper else "plugin without helper")
        (plugin / "hooks").mkdir(exist_ok=True)
        (plugin / "scripts").mkdir(exist_ok=True)
        for name in self.HOOKS:
            self.write(plugin / "hooks" / name,
                       (CORE_HOOKS / name).read_text(encoding="utf-8"))
        names = ["read-guard.sh", "read_guard.py"] + (["find-python.sh"] if helper else [])
        for name in names:
            self.write(plugin / "scripts" / name, (SCRIPTS / name).read_text(encoding="utf-8"))
        refs = plugin / "skills/tech-lead/references"
        refs.mkdir(parents=True, exist_ok=True)
        (refs / "invariants-card.md").write_text("fallback card\n", encoding="utf-8")
        return plugin

    def inner_shell(self, shell) -> str:
        return "/usr/bin/sh" if WINDOWS else shell

    def run_file(self, file: Path, *args, path, shell=None, **kwargs):
        shell = shell or shells()[0]
        return self.run_shell('"$@"', self.inner_shell(shell), posix(file), *args,
                              path=path, shell=shell, **kwargs)

    def guard(self, *entries, helper=True, mode="--pre"):
        script = self.plugin(helper) / "scripts/read-guard.sh"
        results = [self.run_file(script, mode, path=self.path_of(*entries), shell=shell)
                   for shell in shells()]
        for result in results[1:]:
            self.assertEqual((result.returncode, result.stdout),
                             (results[0].returncode, results[0].stdout))
        return results[0]

    def reason(self, result) -> str:
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(len(result.stdout.splitlines()), 1, result.stdout)
        decision = json.loads(result.stdout)["hookSpecificOutput"]
        self.assertEqual(decision["permissionDecision"], "ask")
        return decision["permissionDecisionReason"]

    def test_guard_runs_the_real_python_behind_the_shortcut(self):
        result = self.guard(self.alias, self.real)
        self.assertEqual((result.returncode, result.stdout), (0, ""), result.stderr)
        self.assertTrue(all("read_guard.py" in line for line in self.ran()))

    def test_guard_asks_and_says_what_to_do_with_only_the_shortcut(self):
        reason = self.reason(self.guard(self.alias))
        for words in ("Install Python", "is a link", "on PATH outside the project", "Microsoft Store"):
            self.assertIn(words, reason)
        self.assertEqual(self.guard(self.alias, mode="").stdout, "")

    def test_guard_never_tries_a_second_interpreter(self):
        for code in (1, 3, 126, 127):
            with self.subTest(code=code):
                first = self.python(f"exit-{code}", code)
                self.assertIn("started Python but it failed",
                              self.reason(self.guard(first, self.real)))
                self.assertTrue(all(line.startswith(f"exit-{code} ") for line in self.ran()))

    def test_guard_decides_under_an_inherited_errexit(self):
        script = self.plugin() / "scripts/read-guard.sh"
        failing, blocking = self.python("failing", 1), self.python("blocking", 2)
        for shell in shells():
            def run(python):
                return self.run_shell('"$1" -e "$2" --pre', posix(shell), posix(script),
                                      path=self.path_of(self.alias, python), shell=shell)
            with self.subTest(shell=shell):
                self.assertIn("started Python but it failed", self.reason(run(failing)))
                self.assertEqual(run(blocking).returncode, 2)

    def test_guard_keeps_the_block_exit_code(self):
        result = self.guard(self.python("blocking", 2), self.real)
        self.assertEqual(result.returncode, 2, result.stderr)
        self.assertTrue(all(line.startswith("blocking ") for line in self.ran()))

    @unittest.skipUnless(WINDOWS, "MSYS argument conversion (real Git Bash only)")
    def test_script_paths_survive_disabled_argument_conversion(self):
        # A fake that hands the script path to a native program, unconverted.
        native = self.dir("native")
        interpreter = Path(sys.executable).as_posix()
        self.write(native / "python3",
                   f"#!/bin/sh\nexec '{interpreter}' -I -c "
                   "'import os, sys; sys.exit(0 if os.path.isfile(sys.argv[1]) else 9)' \"$2\"\n")
        script = self.plugin() / "scripts/read-guard.sh"
        result = self.run_file(script, "--pre", path=self.path_of(native),
                               env={"MSYS_NO_PATHCONV": "1", "MSYS2_ARG_CONV_EXCL": "*"})
        self.assertEqual((result.returncode, result.stdout), (0, ""), result.stderr)

    def test_linked_hooks_directory_keeps_the_plugin_root(self):
        plugin = self.plugin()
        # Nothing next to the link target that the scripts could load instead.
        target = self.dir("detached") / "hooks"
        shutil.move(plugin / "hooks", target)
        self.symlink(plugin / "hooks", target)
        for name, (args, worker) in self.HOOKS.items():
            for shell in shells():
                with self.subTest(name=name, shell=shell):
                    result = self.run_file(plugin / "hooks" / name, *args, shell=shell,
                                           path=self.path_of(self.real))
                    self.assertEqual(result.returncode, 0, result.stderr)
                    ran = self.ran()
                    self.assertEqual(len(ran), 1, ran)
                    self.assertIn(f"/plugin/scripts/{worker}", ran[0])

    def test_outdated_hooks_export_the_plugin_root(self):
        plugin = self.plugin()
        exported = self.dir("exported")
        self.write(exported / "python3",
                   "#!/bin/sh\nprintf '%s\\n' \"${CLAUDE_PLUGIN_ROOT-unset}\" >> \"$MARC_LOG\"\n")
        for name in ("outdated-check.sh", "outdated-recheck.sh"):
            for shell in shells():
                with self.subTest(name=name, shell=shell):
                    result = self.run_file(plugin / "hooks" / name, shell=shell,
                                           path=self.path_of(exported))
                    self.assertEqual(result.returncode, 0, result.stderr)
                    ran = self.ran()
                    self.assertEqual(len(ran), 1, ran)
                    self.assertTrue(os.path.isdir(ran[0]), ran)
                    self.assertTrue(os.path.samefile(ran[0], plugin), ran)

    def test_guard_asks_without_its_helper(self):
        self.assertIn("could not start", self.reason(self.guard(self.real, helper=False)))
        self.assertEqual(self.ran(), [])

    def test_every_hook_script_passes_over_the_shortcut(self):
        plugin = self.plugin()
        for name, (args, worker) in self.HOOKS.items():
            for shell in shells():
                with self.subTest(name=name, shell=shell):
                    result = self.run_file(plugin / "hooks" / name, *args, shell=shell,
                                           path=self.path_of(self.alias, self.real))
                    self.assertEqual(result.returncode, 0, result.stderr)
                    ran = self.ran()
                    self.assertEqual(len(ran), 1, ran)
                    self.assertTrue(ran[0].startswith("real -I "), ran)
                    self.assertIn(worker, ran[0])

    def check_fallback(self, name, result):
        self.assertEqual(result.returncode, 0, (name, result.stderr))
        if name == "agy-hook.sh":
            message = json.loads(result.stdout)["injectSteps"][0]["systemMessage"]
            self.assertIn("requires a working python3", message["systemMessage"])
        elif name == "invariants-card.sh":
            self.assertIn("fallback card", result.stdout)
        else:
            self.assertEqual(result.stdout, "", name)

    def test_every_hook_script_keeps_its_fallback(self):
        failing = self.python("failing", 1)
        cases = (("no python", True, (self.alias,), []),
                 ("no helper", False, (self.real,), []),
                 ("python fails", True, (failing, self.real), ["failing"]))
        for label, helper, entries, expected in cases:
            plugin = self.plugin(helper)
            for name, (args, _worker) in self.HOOKS.items():
                with self.subTest(case=label, name=name):
                    self.check_fallback(name, self.run_file(
                        plugin / "hooks" / name, *args, path=self.path_of(*entries)))
                    self.assertEqual([line.split()[0] for line in self.ran()], expected)

    @unittest.skipIf(REPO is None, "no compiled harnesses next to this copy")
    def test_every_compiled_inline_command(self):
        """The generated hooks.json text itself, for each harness that has one."""
        bare = self.plugin(helper=False)
        failing = self.python("failing", 1)
        count = 0
        for harness in ("claude-code", "codex", "copilot"):
            plugin = REPO / "harnesses" / harness / "marc"
            catalog = json.loads((plugin / "hooks/hooks.json").read_text(encoding="utf-8"))
            for groups in catalog["hooks"].values():
                for group in groups:
                    for handler in group.get("hooks", [group]):
                        command = handler.get("command") or handler.get("bash", "")
                        if "scripts/hook_" not in command:
                            continue
                        count += 1
                        for root, entries, expected in (
                                (plugin, (self.alias, self.real), ["real"]),
                                (plugin, (self.alias,), []),
                                (plugin, (failing, self.real), ["failing"]),
                                (bare, (self.real,), [])):
                            with self.subTest(harness=harness, expected=expected, command=command[-90:]):
                                env = dict.fromkeys(
                                    ("CLAUDE_PLUGIN_ROOT", "PLUGIN_ROOT", "COPILOT_PLUGIN_ROOT",
                                     "COPILOT_PLUGIN_DATA"), str(root))
                                result = self.run_shell('eval "$MARC_COMMAND"', path=self.path_of(*entries),
                                                        env=dict(env, MARC_COMMAND=command))
                                self.assertEqual(result.returncode, 0, result.stderr)
                                self.assertEqual([x.split()[0] for x in self.ran()], expected)
                                if "team.toml" in command and expected != ["real"]:
                                    self.assertIn("requires a working python3", result.stdout)
        self.assertGreaterEqual(count, 5)


if __name__ == "__main__":
    unittest.main()
