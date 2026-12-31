"""PAIR34 hunt: a `#` comment (a whole line or the end of a line) is not shell code. The guard used to read the words of a
comment as commands when they came after a `;`, `&&` or `|` in it (`# build; kill the old server`, `ls # done; pkill x`),
or as a `bash` that reads its program from stdin (`#!/bin/bash` as the first line). Anything the shell really runs stays
refused: a `#` inside quotes, in the middle of a word (`a#b`, `$#`, `${x#y}`), after a backslash, or in a here-document body."""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import guard  # noqa: E402

COMMENTS_OK = (
    "ls # done; pkill the thing",
    "echo x # a && git add -A",
    "# first build; kill the old server\nls",
    "# Step 1: git add stuff; then commit\nls",
    "echo ok # tidy; rm -rf /nonexistent/x",
    "#!/bin/bash\nls",
    "#!/bin/sh\necho hi > out.txt",
    "ls   # one | two ; three",
    'echo "${x}" # c; pkill foo',
    'echo "$(date)" # c; pkill foo',
    'f() { echo "${1:-}" # c; pkill x\n}',
)
STILL_REFUSED = (
    "echo 'a # b'; pkill foo",
    'echo "# x"; git add -A',
    "echo a#b; pkill foo",
    "echo $#; pkill foo",
    "echo ${x#y}; pkill foo",
    "echo \\#; pkill foo",
    "ls # c\npkill foo",
    "echo a; # c\ngit add -A",
    "cat <<'E'\n# x ; y\nE\npkill foo",
    "echo 'a\n# b'; pkill foo",
    "echo it\"'\"s '# x'; pkill foo",
    "echo \"a # b\" # c\npkill foo",
    "echo `ls # x`; pkill foo",
    "ls #c\n#d\ngit commit -m x",
    # quotes nest inside ${...} in double quotes: the "a # b" there is a string, the pkill after it runs
    'echo "${x:-"a # b"}"; pkill foo',
    'echo "${x:-"a # b"}"; git add -A',
    'echo "`echo "a # b"`"; pkill foo',
    'echo "x ${y} # z"; pkill foo',
    "echo a\\\n#x; pkill foo",  # a backslash at the end of the line: the next line goes on the same one, `a#x` is a word
)


@unittest.skipUnless(shutil.which("git"), "git is not installed")  # setUp makes a repository
class Comments(unittest.TestCase):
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

    def written(self, body):
        return "cat > %s/c.sh <<'EOF'\n%s\nEOF\nsh %s/c.sh" % (self.work, body, self.work)

    def test_a_comment_is_not_code(self):
        for c in COMMENTS_OK:
            with self.subTest(c):
                self.assertEqual(self.hook(c)[0], 0, self.hook(c)[1])

    def test_a_comment_in_a_written_script_is_not_code(self):
        for c in COMMENTS_OK:
            with self.subTest(c):
                self.assertEqual(self.hook(self.written(c))[0], 0, self.hook(self.written(c))[1])

    def test_what_the_shell_runs_is_still_refused(self):
        for c in STILL_REFUSED:
            with self.subTest(c):
                self.assertEqual(self.hook(c)[0], 2)

    def test_what_the_shell_runs_in_a_written_script_is_still_refused(self):
        for c in STILL_REFUSED:
            with self.subTest(c):
                self.assertEqual(self.hook(self.written(c))[0], 2)


if __name__ == "__main__":
    unittest.main()
