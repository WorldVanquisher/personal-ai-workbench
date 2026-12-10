"""Commands the guard let through although they write where a worker may not, or run a program (review of guardro, PAIR10).

  H1  `cd X; W=$PWD`: after `;` the cd may have failed and $PWD is still the folder the shell was in, so `$W/../..` climbs from
      somewhere else. `$PWD` is read as the tracked folder only when every `cd` before it is joined to it by `&&`;
  H2  a pager runs a program: `GIT_PAGER=...` / `PAGER=...` in the command, or `git -p` / `--paginate`, make a git command
      (log, config --list, worktree list, ...) no longer read-only. `GIT_PAGER=cat` and an empty value stay fine;
  H3  writers the write check did not read: sed's `w`/`W` commands and the `w` flag of `s` (a file), sed's `e` command and
      the `e` flag of `s` (a program), `sed -f FILE` (a script the guard cannot read); find's -fprint/-fprint0/-fprintf/-fls
      FILE; `diff --output=FILE`, `sdiff -o FILE`, `git diff/log/show --output=FILE`. The file is checked as any write target
      (inside the lane's paths: fine; .git, outside, a variable: refused).

Every case runs the real hook as `pai round launch` installs it (round_guard.py, strict-destructive on). Each refused class is
followed by what stays allowed."""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from test_guard_false_refusals2 import Lane2  # noqa: E402


class H1CdThenPwd(Lane2):
    def test_refused(self):
        for c in (
                "cd @C@/nonexistent/a/b/c/d/e/f/g/h; W=$PWD && cat > $W/../../../../../../../../../x",  # the review's probe
                "cd @C@/nonexistent/a/b/c; true && W=$PWD && cat > $W/../../../../../../../f",
                "cd @C@/nonexistent/a/b; true && W=$PWD && cat > $W/../../../f",
                "cd @C@/nonexistent/a/b; true && W=$PWD && cat > $W/../../../../../../x",
                "cd @C@; W=$PWD; cat > $W/f",  # `;`: not trusted, even when the folder exists
                "cd @C@ && true; W=$PWD; cat > $W/f",  # a `;` between the cd and the assignment
                "cd @C@; cd sub && W=$PWD && cat > $W/f",  # the first cd may fail, the second is then relative to another folder
                "cd @C@\nW=$PWD\ncat > $W/f"):
            with self.subTest(c):
                self.blocked(c)

    def test_allowed(self):
        os.makedirs(os.path.join(self.work, "sub"))
        for c in ("cd @C@ && W=$PWD && cat > $W/f", "cd @C@ && W=$PWD && echo x | tee $W/f",
                  "cd @C@ && cd sub && W=$PWD && echo x > $W/f", "cd @WT@/docs && W=$PWD && echo x > $W/f",
                  "cd @C@ && W=/x && W2=$PWD && echo x > $W2/f"):
            with self.subTest(c):
                self.allowed(c)
        self.allowed("W=$PWD && echo x > $W/f", cwd=self.work)  # no cd at all: the start folder


class H2GitPager(Lane2):
    def test_refused(self):
        for c in ("GIT_PAGER='touch @OUT@/p' git -p log", "GIT_PAGER='touch @OUT@/p' git -p config --list",
                  "GIT_PAGER='touch @OUT@/p' git config --list", "GIT_PAGER='touch @OUT@/p' git --paginate worktree list",
                  "GIT_PAGER='touch @OUT@/p' git log", "PAGER='touch @OUT@/p' git log -1", "PAGER=less git log",
                  "export GIT_PAGER='touch @OUT@/p'; git status", "git -p log", "git --paginate status",
                  "git -C @WT@ -p log", "git -p config --list", "env GIT_PAGER='touch @OUT@/p' git log",
                  "read GIT_PAGER; git log", "GIT_PAGER=\"sh -c 'touch @OUT@/p'\" git show",
                  "GIT_PAGER=cat\\;touch\\ @OUT@/p git log",  # the value is `cat;touch ...`: the backslashes hide it in the bare text
                  "GIT_\"PAGER\"='touch @OUT@/p' git log", "GIT_PAGER='cat;touch @OUT@/p' git log"):
            with self.subTest(c):
                self.blocked(c)

    def test_allowed(self):
        for c in ("git log --oneline -3", "git --no-pager log -1", "git -P log -1", "GIT_PAGER=cat git log -1",
                  "PAGER=cat git log -1", "GIT_PAGER= git log -1", "GIT_PAGER='cat' git log -1", "git log -p -1", "git config --list",
                  "git worktree list", "git show -p HEAD", "grep -n PAGER docs/x.md"):
            with self.subTest(c):
                self.allowed(c)


class H3SedFindDiffWrites(Lane2):
    def test_refused(self):
        for c in (
                # the review's probes (P1)
                "sed -n 'w .git/x' a", "sed 's/a/b/w .git/x' a", "sed -e p -e 'w .git/x' a", "sed '1e touch @OUT@/f' a",
                "sed -n '/x/{w .git/y\n}' a", "sed '$w .git/x' a", "sed -e 'a\\' -e 'w .git/x' a", "sed 's/a/b/g;w .git/x' a",
                "sed 'y/a/b/;w .git/x' a", "sed 'b x;w .git/x' a", "sed '#n\nw .git/x' a",
                "find . -fprint .git/x", "find . -fprintf .git/hooks/pre-commit x", "find . -fls .git/x",
                "diff -x .git a b --output=.git/x",
                # the same holes, other spellings
                "sed -n 'W .git/x' a", "sed 's/a/b/e' a", "sed 'e' a", "sed ':a;w .git/x' a", "sed -ne 'w .git/x' a",
                "sed --expression='w .git/x' a", "sed -n 'w @OUT@/x' a", "sed 's/a/b/w @OUT@/x' a", "sed -n 'w $X/f' a",
                "sed -n 'w @WT@/src/x' a", "sed -i 's/a/b/w .git/x' @C@/f", "sed -f s.sed a", "sed --file=s.sed a",
                "sed -n '1w .git/x' a", "sed '/a/,/b/w .git/x' a",
                "sed -n --e='w .git/x' a", "sed -n --expr 'w @OUT@/x' a", "sed --fi=s.sed a",  # GNU abbreviations
                "find . -fprint0 .git/x", "find . -fprint @OUT@/x", "find . -name x -fprintf @OUT@/x '%p'",
                "diff --output=@OUT@/x a b", "diff a b --output .git/x", "diff --outp=.git/x a b",
                "sdiff -o .git/x a b", "sdiff --output=@OUT@/x a b",
                "git diff --output=.git/hooks/pre-commit", "git log -p --output=@OUT@/x", "git show --output .git/x HEAD",
                # review (guardholerev): the argument of -l is not the script, and `--sandbox` after `--` is a file name
                "sed -l 5 'w .git/x' a", "sed -l 5 'w @OUT@/x' a", "sed -nl 5 'w .git/x' a", "sed --l 5 'w .git/x' a",
                "sed --line-length 5 'w @OUT@/x' a", "sed -n 'w .git/x' -- --sandbox", "sed -n -- 'w @OUT@/x' a"):
            with self.subTest(c):
                self.blocked(c)

    def test_allowed(self):
        for c in ("sed -i 's/a/b/' f", "sed -n '/x/p' a", "sed 's/a/b/g' a > @C@/o", "sed ':a;N;$!ba;s/\\n/ /g' a",
                  "sed -n 'w @C@/o' a", "sed 's/a/b/w @C@/o' a", "sed -n 'w /dev/stdout' a", "sed 's/w/e/' a",
                  "sed -e 's/a/b/' -e 'w @C@/o' a", "sed -i.bak 's/a/b/' f",
                  "find . -name x -print", "find . -fprint @C@/list", "find . -fprintf @C@/list '%p\\n'",
                  "find . -fls @C@/ls.txt", "diff a b", "diff -u a b > @C@/d.patch", "diff -rq a b -x .git",
                  "diff --output=@C@/d.txt a b", "git diff --output=@C@/x.diff", "git diff --stat",
                  "git log --output-indicator-new=+ -1",
                  "sed -l 5 -n l a", "sed -nl 5 l a", "sed --line-length=5 -n l a", "sed --sandbox -n p a",
                  "sed -n -- 'w @C@/o' a"):
            with self.subTest(c):
                self.allowed(c, cwd=self.work)


if __name__ == "__main__":
    unittest.main()
