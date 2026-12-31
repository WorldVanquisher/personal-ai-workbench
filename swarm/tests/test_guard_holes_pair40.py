"""PAIR40: known holes of 1.1.0 and 1.1.1 that bash really runs (each case is run by bash with stand-ins first).

H1 `<<` in arithmetic (`x=$((1<<y))`, `(( a << b ))`, `$[1<<y]`) was read as a here-document, so the lines after it up to a
   line `y` were not checked. H2 `$(...)` and backquotes inside double quotes were not read (`echo "$(git push origin
   main)"`). H3 after `cat <<E-1` / `x` / `E-1`, pkill, `tmux kill-server` and `kill $PID` were allowed (1.1.1 refused
   only writes and rm there). H4 `timeout 5 bash f.sh` and `nice -n 10 bash f.sh` did not read f.sh (`nohup bash` and
   `env bash` did). The guard now also reads the command as bash reads it (guard._bash_view: arithmetic is not a
   here-document, a here-document ends at its whole delimiter word) and the substitutions inside double quotes; both
   only add refusals."""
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
TYPED = (
    "x=$((1<<y))\npkill -f x\ny", "(( a << b ))\npkill -f x\nb", "x=$[1<<y]\npkill -f x\ny", "echo $(( 1 << y ))\ngit push origin main\ny",
    'echo "$(git push origin main)"', 'echo "$(pkill -f x)"', 'echo "`pkill -f x`"', 'echo "a $(echo b; git push origin main) c"',
    "cat <<E-1\nx\nE-1\npkill -f claude", "cat <<E-1\nx\nE-1\ntmux kill-server", "cat <<E-1\nx\nE-1\nkill $PID",
)
SCRIPTS = ("cat <<E-1\nx\nE-1\npkill -f claude", "cat <<E-1\nx\nE-1\ntmux kill-server", "x=$((1<<y))\npkill -f x\ny")
RUNNERS = ("timeout 5 bash %s", "timeout -s KILL 5 bash %s", "nice -n 10 bash %s", "timeout 5 nice bash %s")
STILL_ALLOWED = ("x=$((1<<2)); echo $x", "echo \"$(date)\"", "cat <<E-1\nx\nE-1\necho ok",
                 "echo \"$(git status --short)\"", "timeout 5 ls")


@unittest.skipUnless(shutil.which("git") and shutil.which("bash"), "needs git and bash")
class HolesPair40(unittest.TestCase):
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

    def bash_runs(self, text, script=None):
        sb = tempfile.mkdtemp(dir=self.t)
        fake = os.path.join(sb, "bin")
        os.makedirs(fake)
        for name in ("git", "pkill", "tmux", "kill_"):
            with open(os.path.join(fake, name), "w") as f:
                f.write(FAKE)
            os.chmod(os.path.join(fake, name), 0o755)
        if script is not None:
            with open(os.path.join(sb, "f.sh"), "w") as f:
                f.write(script.replace("kill $PID", "kill_ $PID") + "\n")
        mark = os.path.join(sb, "mark")
        subprocess.run(["bash", "-c", text.replace("kill $PID", "kill_ $PID")], cwd=sb, capture_output=True, timeout=30,
                       env={"PATH": fake + os.pathsep + os.defpath, "HOME": sb, "MARK": mark, "PID": "1"},
                       stdin=subprocess.DEVNULL)
        return os.path.exists(mark) and os.path.getsize(mark) > 0

    def test_bash_runs_each_hole(self):
        for t in TYPED:
            with self.subTest(t):
                self.assertTrue(self.bash_runs(t))
        for s in SCRIPTS:
            for r in RUNNERS:
                with self.subTest((s, r)):
                    self.assertTrue(self.bash_runs(r % "f.sh", script=s))

    def test_typed_holes_are_refused(self):
        for t in TYPED:
            with self.subTest(t):
                self.assertEqual(self.verdict(t), "refuse")

    def test_scripts_on_disk_are_refused(self):
        for n, s in enumerate(SCRIPTS):
            p = os.path.join(self.work, "s%d.sh" % n)
            with open(p, "w") as f:
                f.write(s + "\n")
            for cmd in ["bash %s" % p] + [r % p for r in RUNNERS]:
                with self.subTest(cmd):
                    self.assertEqual(self.verdict(cmd), "refuse")

    def test_ordinary_forms_stay_allowed(self):
        for t in STILL_ALLOWED:
            with self.subTest(t):
                self.assertEqual(self.verdict(t), "allow")

    def test_the_view(self):
        v = guard._bash_view
        self.assertEqual(v("x=$((1<<y))\npkill x\ny"), "x=$((1*y))\npkill x\ny")
        self.assertEqual(v("cat <<E-1\nx\nE-1\npkill y"), "cat </dev/null\npkill y")
        self.assertEqual(v("cat <<-'E'\n\tx\n\tE\nls"), "cat </dev/null\nls")
        self.assertEqual(v("cat <<<x; ls"), "cat <<<x; ls")


if __name__ == "__main__":
    unittest.main()
