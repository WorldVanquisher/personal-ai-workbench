"""PAIR40 review of pai-guardfp: holes that 1.1.0, 1.1.1 and the lane all allowed and bash really runs, plus a rule of the
lane that no test guarded (each hole is run by bash with stand-ins first).

R1 a `<<` that bash does not read as a here-document still hid the lines after it from every reading: inside quotes
   (`let 'x=1<<y'`, `echo "a<<y"`, `x='<<y'`), after a backslash (`echo a\\<<y`), in a comment (`ls # <<y`), and in nested
   arithmetic (`$(( ((1)) << y ))`, `$[ $[1] << y ]`). guard._bash_view now masks those (_mask_quoted, _mask_arith).
R2 no test failed when check_destructive resolved variables after `. file` / `source file` (may_reset_variables), where
   `W=<lane>; . ./e.sh; rm -rf $W/x` deletes wherever e.sh points W."""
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
HIDERS = ("let 'x=1<<y'", 'let "x=1<<y"', "echo 'a<<y'", 'echo "a<<y"', "x='<<y'", "echo a\\<<y", "ls # <<y",
          "echo $(( ((1)) << y ))", "echo $[ $[1] << y ]")
PAYLOADS = ("pkill -f claude", "tmux kill-server")
STILL_ALLOWED = ("echo \"$(cat <<'EOF'\nfix: do not pkill -f claude\nEOF\n)\"",
                 "x=$(cat <<'E'\ndon't tmux kill-server\nE\n); echo \"$x\"", "x=$(( ((1)) << 2 )); echo $x",
                 "echo 'a<<b'", "cat <<E\nit's\nE\necho ok", "ls # a <<comment")


@unittest.skipUnless(shutil.which("git") and shutil.which("bash"), "needs git and bash")
class Pair40Review(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.t = os.path.realpath(tmp.name)
        self.repo, self.work, self.out = (os.path.join(self.t, x) for x in ("wt", "work", "outside"))
        for d in (self.repo, self.work, self.out):
            os.makedirs(d)
        subprocess.run(["git", "init", "-q"], cwd=self.repo, check=True, capture_output=True)

    def verdict(self, cmd):
        argv = [sys.executable, "-B", guard.__file__, "bash", "--root", self.repo, "--lane-dir", self.work, "--strict-destructive"]
        p = subprocess.run(argv, input=json.dumps({"tool_name": "Bash", "tool_input": {"command": cmd}, "cwd": self.repo}),
                           capture_output=True, text=True)
        self.assertIn(p.returncode, (0, 2), p.stderr)
        return "allow" if p.returncode == 0 else "refuse"

    def bash_marks(self, text):
        sb = tempfile.mkdtemp(dir=self.t)
        fake = os.path.join(sb, "bin")
        os.makedirs(fake)
        for name in ("pkill", "tmux", "rm"):
            with open(os.path.join(fake, name), "w") as f:
                f.write(FAKE)
            os.chmod(os.path.join(fake, name), 0o755)
        mark = os.path.join(sb, "mark")
        subprocess.run(["bash", "-c", text], cwd=self.repo, capture_output=True, timeout=30, stdin=subprocess.DEVNULL,
                       env={"PATH": fake + os.pathsep + os.defpath, "HOME": sb, "MARK": mark})
        if not os.path.exists(mark):
            return ""
        with open(mark) as f:
            return f.read()

    def cases(self):
        return [h + "\n" + p + "\ny" for h in HIDERS for p in PAYLOADS]

    def test_bash_runs_each_hidden_line(self):
        for t in self.cases():
            with self.subTest(t):
                self.assertIn(t.split("\n")[1].split()[0], self.bash_marks(t))

    def test_typed_are_refused(self):
        for t in self.cases():
            with self.subTest(t):
                self.assertEqual(self.verdict(t), "refuse")

    def test_scripts_are_refused(self):
        for n, t in enumerate(self.cases()):
            p = os.path.join(self.work, "s%d.sh" % n)
            with open(p, "w") as f:
                f.write(t + "\n")
            with self.subTest(t):
                self.assertEqual(self.verdict("bash %s" % p), "refuse")

    def test_ordinary_forms_stay_allowed(self):
        for t in STILL_ALLOWED:
            with self.subTest(t):
                self.assertEqual(self.verdict(t), "allow")

    def test_delete_after_source_is_refused(self):
        with open(os.path.join(self.repo, "e.sh"), "w") as f:
            f.write("W=%s\n" % self.out)
        for how in (". ./e.sh", "source e.sh", "builtin source ./e.sh"):
            t = "W=%s; %s; rm -rf $W/x" % (self.work, how)
            with self.subTest(t):
                self.assertIn("rm -rf %s/x" % self.out, self.bash_marks(t))
                self.assertEqual(self.verdict(t), "refuse")
        self.assertEqual(self.verdict("W=%s; rm -rf $W/x" % self.work), "refuse")  # PAIR42: deletes read no variable (1.1.1)

    def test_the_view(self):
        v = guard._bash_view
        self.assertEqual(v("let 'x=1<<y'\npkill\ny"), "let 'x=1__y'\npkill\ny")
        self.assertEqual(v("echo $(( ((1)) << y ))\npkill\ny"), "echo $(( ((1)) * y ))\npkill\ny")
        self.assertEqual(v("ls # <<y\npkill\ny"), "ls # __y\npkill\ny")
        self.assertEqual(v("git commit -m \"$(cat <<'EOF'\nmsg\nEOF\n)\"\nls"), "git commit -m \"$(cat </dev/null\n)\"\nls")
        self.assertEqual(v("cat <<E\nit's\nE\nls\ncat <<F\nb\nF\nok"), "cat </dev/null\nls\ncat </dev/null\nok")


if __name__ == "__main__":
    unittest.main()
