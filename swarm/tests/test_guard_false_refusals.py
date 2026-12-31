"""Four false refusals of the guard, seen with a real `claude -p` on 2026-12-08, and what must still be refused.

Origin: in five real headless runs the guard refused 12 commands; 10 of them were ordinary work:
  O1a  a write target with a variable (`W=/abs/dir; cp a $W/x`, `> "$H/evidence/f.txt"`, `$PWD/../x`);
  O1b  `git archive` (read-only: it prints a tar stream) was treated as a change to the repository;
  O1d  `git apply --check` (only checks a patch) likewise;
  O1c  the body of a quoted here-document (`python3 - <<'E'` ... `E`) was read as shell by the git check.
The two refusals that touch `.git` are right and stay. Every case runs the real hook as `pai round launch` installs it
(round_guard.py: JSON on stdin, exit 2 blocks, strict-destructive on, the lane's work and handoff folders extra).

The REAL commands below are the ones from the runs, with the paths replaced by folders of the same shape inside a temporary
folder (and the long python bodies of the here-documents cut to the lines that mention git: the guard never reads a
quoted body any more, and before the fix it was those lines that were refused). Seven of the ten are otherwise the
commands as they ran. Three are cut to the part that one of the four reasons refused, because the rest of the real
command is refused for another reason that stays: hlminor-4 (it went on with `exp(){ sed -i "$3" "$2"; }`, a function
parameter the guard cannot know), hlminor-7 (it went on with a real `git apply`, a write), hlminorrev-11 (it went on
with `for ...; do ... > /tmp/hlmr_base_$$.tmp; ...; rm ...` in the shared /tmp, refused by the write and delete rules).

The second half is the other direction: each command there has to stay refused, with the reason it is dangerous.
A value that would be fine if substituted (a folder inside the task paths) is used on purpose, so a block here means the
guard did not trust the variable, not that the folder was outside."""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
SWARM = os.path.dirname(HERE)
ROUND_GUARD = os.path.join(SWARM, "round_guard.py")
sys.path.insert(0, SWARM)
import guard  # noqa: E402

ALLOW = ("swarm", "pai", "tests", "docs")
OUTSIDE = "/etc/pai-guardfp-outside"  # not below any temporary folder, so it is outside whatever TMPDIR is


class Lane(unittest.TestCase):
    """<base>/workers/PAIR/lane (the worktree), <base>/cache/pai-PAIR/lane (work), <base>/vault/Agent Inbox/PAIR/lane (handoff):
    the same shape as a round, so `$PWD/../../../cache/...` means what it meant."""

    def setUp(self):
        self.base = os.path.realpath(tempfile.mkdtemp(prefix="pai-guardfp-"))
        self.addCleanup(__import__("shutil").rmtree, self.base, ignore_errors=True)
        self.wt = os.path.join(self.base, "workers", "PAIR1-20261208", "lane")
        self.work = os.path.join(self.base, "cache", "pai-PAIR1-20261208", "lane")
        self.handoff = os.path.join(self.base, "vault", "Agent Inbox", "PAIR1-20261208", "lane")
        for d in (self.wt, self.work, self.handoff):
            os.makedirs(d)
        for d in ALLOW + ("tools",):
            os.makedirs(os.path.join(self.wt, d))
        os.makedirs(os.path.join(self.handoff, "evidence"))
        os.makedirs(os.path.join(self.wt, "src"))

    def sub(self, text):
        return (text.replace("@WT@", self.wt).replace("@C@", self.work).replace("@H@", self.handoff)
                .replace("@BASE@", self.base).replace("@OUT@", OUTSIDE))

    def run_hook(self, command, cwd=None, allow=ALLOW):
        # Without git's config variables, whatever the test runner has (CI sets GIT_CONFIG_GLOBAL=/dev/null): with one of
        # them set the guard refuses `git archive` on purpose, which the cases here are not about.
        env = {k: v for k, v in os.environ.items() if k not in guard.GIT_CONFIG_ENV}
        env["TMPDIR"] = self.base
        argv = [sys.executable, "-B", ROUND_GUARD, "bash", "--root", self.wt, "--extra", self.work, "--extra", self.handoff]
        for a in allow:
            argv += ["--allow", a]
        data = {"tool_name": "Bash", "tool_input": {"command": self.sub(command)}, "cwd": cwd or self.wt}
        return subprocess.run(argv, input=json.dumps(data), capture_output=True, text=True, timeout=30, env=env)

    def blocked(self, command, **kw):
        p = self.run_hook(command, **kw)
        self.assertEqual(p.returncode, 2, "not blocked: %r\n%s" % (command, p.stderr))
        return p.stderr

    def allowed(self, command, **kw):
        p = self.run_hook(command, **kw)
        self.assertEqual(p.returncode, 0, "blocked: %r\n%s" % (self.sub(command), p.stderr))


# The commands of the 2026-12-08 runs the guard refused. (name, command). Paths are the shape of the real ones.
REAL = {
    "canary-1-test-home": (  # run 1: "cannot tell where this command writes ('$C/test-home')"
        'C=@C@; mkdir -p $C/test-home && echo "$(date +%T) start" >> $C/STATUS.md && (HOME=$C/test-home timeout 300 '
        'python3 tools/strict_unittest.py swarm/tests --pattern test_round_headless.py > $C/test.log 2>&1; '
        'echo "exit $?" >> $C/test.log) ; echo "$(date +%T) done" >> $C/STATUS.md; tail -15 $C/test.log'),
    "hlminor-2-pwd": (  # "$PWD/../../../cache/..."; the first python body is one of two, cut to the lines with git words
        "python3 - <<'E'\np='tests/test_doctor_headless.py'\ns=open(p).read()\ns=s.replace('a','b')\nopen(p,'w').write(s)\nE\n"
        "sed -i 's/x/y/' tests/test_doctor_headless.py\n"
        "mkdir -p $PWD/../../../cache/pai-PAIR1-20261208/lane/test-home '@H@/evidence'\n"
        'W=@C@; H="@H@"\n'
        'HOME=$W/test-home nice -n 10 python3 tools/strict_unittest.py tests/test_doctor_headless.py 2>&1 | tail -40 '
        '| tee "$H/evidence/before-fix.txt" | tail -30'),
    "hlminor-3-evidence": (  # "$H/evidence/before-fix.txt": H on its own, then export HOME
        'H="@H@"; export HOME=@C@/test-home\n'
        '( nice -n 10 python3 tools/strict_unittest.py tests --pattern test_doctor_headless.py; '
        'nice -n 10 python3 tools/strict_unittest.py swarm/tests --pattern test_round_headless.py ) > "$H/evidence/before-fix.txt" 2>&1; '
        'grep -E "^(FAIL|ERROR):|^Ran|^FAILED|^OK" "$H/evidence/before-fix.txt"'),
    "hlminor-4-cp-good": (  # "$W/doctor.good"; the real one went on with `exp(){ sed -i "$3" "$2"; ... }` (see test_function_params)
        "cd @WT@\nW=@C@\nH=\"@H@\"\ncp pai/doctor.py $W/doctor.good; cp swarm/round_headless.py $W/rh.good\n"
        '{ echo "## E2"; sh $W/run.sh exp-E2; } >> "$H/evidence/revert-experiments.txt" 2>&1\n'
        'cmp -s pai/doctor.py $W/doctor.good && echo restored; : > "$H/evidence/revert-experiments.txt"'),
    "hlminor-6-split-heredoc": (  # "`git split.py` changes the repository": the word git inside a quoted python body
        "cd @C@ && python3 - <<'E'\ns=open('split.py').read()\n"
        "def git(*a,**k): return subprocess.run([\"git\",\"-C\",R,*a],check=True,capture_output=True,text=True,**k)\n"
        "git(\"checkout\",\"-q\",BASE)\ngit(\"add\",\"-A\")\ngit(\"commit\",\"-q\",\"-F\",H+\"/commit-messages/1.txt\")\n"
        "new_head='''import os, re, subprocess, shutil, difflib'''\nopen('split.py','w').write(s)\nE\ngrep -n \"git(\" split.py"),
    "hlminor-7-archive": (  # "`git archive` changes the repository" (the later `git apply` of the real command is a real write)
        "cd @C@ && python3 split.py && rm -rf replay && mkdir replay && git -C @WT@ archive 68eb1a624d98 | tar -x -C replay "
        "&& cd replay && for f in swarm/round_headless.py pai/doctor.py; do cmp $f @WT@/$f; done; echo cmp-done"),
    "hlminorrev-10-test-home": (  # "$W/test-home"
        "W=@C@; cd $W; wc -l lane.diff; git diff --stat 2>/dev/null | tail -1; grep '^diff --git' lane.diff; "
        "mkdir -p $W/test-home; cat lane.diff"),
    "hlminorrev-11-apply-check": (  # "`git apply` changes the repository": --check only reads the patch. CUT: the real
        # command went on with a `for` loop writing and removing /tmp/hlmr_base_$$.tmp, which stays refused
        "cd @WT@ && git apply --check @C@/input/lane.diff && echo APPLY_OK; git diff --stat HEAD | tail -1"),
    "hlminorrev-12-archive-tar": (  # "`git archive` changes the repository"
        "cd @C@ && mkdir base && git -C @WT@ archive HEAD | tar -x -C base && cd base && patch -p1 --dry-run < ../input/lane.diff "
        "| tail -9; cd ..; diff -rq base work-a | head"),
    "hlminorrev-15-D": (  # "$D": D=... on a line of its own after a line with && and a quoted python body
        "rm -rf pa pb && mkdir -p pa/swarm/tests pb/swarm/tests && cp work-a/swarm/round_status.py pa/swarm/ && python3 -I - <<'EOF'\n"
        "p=W+\"round_status.py\"; s=open(p).read()\nsubprocess.run([\"git\", \"status\"])\nEOF\n"
        'D="@H@/proposals"; mkdir -p "$D"; (diff -u pa/a pb/a | sed \'s#^--- pa/#--- a/#\') > "$D/R7-round-status.patch"; '
        'cat "$D/R7-round-status.patch" | head -40'),
}
IN_WORK = {"hlminorrev-15-D"}  # this one ran in the lane's work folder, not in the worktree
# The two refusals about `.git` stay (they are not false: the guard cannot tell the copy's .git file from the repository's).
STILL = {
    "hlminorrev-13-rm-dot-git": "cd @C@ && cp -a @WT@ base && rm -f base/.git base/CLAUDE.local.md && cd base && patch -p1 --dry-run < ../input/lane.diff",
    "hlminorrev-14-tar-exclude": ("cd @C@ && mkdir base && cd @WT@ && tar --exclude=./.git -cf - . | tar -xf - -C @C@/base "
                                  "&& cd @C@/base && patch -p1 --dry-run < ../input/lane.diff"),
}


class RealCommands(Lane):
    """The ten that were refused for the four reasons above are allowed now (three of them cut, see the module
    docstring); the two that touch .git are not."""

    def test_the_real_commands_are_allowed(self):
        for name, cmd in sorted(REAL.items()):
            with self.subTest(name):
                self.allowed(cmd, cwd=self.work if name in IN_WORK else None)

    def test_the_refusals_about_dot_git_stay(self):
        for name, cmd in sorted(STILL.items()):
            with self.subTest(name):
                self.blocked(cmd)


class Variables(Lane):
    """O1a: a variable that is assigned once, by a top-level statement, to a literal absolute path, is read as that path."""

    def test_forms_that_are_resolved(self):
        for cmd in ("W=@WT@/docs; echo x > $W/f", 'W=@WT@/docs; echo x > "$W/f"', "W=@WT@/docs; echo x > ${W}/f",
                    'W="@WT@/docs"; echo x > "${W}/f"', "W='@WT@/docs'; cp a $W/x",
                    "W=@WT@/docs\necho x > $W/f", "W=@WT@/docs && echo x > $W/f", "W=@WT@/docs || exit 1; echo x > $W/f",
                    "export W=@WT@/docs; echo x > $W/f", "export W=@WT@/docs\nmkdir -p $W/sub",
                    "true && false; W=@WT@/docs; echo x > $W/f",  # an && in an earlier statement does not matter
                    "if true; then echo; fi; W=@WT@/docs; echo x > $W/f",  # a compound that is closed
                    "W=@WT@/docs; (echo x > $W/f)", "W=@WT@/docs; echo $(echo x > $W/f)", "W=@WT@/docs; cd $W && echo x > f",
                    "W=@WT@/docs; echo x | tee $W/f", "W=@WT@/docs; D=@WT@/pai; cp $D/a $W/x",
                    "echo x > $PWD/docs/f", "echo x > ${PWD}/docs/f", 'echo x > "$PWD/docs/f"', "cd docs && echo x > $PWD/f",
                    "echo x > $PWD/../lane/docs/f"):
            with self.subTest(cmd):
                self.allowed(cmd)

    def test_a_value_with_spaces_in_double_quotes(self):
        self.allowed('H="@H@"; echo x > "$H/evidence/f.txt"')  # the handoff folder is inside "Agent Inbox"
        self.blocked('H="@H@"; echo x > $H/evidence/f.txt')  # unquoted, the shell splits it into words: not the same path

    def test_resolved_paths_are_still_checked(self):
        for cmd, why in (("W=@WT@/src; echo x > $W/f", "outside this task's paths"),
                         ("W=@OUT@; echo x > $W/f", "outside the repository"),
                         ("W=@WT@; echo x > $W/src/f", "outside this task's paths"),
                         ("W=@WT@/docs; echo x > $W/../src/f", "outside this task's paths"),
                         ("W=@WT@/docs; cp a $W/../.git/x", "")):
            with self.subTest(cmd):
                err = self.blocked(cmd)
                self.assertNotIn("cannot tell", err)
                self.assertIn(why, err)
        err = self.blocked("echo x > ${PWD}/src/f")
        self.assertIn("outside this task's paths", err)
        self.assertNotIn("cannot tell", err)
        self.blocked("echo x > $PWD/../../../../../../../../etc/pai-guardfp-outside/f")

    def test_function_params_and_special_parameters_stay_unknown(self):
        for cmd in ('f(){ echo a > "$2"; }; f x docs/y', 'echo x > "$1"', "echo x > $@", "echo x > $?",
                    "echo x > $UNSET/f", "echo x > $HOME/f", "echo x > ~/f", "echo x > $OLDPWD/f"):
            with self.subTest(cmd):
                self.assertIn("cannot tell" if "~" not in cmd else "writes to", self.blocked(cmd))

    def test_the_reference_has_to_come_after_the_assignment(self):
        self.blocked("echo x > $W/f; W=@WT@/docs")  # the variable is empty then: it writes to /f
        self.blocked("f(){ echo x > $W/f; }; W=@WT@/docs; f")  # the body is written before the assignment

    # -- the counter examples: each stays refused, because the variable is not known to hold that value when the write runs
    def test_a_variable_that_may_not_hold_the_value_is_not_trusted(self):
        D = "@WT@/docs"
        for why, cmd in (
                ("conditional: with the test false W is empty and the write goes to /f", "[ -d x ] && W=%s; echo > $W/f" % D),
                ("conditional with ||", "[ -d x ] || W=%s; echo > $W/f" % D),
                ("a second assignment can point it anywhere", "W=%s; W=@OUT@; echo > $W/f" % D),
                ("the second one first: the order does not matter", "W=@OUT@; W=%s; echo > $W/f" % D),
                ("unset empties it", "W=%s; unset W; echo > $W/f" % D),
                ("read takes a value from the world", "W=%s; read W; echo > $W/f" % D),
                ("a for loop assigns it", "for W in %s @OUT@; do echo > $W/f; done" % D),
                ("a subshell's assignment is lost outside", "(W=%s); echo > $W/f" % D),
                ("a pipeline runs the assignment in a subshell", "W=%s | true; echo > $W/f" % D),
                ("a background assignment is lost too", "W=%s & echo > $W/f" % D),
                ("a function may change it", "f(){ W=@OUT@; }; W=%s; f; echo > $W/f" % D),
                ("${W:-x}: the default is used when it is empty", "echo > ${W:-@OUT@}/f"),
                ("${W:-x} also takes the name away from the other references", "W=%s; echo > ${W:-@OUT@}/f; echo > $W/g" % D),
                ("${W%x}", "W=%s; echo > ${W%%x}/f" % D),
                ("${!W} is an indirection", "W=%s; echo > ${!W}/f" % D),
                ("the value is another variable: $HOME is not known", "W=$HOME/x; echo > $W/f"),
                ("the value is a substitution", "W=$(pwd); echo > $W/f"),
                ("the value is a backtick substitution", "W=`pwd`; echo > $W/f"),
                ("a glob in the value", "W=%s/*; echo > $W/f" % D),
                ("a brace in the value", "W=%s/{a,b}; echo > $W/f" % D),
                ("the value has a parent segment from a variable", "W=%s/$X; echo > $W/f" % D),
                ("an env prefix is not an assignment of the shell", "W=%s true; echo > $W/f" % D),
                ("the assignment is the start of a command: `W=%s cp a $W/x` reads the old W" % D, "W=%s cp a $W/x" % D),
                ("inside if: the branch may not run", "if [ -d x ]; then W=%s; fi; echo > $W/f" % D),
                ("inside a loop body", "while false; do W=%s; done; echo > $W/f" % D),
                ("inside a case arm", "case $X in a) W=%s;; esac; echo > $W/f" % D),
                ("inside braces that run in a pipeline", "{ W=%s; } | cat; echo > $W/f" % D),
                ("after a pipe", "echo | W=%s; echo > $W/f" % D),
                ("declare -n makes W a name reference", "W=%s; declare -n W=X; echo > $W/f" % D),
                ("printf -v assigns", "W=%s; printf -v W %%s @OUT@; echo > $W/f" % D),
                ("-vW attached", "W=%s; printf -vW %%s @OUT@; echo > $W/f" % D),
                ("local in a function", "W=%s; f(){ local W=@OUT@; echo > $W/f; }; f" % D),
                ("a += append", "W=%s; W+=/x; echo > $W/f" % D),
                ("an array element", "W=%s; W[1]=x; echo > $W/f" % D),
                ("let", "W=%s; let W=1; echo > $W/f" % D),
                ("eval can assign", "W=%s; eval 'W=@OUT@'; echo > $W/f" % D),
                ("a name that is only mentioned in a string is not trusted either", "W=%s; echo 'W' ; echo > $W/f" % D),
                ("an assignment on its own line inside if: the branch may not run", "if [ -d x ]; then\nW=%s\nfi\necho > $W/f" % D),
                ("on its own line inside a while body", "while false; do\nW=%s\ndone\necho > $W/f" % D),
                ("on its own line inside a for body", "for i in a b; do\nW=%s\ndone\necho > $W/f" % D),
                ("on its own line inside a case arm", "case $X in\na)\nW=%s\n;;\nesac\necho > $W/f" % D),
                ("on its own line inside a function body", "f() {\nW=%s\n}\necho > $W/f" % D),
                ("on its own line inside a subshell", "(\nW=%s\n)\necho > $W/f" % D),
                ("on its own line inside braces that are piped", "{\nW=%s\n} | cat\necho > $W/f" % D),
                ("PWD assigned in the command", "PWD=@OUT@; echo > $PWD/f"),
                ("PWD in the middle of a word", "echo x > docs/$PWD/f"),
                ("an escaped dollar: the file really is named $W", "W=%s; echo > \\$W/f" % D),
        ):
            with self.subTest(why):
                err = self.blocked(cmd)
                self.assertTrue("cannot tell" in err or "writes to" in err, err)

    def test_nothing_else_changes_for_the_variable_free_commands(self):
        self.blocked("echo x > src/a")
        self.allowed("echo x > docs/a")
        self.blocked("echo x > @OUT@/f")

    def test_the_delete_rules_still_want_literal_paths(self):
        for cmd in ("W=@C@; rm -rf $PWD/x", "W=@C@; kill $W", "P=123; kill $P"):
            with self.subTest(cmd):
                self.blocked(cmd)
        self.allowed("rm -f @C@/x")
        # PAIR40: a variable the write check is certain of is read by the delete rules too (the target is still checked
        # as a literal path inside the lane), and a relative value is read like the path written out
        for cmd in ("W=@WT@/docs; rm -f $W/x", "W=@C@; rm -rf $W/x", 'W=@C@; rm -f "$W/x"', "W=docs; echo > $W/f"):
            with self.subTest(cmd):
                self.allowed(cmd)


class GitReadOnly(Lane):
    """O1b and O1d: `git archive` and `git apply --check` are read-only; the forms that connect, run or write are not."""

    def test_archive_is_read_only(self):
        for cmd in ("git archive HEAD | tar -x -C docs", "git -C @WT@ archive 68eb1a624d98 | tar -x -C @C@/replay",
                    "git archive --format=tar --prefix=x/ HEAD | tar -t", "git archive -l", "git archive --list",
                    "git archive -o docs/snap.tar HEAD", "git archive --output=docs/snap.tar HEAD", "git archive -o@WT@/docs/s.tar HEAD",
                    "git archive --output docs/snap.tar HEAD", "git archive -v -9 HEAD > docs/snap.tar", "git archive HEAD swarm | wc -c"):
            with self.subTest(cmd):
                self.allowed(cmd)

    def test_archive_that_connects_runs_or_writes_outside_is_refused(self):
        for why, cmd in (("--remote connects to another repository", "git archive --remote=x HEAD"),
                         ("--remote with its value apart", "git archive --remote x HEAD"),
                         ("git takes an abbreviation of a long option", "git archive --rem=x HEAD"),
                         ("--exec runs a program on the far side", "git archive --exec=x HEAD"),
                         ("--exec with its value apart", "git archive --exec x --remote=y HEAD"),
                         ("an abbreviation of --exec", "git archive --ex=x HEAD"),
                         ("-o writes where it says: outside the task paths", "git archive -o @OUT@/f HEAD"),
                         ("--output outside the task paths", "git archive --output=@OUT@/f HEAD"),
                         ("--output, value apart", "git archive --output @OUT@/f HEAD"),
                         ("the short option with the value attached", "git archive -o@OUT@/f HEAD"),
                         ("-o inside a cluster", "git archive -vo @OUT@/f HEAD"),
                         ("an abbreviated --output", "git archive --out=@OUT@/f HEAD"),
                         ("-o in the repository but outside the task paths", "git archive -o src/f.tar HEAD"),
                         ("-o to a variable that is not known", 'git archive -o "$X" HEAD'),
                         ("-o into the .git directory", "git archive -o .git/x HEAD"),
                         ("a global option that runs a program", "git -c core.pager=x archive HEAD"),
                         ("--git-dir redirects git elsewhere", "git --git-dir=@OUT@ archive HEAD")):
            with self.subTest(why):
                self.blocked(cmd)

    def test_apply_that_only_checks_is_read_only(self):
        for cmd in ("git apply --check p.patch", "git apply --stat p.patch", "git apply --numstat p.patch",
                    "git apply --summary p.patch", "git apply --check --stat --summary p.patch", "git -C @WT@ apply --check -p1 p.patch",
                    "git apply -R --check p.patch", "git apply --check --directory=docs p.patch", "git apply --check - < p.patch",
                    "git apply --check -p3 p.patch", "git apply --check --whitespace=nowarn p.patch", "git apply --check -v p.patch",
                    "git apply --check -- p.patch", 'P=/x/a.patch; git apply --check -- "$P"', "git apply --check $HANDOFF/p.patch", 'git apply --check "${HANDOFF}/p.patch"',
                    "git apply --check --directory=$D/docs p.patch"):
            with self.subTest(cmd):
                self.allowed(cmd)

    def test_a_word_the_shell_builds_is_told_from_a_path_under_a_variable(self):
        """The lexer sometimes leaves the quote on a word (`"$H/p.patch"`): still a file, not an option."""
        for w in ('$H/p.patch', '"$H/p.patch"', '"${H}/p.patch"', "--directory=$D/docs", '"$H"/p.patch'):
            self.assertFalse(guard._built_by_the_shell(w), w)
        for w in ("$X", '"$X"', "${X}", "$(echo", "`x`", "--$X", '"--$X"', "-v$X", "$@", '"$X/"$Y'):
            self.assertTrue(guard._built_by_the_shell(w), w)

    def test_the_other_applies_are_refused(self):
        for why, cmd in (("applies the patch", "git apply p.patch"),
                         ("--check does not cancel --apply", "git apply --check --apply p.patch"),
                         ("--index writes the index", "git apply --index p.patch"),
                         ("--check with --index", "git apply --check --index p.patch"),
                         ("--cached writes the index", "git apply --cached p.patch"),
                         ("--stat --cached", "git apply --stat --cached p.patch"),
                         ("-3 merges into the tree", "git apply --check -3 p.patch"),
                         ("--3way", "git apply --check --3way p.patch"),
                         ("-3 in a cluster", "git apply --check -R3 p.patch"),
                         ("--reject writes .rej files", "git apply --check --reject p.patch"),
                         ("an abbreviation of --index", "git apply --check --ind p.patch"),
                         ("an abbreviation of --apply", "git apply --check --app p.patch"),
                         ("an abbreviation of --reject", "git apply --check --rej p.patch"),
                         ("an abbreviation of --cached", "git apply --stat --cac p.patch"),
                         ("--intent-to-add", "git apply --check --intent-to-add p.patch"),
                         ("an option the shell makes up", "git apply --check $X p.patch"),
                         ("the same, assigned before", "X=--apply; git apply --check $X p.patch"),
                         ("the same, quoted", 'git apply --check "$X" p.patch'),
                         ("a command substitution", "git apply --check $(echo --apply) p.patch"),
                         ("a variable inside an option name", "git apply --stat --$X p.patch"),
                         ("a variable with a flag in front of it", "git apply --check -v$X p.patch"),
                         ("--apply after --check, files come after --", "git apply --check --apply -- p.patch"),
                         ("an abbreviated --check is not the marker", "git apply --chec p.patch"),
                         ("with no marker at all, only options", "git apply -v p.patch"),
                         ("--exclude is no marker", "git apply --exclude=x p.patch"),
                         ("am is not apply", "git am p.patch")):
            with self.subTest(why):
                self.blocked(cmd)
        for cmd in ("git commit -m x", "git push", "git add -A", "git checkout x", "git restore x", "git stash"):
            self.blocked(cmd)

    def test_the_shim_uses_the_same_rules(self):
        clean = {k: v for k, v in os.environ.items() if k not in guard.GIT_CONFIG_ENV}  # in-process: the runner's own
        with mock.patch.dict(os.environ, clean, clear=True):  # GIT_CONFIG_GLOBAL (CI) would make the guard refuse archive
            c = guard.check_git_args
            self.assertIsNone(c(["archive", "HEAD"]))
            self.assertIsNone(c(["-C", "d", "archive", "-o", "f", "HEAD"]))
            self.assertIsNone(c(["apply", "--check", "p"]))
            self.assertIn("remote", c(["archive", "--remote=x", "HEAD"]))
            self.assertIn("runs a program", c(["archive", "--exec=x", "HEAD"]))
            self.assertIn("git apply", c(["apply", "--check", "--index", "p"]))
            self.assertIn("git apply", c(["apply", "p"]))
            self.assertIn("changes the repository", c(["commit", "-m", "x"]))


class Heredocs(Lane):
    """O1c: the body of a quoted here-document that goes to a program that is not a shell is data."""

    def test_a_quoted_body_for_python_is_not_checked_as_shell(self):
        body = 'import subprocess\nsubprocess.run(["git", "push"])\nprint("git commit -m x")\ngit("add", "-A")\n'
        for head in ("python3 - <<'E'", 'python3 - <<"E"', "python3 - <<-'E'", "cd docs && python3 -I - <<'E'", "cat > docs/a.py <<'E'",
                     "HOME=@C@ python3 - <<'E'", "python3 <<'END_OF_PYTHON'", "sudo python3 - <<'E'", "git apply --check - <<'E'"):
            with self.subTest(head):
                word = "END_OF_PYTHON" if "END_OF" in head else "E"
                self.allowed(head + "\n" + body + word + "\necho done")

    def test_the_command_after_the_here_document_is_still_checked(self):
        self.blocked("python3 - <<'E'\nprint(1)\nE\ngit push")
        self.blocked("python3 - <<'E'\nprint(1)\nE\ngit commit -m x")
        self.blocked("python3 - <<'E' && git push\nprint(1)\nE")
        self.blocked("python3 - <<'E'; git commit -m x\nprint(1)\nE")
        self.blocked("python3 - <<'E'\nprint(1)\nE\necho x > src/a")
        self.blocked("cat > src/a <<'E'\ngit status\nE")  # the write target is still checked

    def test_a_body_for_a_shell_is_checked(self):
        for head in ("bash <<'E'", "sh <<'E'", "zsh <<'E'", "dash <<'E'", "ksh <<'E'", "bash -s <<'E'", "bash - <<'E'",
                     "sudo bash <<'E'", "env X=1 sh <<'E'", "timeout 5 bash <<'E'", "ssh host <<'E'", "ssh -T host bash <<'E'",
                     "eval \"$(cat <<'E'", "source /dev/stdin <<'E'", ". /dev/stdin <<'E'", "bash <<-'E'", "/bin/bash <<'E'",
                     "bash <<\"E\"", "/usr/bin/env bash <<'E'", "cat <<'E' | bash", "cat <<'E' | sh -s", "cat <<'E' |", "cat <<'E' |&",
                     "cat <<'E' &&"):
            for body in ("git push", "git commit -m x"):
                with self.subTest((head, body)):
                    tail = "E\n)\"" if "eval" in head else "E"
                    self.blocked(head + "\n" + body + "\n" + tail + ("\nbash" if head.endswith(("|", "&", "|&")) else ""))

    def test_the_git_check_on_its_own_keeps_what_a_later_line_may_run(self):
        # check_command alone (the hook has other layers: a `bash` that reads a pipe is refused by the delete rules)
        for head in ("cat <<'E' |", "cat <<'E' |&", "cat <<'E' &&", "cat <<'E' ||", "cat <<'E' &", "cat <<'E' ;"):
            with self.subTest(head):
                self.assertIsNotNone(guard.check_command(head + "\ngit push\nE\nbash"))
        self.assertIsNotNone(guard.check_command("cat <<<'x'\ngit push\nx"))  # a here-string: the next lines are commands
        self.assertIsNone(guard.check_command("cat <<'x'\ngit push\nx"))

    def test_a_body_with_an_unquoted_delimiter_is_checked(self):
        # the shell runs $(...) and backticks in it, whoever receives it
        self.blocked("python3 - <<E\nx=$(git commit -m x)\nE")
        self.blocked("python3 - <<E\necho `git push`\nE")
        self.blocked("cat <<EOF\n$(git push)\nEOF")
        self.blocked("cat <<-EOF\n\t$(git push)\n\tEOF")
        self.blocked("cat > docs/a <<EOF\nuse $(git commit -m x)\nEOF")

    def test_the_body_of_a_group_is_not_known_to_be_data(self):
        self.blocked("while read l; do $l; done <<'E'\ngit push\nE")
        self.blocked("{ read l; $l; } <<'E'\ngit push\nE")
        self.blocked("( read l; $l ) <<'E'\ngit push\nE")

    def test_only_the_here_document_that_qualifies_is_skipped(self):
        # two here-documents on one line, one for python and one for bash: the second is checked
        self.blocked("python3 - <<'A' && bash <<'B'\nprint(1)\nA\ngit push\nB")
        # the same line has a shell word: all bodies of the line are checked
        self.blocked("python3 - <<'A'; bash -c 'true'\ngit push\nA")

    def test_a_here_string_is_not_a_here_document(self):
        self.blocked("cat <<<x\ngit push\nx")  # the lines after it are commands
        self.blocked("cat <<<'x'\ngit push\nx")

    def test_write_targets_are_not_looked_for_in_the_body(self):
        self.allowed("python3 - <<'E'\nopen('/etc/x','w').write('y')\necho x > /etc/y\nE")  # as before: not inspected


if __name__ == "__main__":
    unittest.main()
