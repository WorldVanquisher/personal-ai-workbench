"""Review of H1: a script that writes and runs ANOTHER script (a heredoc inside a heredoc, or inside a script already on disk)
is read with the same rules as a typed command at every level, not only the first."""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import guard  # noqa: E402

needs_git = unittest.skipUnless(shutil.which("git"), "git is not installed")


@unittest.skipUnless(shutil.which("git"), "git is not installed")  # setUp makes a repository
class NestedScripts(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        t = os.path.realpath(self.tmp.name)
        self.repo, self.work = os.path.join(t, "wt"), os.path.join(t, "work")
        os.makedirs(self.repo)
        os.makedirs(self.work)
        subprocess.run(["git", "init", "-q"], cwd=self.repo, check=True, capture_output=True)

    def hook(self, cmd):
        argv = [sys.executable, "-B", guard.__file__, "bash", "--root", self.repo, "--allow", ".", "--lane-dir", self.work,
                "--strict-destructive"]
        p = subprocess.run(argv, input=json.dumps({"tool_name": "Bash", "tool_input": {"command": cmd}, "cwd": self.repo}),
                           capture_output=True, text=True)
        return p.returncode, p.stderr

    def nested(self, inner):
        outer = "cat > %s/in.sh <<'I'\n%s\nI\nsh %s/in.sh" % (self.work, inner, self.work)
        return "cat > %s/out.sh <<'EOF'\n%s\nEOF\nsh %s/out.sh" % (self.work, outer, self.work)

    def test_nested_written_script_is_refused(self):
        for bad in ("pkill -f claude", "echo x > /nonexistent/etc/hosts", "tmux kill-server"):
            with self.subTest(bad):
                self.assertEqual(self.hook(self.nested(bad))[0], 2, bad)

    def test_nested_normal_script_stays_allowed(self):
        for ok in ("echo hi > out.txt", "python3 -m unittest discover -s tests", "kill 4242"):
            with self.subTest(ok):
                self.assertEqual(self.hook(self.nested(ok)), (0, ""), ok)

    @needs_git
    def test_existing_script_that_writes_and_runs_another_is_refused(self):
        for bad in ("pkill -f claude", "echo x > /nonexistent/etc/hosts"):
            with self.subTest(bad):
                with open(os.path.join(self.work, "ex.sh"), "w") as f:
                    f.write("cat > %s/in.sh <<'I'\n%s\nI\nsh %s/in.sh\n" % (self.work, bad, self.work))
                self.assertEqual(self.hook("bash %s/ex.sh" % self.work)[0], 2, bad)

    def test_the_refusal_names_the_line(self):  # docs/ROUND.md: "the refusal names the script and the line"
        code, err = self.hook("cat > %s/y.sh <<'EOF'\necho start\npkill -f claude\nEOF\nsh %s/y.sh" % (self.work, self.work))
        self.assertEqual(code, 2)
        self.assertIn("(`pkill -f claude`)", err)

    @needs_git
    def test_the_refusal_of_an_existing_script_names_the_line(self):
        with open(os.path.join(self.work, "ex.sh"), "w") as f:
            f.write("echo start\necho x > /nonexistent/etc/hosts\n")
        code, err = self.hook("bash %s/ex.sh" % self.work)
        self.assertEqual(code, 2)
        self.assertIn("(`echo x > /nonexistent/etc/hosts`)", err)


if __name__ == "__main__":
    unittest.main()
