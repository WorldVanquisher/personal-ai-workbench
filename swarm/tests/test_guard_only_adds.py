"""PAIR44: this guard only adds refusals to 1.1.1's.

hook_main runs the checks of 1.1.1 first exactly as 1.1.1 ran them (guard._as_in_1_1_1: the readings added since PAIR40
are off), and only when they allow runs them again with those readings on. So what 1.1.1 refused is refused, with 1.1.1's
reason, and nothing it refused is let through: not a comment in a simple typed command (PAIR40 cut it; taken out again)
and not the list forms of git tag/branch/stash/remote (PAIR40 and PAIR42 allowed them; taken out again), neither in the
hook nor in the git shim of `pai run`.

The 1.1.1 guard is `git show 446fd95:swarm/guard.py`, loaded from a scratch copy."""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, ".."))
import guard  # noqa: E402

REPO = os.path.dirname(os.path.dirname(HERE))
BASE_V111 = "446fd95"

GIT_LISTS = ("tag", "tag -l", "tag --list --sort=-v:refname", "tag --contains 46f7526", "tag -n3", "branch", "branch -a",
             "branch -vv", "branch --show-current", "branch --list w*", "stash list", "stash show -p", "remote", "remote -v",
             "remote get-url origin")
HOOK_LISTS = ("git tag | tail -3", "git tag | head", "git stash list >/dev/null; git diff --stat | tail -1",
              "git branch -a | head", "git remote -v; git log --oneline | head -3", "git tag --contains 46f7526 | head",
              "git tag -l | sort -V | tail -3", "(git tag)", "ls && git branch -a")
COMMENTS = ("ls # done; pkill the thing", "echo x # a && git add -A", "echo ok # tidy; rm -rf /nonexistent/x",
            "# first build; kill the old server\nls", "# Step 1: git add stuff; then commit\nls",
            "echo hi # git push origin main", "echo ok # > /etc/hosts", "# echo x > /etc/hosts\necho ok")


def _hook(guard_file, cmd, root, *extra):
    p = subprocess.run([sys.executable, "-B", guard_file, "bash", "--root", root, *extra],
                       input=json.dumps({"tool_name": "Bash", "tool_input": {"command": cmd}, "cwd": root}),
                       capture_output=True, text=True, timeout=60)
    return p.returncode, p.stderr.strip()


class ListsAndComments(unittest.TestCase):
    def test_the_list_forms_of_git_are_refused_as_in_1_1_1(self):
        for a in GIT_LISTS:
            with self.subTest(a):
                self.assertIsNotNone(guard.check_git_args(a.split()))
        self.assertIsNone(guard.check_git_args(["log", "--oneline"]))  # read-only git is still fine

    def test_in_the_hook(self):
        with tempfile.TemporaryDirectory() as t:
            t = os.path.realpath(t)
            for cmd in HOOK_LISTS + ("git -C %s branch -a | head" % t,):
                with self.subTest(cmd):
                    self.assertEqual(_hook(guard.__file__, cmd, t)[0], 2)
            self.assertEqual(_hook(guard.__file__, "git log --oneline | head -3", t)[0], 0)

    def test_a_typed_comment_is_read_as_in_1_1_1(self):
        with tempfile.TemporaryDirectory() as t:
            t = os.path.realpath(t)
            for cmd in COMMENTS:
                with self.subTest(cmd):
                    self.assertEqual(_hook(guard.__file__, cmd, t, "--strict-destructive")[0], 2)

    @unittest.skipUnless(shutil.which("true"), "no true")
    def test_the_shim_refuses_the_list_forms(self):
        """The shim (pai run's git) refuses them too, with or without a GIT_* variable (PAIR42 review: with
        `GIT_EXTERNAL_DIFF=prog`, `git stash show -p` runs prog); PAI_REAL_GIT=true stands in for git."""
        true = shutil.which("true")
        base = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
        for args, extra, rc in ((["stash", "show", "-p"], {}, 2), (["stash", "show", "-p"], {"GIT_EXTERNAL_DIFF": "/opt/x"}, 2),
                                (["tag", "-l"], {}, 2), (["branch", "-a"], {"GIT_DIR": "/opt/x"}, 2), (["log"], {}, 0)):
            with self.subTest(args=args, extra=extra):
                p = subprocess.run([sys.executable, "-B", guard.__file__, "shim", "git", *args],
                                   env=dict(base, PAI_REAL_GIT=true, **extra), capture_output=True, text=True)
                self.assertEqual(p.returncode, rc, p.stderr)


@unittest.skipUnless(shutil.which("git"), "git is not installed")
class FilesReadWithoutHistory(unittest.TestCase):
    """FirstAsIn111 needs commit 446fd95 and skips without it (a `git archive` copy, the release bundle). This one does
    not: the thirteenth script, the one 1.1.1 reads, must still be refused when twelve scripts found only since PAIR40
    (after `timeout 1`) come first. It turns red when the 1.1.1 pass (_as_in_1_1_1) no longer turns those readings off."""

    def test_more_scripts_found_do_not_use_up_the_files_read(self):
        with tempfile.TemporaryDirectory() as t:
            t = os.path.realpath(t)
            subprocess.run(["git", "init", "-q", t], check=True)
            names = ["s%d.sh" % k for k in range(guard.SCRIPT_FILES_MAX)]
            for n in names:
                with open(os.path.join(t, n), "w") as f:
                    f.write("echo ok\n")
            with open(os.path.join(t, "evil.sh"), "w") as f:
                f.write("pkill -f pai-test-nothing\n")
            cmd = "; ".join("timeout 1 bash %s" % n for n in names) + "; bash evil.sh"
            rc, err = _hook(guard.__file__, cmd, t, "--strict-destructive")
            self.assertEqual(rc, 2, err)
            self.assertIn("evil.sh", err)


@unittest.skipUnless(shutil.which("git") and shutil.which("bash"), "git or bash is not installed")
class FirstAsIn111(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp()
        cls.v111 = os.path.join(cls.tmp, "guard_v111.py")
        p = subprocess.run(["git", "-C", REPO, "show", BASE_V111 + ":swarm/guard.py"], capture_output=True, text=True)
        if p.returncode:
            shutil.rmtree(cls.tmp)
            raise unittest.SkipTest("no 1.1.1 commit in this repository")
        with open(cls.v111, "w", encoding="utf-8") as f:
            f.write(p.stdout)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp)

    def test_the_added_readings_are_off_inside_as_in_1_1_1(self):
        self.assertFalse(guard._EXACT_V111[0])
        with guard._as_in_1_1_1():
            self.assertTrue(guard._EXACT_V111[0])
            self.assertEqual(guard._runs_of_scripts("timeout 5 bash f; time -p sh g; { bash h; }"), [])
        self.assertFalse(guard._EXACT_V111[0])
        self.assertEqual(guard._runs_of_scripts("timeout 5 bash f; time -p sh g; { bash h; }"),
                         [("f", True), ("g", True), ("h", True)])

    def test_what_1_1_1_refuses_is_refused_with_its_reason(self):
        with tempfile.TemporaryDirectory() as t:
            t = os.path.realpath(t)
            for cmd in COMMENTS + HOOK_LISTS + ("git push origin main", "echo x > /etc/hosts", "rm -rf /nonexistent/x",
                                                "pkill -f claude"):
                with self.subTest(cmd):
                    old = _hook(self.v111, cmd, t, "--strict-destructive")
                    self.assertEqual(old[0], 2, old)
                    self.assertEqual(_hook(guard.__file__, cmd, t, "--strict-destructive"), old)

    def test_more_scripts_found_do_not_use_up_the_files_read(self):
        """1.1.1 reads up to SCRIPT_FILES_MAX scripts on disk per command. The scripts found only since PAIR40 (after
        `timeout 1`) must not use them up before the one 1.1.1 reads: here the thirteenth, `bash evil.sh`, pkills."""
        with tempfile.TemporaryDirectory() as t:
            t = os.path.realpath(t)
            subprocess.run(["git", "init", "-q", t], check=True)
            names = ["s%d.sh" % k for k in range(guard.SCRIPT_FILES_MAX)]
            for n in names:
                with open(os.path.join(t, n), "w") as f:
                    f.write("echo ok\n")
            with open(os.path.join(t, "evil.sh"), "w") as f:
                f.write("pkill -f pai-test-nothing\n")
            cmd = "; ".join("timeout 1 bash %s" % n for n in names) + "; bash evil.sh"
            old = _hook(self.v111, cmd, t, "--strict-destructive")
            self.assertEqual(old[0], 2, old)
            self.assertEqual(_hook(guard.__file__, cmd, t, "--strict-destructive"), old)


if __name__ == "__main__":
    unittest.main()
