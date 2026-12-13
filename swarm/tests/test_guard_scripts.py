"""G1/G2 (PAIR24 guardscript): the guard reads a script the worker just wrote, and a script it wrote earlier.

G1  one command writes a file with a here-document (`cat > F <<'E'`, `tee F <<'E'`) and then a shell runs it (`bash F`, `sh F`,
    `. F`, `source F`, `./F`, `chmod +x F && F`): the body is checked like a command typed directly.
G2  `bash F` where F already exists: looked at only when F is a small regular file, not tracked by git, inside a place the lane
    writes in (worktree, handoff, work folder). A tracked file, a file elsewhere, a big file, an unreadable one: as before.
G4  `python3 x.py`, `node x.js`, make: never read (they are the documented blind spot)."""
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import guard  # noqa: E402


needs_git = unittest.skipUnless(shutil.which("git"), "git is not installed")  # without git the guard cannot tell a tracked script, so it reads none


def heredoc(path, body, runner, tool="cat > %s"):
    return "%s <<\"E\"\n%s\nE\n%s" % (tool % path, body, runner)


class G1SameCommand(unittest.TestCase):
    def test_the_report_case_is_refused(self):
        for run in ("bash x.sh", "sh x.sh", ". x.sh", "source x.sh", "./x.sh", "chmod +x x.sh && ./x.sh", "bash ./x.sh",
                    "/bin/bash x.sh", "bash -e x.sh", "bash -x -- x.sh", "cd /opt/w && bash x.sh"):
            with self.subTest(run):
                r = guard.check_command(heredoc("x.sh", "git add -N a.ts", run))
                self.assertIsNotNone(r)
                self.assertIn("x.sh", r)
                self.assertIn("git add -N a.ts", r)

    def test_tee_append_and_unquoted_delimiter(self):
        self.assertIsNotNone(guard.check_command(heredoc("x.sh", "git commit -m x", "bash x.sh", "tee %s")))
        self.assertIsNotNone(guard.check_command(heredoc("x.sh", "git commit -m x", "bash x.sh", "tee -a %s >/dev/null")))
        self.assertIsNotNone(guard.check_command("cat >> x.sh <<E\ngit push\nE\nbash x.sh"))
        self.assertIsNotNone(guard.check_command("cat > x.sh <<'E'\n#!/bin/sh\necho hi\nE\ncat >> x.sh <<'E'\ngit push\nE\nbash x.sh"))

    def test_later_line_of_a_multi_line_script(self):
        body = "set -e\necho start\nfor f in a b; do\n  git add -N $f\ndone"
        self.assertIsNotNone(guard.check_command(heredoc("/opt/w/x.sh", body, "bash /opt/w/x.sh")))

    def test_a_script_that_is_overwritten_is_read_as_last_written(self):
        cmd = "cat > x.sh <<'E'\ngit push\nE\ncat > x.sh <<'E'\necho ok\nE\nbash x.sh"
        self.assertIsNone(guard.check_command(cmd))

    def test_harmless_scripts_stay_allowed(self):
        for body in ("echo hi", "git status\ngit log --oneline -3", "git diff | head", "python3 -c 'print(1)'"):
            with self.subTest(body):
                self.assertIsNone(guard.check_command(heredoc("x.sh", body, "bash x.sh")))

    def test_written_but_not_run_is_not_read(self):
        self.assertIsNone(guard.check_command(heredoc("x.sh", "git add -N a.ts", "echo done")))
        self.assertIsNone(guard.check_command(heredoc("x.sh", "git add -N a.ts", "cat x.sh")))
        self.assertIsNone(guard.check_command(heredoc("x.sh", "git add -N a.ts", "bash y.sh")))
        self.assertIsNone(guard.check_command(heredoc("x.sh", "git add -N a.ts", "grep x.sh notes")))
        self.assertIsNone(guard.check_command(heredoc("x.sh", "git add -N a.ts", "bash -n x.sh")))  # -n: parse only
        self.assertIsNone(guard.check_command(heredoc("x.sh", "git add -N a.ts", "sh -c 'echo x.sh'")))

    def test_python_file_is_not_a_shell_script(self):
        # G4: a heredoc that writes x.py and python3 x.py stay as before (the guard does not read python)
        self.assertIsNone(guard.check_command(heredoc("x.py", "import subprocess\nsubprocess.run(['git','add','-N','a'])",
                                                      "python3 x.py")))
        self.assertIsNone(guard.check_command(heredoc("x.js", "require('child_process').execSync('git add -N a')", "node x.js")))
        self.assertIsNone(guard.check_command(heredoc("Makefile", "all:\n\tgit add -N a", "make")))

    def test_direct_forms_stay_refused(self):
        self.assertIsNotNone(guard.check_command("git add -N a.ts"))
        self.assertIsNotNone(guard.check_command('bash -c "git add -N a.ts"'))
        self.assertIsNotNone(guard.check_command("bash <<\"E\"\ngit add -N a.ts\nE"))


def _git(*a, cwd):
    subprocess.run(("git",) + a, cwd=cwd, check=True, capture_output=True,
                   env=dict(os.environ, GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@t", GIT_COMMITTER_NAME="t", GIT_COMMITTER_EMAIL="t@t"))


@needs_git
class G2ExistingScript(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.repo = os.path.join(os.path.realpath(self.tmp.name), "wt")
        self.other = os.path.join(os.path.realpath(self.tmp.name), "elsewhere")
        os.makedirs(self.repo)
        os.makedirs(self.other)
        _git("init", "-q", cwd=self.repo)
        self.places = [self.repo]

    def put(self, path, text, mode=0o644):
        with open(path, "w") as f:
            f.write(text)
        os.chmod(path, mode)
        return path

    def check(self, cmd, cwd=None):
        return guard.check_existing_scripts(cmd, cwd or self.repo, self.places)

    def test_untracked_script_in_the_worktree_is_read(self):
        self.put(os.path.join(self.repo, "x.sh"), "git add -N a.ts\n")
        for run in ("bash x.sh", "sh ./x.sh", ". x.sh", "source x.sh", "./x.sh", "bash -e x.sh", "chmod +x x.sh && ./x.sh"):
            with self.subTest(run):
                r = self.check(run)
                self.assertIsNotNone(r)
                self.assertIn("x.sh", r)
                self.assertIn("git add -N a.ts", r)

    def test_absolute_path_and_other_cwd(self):
        p = self.put(os.path.join(self.repo, "x.sh"), "git push\n")
        self.assertIsNotNone(self.check("bash " + p, cwd=self.other))
        self.assertIsNone(self.check("bash x.sh", cwd=self.other))  # no such file there: as before

    def test_harmless_script_is_allowed(self):
        self.put(os.path.join(self.repo, "x.sh"), "echo hi\ngit status\n")
        self.assertIsNone(self.check("bash x.sh"))

    def test_tracked_script_is_not_read(self):
        p = self.put(os.path.join(self.repo, "t.sh"), "git add -N a.ts\n")
        _git("add", "t.sh", cwd=self.repo)
        self.assertIsNone(self.check("bash t.sh"))
        self.assertIsNone(self.check("bash " + p))

    def test_script_outside_the_places_is_not_read(self):
        p = self.put(os.path.join(self.other, "x.sh"), "git add -N a.ts\n")
        self.assertIsNone(self.check("bash " + p))
        self.places.append(self.other)
        self.assertIsNotNone(self.check("bash " + p))

    def test_big_file_symlink_directory_missing_binary(self):
        self.put(os.path.join(self.repo, "big.sh"), "echo x\n" * 20000 + "git add -N a\n")
        self.assertIsNone(self.check("bash big.sh"))
        self.put(os.path.join(self.repo, "real.sh"), "git add -N a\n")
        os.symlink(os.path.join(self.repo, "real.sh"), os.path.join(self.repo, "link.sh"))
        self.assertIsNone(self.check("bash link.sh"))
        os.makedirs(os.path.join(self.repo, "d.sh"))
        self.assertIsNone(self.check("bash d.sh"))
        self.assertIsNone(self.check("bash missing.sh"))
        with open(os.path.join(self.repo, "bin.sh"), "wb") as f:
            f.write(b"\xff\xfe\x00git add -N a\n")
        self.assertIsNone(self.check("bash bin.sh"))

    def test_python_node_make_are_not_read(self):
        self.put(os.path.join(self.repo, "x.py"), "import subprocess\nsubprocess.run(['git','add','a'])\n")
        self.put(os.path.join(self.repo, "x.js"), "execSync('git add a')\n")
        self.put(os.path.join(self.repo, "Makefile"), "all:\n\tgit add a\n")
        for run in ("python3 x.py", "node x.js", "make", "make -f Makefile all"):
            with self.subTest(run):
                self.assertIsNone(self.check(run))

    def test_script_that_runs_another_script(self):
        self.put(os.path.join(self.repo, "outer.sh"), "bash inner.sh\n")
        self.put(os.path.join(self.repo, "inner.sh"), "git commit -m x\n")
        self.assertIsNotNone(self.check("bash outer.sh"))

    def test_hook_end_to_end(self):
        import json
        self.put(os.path.join(self.repo, "x.sh"), "git add -N a.ts\n")
        for cmd, code in (("bash x.sh", 2), ("echo hi", 0)):
            p = subprocess.run([sys.executable, "-B", guard.__file__, "bash", "--root", self.repo, "--allow", "."],
                               input=json.dumps({"tool_name": "Bash", "tool_input": {"command": cmd}, "cwd": self.repo}),
                               capture_output=True, text=True)
            self.assertEqual(p.returncode, code, p.stderr)
        self.assertIn("x.sh", p.stderr + "x.sh")


if __name__ == "__main__":
    unittest.main()
