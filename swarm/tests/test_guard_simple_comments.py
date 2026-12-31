"""PAIR40: a comment at the end of a line is not read as commands, but only in a typed command that is provably simple.

1.1.1 reads the words of every comment (a refused word in it refuses the command, as in 1.1.0), because each attempt to cut
comments from any shell text left holes (PAIR34-PAIR39). guard.provably_simple(text) is True only for text in which bash
starts a comment at every `#` that begins a word and nowhere else, and keeps it to the end of the line: no quote of any
kind, no backslash, no `$(`, backquote, `<<`, `((`, `[`/`]`, `{`/`}`, `!`, no `(` that follows a word character (`$(`,
`<(`, `@(`, `f()`, `a=(`), no `case`. Only such text loses its comments (guard.cut_simple_comments); every other text is
read whole, as 1.1.0 read it. Each case the guard now allows is also run by bash with harmless stand-ins for git, pkill
and kill: the stand-ins must not run."""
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

FAKE = "#!/bin/sh\necho \"$(basename \"$0\") $*\" >> \"$MARK\"\n"

# not simple: each of these makes `#` mean something else somewhere, or hides where a line ends
NOT_SIMPLE = (
    "echo 'a # b'; ls", 'echo "a # b"; ls', "echo `echo a # b`", "echo a\\\n# b", "echo \\# a", "echo ${x:- # }",
    "echo ${#x}", "echo $(echo a # b\n)", "echo $((1 # 2\n))", "(( 2 # 3 ))", "((\n 2 # 3 ))", "cat <<E\n# x\nE",
    "cat <<<x # c", "[ a = # ]", "[[ a =~ (x| #b) ]]", "echo $[ 2 # 3 ]", "a[ k # ]=1", "{ echo a; } # c", "ls !(#*)",
    "echo !# c", "echo @(a|#b)", "echo +(a|#b)", "echo *(a|#b)", "echo ?(a|#b)", "cat <(echo a # b\n)", "tee >(cat # x\n)",
    "a=(1 #x\n2)", "f() # c\n{ :; }", "case a in a) ls;; # c\nesac", "echo $'a\\' # b'",
)
SIMPLE = ("ls # done; pkill -f claude", "make test # then git push origin main", "# step 1; git add -A\nls",
          "cd /opt/x && ls -la # rm -rf /", "echo a;#c; pkill x", "(ls)#c; pkill x", "ls\t# kill $PID")
# allowed now (typed): the danger is only in a comment of a simple text
NOW_ALLOWED = ("ls # done; pkill -f claude", "echo hi # git push origin main", "make test # then tmux kill-server",
               "# first build; kill $PID\nls", "ls -la # x && git add -A", "echo a;#c; pkill x", "(ls)#c; git push origin main",
               "cd /opt && ls # rm -rf /")
# still refused: the danger runs (not in a comment), or the text is not simple and is read whole as in 1.1.0
STILL_REFUSED = ("ls; pkill x # c", "echo a#b; pkill x", "echo $#; pkill x", "x=#c; git push origin main",
                 "echo 'x' # c; pkill x", 'echo "x" # c; git push origin main', "echo $(date) # c; pkill x",
                 "echo a # c\npkill x", "echo `date` # c; pkill x", "ls # c \\\npkill x", "cat <<E # c; pkill x\nE",
                 "echo ${x} # c; pkill x", "[ -f x ] # c; pkill x", "(( 1 )) # c; pkill x", "ls !(x) # c; pkill x")


class ProvablySimple(unittest.TestCase):
    def test_every_form_that_is_not_simple_is_said_so(self):
        for t in NOT_SIMPLE:
            with self.subTest(t):
                self.assertFalse(guard.provably_simple(t))
                self.assertIsNone(guard.cut_simple_comments(t))

    def test_simple_texts(self):
        for t in SIMPLE:
            with self.subTest(t):
                self.assertTrue(guard.provably_simple(t))

    def test_the_cut(self):
        c = guard.cut_simple_comments
        self.assertEqual(c("ls # done; pkill -f claude"), "ls ")
        self.assertEqual(c("# a; b\nls # c\nmake"), "\nls \nmake")
        self.assertEqual(c("echo a#b $# x=#c # d"), "echo a#b $# x=#c ")
        self.assertEqual(c("echo a;#c; pkill x"), "echo a;")
        self.assertEqual(c("(ls)#c"), "(ls)")
        self.assertIsNone(c("ls -la"))  # nothing to cut


@unittest.skipUnless(shutil.which("git") and shutil.which("bash"), "needs git and bash")
class SimpleCommentsInTheHook(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.t = os.path.realpath(tmp.name)
        self.repo, self.work = os.path.join(self.t, "wt"), os.path.join(self.t, "work")
        os.makedirs(self.repo)
        os.makedirs(self.work)
        subprocess.run(["git", "init", "-q"], cwd=self.repo, check=True, capture_output=True)

    def verdict(self, cmd):
        argv = [sys.executable, "-B", guard.__file__, "bash", "--root", self.repo, "--lane-dir", self.work, "--strict-destructive"]
        p = subprocess.run(argv, input=json.dumps({"tool_name": "Bash", "tool_input": {"command": cmd}, "cwd": self.repo}),
                           capture_output=True, text=True)
        self.assertIn(p.returncode, (0, 2), p.stderr)
        return "allow" if p.returncode == 0 else "refuse"

    def bash_runs_the_danger(self, cmd):
        sb = tempfile.mkdtemp(dir=self.t)
        fake = os.path.join(sb, "bin")
        os.makedirs(fake)
        for name in ("git", "pkill", "kill", "tmux", "rm", "make"):
            with open(os.path.join(fake, name), "w") as f:
                f.write(FAKE)
            os.chmod(os.path.join(fake, name), 0o755)
        mark = os.path.join(sb, "mark")
        # `kill` is a builtin: in the text it is renamed so the stand-in on PATH is what runs
        text = cmd.replace("kill $PID", "kill_ $PID").replace("cd /opt", "cd " + sb)
        os.symlink(os.path.join(fake, "kill"), os.path.join(fake, "kill_"))
        subprocess.run(["bash", "-c", text], cwd=sb, env={"PATH": fake + os.pathsep + os.defpath, "HOME": sb, "MARK": mark},
                       capture_output=True, timeout=30, stdin=subprocess.DEVNULL)
        if not os.path.exists(mark):
            return False
        with open(mark) as f:
            ran = [ln.split()[0] for ln in f if ln.strip()]
        return any(n in ("git", "pkill", "kill", "kill_", "tmux", "rm") for n in ran)

    def test_a_danger_only_in_a_comment_of_a_simple_text_is_allowed(self):
        for cmd in NOW_ALLOWED:
            with self.subTest(cmd):
                self.assertEqual(self.verdict(cmd), "allow")
                self.assertFalse(self.bash_runs_the_danger(cmd))

    def test_the_rest_is_refused_as_in_1_1_0(self):
        for cmd in STILL_REFUSED:
            with self.subTest(cmd):
                self.assertEqual(self.verdict(cmd), "refuse")

    def test_the_bash_check_sees_a_danger_that_runs(self):
        self.assertTrue(self.bash_runs_the_danger("ls; pkill x # c"))
        self.assertTrue(self.bash_runs_the_danger("echo a # c\ngit push origin main"))


if __name__ == "__main__":
    unittest.main()
