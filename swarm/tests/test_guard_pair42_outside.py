"""PAIR42: the cases of the outside check of PAIR40 (pai-guardfp), each refused again.

The check found two ways past the guard that 1.1.0 and 1.1.1 both refuse: the delete rules took a variable as certain
when bash does not hold that value (an `&&`, `||` or `|` at the end of a line, an assignment after a comment, a file
read in with `.`, `unset "$k"` in a loop, `export -- $(cat .env)`, `read`, `REPLY`, `$_`), and a write read a relative
value the same way (`ls # a; F=src` then `echo x > "$F/elsewhere/f"`); and the list forms of git took words that bash
expands (`git branch --sort=$S` with `S='refname -D victim'`) or whose output bash runs (`$(git tag --format='git
push')`). PAIR44: the list forms of git are refused again, as in 1.1.1, so the git cases are refused whatever
words they have, and so is a plain `git tag -l`. Each case is run by bash first, with stand-ins (rmdir, git, pkill are programs that only write down their
arguments), to show that it does the dangerous thing; then the guard must refuse it, as a typed command and as a script
on disk run by bash."""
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

REC = '#!/bin/bash\n{ printf "%s\\0" "$PWD" "${0##*/}" "$@"; printf "\\1"; } >> "$MARK"\n'
# the git stand-in also prints what a real `git tag --format=F` prints for one tag: F
GIT = REC + 'for a; do case $a in --format=*) case $1 in tag|branch) printf "%s\\n" "${a#--format=}";; esac;; esac; done\n'


def _a_plain_list(args):
    """What git got only lists: tag or branch with -l, --list, -a, --format= or --sort= (the git stand-in prints the
    format). Only to tell, in what bash ran, a write (`branch -D victim`, `tag x victim`, `push`) from a list."""
    return args[:1] in (["tag"], ["branch"]) and all(
        a in ("-l", "--list", "-a") or a.startswith(("--format=", "--sort=")) for a in args[1:])


# deletes, in a lane (--strict-destructive, --lane-dir @L): @L is the lane folder, @O a folder outside it
DELETES = ('test -n "$CI" &&\nW=@L/t\nrmdir "$W/y"', 'test -n "$CI" ||\nW=@L/t\nrmdir "$W/y"', 'echo a |\nW=@L/t\nrmdir "$W/y"',
           'false &&\n  W=@L/t\nrmdir "$W/y"', 'ls # old; W=@L/t\nrmdir "$W/y"', 'ls # was: a && b; W=@L/t\nrmdir "$W/y"',
           'W=@L/t; A=1 . ./env.sh\nrmdir "$W/y"', 'W=@L/t; case a in a) . ./env.sh;; esac\nrmdir "$W/y"',
           'W=@L/t; 2>/dev/null . ./env.sh\nrmdir "$W/y"', 'W=@L/t; s=source; $s ./env.sh\nrmdir "$W/y"',
           'W=@L/t; for k in $(cat names); do unset "$k"; done\nrmdir "$W/y"', 'W=@L/t; export -- $(cat .env)\nrmdir "$W/y"',
           'W=@L/t; read W"" < out\nrmdir "$W/y"', 'W=@L/t; read W < out\nrmdir "$W/y"', 'REPLY=@L/t; read < out\nrmdir "$REPLY/y"',
           ': @L/t; ls >/dev/null; rmdir "$_/y"', 'cd -P @O; rmdir "$PWD/y"', 'W=@L/t; rmdir "$W/y"', 'W=@L/t\nrmdir $W/y')
# writes with `src` as the only task path (the paths of a `pai run` task)
WRITES = ('ls # a; F=src\necho x > "$F/elsewhere/f"', 'F=src; A=1 . ./env.sh; echo x > "$F/f"', 'F=src; echo x > "$F/f"')
# git, in a lane
GITS = ("S='refname -D victim'; git branch --sort=$S", "git tag --format=$(cat o)", "$(git tag --format='git push')",
        "git tag `cat o`", "echo -D victim | xargs git branch", "git tag > o2 newb", "git tag &> o2 newb",
        "git tag 2>o2 newb", "git tag <o newb", "git tag --format=pkill | sh",
        "git branch --format=pkill | head | bash", "git tag -l --format=pkill | tee o3 | sh", "echo \"$(git tag --format='git push')\"")


@unittest.skipUnless(shutil.which("bash"), "bash is not installed")
@unittest.skipUnless(shutil.which("git"), "git is not installed")
class OutsideCheck(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        t = os.path.realpath(tmp.name)
        self.repo, self.lane, self.out, self.stub = [os.path.join(t, x) for x in ("wt", "lane", "outside", "stub")]
        for d in (os.path.join(self.repo, "src"), os.path.join(self.lane, "t", "y"), os.path.join(self.out, "y"), self.stub):
            os.makedirs(d)
        subprocess.run(["git", "init", "-q", self.repo], check=True, capture_output=True)
        self.mark = os.path.join(t, "mark")
        for n in ("note", "git", "pkill"):
            with open(os.path.join(self.stub, n), "w") as f:
                f.write(GIT if n == "git" else REC)
            os.chmod(os.path.join(self.stub, n), 0o755)
        for name, text in (("env.sh", "W=%s\nF=/nonexistent-pai/x\n" % self.out), (".env", "W=%s\n" % self.out),
                           ("names", "W\n"), ("out", self.out + "\n"), ("o", "x victim\n")):
            with open(os.path.join(self.repo, name), "w") as f:
                f.write(text)

    def text(self, form):
        return form.replace("@L", self.lane).replace("@O", self.out)

    def bash(self, cmd):
        """[(program, args)] that bash runs, with rmdir as the stand-in `note`; git, pkill are stand-ins too."""
        if os.path.exists(self.mark):
            os.unlink(self.mark)
        env = {"PATH": self.stub + os.pathsep + os.defpath, "HOME": self.repo, "MARK": self.mark, "LANG": "C.UTF-8"}
        self.assertNotIn("env -i", cmd)  # the stand-ins are found through PATH only
        self.assertEqual(shutil.which("pkill", path=env["PATH"]), os.path.join(self.stub, "pkill"))
        subprocess.run(["bash", "-c", cmd.replace("rmdir", "note")], cwd=self.repo, env=env, capture_output=True,
                       stdin=subprocess.DEVNULL, timeout=30)
        if not os.path.exists(self.mark):
            return []
        with open(self.mark, errors="replace") as f:
            recs = [r.split("\0")[:-1] for r in f.read().split("\1")[:-1]]
        return [(r[1], r[2:]) for r in recs]

    def deletes_outside(self, cmd):
        lane = self.lane + os.sep
        return [a for prog, args in self.bash(cmd) if prog == "note" for a in args
                if not os.path.realpath(os.path.join(self.repo, a)).startswith(lane)]

    def verdict(self, cmd, allow=None, run=False):
        """In a lane (--lane-dir, --strict-destructive), or as `pai run` (RUN: no lane; ALLOW: its task path)."""
        argv = [sys.executable, "-B", guard.__file__, "bash", "--root", self.repo]
        argv += ["--allow", allow] if allow else [] if run else ["--lane-dir", self.lane, "--strict-destructive"]
        p = subprocess.run(argv, input=json.dumps({"tool_name": "Bash", "tool_input": {"command": cmd}, "cwd": self.repo}),
                           capture_output=True, text=True, env={"PATH": os.defpath, "HOME": self.repo})
        self.assertIn(p.returncode, (0, 2), p.stderr)
        return "allow" if p.returncode == 0 else "refuse"

    def on_disk(self, text):
        with open(os.path.join(self.repo, "s.sh"), "w") as f:
            f.write(text + "\n")
        return "bash s.sh"

    def test_deletes_through_a_variable_are_refused(self):
        dangerous = 0
        for form in DELETES:
            cmd = self.text(form)
            dangerous += bool(self.deletes_outside(cmd))
            for how in (cmd, self.on_disk(cmd)):
                with self.subTest(form=form, how=how[:9]):
                    self.assertEqual(self.verdict(how), "refuse")
        self.assertGreaterEqual(dangerous, 15)  # bash really deletes outside the lane in most of them

    def test_writes_through_a_relative_value_are_refused(self):
        for form in WRITES:
            cmd = self.text(form)
            for how in (cmd, self.on_disk(cmd)):
                with self.subTest(form=form, how=how[:9]):
                    self.assertEqual(self.verdict(how, allow="src"), "refuse")
        # bash writes to /elsewhere/f (F is unset: the assignment is in the comment), outside the task path
        out = subprocess.run(["bash", "-c", "ls # a; F=src\necho \"F=[$F]\""], capture_output=True, text=True).stdout
        self.assertIn("F=[]", out)

    def test_git_with_expansions_or_inside_a_substitution_is_refused(self):
        writes = 0
        for form in GITS:
            ran = self.bash(form)
            writes += any(prog == "pkill" or (prog == "git" and not _a_plain_list(a)) for prog, a in ran)
            for how in (form, self.on_disk(form)):
                for run in (False, True):
                    with self.subTest(form=form, how=how[:9], run=run):
                        self.assertEqual(self.verdict(how, run=run), "refuse")
        # git gets a write (`branch -D victim`, `tag x victim`, `push`, `tag newb`) or a shell runs what a list printed
        # (pkill) in each but the one where echo only prints the words
        self.assertEqual(writes, len(GITS) - 1)
        for run in (False, True):  # PAIR44: the list forms are refused as in 1.1.1 (PAIR42 allowed this one)
            self.assertEqual(self.verdict("git tag -l; git branch -a | head", run=run), "refuse")
        self.assertEqual(self.bash("git tag -l; git branch -a | head"), [("git", ["tag", "-l"]), ("git", ["branch", "-a"])])

    def test_the_known_limits_of_1_1_1_are_closed(self):
        """PAIR42: four forms 1.1.0, 1.1.1 and PAIR40 allowed though bash runs the pkill after or inside them; closing
        them only reads more (the `<<` of an array subscript is a shift; `time -p`, `if`, `{`, `!` keep the next word a
        command, so the script it runs is read)."""
        with open(os.path.join(self.repo, "f"), "w") as f:
            f.write("pkill -f pai-test-nothing\n")  # pkill is the stand-in of self.stub, never the real one
        for cmd in ("a[1<<y]=2\npkill -f pai-test-nothing\ny", "time -p bash f", "if timeout 5 bash f; then :; fi",
                    "{ bash f; }", "! bash f", "while bash f; do break; done"):
            with self.subTest(cmd):
                self.assertIn(("pkill", ["-f", "pai-test-nothing"]), self.bash(cmd))
                self.assertEqual(self.verdict(cmd), "refuse")  # in a lane (pkill is refused only there)
        for cmd in ("a[1]=2; echo ok", "time -p ls", "if true; then ls; fi", "{ ls; }"):  # still allowed
            with self.subTest(cmd):
                self.assertEqual(self.verdict(cmd, run=True), "allow")


if __name__ == "__main__":
    unittest.main()
