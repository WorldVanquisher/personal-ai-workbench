"""NIGHT-20261130 cold-start fixes of `pai init`: PFX-013 (routing and --project), PFX-014 (the owner's vault gets its
Agent Inbox), PFX-005 (the project's test entry point). Disposable folders only; no agent, no network, no JEV."""
import contextlib
import io
import os
import shutil
import subprocess
import sys
import tomllib
import unittest
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_init_flow as base  # noqa: E402
from pai import initcfg, launch  # noqa: E402

ROOT = base.ROOT


needs_git = unittest.skipUnless(shutil.which("git"), "git is not installed")  # as swarm/tests/test_round_new.py


class Routing(unittest.TestCase):
    """PFX-013: the one-step flags reach the one-step init; --project is refused with the right command."""

    def test_one_step_flags_go_to_pai_not_the_workbench(self):
        for argv in (["init", "--yes"], ["init", "--yes", "--name", "x"], ["init", "--new"], ["init", "--clone", "u"],
                     ["init", "--clone=u"], ["init", "--where"], ["init", "--api"], ["init", "--edit"],
                     ["init", "--remote-url", "u"], ["init", "--no-manual"], ["init", "--jev", "none"],
                     ["init", "--jev=file"]):
            self.assertIsNone(launch.workbench_command(argv), argv)

    def test_the_plain_forms_are_the_one_step_init(self):  # D-INIT-1 = A (docs/INIT.md section 7)
        for argv in (["init"], ["init", "--default-agent", "claude"], ["init", "--name", "x"],
                     ["init", "--check", "test=true"], ["init", "--repo", "/r"], ["init", "--help"]):
            self.assertIsNone(launch.workbench_command(argv), argv)

    def test_the_workbench_forms_stay_with_the_workbench(self):
        for argv in (["init", "--update", "--check", "test=true"], ["init", "--no-input", "--jev", "skip"],
                     ["init", "--no-input", "--default-agent", "claude"], ["init", "--tasks", "/t"],
                     ["init", "--tasks=/t"], ["init", "--worktree-root", "/w", "--jev", "skip"], ["init", "--workers", "2"],
                     ["init", "--remote", "up"], ["init", "--jev", "ask"], ["init", "--jev=skip"]):
            self.assertEqual(launch.workbench_command(argv), "init", argv)


class NoGit(base.Sandbox):
    """Without git on PATH the one-step init says so and writes nothing (it is not a traceback or a bare ENOENT)."""

    def test_init_names_the_missing_program_and_writes_nothing(self):
        empty = os.path.join(self.t, "no-programs")
        os.makedirs(empty)
        folder = self.folder("repo")
        before = base.snapshot(self.t)
        env = {k: v for k, v in os.environ.items() if k != "PAI_SWARM_GIT"}
        env.update(PATH=empty, PYTHONPATH=str(ROOT))
        p = subprocess.run([sys.executable, "-B", str(ROOT / "bin" / "pai.py"), "init", "--yes"], cwd=folder, env=env,
                           capture_output=True, text=True, timeout=120, stdin=subprocess.DEVNULL)
        self.assertEqual(p.returncode, 2, p.stdout + p.stderr)
        self.assertIn("git is not installed", p.stdout + p.stderr)
        self.assertNotIn("Traceback", p.stderr)
        self.assertNotIn("[Errno", p.stdout + p.stderr)
        self.assertEqual(base.snapshot(self.t), before)


@needs_git
class ProjectFlag(base.Sandbox):
    def run_pai(self, *args, module=False):
        cmd = [sys.executable, "-B"] + (["-m", "pai"] if module else [str(ROOT / "bin" / "pai.py")]) + list(args)
        env = dict(os.environ, PYTHONPATH=str(ROOT))
        return subprocess.run(cmd, cwd=self.dir_, env=env, capture_output=True, text=True, timeout=120,
                              stdin=subprocess.DEVNULL)

    def test_project_flag_is_refused_with_the_command_to_type_and_writes_nothing(self):
        self.dir_ = initcfg.create_repo(self.folder("repo"))
        before = base.snapshot(self.t)
        for module in (False, True):
            for argv in (("init", "--project", "flh"), ("init", "--project=flh", "--default-agent", "none")):
                p = self.run_pai(*argv, module=module)
                self.assertEqual(p.returncode, 2, p.stdout + p.stderr)
                self.assertIn("pai init --yes --name flh", p.stderr)
        self.assertEqual(base.snapshot(self.t), before)

    def test_the_command_it_names_runs_the_one_step_flow(self):
        self.dir_ = self.folder("repo")
        p = self.run_pai("init", "--yes", "--name", "flh")
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertTrue(os.path.isfile(os.path.join(self.dir_, "CLAUDE.local.md")))
        self.assertTrue(os.path.isfile(os.path.join(self.pai_home, "workbench", "projects", "flh.toml")))


@needs_git
class WorkbenchOptionsAreNotDropped(ProjectFlag):
    def test_one_step_with_a_workbench_option_is_refused(self):
        self.dir_ = initcfg.create_repo(self.folder("repo2"))
        before = base.snapshot(self.t)
        p = self.run_pai("init", "--yes", "--tasks", "/nowhere/tasks", "--workers", "3")
        self.assertEqual(p.returncode, 2, p.stdout + p.stderr)
        self.assertIn("--tasks, --workers", p.stderr)
        self.assertIn("pai init --update", p.stderr)
        self.assertEqual(base.snapshot(self.t), before)


@needs_git
@unittest.skipIf(os.name == "nt", "the workbench (pai status) runs in WSL, not on native Windows")
class LauncherFindsTheConfiguration(base.Sandbox):
    """F19: a workbench command started by `pai` sees the files this repository's git config names."""

    def test_workbench_commands_get_the_variables_core_commands_do_not(self):
        repo = initcfg.create_repo(self.folder("repo"))
        subprocess.run(["git", "-C", repo, "config", "--local", "pai.workbenchhome", "/somewhere/wb"], check=True)
        probe = ("import os, sys, types; sys.path.insert(0, %r); from pai import launch; m = types.ModuleType('workbench'); "
                 "m.main = lambda a: print(os.environ.get('PAI_WORKBENCH_HOME')) or 0; sys.modules['workbench'] = m; "
                 "launch.main(['status'])" % str(ROOT))
        env = {k: v for k, v in os.environ.items() if not k.startswith("PAI_")}
        p = subprocess.run([sys.executable, "-B", "-c", probe], cwd=repo, env=env, capture_output=True, text=True, timeout=60)
        self.assertEqual(p.stdout.strip(), "/somewhere/wb", p.stderr)
        p = subprocess.run([sys.executable, "-B", "-c", probe], cwd=repo, env=dict(env, PAI_WORKBENCH_HOME="/mine"),
                           capture_output=True, text=True, timeout=60)
        self.assertEqual(p.stdout.strip(), "/mine", "a variable already set wins")


@needs_git
class OwnerVaultInbox(base.Sandbox):
    """PFX-014: a vault without Agent Inbox/ gets it, listed in the preview (F23)."""

    def test_created_and_listed(self):
        vault = os.path.join(self.t, "Vault")
        os.makedirs(os.path.join(vault, "Notes"))
        d = self.folder()
        code, out = self.init(d, vault=vault)
        self.assertEqual(code, 0, out)
        self.assertRegex(out, r"new +Agent Inbox/")
        self.assertTrue(os.path.isdir(os.path.join(vault, "Agent Inbox")))
        self.assertEqual(sorted(os.listdir(vault)), ["Agent Inbox", "Notes", "PAI"])
        self.assertEqual(os.listdir(os.path.join(vault, "Agent Inbox")), [])

    def test_interactive_the_vault_question_names_it_and_declining_writes_nothing(self):
        vault = os.path.join(self.t, "Vault")
        os.makedirs(vault)
        d = self.folder()
        os.chdir(d)
        out, err = io.StringIO(), io.StringIO()

        def inp():
            return "n" if "into your vault" in err.getvalue().splitlines()[-1] else ""
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = initcfg.run(base.init_args(vault=vault, yes=False), inp=inp,
                               out=lambda s="", end="\n": out.write(s + end))
        self.assertEqual(code, 1, out.getvalue())
        self.assertIn("Agent Inbox", err.getvalue().split("into your vault")[1])
        self.assertEqual(os.listdir(vault), [])
        self.assertEqual(os.listdir(d), [])

    def test_a_file_named_agent_inbox_refuses_before_any_write(self):
        vault = os.path.join(self.t, "Vault")
        os.makedirs(vault)
        Path(vault, "Agent Inbox").write_text("a note\n")
        d = self.folder()
        with self.assertRaises(initcfg.InitStop) as cm:
            self.init(d, vault=vault)
        self.assertIn("not a folder", str(cm.exception))
        self.assertEqual(os.listdir(d), [])


class Detect(base.Sandbox):
    """PFX-005: the test entry point is read from the repository."""

    def repo(self, files):
        d = self.folder("r%d" % len(os.listdir(self.work)))
        for name, text in files.items():
            p = Path(d, name)
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(text, encoding="utf-8")
        return d

    def first(self, files):
        found = initcfg.detect_tests(self.repo(files))
        return found[0][0] if found else None

    def test_entry_points(self):
        self.assertEqual(self.first({"Makefile": "test:\n\ttrue\nverify: test\n\ttrue\n"}), "make verify")
        self.assertEqual(self.first({"Makefile": "test:\n\ttrue\n"}), "make test")
        self.assertIsNone(self.first({"Makefile": "verify := 1\nbuild:\n\ttrue\n"}))
        self.assertEqual(self.first({"package.json": '{"scripts": {"test": "vitest run"}}'}), "npm test")
        self.assertIsNone(self.first({"package.json": '{"scripts": {"test": "echo \\"Error: no test specified\\" && exit 1"}}'}))
        self.assertIsNone(self.first({"package.json": "not json"}))
        self.assertEqual(self.first({"go.mod": "module x\n"}), "go test ./...")
        self.assertEqual(self.first({"pyproject.toml": "[tool.pytest.ini_options]\n"}), "python3 -B -m pytest")
        self.assertEqual(self.first({"tests/test_a.py": ""}), "python3 -B -m unittest discover -s tests")
        self.assertEqual(self.first({"tools/verify.py": "", "tests/test_a.py": ""}), "python3 -B tools/verify.py")
        self.assertEqual(self.first({"Makefile": "verify:\n\ttrue\n", "go.mod": "module x\n"}), "make verify")
        self.assertIsNone(self.first({"README.md": "x"}))

    def committed(self, files):
        d = initcfg.create_repo(self.repo(files))
        base.git(d, "add", ".")
        base.git(d, "commit", "-qm", "seed")
        return d

    def checks(self, name):
        data = tomllib.loads(Path(self.pai_home, "workbench", "projects", name + ".toml").read_text())
        return (data.get("review") or {}).get("checks")

    @needs_git
    def test_yes_writes_it_and_lists_it(self):
        d = self.committed({"Makefile": "verify:\n\ttrue\n"})
        code, out = self.init(d, name="demo")
        self.assertEqual(code, 0, out)
        self.assertEqual(self.checks("demo"), {"test": ["make", "verify"]})
        self.assertIn("review.checks.test = make verify (found: Makefile target verify)", out)
        self.assertIn("`make verify`", Path(d, "AGENTS.md").read_text())

    @needs_git
    def test_an_explicit_check_wins(self):
        d = self.committed({"Makefile": "verify:\n\ttrue\n"})
        self.assertEqual(self.init(d, name="demo", check=["test=true"])[0], 0)
        self.assertEqual(self.checks("demo"), {"test": ["true"]})

    @needs_git
    def test_nothing_found_says_so(self):
        d = self.committed({"README.md": "x"})
        code, out = self.init(d, name="demo")
        self.assertEqual(code, 0, out)
        self.assertIn("review.checks.test: no test entry point found", out)
        self.assertFalse(self.checks("demo"))

    @needs_git
    def test_an_existing_workbench_file_is_not_changed_but_the_command_is_suggested(self):
        d = self.committed({"README.md": "x"})
        self.assertEqual(self.init(d, name="demo")[0], 0)
        Path(d, "Makefile").write_text("verify:\n\ttrue\n")
        code, out = self.init(d, name="demo")
        self.assertEqual(code, 0, out)
        self.assertFalse(self.checks("demo"))
        self.assertIn("pai init --update --check 'test=make verify'", out)


if __name__ == "__main__":
    unittest.main()


@needs_git
class VaultMustBeAFolder(base.Sandbox):
    """PN-002: a vault path that is missing or is a file stops init before any write, saying which of the two it is."""

    def test_a_missing_vault_is_named_and_nothing_is_written(self):
        d = self.folder()
        with self.assertRaises(initcfg.InitStop) as cm:
            self.init(d, vault=os.path.join(self.t, "NoSuchVault"))
        self.assertIn("does not exist", str(cm.exception))
        self.assertEqual(os.listdir(d), [])

    def test_a_file_is_not_called_missing(self):
        f = os.path.join(self.t, "notafolder")
        Path(f).write_text("x\n")
        d = self.folder()
        with self.assertRaises(initcfg.InitStop) as cm:
            self.init(d, vault=f)
        self.assertIn("is a file, not a folder", str(cm.exception))
        self.assertEqual(os.listdir(d), [])
