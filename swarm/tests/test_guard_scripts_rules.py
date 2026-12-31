"""H1 (B4 of the PAIR29 hunt): a script the worker writes (and runs in the same command) or one already on disk is read with the
SAME rules as a typed command: the git rules, where it writes, and (--strict-destructive) what it deletes and kills.
Normal scripts (tests, writes inside the worktree or the lane folders, `kill` of a pid the typed rules allow) stay allowed."""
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

BAD = ("echo hi > /nonexistent/etc/hosts", "sed -i s/a/b/ /nonexistent/etc/hosts", "rm -rf /nonexistent/data/x",
       "pkill -f claude", "tmux kill-server", "cp a /nonexistent/out/a")
GOOD = ("echo hi > out.txt", "python3 -m unittest discover -s tests", "mkdir -p build && echo x > build/log.txt",
        "ls -la && cat README.md", "echo done > /tmp/h1-ok.txt", "for f in a b; do echo $f >> notes.txt; done",
        "tests/run.sh --quick 2>&1 | tail -5", "cd . && echo x > r.txt")


@unittest.skipUnless(shutil.which("git"), "git is not installed")  # setUp makes a repository
class ScriptRules(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        t = os.path.realpath(self.tmp.name)
        self.repo, self.work = os.path.join(t, "wt"), os.path.join(t, "work")
        os.makedirs(self.repo)
        os.makedirs(self.work)
        subprocess.run(["git", "init", "-q"], cwd=self.repo, check=True, capture_output=True)

    def hook(self, cmd, strict=True):
        argv = [sys.executable, "-B", guard.__file__, "bash", "--root", self.repo, "--allow", ".", "--lane-dir", self.work]
        if strict:
            argv.append("--strict-destructive")
        p = subprocess.run(argv, input=json.dumps({"tool_name": "Bash", "tool_input": {"command": cmd}, "cwd": self.repo}),
                           capture_output=True, text=True)
        return p.returncode, p.stderr

    def written(self, body):
        return "cat > %s/y.sh <<'EOF'\n%s\nEOF\nsh %s/y.sh" % (self.work, body, self.work)

    def test_typed_commands_are_refused_the_premise(self):
        for b in BAD:
            with self.subTest(b):
                self.assertEqual(self.hook(b)[0], 2)

    def test_written_script_is_refused_like_the_typed_command(self):
        for b in BAD:
            with self.subTest(b):
                code, err = self.hook(self.written(b))
                self.assertEqual(code, 2, b)
                self.assertIn("y.sh", err)

    @needs_git
    def test_existing_script_is_refused_like_the_typed_command(self):
        for b in BAD:
            with self.subTest(b):
                with open(os.path.join(self.work, "ex.sh"), "w") as f:
                    f.write("echo start\n%s\n" % b)
                code, err = self.hook("bash %s/ex.sh" % self.work)
                self.assertEqual(code, 2, b)
                self.assertIn("ex.sh", err)

    def test_normal_written_scripts_stay_allowed(self):
        for b in GOOD:
            with self.subTest(b):
                self.assertEqual(self.hook(self.written(b)), (0, ""), b)
                self.assertEqual(self.hook(b)[0], 0, "typed: " + b)

    @needs_git
    def test_normal_existing_scripts_stay_allowed(self):
        for b in GOOD:
            with self.subTest(b):
                with open(os.path.join(self.work, "ex.sh"), "w") as f:
                    f.write("#!/bin/sh\n# note\n%s\n" % b)
                self.assertEqual(self.hook("bash %s/ex.sh" % self.work)[0], 0, b)

    def test_destructive_rules_apply_only_with_the_strict_flag(self):
        self.assertEqual(self.hook(self.written("pkill -f claude"), strict=False)[0], 0)
        self.assertEqual(self.hook(self.written("echo hi > /nonexistent/etc/hosts"), strict=False)[0], 2)

    def test_kill_of_a_literal_pid_and_rm_inside_the_lane_stay_allowed_as_typed(self):
        for b in ("kill 4242", "rm -f %s/tmp.txt" % self.work, "rm -rf build"):
            with self.subTest(b):
                typed = self.hook(b)[0]
                self.assertEqual(self.hook(self.written(b))[0], typed, b)


if __name__ == "__main__":
    unittest.main()
