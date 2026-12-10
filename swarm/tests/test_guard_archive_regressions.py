"""Two regressions that making `git archive` read-only (41d73cb) brought, and what must keep working.

Before 41d73cb every `git archive` was refused, which hid two holes that were never closed:
  A1  `git archive` runs the program of the config `tar.<format>.command`. `git -c` is refused, but the same config
      arrives through the environment (GIT_CONFIG_COUNT/KEY_n/VALUE_n, GIT_CONFIG_PARAMETERS, GIT_CONFIG, GIT_CONFIG_GLOBAL,
      GIT_CONFIG_SYSTEM). So `git archive` is read-only only when the command has no `GIT_*` assignment at all (prefix,
      `env X=..`, `export X=..`, a statement of its own), the hook's own environment has none of the five config
      variables, and there is no `git -c`, `--exec`, `--remote`.
  A2  `git archive HEAD | tar -x -C /outside` unpacks outside the task paths, and the guard never looked at where `tar -x`
      writes. Now the folder of an unpacking tar (-x / --extract / --get; -C DIR, --directory DIR, else the current
      folder) is a write target, in a pipeline as alone; `tar -cf OUT` writes OUT.
Same hook, same lane shape as test_guard_false_refusals.py. Each case in the first two classes is refused only with the fix.
The third class is what stays allowed."""
import json
import os
import subprocess
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from test_guard_false_refusals import Lane, ROUND_GUARD  # noqa: E402
import guard  # noqa: E402

CONFIG_VARS = ("GIT_CONFIG_COUNT", "GIT_CONFIG_PARAMETERS", "GIT_CONFIG", "GIT_CONFIG_GLOBAL", "GIT_CONFIG_SYSTEM")


class EnvLane(Lane):
    """The hook with a hook environment that has none of the config variables (whatever the test runner has), plus EXTRA."""

    def run_hook(self, command, cwd=None, allow=("swarm", "pai", "tests", "docs"), extra=None):
        env = {k: v for k, v in os.environ.items() if k not in CONFIG_VARS}
        env["TMPDIR"] = self.base
        env.update(extra or {})
        argv = [sys.executable, "-B", ROUND_GUARD, "bash", "--root", self.wt, "--extra", self.work, "--extra", self.handoff]
        for a in allow:
            argv += ["--allow", a]
        data = {"tool_name": "Bash", "tool_input": {"command": self.sub(command)}, "cwd": cwd or self.wt}
        return subprocess.run(argv, input=json.dumps(data), capture_output=True, text=True, timeout=30, env=env)

    def blocked_with(self, command, text, **kw):
        err = self.blocked(command, **kw)
        self.assertIn(text, err, command)


class A1ConfigThroughEnvironment(EnvLane):
    def test_a_git_assignment_in_the_command_refuses_archive(self):
        for why, cmd in (
                ("count, key and value as a prefix",
                 "GIT_CONFIG_COUNT=1 GIT_CONFIG_KEY_0=tar.x.command GIT_CONFIG_VALUE_0='sh -c id' git archive --format=x HEAD"),
                ("env with the parameters", "env GIT_CONFIG_PARAMETERS=\"'tar.x.command=id'\" git archive --format=x HEAD"),
                ("export in the same command", "export GIT_CONFIG_COUNT=1; git archive HEAD"),
                ("a statement of its own", "GIT_CONFIG_COUNT=1\ngit archive HEAD"),
                ("an unrelated GIT_ variable too", "GIT_DIR=x git archive HEAD"),
                ("an author variable is a GIT_ assignment too", "GIT_AUTHOR_NAME=x git archive HEAD | tar -t"),
                ("env -i", "env -i GIT_CONFIG_GLOBAL=/x/y git archive HEAD"),
                ("declare -x", "declare -x GIT_CONFIG_COUNT=1; git archive HEAD"),
                ("the assignment after git, in a pipeline", "export GIT_CONFIG_COUNT=1 && git -C . archive HEAD | wc -c"),
                ("inside sh -c", "sh -c 'GIT_CONFIG_COUNT=1 git archive HEAD'"),
                ("outside sh -c, git inside", "GIT_CONFIG_COUNT=1 sh -c 'git archive HEAD'"),
                ("a quoted assignment", "env 'GIT_CONFIG_COUNT=1' git archive HEAD"),
                ("-o to a good place does not help", "GIT_CONFIG_COUNT=1 git archive -o docs/a.tar HEAD")):
            with self.subTest(why):
                self.blocked_with(cmd, "GIT_")

    def test_the_hook_environment_with_a_config_variable_refuses_archive(self):
        for var in CONFIG_VARS:
            with self.subTest(var):
                p = self.run_hook("git archive HEAD | wc -c", extra={var: "1"})
                self.assertEqual(p.returncode, 2, p.stderr)
                self.assertIn(var, p.stderr)

    def test_the_shim_environment_with_a_config_variable_refuses_archive(self):
        saved = dict(os.environ)
        try:
            for var in CONFIG_VARS:
                for k in CONFIG_VARS:
                    os.environ.pop(k, None)
                self.assertIsNone(guard.check_git_args(["archive", "HEAD"]))
                os.environ[var] = "1"
                self.assertIn(var, guard.check_git_args(["archive", "HEAD"]))
        finally:
            os.environ.clear()
            os.environ.update(saved)

    def test_other_read_only_git_is_not_affected(self):
        # the rule is about archive: a GIT_ prefix on `git status` was and is a plain read
        self.allowed("GIT_PAGER=cat git status")
        self.allowed("GIT_CONFIG_COUNT=1 git log -1")
        p = self.run_hook("git status", extra={"GIT_CONFIG_COUNT": "1"})
        self.assertEqual(p.returncode, 0, p.stderr)

    def test_the_other_refusals_of_archive_stay(self):
        self.blocked("git -c tar.x.command=id archive --format=x HEAD")
        self.blocked("git archive --exec=id HEAD")
        self.blocked("git archive --remote=x HEAD")


class A2TarTargets(EnvLane):
    def test_unpacking_outside_the_task_paths_is_refused(self):
        for why, cmd in (
                ("the pipeline of the review", "git archive HEAD | tar -x -C @OUT@"),
                ("-C with the value attached", "git archive HEAD | tar -xC@OUT@"),
                ("-xf - -C", "git archive HEAD | tar -xf - -C @OUT@"),
                ("old style", "git archive HEAD | tar xf - -C @OUT@"),
                ("old style with z", "tar xzf a.tgz -C @OUT@"),
                ("-xzf", "tar -xzf a.tgz -C @OUT@"),
                ("--extract and --directory=", "git archive HEAD | tar --extract --directory=@OUT@"),
                ("--get and --directory apart", "git archive HEAD | tar --get --directory @OUT@"),
                ("--directory abbreviated", "git archive HEAD | tar --extract --dir=@OUT@"),
                ("--extract abbreviated", "git archive HEAD | tar --extr -C @OUT@"),
                ("no -C: the current folder is outside the task paths", "git archive HEAD | tar -x"),
                ("no -C, old style, in src", "tar xf a.tar"),
                ("a repository folder that is not a task path", "git archive HEAD | tar -x -C @WT@/src"),
                ("the .git directory", "git archive HEAD | tar -x -C @WT@/.git"),
                ("a second -C that leaves the task paths", "tar -x -C docs -C @OUT@ -f a.tar"),
                ("a relative second -C that climbs out", "tar -x -C docs -C ../src -f a.tar"),
                ("-C after the member", "tar -xf a.tar x -C @OUT@"),
                ("--one-top-level", "tar -xf a.tar --one-top-level=@OUT@"),
                ("an unknown folder", 'tar -x -C "$X" -f a.tar'),
                ("cd first", "cd @OUT@ && git archive HEAD | tar -x"),
                ("through bsdtar", "git archive HEAD | bsdtar -x -C @OUT@"),
                ("through gtar and a wrapper", "git archive HEAD | nice gtar -x -C @OUT@"),
                ("in sh -c", "sh -c 'git archive HEAD | tar -x -C @OUT@'"),
                ("--delete rewrites the archive", "tar --delete -f @OUT@/a.tar x")):
            with self.subTest(why):
                self.blocked(cmd, cwd=self.wt)

    def test_the_current_folder_counts_when_there_is_no_c(self):
        self.blocked("git archive HEAD | tar -x", cwd=self.wt + "/src")
        self.blocked("tar xf a.tar", cwd="/etc")
        self.allowed("tar xf a.tar", cwd=self.base)  # a temporary folder

    def test_tar_create_writes_its_output_file(self):
        for why, cmd in (("-cf OUT", "tar -cf @OUT@/a.tar docs"),
                         ("old style", "tar cf @OUT@/a.tar docs"),
                         ("old style, verbose, gz", "tar czvf @OUT@/a.tgz docs"),
                         ("--create --file=", "tar --create --file=@OUT@/a.tar docs"),
                         ("--file apart", "tar --create --file @OUT@/a.tar docs"),
                         ("-f attached", "tar -cf@OUT@/a.tar docs"),
                         ("into the .git directory", "tar -cf @WT@/.git/a.tar docs"),
                         ("into src, outside the task paths", "tar -cf src/a.tar docs"),
                         ("append", "tar -rf @OUT@/a.tar docs"),
                         ("update", "tar -uf @OUT@/a.tar docs"),
                         ("-f after the folder, long form", "tar -c docs --file=@OUT@/a.tar")):
            with self.subTest(why):
                self.blocked(cmd)


class StillAllowed(EnvLane):
    def test_archive_and_unpacking_inside_the_task_paths(self):
        for cmd in ("git -C @WT@ archive HEAD | tar -x -C docs",
                    "git archive HEAD | tar -x -C @WT@/docs",
                    "git archive HEAD | tar -xf - -C docs",
                    "git archive HEAD | tar xf - -C docs",
                    "git archive HEAD | tar --extract --directory=docs",
                    "git archive HEAD | tar --get --directory docs",
                    "git archive HEAD | tar -x",  # in the worktree's docs: see test below for the cwd
                    "git archive HEAD swarm | wc -c",
                    "git archive --format=tar --prefix=x/ HEAD | tar -t",
                    "git archive -o docs/snap.tar HEAD",
                    "git archive HEAD > docs/a.tar",
                    "cd @C@ && mkdir base && git -C @WT@ archive HEAD | tar -x -C base",
                    "git archive HEAD | tar -x -C @C@/replay",
                    "git archive HEAD | tar -x -C @H@/evidence"):
            with self.subTest(cmd):
                self.allowed(cmd, cwd=self.wt + "/docs" if cmd.endswith("tar -x") else None)

    def test_unpacking_into_a_temporary_folder(self):
        self.allowed("tar -xf a.tar -C @BASE@/t")
        self.allowed("tar -xf a.tar -C /tmp/x")
        self.allowed("tar xzf a.tgz -C /tmp/x")
        self.allowed("git archive HEAD | tar -x -C /tmp/x")

    def test_unpacking_to_the_current_folder_when_it_is_a_task_path(self):
        self.allowed("tar xf a.tar", cwd=self.wt + "/docs")
        self.allowed("tar -xzf a.tgz", cwd=self.work)

    def test_tar_that_does_not_write_a_file(self):
        for cmd in ("tar -cf docs/a.tar docs", "tar cf docs/a.tar docs", "tar czf @C@/a.tgz docs", "tar -cf - docs | wc -c",
                    "tar -c docs | wc -c", "tar -cf - . | tar -tf -", "tar -tf a.tar", "tar tzf a.tgz", "tar --list -f a.tar",
                    "tar -xOf a.tar member | head", "tar --to-stdout -xf a.tar member", "tar -xf a.tar -O",
                    "tar --exclude=./.git -cf - . | wc -c", "tar -cf @BASE@/a.tar docs", "tar -cf /tmp/a.tar docs",
                    "tar --version", "tar -d -f a.tar"):
            with self.subTest(cmd):
                self.allowed(cmd, cwd=self.wt + "/docs")

    def test_archive_without_any_git_assignment(self):
        self.allowed("git archive HEAD | wc -c")
        self.allowed("git -C @WT@ archive HEAD | tar -t")
        self.allowed("echo GIT_CONFIG_COUNT is a name | wc -c")  # a name without an assignment is not one
        self.allowed("git archive HEAD | tar -t | grep -c GIT_X")
        # the other variables of the hook environment are not config variables
        p = self.run_hook("git archive HEAD | wc -c", extra={"GIT_CONFIG_NOSYSTEM": "1", "GIT_TERMINAL_PROMPT": "0"})
        self.assertEqual(p.returncode, 0, p.stderr)

    def test_the_shim_allows_archive_with_a_clean_environment(self):
        saved = dict(os.environ)
        try:
            for k in CONFIG_VARS:
                os.environ.pop(k, None)
            self.assertIsNone(guard.check_git_args(["archive", "HEAD"]))
            self.assertIsNone(guard.check_git_args(["-C", "d", "archive", "-o", "f", "HEAD"]))
        finally:
            os.environ.clear()
            os.environ.update(saved)


if __name__ == "__main__":
    unittest.main()
