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
quoted body any more, and before the fix it was those lines that were refused).

The second half is the other direction: each command there has to stay refused, with the reason it is dangerous.
A value that would be fine if substituted (a folder inside the task paths) is used on purpose, so a block here means the
guard did not trust the variable, not that the folder was outside."""
import json
import os
import subprocess
import sys
import tempfile
import unittest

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
        env = dict(os.environ, TMPDIR=self.base)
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
                    "git apply --check -p3 p.patch", "git apply --check --whitespace=nowarn p.patch", "git apply --check -v p.patch"):
            with self.subTest(cmd):
                self.allowed(cmd)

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
                         ("an abbreviated --check is not the marker", "git apply --chec p.patch"),
                         ("with no marker at all, only options", "git apply -v p.patch"),
                         ("--exclude is no marker", "git apply --exclude=x p.patch"),
                         ("am is not apply", "git am p.patch")):
            with self.subTest(why):
                self.blocked(cmd)
        for cmd in ("git commit -m x", "git push", "git add -A", "git checkout x", "git restore x", "git stash"):
            self.blocked(cmd)

    def test_the_shim_uses_the_same_rules(self):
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
