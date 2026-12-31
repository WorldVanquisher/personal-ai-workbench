"""Six more false refusals of the guard, seen in real headless runs of 2026-12-08 (the second batch), and what must still be
refused. Same hook and lane shape as test_guard_false_refusals.py (`pai round launch`: JSON on stdin, exit 2 blocks).

  R1  a variable that holds another variable plus a literal tail (`W=/abs; S=$W/split; ... > $S/x`);
  R2  a quoted literal variable (`H="/abs/Agent Inbox/x"`) was refused when `%H` (a date format) is somewhere in the command:
      the "name appears nowhere else" check counted the H of `%H` as a mention of the variable;
  R3  `cd "$H"` and then a relative path (same cause as R2 in the real command; the cd itself was fine);
  R4  `$$` (and `$PPID`) in the last path segment (`> /tmp/gar-red.$$`): only digits, the directory part is literal;
  R5  `cp a b 2>/dev/null`: the `2` of `2>` was read as the last operand of cp, "writes to 2";
  R6  `cd $W/replay && git apply ../p1.patch` in a scratch copy that is not in any git repository.

The REAL commands are the ones of the runs with the paths replaced by folders of the same shape. The second half of each class is
what has to stay refused, with the reason it is dangerous. The delete, kill and tmux rules are not touched (one test says so)."""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from test_guard_false_refusals import Lane  # noqa: E402


class Lane2(Lane):
    def setUp(self):
        super().setUp()
        with open(os.path.join(self.wt, ".git"), "w") as f:  # a worktree has a .git file
            f.write("gitdir: %s/.git/worktrees/lane\n" % self.base)
        os.makedirs(os.path.join(self.work, "replay", "swarm"))  # a scratch copy: no .git anywhere above it
        os.makedirs(os.path.join(self.work, "bare", "sub"))
        with open(os.path.join(self.work, "bare", ".git"), "w") as f:
            f.write("gitdir: %s/.git\n" % self.wt)


class Real(Lane2):
    def test_r1_a_variable_from_a_variable(self):
        self.allowed("W=@C@; S=$W/split; mkdir -p $S && echo x > $S/x; cp a \"$S/y\"")
        self.allowed("W=@C@\nS=\"$W/split\"\necho x > ${S}/x")
        self.allowed("W=@C@; S=${W}/a/b; echo x > $S/x")

    def test_r2_a_quoted_literal_path_variable_with_a_date_format_in_the_command(self):
        self.allowed("H=\"@H@\"\ncat > \"$H/RESULTS.md\" <<'EOF'\n# results\nEOF\n"
                     "date '+%Y-%m-%d %H:%M' > \"$H/DONE\"; cat \"$H/DONE\"")

    def test_r3_cd_to_a_literal_variable_then_a_relative_path(self):
        self.allowed("H=\"@H@\"; W=@C@\ncd \"$H\"\nprintf x > evidence/P3-GAR-001.txt\n"
                     "date '+%H:%M' > evidence/t.txt")
        self.allowed("W=@C@; S=$W/replay; cd \"$S\" && echo x > swarm/f.txt")

    def test_r4_dollar_dollar_in_the_last_segment(self):
        self.allowed("echo x > /tmp/gar-red.$$")
        self.allowed("echo x > @WT@/docs/f.$$; echo y >> @WT@/docs/f.$$.log")
        self.allowed("cp a /tmp/gar-red.$PPID; echo x > /tmp/$$/x")

    def test_r5_a_file_descriptor_before_a_redirection_is_not_an_operand(self):
        self.allowed("mkdir -p @C@/tt && cp a @C@/tt/ 2>/dev/null; ls")
        self.allowed("cp a @C@/tt/b 2>&1 | tail -3")
        self.allowed("cp a @C@/tt/b 2> /dev/null")
        self.allowed("cp a @C@/tt/b 2>@C@/err.log")
        self.blocked("cp a @OUT@/b 2>/dev/null")  # the real target is still checked
        self.blocked("cp a b 2>@OUT@/err.log")  # and so is the target of the redirection of fd 2
        self.blocked("cp a 2 >@OUT@/x")  # `2` with a space is an operand: here it is not at all the last one, the redirect is

    def test_r6_git_apply_in_a_scratch_copy_outside_any_repository(self):
        self.allowed("cd replay && git apply --check ../p1.patch && git apply ../p1.patch && git apply --check ../p2.patch "
                     "&& git apply ../p2.patch && echo REPLAY-APPLIED", cwd=self.work)
        self.allowed("W=@C@; cd $W/replay && git apply ../p1.patch", cwd=self.work)
        self.allowed("git apply -p1 --whitespace=nowarn ../p1.patch", cwd=os.path.join(self.work, "replay"))


class Still(Lane2):
    """Each of these has to stay refused, and the reason is what makes it dangerous."""

    # -- R1
    def test_r1_the_chain_is_trusted_only_when_every_link_is_certain(self):
        W = "@C@"
        for why, cmd in (
                ("W assigned twice: S holds the first, the write goes by the second", "W=%s; S=$W/s; W=@OUT@; echo > $S/x" % W),
                ("W assigned twice, the other order", "W=@OUT@; W=%s; S=$W/s; echo > $S/x" % W),
                ("S assigned twice", "W=%s; S=$W/a; S=@OUT@; echo > $S/x" % W),
                ("S assigned conditionally: may be empty, then the write goes to /x", "W=%s; [ -d x ] && S=$W/a; echo > $S/x" % W),
                ("W assigned conditionally", "[ -d x ] && W=%s; S=$W/a; echo > $S/x" % W),
                ("W not assigned: S is /a", "S=$W/a; echo > $S/x"),
                ("W assigned after S: S was built from an empty W", "S=$W/a; W=%s; echo > $S/x" % W),
                ("the tail is not literal", "W=%s; S=$W/$X; echo > $S/x" % W),
                ("the tail is a command substitution", "W=%s; S=$W/$(pwd); echo > $S/x" % W),
                ("a longer name is another variable (W2 is unset)", "W=%s; S=$W2/a; echo > $S/x" % W),
                ("a modifier changes the value", "W=%s; S=${W:-/etc}/a; echo > $S/x" % W),
                ("S built in a subshell is gone afterwards", "W=%s; (S=$W/a); echo > $S/x" % W),
                ("S in a pipeline stage is a subshell", "W=%s; S=$W/a | cat; echo > $S/x" % W),
                ("IFS splits an unquoted value", "W=%s; IFS=/; S=$W/a; echo > $S/x" % W),
                ("W is read in", "W=%s; read W; S=$W/a; echo > $S/x" % W)):
            with self.subTest(why):
                self.blocked(cmd)

    def test_r1_the_substituted_path_is_checked_as_the_real_path(self):
        for cmd in ("W=@WT@/docs; S=$W/../src; echo > $S/x", "W=@WT@/docs; S=$W/../../../../../../../../etc; echo > $S/x",
                    "W=@WT@/docs; S=$W/../.git; echo > $S/x", "W=@WT@/src; S=$W/a; echo > $S/x"):
            with self.subTest(cmd):
                err = self.blocked(cmd)
                self.assertNotIn("cannot tell", err)

    def test_r1_deleting_through_a_variable_is_still_refused(self):
        # PAIR40: the delete rules read the variables that are certain (they were refused before); not certain: refused
        for cmd in ("W=@C@; S=$W/split; rm $S/x", "W=@C@; S=$W/split; rm -rf $S", "W=@C@; rm $W/x", "H=\"@H@\"; rm \"$H/x\""):
            with self.subTest(cmd):
                self.allowed(cmd)
        for cmd in ("W=@C@; W=/opt; rm $W/x", "W=$(pwd); rm $W/x", "rm $W/x"):
            with self.subTest(cmd):
                self.blocked(cmd)

    # -- R2 / R3
    def test_r2_a_value_that_is_not_certain_is_still_refused(self):
        for why, cmd in (
                ("a command substitution", 'H="$(echo @C@)"; echo > "$H/x"'),
                ("a backtick", 'H="`echo @C@`"; echo > "$H/x"'),
                ("assigned twice", 'H="@C@"; H="@OUT@"; echo > "$H/x"; date +%H'),
                ("H is a loop variable", 'H="@C@"; for H in @OUT@; do echo > "$H/x"; done; date +%H'),
                ("H is declared again", 'H="@C@"; declare H=@OUT@; echo > "$H/x"; date +%H'),
                ("printf -v sets H", 'H="@C@"; printf -v H %s @OUT@; echo > "$H/x"; date +%H'),
                ("H cut by a modifier", 'H="@C@"; echo > "${H%x}/x"; date +%H'),
                ("unquoted with a space in the value", 'H="@H@"; echo > $H/x; date +%H')):
            with self.subTest(why):
                self.blocked(cmd)

    def test_r3_cd_to_a_variable_stays_careful(self):
        for why, cmd in (
                ("cd may fail and the write then goes to the folder the shell was in", 'H="@C@"; cd "$H" || true; echo > f.txt'),
                ("cd with exit is the same text: the guard does not read what follows", 'H="@C@"; cd "$H" || exit; echo > f.txt'),
                ("after cd .. the folder is the parent: outside the task's paths", "W=@WT@/docs; cd $W; cd ..; echo > x"),
                ("cd to an unknown variable", 'cd "$X"; echo > f.txt'),
                ("cd - goes back to an unknown folder", 'H="@C@"; cd "$H"; cd -; echo > f.txt'),
                ("a value that is not certain", 'H="$(pwd)"; cd "$H"; echo > f.txt'),
                ("cd into the worktree root, outside the task's paths", 'H="@WT@"; cd "$H"; echo > f.txt'),
                ("cd in a subshell does not move the shell", 'H="@C@"; (cd "$H"); echo > f.txt')):
            with self.subTest(why):
                self.blocked(cmd)

    # -- R4
    def test_r4_only_dollar_dollar_and_ppid_are_digits(self):
        for why, cmd, text in (
                ("other variables stay refused", "echo > /tmp/gar.$X", "cannot tell"),
                ("$$ next to another variable", "echo > /tmp/gar.$$$X", "cannot tell"),
                ("a name that starts like PPID", "echo > /tmp/gar.${PPID}x", "cannot tell"),
                ("$PPIDX is another variable", "echo > /tmp/gar.$PPIDX", "cannot tell"),
                ("a command substitution next to $$", "echo > /tmp/$$/$(pwd)", "cannot tell"),
                ("the directory part is outside", "echo > @OUT@/f.$$", "outside the repository"),
                ("the directory part is outside the task's paths", "echo > @WT@/src/f.$$", "outside this task's paths"),
                ("the directory part is .git", "echo > @WT@/.git/f.$$", ".git"),
                ("$$ as a first segment is the relative path 0/..", "echo > $$/../../../../../../../../etc/pai-guardfp-outside/x", "outside")):
            with self.subTest(why):
                err = self.blocked(cmd)
                self.assertIn(text, err)

    def test_r4_dollar_dollar_in_a_directory_part_is_checked_as_digits(self):
        self.blocked("echo > @WT@/src/$$/x")
        self.blocked("echo > @OUT@/$$/x")
        self.allowed("echo > /tmp/$$/x")

    # -- R5
    def test_r5_a_real_operand_that_is_a_number_is_still_a_target(self):
        self.blocked("cp a 2")  # a file named 2 in the worktree root: outside the task's paths
        self.assertIn("writes to 2", self.blocked("cp a 2"))
        self.blocked("cp a 2 2>/dev/null")  # the redirection does not hide the operand
        self.blocked("echo x > 2")
        self.blocked("touch 2 3")

    # -- R6
    def test_r6_git_apply_that_writes_a_repository_is_still_refused(self):
        rep = os.path.join(self.work, "replay")
        for why, cmd, cwd in (
                ("the worktree is a repository", "git apply ../p1.patch", self.wt),
                ("a subfolder of the worktree is in the repository", "cd docs && git apply p1.patch", self.wt),
                ("cd into the worktree", "cd @WT@ && git apply p1.patch", self.work),
                ("a subfolder of the worktree by a variable", "W=@WT@; cd $W/docs && git apply p1.patch", self.work),
                ("git -C names another folder, and is not read here", "git -C @WT@ apply p1.patch", rep),
                ("git -C to the scratch copy: -C is not understood", "git -C @C@/replay apply p1.patch", self.work),
                ("GIT_DIR points at a repository", "GIT_DIR=@WT@/.git git apply p1.patch", rep),
                ("exported GIT_DIR", "export GIT_DIR=@WT@/.git; git apply p1.patch", rep),
                ("env GIT_WORK_TREE", "env GIT_WORK_TREE=@WT@ git apply p1.patch", rep),
                ("--directory moves the writes", "git apply --directory=../../workers p1.patch", rep),
                ("--directory, separate value", "git apply --directory ../../workers p1.patch", rep),
                ("--index writes the index", "git apply --index p1.patch", rep),
                ("--cached", "git apply --cached p1.patch", rep),
                ("-3", "git apply -3 p1.patch", rep),
                ("--3way", "git apply --3way p1.patch", rep),
                ("--reject", "git apply --reject p1.patch", rep),
                ("an abbreviation of --reject", "git apply --rej p1.patch", rep),
                ("--unsafe-paths", "git apply --unsafe-paths p1.patch", rep),
                ("an option the guard does not know", "git apply --some-new-option p1.patch", rep),
                ("a scratch folder that holds a .git file (a worktree)", "cd bare && git apply p1.patch", self.work),
                ("a subfolder of that", "cd bare/sub && git apply p1.patch", self.work),
                ("a folder outside the task's and extra paths", "cd @OUT@ && git apply p1.patch", self.work),
                ("a folder that cannot be known", "cd $X && git apply p1.patch", self.work),
                ("cd that may fail", "cd replay || true; git apply p1.patch", self.work),
                ("cd that may fail, then the shell is still where it was", "cd @C@/replay || true; git apply p1.patch", self.wt),
                ("cd in a subshell does not move the shell", "(cd @C@/replay); git apply p1.patch", self.wt),
                ("cd in a pipeline stage", "cd @C@/replay | cat; git apply p1.patch", self.wt),
                ("cd in the background", "cd @C@/replay & git apply p1.patch", self.wt),
                ("inside a loop", "for f in a b; do git apply $f; done", rep),
                ("inside a function", "f() { git apply p1.patch; }; f", rep),
                ("inside sh -c", "sh -c 'git apply p1.patch'", rep),
                ("a command substitution", "echo $(git apply p1.patch)", rep),
                ("a redirection target", "git apply p1.patch > @OUT@/x", rep),
                ("the scratch copy is left by cd ..", "cd replay && cd .. && cd @WT@ && git apply p1.patch", self.work),
                ("a push after the apply is still a push", "git apply p1.patch && git push origin x", rep),
                ("a commit after the apply", "git apply p1.patch; git commit -am x", rep)):
            with self.subTest(why):
                self.blocked(cmd, cwd=cwd)

    def test_r6_the_same_apply_in_two_places_is_refused_when_one_is_a_repository(self):
        # the exception is by the exact words of the command: one place that is not safe makes the words unsafe
        rep = os.path.join(self.work, "replay")
        self.blocked("git apply p1.patch; cd @WT@; git apply p1.patch", cwd=rep)

    def test_r6_a_git_environment_in_the_process_makes_it_unsafe(self):
        import subprocess
        import json
        import guard
        rep = os.path.join(self.work, "replay")
        env = dict(os.environ, TMPDIR=self.base, GIT_DIR=os.path.join(self.wt, ".git"))
        argv = [sys.executable, "-B", os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(guard.__file__))), "swarm", "round_guard.py"),
                "bash", "--root", self.wt, "--extra", self.work, "--extra", self.handoff, "--allow", "docs"]
        data = {"tool_name": "Bash", "tool_input": {"command": "git apply p1.patch"}, "cwd": rep}
        p = subprocess.run(argv, input=json.dumps(data), capture_output=True, text=True, timeout=30, env=env)
        self.assertEqual(p.returncode, 2, p.stderr)


class Untouched(Lane2):
    """The rules for deleting, killing and tmux are not changed by any of this."""

    def test_delete_kill_and_tmux_are_as_before(self):
        for cmd in ("rm /tmp/gar-red.$$", "rm -f @C@/x.$$", "kill $$", "kill $PPID", "pkill -f x", "tmux kill-server",
                    ):
            with self.subTest(cmd):
                self.blocked(cmd)
        self.allowed("rm @C@/x 2>/dev/null")
        self.allowed("W=@C@; S=$W/x; rm $S")  # PAIR40: a certain variable


if __name__ == "__main__":
    unittest.main()
