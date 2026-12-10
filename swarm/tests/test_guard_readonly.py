"""The false refusals of round 6 (2026-12-08, judged with `pai round wait --refusals`) and what must still be refused.

  G1  read-only git subcommands: `git worktree list`, `git config --get/--get-all/--get-regexp/--list/-l`;
  G2  `.git` as a word is not a write to .git: the value of an exclude option (`diff -x .git`, `tar --exclude=.git`,
      `rsync --exclude .git`, `grep --exclude-dir=.git`) or an operand of a program that only reads (`cat .git`, `ls`, `head`,
      `stat`, `find` without an action, `sed` without -i);
  G3  here-documents: the body of an UNQUOTED here-document that goes to a program that is not a shell (`python3 - <<EOF`) is
      data except its command substitutions ($(...) and backticks), which the shell runs: only those are checked as commands;
      a body that a shell reads (`bash <<'EOF'`, `sh -s <<EOF`) is still checked line by line;
  G4  a scratch copy for `git apply`: `git [-C DIR] archive ... | tar -x -C <literal>` may come before it (and `mkdir`/`rm`
      as before); a `cd` below the unpacked folder is not followed (the archive may hold a symbolic link);
  G5  `A && W=/literal && cmd $W`: the assignment holds for the rest of that `&&` chain (if anything before it fails, nothing
      after it runs); `W=$PWD` holds the folder the guard tracks at that point (literal `cd` steps), or is not trusted.

Every case runs the real hook as `pai round launch` installs it (round_guard.py, strict-destructive on). The REAL commands
are those of the runs with the paths replaced by folders of the same shape. Four are cut to the part that the five relaxations
are about, because the rest of the real command is refused by a rule that stays on purpose (see each test). The second half
of each class is what must stay refused, with a value that would be fine if trusted (a folder inside the lane), so a block
means the guard did not trust it."""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from test_guard_false_refusals2 import Lane2  # noqa: E402

PY_BODY = '''p="$W/p4/b/swarm/round_headless.py"
s=open(p).read()
s=s.replace(\'\'\'TMUX_VARS = ("TMUX", "TMUX_PANE")\'\'\',\'\'\'ROUND_VARS = ("PAI_ROUND_HOME", "PAI_ROUND_CONFIG")  # where the operator's rounds live: a lane does not run `pai round`
TMUX_VARS = ("TMUX", "TMUX_PANE")\'\'\',1)
s=s.replace("if k not in AGENT_VARS + TMUX_VARS}","if k not in AGENT_VARS + TMUX_VARS + ROUND_VARS}",1)
open(p,"w").write(s)
'''


class Real(Lane2):
    """The eleven false refusals of round 6 (isofix 1, waitref 1, isofixrev 3, waitrefrev 1, launchenvrev 5)."""

    def test_isofix_1_python_heredoc_with_an_unquoted_delimiter(self):
        # The real command started with `rm -rf $W/p4`, which the delete rule refuses on purpose (a variable): here a literal.
        self.allowed("H=\"@H@\"; W=@C@\n"
                     "rm -rf @C@/p4 && mkdir -p $W/p4/a/swarm $W/p4/b/swarm && cp swarm/round_headless.py $W/p4/a/swarm/ "
                     "&& cp swarm/round_headless.py $W/p4/b/swarm/\n"
                     "python3 - <<EOF\n" + PY_BODY + "EOF\n"
                     "cd $W/p4 && diff -u a/swarm/round_headless.py b/swarm/round_headless.py > \"$H/proposals/x.patch\"; "
                     "cd - >/dev/null\n"
                     "git apply --check -p1 --directory=. \"$H/proposals/x.patch\" && echo applies\n"
                     "cat > \"$H/proposals/x.md\" <<'EOF'\n# Proposal: `round launch --headless` drops (a) and (b)\nEOF\n")

    def test_isofixrev_2_quoted_heredoc_bodies_written_by_cat(self):
        # The real refusal was the loop `for e in E1 ..; do rm -rf exp-$e; cp -a lane exp-$e; done` (a loop variable: refused
        # on purpose, also for waitrefrev-2). The here-documents around it, with shell-looking text in the bodies, pass.
        self.allowed("cd @C@; cat > scripts/exp.py <<'EOF'\nimport sys, os\nfor x in mods:\n    d, n = x.rsplit(\"/\", 1)\n"
                     "print(\"glob sees:\", [n for _, n in m.modules() if \"zz\" in n])\nEOF\n"
                     "rm -rf exp-E1; cp -a lane exp-E1\n"
                     "sed -i '/isolate_environ(self, self.tmp)/d' exp-E1/swarm/tests/test_round_new.py\n"
                     "python3 - <<'EOF'\np=\"exp-E2/swarm/tests/helpers.py\"; s=open(p).read()\nopen(p,\"w\").write(s)\nEOF\n"
                     "cat > exp-E3/tests/test_zz_leak.py <<'EOF'\nimport os, unittest\n"
                     "for d in a b; do rm -rf $d; done > /etc/x\nEOF\n"
                     "grep -n '^for _k' exp-E4/swarm/tests/helpers.py")
        self.blocked("cd @C@; for e in E1 E2; do rm -rf exp-$e; cp -a lane exp-$e; done")  # the loop: by design

    def test_isofixrev_3_git_config_get_regexp(self):
        self.allowed("cd @WT@; git config --get-regexp '^pai\\.' | sed -E 's#/home/[^/]+#/home/U#'; "
                     "sed -n 216,240p @C@/lane/pai/config.py")

    def test_isofixrev_4_cat_dot_git_file(self):
        self.allowed("cd @WT@; cat .git | sed -E 's#/home/[^/]+#/home/U#'; G=$(sed 's/^gitdir: //' .git); "
                     "C=$(cat $G/commondir 2>/dev/null); echo \"common: $C\"; grep -n -A6 '^\\[pai\\]' \"$G/$C/config\" "
                     "2>/dev/null | sed -E 's#/home/[^/]+#/home/U#'; date")

    def test_waitrefrev_1_diff_exclude_dot_git(self):
        self.allowed("W=@C@; cd $W; mkdir -p test-home; ls input/tree | head -30; ls /tmp | wc -l; "
                     "cp -a input/tree work-tree; cd work-tree; ls; cd @WT@; git status --short | head; "
                     "git diff --stat HEAD -- . | tail -1; diff -rq . $W/work-tree -x .git 2>&1 | head -20")

    STATUS = "cat > STATUS.md <<'E'\n# STATUS launchenvrev\n- R1 todo\nE\n"

    def test_launchenvrev_1_git_worktree_list(self):
        # The real command had `cd $W` and then `rm -rf work-tree base-tree`: the delete rule does not read variables (refused on
        # purpose, launchenvrev-4). Here the cd is literal.
        self.allowed("W=@C@; cd @C@; " + self.STATUS + "rm -rf work-tree base-tree; cp -a input/tree work-tree; "
                     "git -C @WT@ worktree list | head -2; mkdir -p base-tree test-home; "
                     "git -C @WT@ archive HEAD | tar -x -C base-tree; diff -rq base-tree work-tree -x .git -x __pycache__ | head; "
                     "ls work-tree | head -30")

    def test_launchenvrev_2_diff_x_dot_git_after_writes(self):
        self.allowed("W=@C@; cd @C@; " + self.STATUS + "rm -rf work-tree base-tree; cp -a input/tree work-tree; "
                     "mkdir -p base-tree test-home; git -C @WT@ archive HEAD | tar -x -C base-tree; "
                     "diff -rq base-tree work-tree -x .git -x __pycache__ | head; ls work-tree | head -30")

    def test_launchenvrev_3_tar_exclude_dot_git(self):
        self.allowed("W=@C@; cd @C@; " + self.STATUS + "rm -rf work-tree base-tree; cp -a input/tree work-tree; "
                     "mkdir -p base-tree test-home; tar -C @WT@ --exclude=.git -cf - . | tar -x -C base-tree; "
                     "diff -rq base-tree work-tree -x .git -x __pycache__ | head; ls work-tree | head -30")

    def test_launchenvrev_5_w_is_pwd(self):
        # The real command went on with `for t in base work; do cp rev_cmp.py $t-tree/...`: a loop variable, refused on purpose.
        # PAIR13 (H1): after `cd X;` the cd may have failed, so the real `cd @C@; W=$PWD;` is refused again; with `&&` it passes.
        tail = ("cat > $W/rev_cmp.py <<'E'\nimport json, os\nHERE = os.path.dirname(__file__)\nE\n"
                "cp rev_cmp.py base-tree/swarm/tests/test_rev_cmp.py; diff cmp-base.json cmp-work.json && echo IDENT")
        self.blocked("cd @C@; W=$PWD; " + tail)
        self.allowed("cd @C@ && W=$PWD && " + tail)

    def test_launchenvrev_6_w_is_pwd_then_cp_and_chmod(self):
        # PAIR13 (H1): `cd @C@; W=$PWD;` is refused again (the cd may have failed); the literal `W=@C@; cd $W;` passes.
        tail = ("ls work-tree/tools | head -30; mkdir -p $W/patchcheck; "
                "cp -a @WT@/. $W/patchcheck/ 2>&1 | tail -1; chmod -R u+w $W/patchcheck; cd $W/patchcheck; "
                "ls -a | head -5; cat $W/input/patches/1.patch | head -8 | cut -c1-120; "
                "grep -ciE \"claude|co-authored|generated\" $W/input/patches/1.patch")
        self.blocked("cd @C@; W=$PWD; " + tail)
        self.allowed("W=@C@; cd $W; " + tail)

    def test_waitref_1_git_apply_in_the_worktree_stays_refused(self):
        # Not a scratch copy: no `cd`, so the `git apply` ran in the lane's worktree (a git repository) and wrote the file there
        # (put back by `cp` after the test). Refused on purpose; the scratch-copy form of the same replay passes (G4 below).
        self.blocked("W=@C@; H=\"@H@\"\ncp swarm/tests/t.py $W/pp/orig.py; git apply -p1 --directory=. \"$H/proposals/t.patch\" "
                     "&& echo ok; cp $W/pp/orig.py swarm/tests/t.py")
        self.allowed("W=@C@; H=\"@H@\"\nrm -rf @C@/pp && mkdir -p $W/pp && git -C @WT@ archive HEAD | tar -x -C $W/pp "
                     "&& cd $W/pp && git apply -p1 \"@H@/proposals/t.patch\" && echo ok")


class G1ReadOnlyGit(Lane2):
    def test_allowed(self):
        for c in ("git worktree list", "git worktree list --porcelain", "git -C @WT@ worktree list -v",
                  "git config --get user.name", "git config --get-all remote.origin.fetch", "git config --get-regexp '^pai\\.'",
                  "git config --list", "git config -l", "git config --global --get user.email",
                  "git config --show-origin --list", "git config --local --name-only --get-regexp pai"):
            with self.subTest(c):
                self.allowed(c)

    def test_still_refused(self):
        for c in ("git config user.name x", "git config --global user.name x", "git config --add a.b c",
                  "git config --unset a.b", "git config --unset-all a.b", "git config --replace-all a.b c",
                  "git config --edit", "git config -e", "git config --rename-section a b", "git config --remove-section a",
                  "git config --get-regexp pai --add a.b", "git config --get a.b c d", "git config a.b",
                  "git config --file=@C@/c a.b x", "git worktree add ../x", "git worktree remove x", "git worktree prune",
                  "git worktree list; git worktree add x", "git worktree lock x", "git worktree list --expire=now",
                  # review of this branch: a subcommand name of the newer `git config` as an operand
                  "git config --get unset core.foo", "git config --get remove-section core", "git config --get-all unset core.foo",
                  "git config --get edit"):
            with self.subTest(c):
                self.blocked(c)

    def test_shim_agrees(self):
        import guard
        self.assertIsNone(guard.check_git_args(["config", "--get-regexp", "x"]))
        self.assertIsNone(guard.check_git_args(["worktree", "list"]))
        self.assertIsNotNone(guard.check_git_args(["config", "a.b", "c"]))
        self.assertIsNotNone(guard.check_git_args(["worktree", "add", "x"]))


class G2DotGitWord(Lane2):
    def test_allowed(self):
        for c in ("mkdir -p @C@/a; diff -rq a b -x .git", "cp a @C@/b; diff -r --exclude=.git a b",
                  "mkdir -p @C@/t; tar --exclude=.git -cf - . | tar -x -C @C@/t",
                  "mkdir -p @C@/r; rsync -a --exclude=.git ./ @C@/r/", "mkdir -p @C@/r; grep -rn --exclude-dir .git x .",
                  "cp a @C@/x; grep -rn --exclude-dir=.git foo .", "mkdir -p @C@/a; cat .git", "mkdir -p @C@/a; ls -la .git",
                  "touch @C@/a; head -3 .git", "touch @C@/a; stat .git", "mkdir -p @C@/a; find .git -name HEAD",
                  "mkdir -p @C@/a; sed -n 1p .git"):
            with self.subTest(c):
                self.allowed(c)

    def test_still_refused(self):
        for c in ("rm -rf .git", "rm -rf @WT@/.git", "tar -x -C .git -f @C@/a.tar", "cp a .git/config", "mv .git @C@/g",
                  "chmod -R u+w .git", "touch .git/x", "sed -i s/a/b/ .git/config", "find .git -delete",
                  "find .git -name x -exec rm {} +", "rsync -a @C@/src/ .git/", "rsync -a --exclude .git @C@/src/ .git/",
                  "diff -x .git a b > .git/x", "cat .git; rm -rf .git", "ls .git && cp x $(ls -d .git)/config",
                  "cd .git && touch x", "grep -r --exclude-dir=.git x . ; chmod 000 .git", "ln -s @C@/x .git/hooks/pre-commit",
                  "cat a > .git/config", "cp -r .git @C@/g; cp a .git/x",
                  # review of this branch: ways the first draft let through
                  "rsync -a swarm/ -e --exclude .git/hooks/", "rsync -a swarm/ --include --exclude .git/hooks/",
                  "mkdir -p @C@/r; rsync -a --exclude .git ./ @C@/r/; rsync -a x .git",
                  "sed -n 'w ./.git/hooks/pre-commit' swarm/payload", "sed -n 's/^/x/w ./.git/hooks/pre-commit' f",
                  "sed -n '1e touch ./.git/hooks/x' f", "sed --in s/a/b/ .git/config", "sed --in-pl=.bak s/a/b/ .git/config",
                  "cd .git && sed -n 'w hooks/pre-commit' ../swarm/payload", "sed -f @C@/s.sed .git/config"):
            with self.subTest(c):
                self.blocked(c)


class G3HereDocuments(Lane2):
    def test_allowed(self):
        self.allowed("python3 - <<EOF\nprint(\"`date`\")\nEOF")
        self.allowed("W=@C@\npython3 - <<EOF\nopen(\"$W/x\", \"w\").write('''a\nb''')\nEOF")
        self.allowed("cat > @C@/f <<'EOF'\nfor d in a b; do rm -rf exp-$d; cp x exp-$d; done > /etc/x\nEOF")
        self.allowed("cat > @C@/f <<EOF\nit's $(date) and `whoami`\nEOF")

    def test_still_refused(self):
        for c in ("bash <<'EOF'\necho x > @OUT@/f\nEOF", "sh -s <<'EOF'\necho x > @OUT@/f\nEOF",
                  "bash <<EOF\necho x > @OUT@/f\nEOF", "cat <<'EOF' | sh\necho x > @OUT@/f\nEOF",
                  "python3 - <<EOF\nprint(\"$(touch @OUT@/f)\")\nEOF", "python3 - <<EOF\nprint(\"`touch @OUT@/f`\")\nEOF",
                  "python3 - <<EOF\nprint(\"$(git push)\")\nEOF", "cat > @OUT@/f <<'EOF'\nx\nEOF",
                  "cat > @C@/f <<EOF\n$(rm -rf @OUT@)\nEOF", "python3 - <<EOF\n$(echo x > @OUT@/f\nEOF",
                  # review of this branch: a parenthesis in a comment or a case pattern ends the count early
                  "python3 - <<EOF\nx = $(echo hi # )\ncp /etc/hostname @OUT@/pwn\n)\nEOF",
                  "python3 - <<EOF\nx = $(case a in a) cp /etc/hostname @OUT@/pwn ;; esac)\nEOF",
                  "python3 - <<EOF\nx = $(echo ')' ; cp /etc/hostname @OUT@/pwn)\nEOF"):
            with self.subTest(c):
                self.blocked(c)


class G4ScratchApply(Lane2):
    def test_allowed(self):
        for c in ("mkdir -p @C@/s && git -C @WT@ archive HEAD | tar -x -C @C@/s && cd @C@/s && git apply ../p.patch",
                  "rm -rf @C@/s; mkdir -p @C@/s; git archive HEAD | tar -xf - -C @C@/s; cd @C@/s; git apply -p1 @C@/p.patch",
                  "W=@C@; rm -rf @C@/s && mkdir -p $W/s && git -C @WT@ archive --format=tar HEAD | tar -x -C $W/s && "
                  "cd $W/s && git apply --check ../p.patch && git apply ../p.patch"):
            with self.subTest(c):
                self.allowed(c)

    def test_still_refused(self):
        for c in ("mkdir -p @C@/s && git archive HEAD | tar -x -C @C@/s && cd @C@/s/lnk && git apply p.patch",
                  "git archive HEAD | tar -x -C @C@/s && cd @C@/s/sub/.. && git apply p.patch",
                  "git archive HEAD | tar -x -C $X && cd @C@/s && git apply p.patch",
                  "git archive HEAD | tar -x -C @C@/s --to-command=sh && cd @C@/s && git apply p.patch",
                  "git archive HEAD | tar -x -C @C@/s -h && cd @C@/s && git apply p.patch",
                  "git archive HEAD | sh; cd @C@/s && git apply p.patch",
                  "git archive HEAD | tar -x -C @C@/s | cat; cd @C@/s && git apply p.patch",
                  "git archive HEAD | tar -x -C @WT@/docs && cd @WT@/docs && git apply p.patch",
                  "git archive HEAD | tar -x -C @C@/s; ln -s @WT@ @C@/s/l; cd @C@/s/l && git apply p.patch",
                  "git archive HEAD | tar -x -C @C@/s && cd @C@/s && cp -rs @WT@ l && cd l && git apply p.patch",
                  "mkdir -p @C@/s; cd @C@/s; git apply p.patch | cat",
                  # review of this branch: git archive can add a .git that makes the copy a repository
                  "git archive '--add-virtual-file=.git:gitdir: @C@/evil' HEAD | tar -x -C @C@/scr && cd @C@/scr && git apply p.patch",
                  "git archive --add-file=.git HEAD | tar -x -C @C@/scr && cd @C@/scr && git apply p.patch",
                  "git archive --prefix=x/ HEAD | tar -x -C @C@/scr && cd @C@/scr && git apply p.patch"):
            with self.subTest(c):
                self.blocked(c, cwd=self.work)


class G5AndChainAssignments(Lane2):
    def test_allowed(self):
        for c in ("cd @C@ && W=@C@/x && cat > $W/f <<'E'\nx\nE", "true && W=@C@ && echo x > $W/f && cp a $W/g",
                  "cd @C@ && W=$PWD && cat > $W/f <<'E'\nx\nE", "cd @C@ && W=$PWD && echo x | tee $W/f",
                  "W=@C@ && S=$W/a && echo x > $S/f"):
            with self.subTest(c):
                self.allowed(c)

    def test_still_refused(self):
        for c in ("a || W=@C@ && cat > $W/f", "false && W=@C@; cat > $W/f", "cd @C@ && W=@C@ || cat > $W/f",
                  "true && W=@C@ && true || echo x > $W/f", "(W=@C@) && cat > $W/f", "x | W=@C@ && cat > $W/f",
                  "if true; then W=@C@; fi && cat > $W/f", "true && W=@C@ & cat > $W/f",
                  "cd $X && W=$PWD && cat > $W/f", "cd @C@ || true; W=$PWD; cat > $W/f", "cd -; W=$PWD; cat > $W/f",
                  "cd @C@; PWD=/etc; W=$PWD; cat > $W/f", "{ cd @C@; }; W=$PWD; cat > $W/f", "pushd @C@; W=$PWD; cat > $W/f",
                  # review of this branch: a cd the tracker did not see the same way as the shell
                  "X=1 cd @OUT@; W=$PWD; cp swarm/a $W/swarm/f", "\\cd @OUT@; W=$PWD; cp swarm/a $W/swarm/f",
                  "'cd' @OUT@; W=$PWD; cp swarm/a $W/swarm/f", "c''d @OUT@; W=$PWD; cp swarm/a $W/swarm/f"):
            with self.subTest(c):
                self.blocked(c)

    def test_pwd_is_where_the_guard_tracked(self):
        # `cd @C@ && W=$PWD` then a different cd: $W is still @C@, not where the shell went (PAIR13 H1: `&&`, not `;`)
        self.allowed("cd @C@ && W=$PWD && cd @WT@/docs && echo x > $W/f")
        self.blocked("cd @WT@/src && W=$PWD && cd @C@ && echo x > $W/f")  # src is outside the task paths


if __name__ == "__main__":
    unittest.main()
