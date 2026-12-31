"""PAIR34, PAIR39: `#` comments. PAIR34 made the guard cut comments (`ls # done; pkill x` was allowed); reviews then found
cuts that hid commands the shell runs, so 1.1.1 cuts no comments (PAIR39): the words of a comment are read as in 1.1.0.
A typed command is refused when its comment has a refused command in it, as 1.1.0 refused it; a script (written by a
here-document and run) loses its lines that start with `#`, as in 1.1.0, so a whole comment line there is not code, but
a comment at the end of a line is read. Anything the shell really runs stays refused: a `#` inside quotes, in the middle
of a word (`a#b`, `$#`, `${x#y}`), after a backslash, or in a here-document body."""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import guard  # noqa: E402

# words of a refused command in a comment at the end of a line: refused typed (as in 1.1.0) and in a script (1.1.1 reads a
# script with the rules of a typed command)
TRAILING_COMMENTS = (
    "ls # done; pkill the thing",
    "echo x # a && git add -A",
    "echo ok # tidy; rm -rf /nonexistent/x",
    'echo "${x}" # c; pkill foo',
    'echo "$(date)" # c; pkill foo',
    'f() { echo "${1:-}" # c; pkill x\n}',
)
# a whole comment line: refused typed (as in 1.1.0), not code in a script (its `#` lines are dropped, as in 1.1.0)
COMMENT_LINES = (
    "# first build; kill the old server\nls",
    "# Step 1: git add stuff; then commit\nls",
    "#!/bin/bash\nls",
    "#!/bin/sh\necho hi > out.txt",
)
COMMENTS_OK = ("ls   # one | two ; three",)  # nothing refused in it: allowed typed and in a script, as in 1.1.0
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

    def test_a_comment_without_a_refused_command_is_allowed(self):
        for c in COMMENTS_OK:
            with self.subTest(c):
                self.assertEqual(self.hook(c)[0], 0, self.hook(c)[1])
                self.assertEqual(self.hook(self.written(c))[0], 0, self.hook(self.written(c))[1])

    def test_the_words_of_a_typed_comment_are_read_as_in_1_1_0(self):
        """PAIR40: except in a provably simple command (test_guard_simple_comments.py), where bash skips the comment."""
        for c in TRAILING_COMMENTS + COMMENT_LINES:
            with self.subTest(c):
                self.assertEqual(self.hook(c)[0], 0 if guard.provably_simple(c) else 2)
        self.assertEqual([c for c in TRAILING_COMMENTS + COMMENT_LINES if guard.provably_simple(c)],
                         ["ls # done; pkill the thing", "echo x # a && git add -A", "echo ok # tidy; rm -rf /nonexistent/x",
                          "# first build; kill the old server\nls", "# Step 1: git add stuff; then commit\nls"])

    def test_a_comment_line_in_a_written_script_is_not_code(self):
        for c in COMMENT_LINES:
            with self.subTest(c):
                self.assertEqual(self.hook(self.written(c))[0], 0, self.hook(self.written(c))[1])

    def test_a_trailing_comment_in_a_written_script_is_read(self):
        for c in TRAILING_COMMENTS:
            with self.subTest(c):
                self.assertEqual(self.hook(self.written(c))[0], 2)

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
