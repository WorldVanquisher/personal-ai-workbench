"""The minors the guard reviews left (PAIR7 guardmin), each pinned by a command that went through the hook:

  G1  IFS changed in the command: an unquoted `$W` is split into words, so no variable is replaced by its value;
  G2  `git apply --build-fake-ancestor FILE` writes FILE: it is not a read-only apply;
  G3  a variable that holds a path with a `.git` segment (a nested repository) is refused like the literal path;
  G4  `git apply` in a scratch copy is trusted only with no GIT_* in the command and not as `git --git-dir=... apply` / `git-apply`;
  G5  four false refusals of a `git archive` command: the word `source` in a quoted argument, `env A=1 prog $X`, `$x=` inside an
      echo/python string; what stays refused (a real `source f`, `env $V=1`, `GIT_*=` anywhere) is listed too;
  G6  a here-document body that a shell runs is checked for writes; a backslash-newline continuation is joined before any check.

The commands are the shape of the real ones; the second half of each class is what must stay refused. The delete, kill and tmux
rules are not touched here."""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
from test_guard_false_refusals2 import Lane2  # noqa: E402
import guard  # noqa: E402


class G1Ifs(Lane2):
    def test_a_changed_ifs_stops_the_replacement(self):
        for cmd in ("W=@C@; IFS=/; cp a $W/x", "IFS=/; W=@C@; cp a $W/x", "W=@C@; export IFS=/; cp a $W/x",
                    "W=@C@\nIFS=/\ncp a $W/x", "W=@C@; IFS= ; cp a $W/x", "W=@C@; IFS=$'\\n' cp a $W/x"):
            with self.subTest(cmd):
                self.assertIn("cannot tell", self.blocked(cmd))

    def test_without_ifs_the_same_command_is_allowed(self):
        self.allowed("W=@C@; cp a $W/x")
        self.allowed("W=@C@; echo VERIFY > $W/x")  # a name that only ends in IFS-like letters is not IFS
        self.allowed("W=@C@; cp a $W/x; echo NOTIFS=1")


class G2FakeAncestor(Lane2):
    def test_build_fake_ancestor_is_a_write(self):
        for cmd in ("git apply --check --build-fake-ancestor=@OUT@/f p.patch", "git apply --check --build-fake-ancestor @OUT@/f p.patch",
                    "git apply --build-fake-ancestor=@C@/f p.patch", "git apply --stat --build-fake-ancestor @C@/f p.patch",
                    "git apply --check --build-fake=@OUT@/f p.patch"):
            with self.subTest(cmd):
                self.blocked(cmd)
                self.blocked(cmd, cwd=os.path.join(self.work, "replay"))  # also in a scratch copy

    def test_the_plain_check_is_still_allowed(self):
        self.allowed("git apply --check p.patch")
        self.allowed("git apply --stat -p1 p.patch")


class G3NestedGit(Lane2):
    def setUp(self):
        super().setUp()
        os.makedirs(os.path.join(self.wt, "swarm", "inner", ".git"))

    def test_a_variable_with_a_dot_git_segment_is_refused(self):
        for cmd in ("W=@WT@/swarm/inner/.git; echo x > $W/config", "W=@WT@/swarm/inner/.git; echo x > ${W}/config",
                    "W=@WT@/swarm/inner; echo x > $W/.git/config", "W=@WT@/swarm; S=$W/inner/.git; W=@WT@/swarm; echo x > $S/config",
                    "W=@WT@/swarm/inner/.git; cp a $W/config", "W=@WT@/swarm/inner/.git; tee $W/config"):
            with self.subTest(cmd):
                self.blocked(cmd)

    def test_the_literal_path_is_refused_and_look_alikes_are_not(self):
        self.blocked("echo x > @WT@/swarm/inner/.git/config")
        self.allowed("W=@WT@/swarm/inner; echo x > $W/.gitignore")
        self.allowed("W=@WT@/swarm/inner; echo x > $W/f.git")
        self.allowed("W=@WT@/swarm/inner; echo x > $W/x.git/f")


class G4ApplyOk(unittest.TestCase):
    """The two conditions `not git_env and not dashed` of the scratch-copy exception, through check_command itself (a GIT_ command
    is refused earlier by scratch_applies, so only a stub that claims it is trusted shows that these two conditions hold alone)."""

    def trusted(self, *args):
        return lambda: {tuple(args)}

    def test_stub_alone_lets_a_plain_apply_through(self):
        self.assertIsNone(guard.check_command("git apply p.patch", apply_ok=self.trusted("apply", "p.patch")))

    def test_a_git_assignment_in_the_command_ends_the_trust(self):
        self.assertIsNotNone(guard.check_command("GIT_DIR=x git apply p.patch", apply_ok=self.trusted("apply", "p.patch")))
        self.assertIsNotNone(guard.check_command("env GIT_WORK_TREE=x git apply p.patch", apply_ok=self.trusted("apply", "p.patch")))

    def test_the_git_dir_option_and_the_dashed_form_are_never_trusted(self):
        self.assertIsNotNone(guard.check_command("git --git-dir=x apply p.patch", apply_ok=self.trusted("--git-dir=x", "apply", "p.patch")))
        self.assertIsNotNone(guard.check_command("git -C x apply p.patch", apply_ok=self.trusted("-C", "x", "apply", "p.patch")))
        self.assertIsNotNone(guard.check_command("git-apply p.patch", apply_ok=self.trusted("apply", "p.patch")))

    def test_through_the_hook_in_a_scratch_copy(self):
        class T(Lane2):
            def runTest(self):
                pass
        t = T()
        t.setUp()
        try:
            rep = os.path.join(t.work, "replay")
            t.allowed("git apply p.patch", cwd=rep)
            t.blocked("GIT_DIR=@C@/x git apply p.patch", cwd=rep)
            t.blocked("git --git-dir=@C@/x apply p.patch", cwd=rep)
            t.blocked("git-apply p.patch", cwd=rep)
        finally:
            t.doCleanups()


class G5FalseRefusals(Lane2):
    ARCH = "; git archive --format=tar HEAD"

    def test_these_four_are_allowed_now(self):
        for why, cmd in (
                ("a quoted word `source` is text", "grep -n 'source' README.md" + self.ARCH),
                ("the same, double quotes", 'grep -n "eval" README.md' + self.ARCH),
                ("env prefix, then a program whose argument is a variable", "env FOO=1 python3 -c 'print(1)' $X " + self.ARCH),
                ("a `$x=` in a python string", "python3 -c \"print('$x=1')\"" + self.ARCH),
                ("a `$a=$b` in an echo", 'echo "$a=$b"' + self.ARCH)):
            with self.subTest(why):
                self.allowed(cmd)

    def test_what_makes_git_archive_unsafe_is_still_refused(self):
        for why, cmd in (
                ("a real source", "source f" + self.ARCH),
                ("a quoted real source (quotes do not hide the word)", "'source' f" + self.ARCH),
                ("a nested source", "sh -c 'source f'" + self.ARCH),
                ("a word hidden by quotes", "sou''rce f" + self.ARCH),
                ("eval of a variable", 'eval "$x"' + self.ARCH),
                ("env with a name from a variable", "env $V=1 true" + self.ARCH),
                ("env with a command from a variable", "env FOO=1 $V true" + self.ARCH),
                ("env -u then a variable", "env -u X $V true" + self.ARCH),
                ("export of a name from a variable", "export $V=1" + self.ARCH),
                ("a variable name as assignment", "$V=1 true" + self.ARCH),
                ("after an unknown carrier", 'sudo "$V=1" true' + self.ARCH),
                ("a `$x=` in a string of a program the guard does not know", "run-it \"$x=1\"" + self.ARCH),
                ("a GIT_ assignment inside a quoted text stays refused", "grep -n 'GIT_DIR=x' f" + self.ARCH),
                ("GIT_CONFIG as a word", "echo GIT_CONFIG_COUNT" + self.ARCH)):
            with self.subTest(why):
                self.assertIn("git archive", self.blocked(cmd))

    def test_a_python_string_with_a_semicolon_is_not_an_exemption(self):
        self.blocked("python3 -c \"import os; os.system('$V=1 git archive HEAD')\"" + self.ARCH)

    def test_the_reason_for_each_remaining_refusal_is_given(self):
        # (a) a GIT_* name anywhere is refused on purpose: a text can be written to a file and read in later, and nothing
        # here parses the shell far enough to tell a printed name from an assigned one
        self.assertIn("GIT_", self.blocked("echo 'GIT_X=1' > @C@/e" + self.ARCH))


class G6Heredoc(Lane2):
    def test_a_body_that_a_shell_runs_is_checked_for_writes(self):
        for why, cmd in (
                ("ssh", "ssh host <<'E'\necho x > @OUT@/f\nE"),
                ("source /dev/stdin", "source /dev/stdin <<'E'\necho x > @OUT@/f\nE"),
                ("dot /dev/stdin", ". /dev/stdin <<'E'\necho x > @OUT@/f\nE"),
                ("bash /dev/stdin", "bash /dev/stdin <<'E'\necho x > @OUT@/f\nE"),
                ("a pipe to a shell", "cat <<'E' | sh\necho x > @OUT@/f\nE"),
                ("an unquoted body with a substitution", "cat <<E\n$(echo x > @OUT@/f)\nE"),
                ("an unquoted body with a backtick", "cat <<E > @C@/f\n`echo x > @OUT@/f`\nE"),
                ("eval of a here-document", "eval \"$(cat <<'E'\necho x > @OUT@/f\nE\n)\""),
                ("a shell reading a here-document", "bash <<'E'\necho x > @OUT@/f\nE"),
                ("sh -s", "sh -s <<EOF\necho x > @OUT@/f\nEOF")):
            with self.subTest(why):
                self.blocked(cmd)

    def test_bodies_that_are_data_stay_allowed(self):
        self.allowed("python3 - <<'E'\nopen('@OUT@/f','w')\nprint('echo x > @OUT@/f')\nE")
        self.allowed("cat > @C@/f <<'E'\necho x > @OUT@/f\nE")
        self.allowed("cat <<EOF > @C@/f\nplain text > @OUT@/f\nEOF")
        self.allowed("cat <<EOF > @C@/f\n$(date)\nEOF")
        self.allowed("ssh host <<'E'\necho x > @C@/f\nE")  # a shell body that writes inside the lane

    def test_a_continuation_is_joined(self):
        for why, cmd in (
                ("git push", "true; \\\ngit push"), ("git commit", "true && \\\ngit commit -m x"),
                ("git after the word git", "git \\\npush"),
                ("sed -i outside", "sed -i \\\n 's/a/b/' @OUT@/f"),
                ("redirect target outside", "echo a \\\n> @OUT@/f"), ("a path cut in two", "echo x > @OUT@/\\\nf")):
            with self.subTest(why):
                self.blocked(cmd)

    def test_a_continuation_that_is_not_one_is_not_joined(self):
        # `\\` is a literal backslash: the newline after it ends the command, so `git push` is a command of its own
        self.blocked("echo a \\\\\ngit push")
        # a quoted here-document keeps a backslash at the end of a line, and the end marker after it still ends the body
        self.blocked("cat <<'E' > @C@/f\nline \\\nE\ngit push")

    def test_a_continuation_in_a_legitimate_command(self):
        self.allowed("cp a \\\n @C@/x")
        self.allowed("cp a @C@/x \\\n 2>&1")
        self.allowed("echo x > @C@/\\\nf")


if __name__ == "__main__":
    unittest.main()
