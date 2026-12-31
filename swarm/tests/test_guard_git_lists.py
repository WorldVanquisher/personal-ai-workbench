"""PAIR40: git commands that only list are read-only: `git tag` (list forms), `git branch` (list forms), `git stash list` /
`git stash show`, `git remote` / `git remote -v` / `git remote get-url`. The recount of the sprint's refusals found 8 of
them refused as "changes the repository" (`git tag | tail -3`, `git tag --contains C`, `git stash list`, `git -C wt
branch -a`, `git remote -v`). Every form that creates, deletes, moves or sets something is still refused, and so is any
option the guard does not know; `--output` (writes a file) and `--ext-diff` (runs a program) as for `git log`.

PAIR42 (outside check): `S='refname -D victim'; git branch --sort=$S` deleted a branch, `git tag --format=$(cat o)` made a
tag, `$(git tag --format='git push')` ran a push. The list forms are now read-only only when the command has no `$` and
no backquote anywhere, no `<(`/`>(`, git is the first word of its command (not an argument of xargs, env...) and no
GIT_* variable is set; every other git command is judged as in 1.1.1."""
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

LISTS = ("tag", "tag -l", "tag --list", "tag -l v1*", "tag --list --sort=-v:refname", "tag --contains 46f7526", "tag --contains",
         "tag -n", "tag -n3", "tag --points-at HEAD", "tag --merged main", "tag --no-merged", "tag --format=%(refname)",
         "branch", "branch -a", "branch -r", "branch -v", "branch -vv", "branch --all", "branch --show-current",
         "branch --list", "branch --list w*", "branch -a --contains HEAD", "branch --merged", "branch --no-color",
         "branch --sort=-committerdate", "stash list", "stash list --oneline", "stash list -n 3", "stash show",
         "stash show -p", "stash show --stat stash@{1}", "remote", "remote -v", "remote --verbose", "remote get-url origin",
         "remote get-url --push origin")
WRITES = ("tag v1", "tag v1 HEAD", "tag -a v1 -m x", "tag -d v1", "tag --delete v1", "tag -f v1", "tag -s v1", "tag -m x v1",
          "tag --contains C v1", "tag -l -d v1", "tag -F f v1", "tag --create-reflog v1", "branch new", "branch -d x",
          "branch -D x", "branch --delete x", "branch -m a b", "branch -M b", "branch -c a b", "branch -a new", "branch -r new",
          "branch -f x", "branch --set-upstream-to=o/m", "branch -u o/m", "branch --unset-upstream", "branch --edit-description",
          "branch -t x o/m", "branch --contains HEAD new", "stash", "stash push", "stash pop", "stash apply", "stash drop",
          "stash clear", "stash save x", "stash create", "stash store x", "stash branch b", "stash list --output=/tmp/x",
          "stash list --output /tmp/x", "stash show --output=x", "stash show --ext-diff", "remote add o u", "remote remove o",
          "remote rm o", "remote rename a b", "remote set-url o u", "remote show o", "remote prune o", "remote update",
          "remote set-head o -a", "remote -v add o u", "remote get-url", "stash list -p --ext-diff")


class GitLists(unittest.TestCase):
    def test_list_forms_are_read_only(self):
        for a in LISTS:
            with self.subTest(a):
                self.assertIsNone(guard.check_git_args(a.split(), lists_ok=True))
                # PAIR42: only for words that are the words git gets (_git_lists_ok); else as in 1.1.1
                self.assertIsNotNone(guard.check_git_args(a.split()))

    def test_every_other_form_is_still_refused(self):
        for a in WRITES:
            with self.subTest(a):
                self.assertIsNotNone(guard.check_git_args(a.split(), lists_ok=True))

    def test_the_shim_refuses_the_list_forms_with_a_git_variable(self):
        # PAIR42 review: the shim (pai run's git) allows the list forms only when no GIT_* variable is set
        # (`GIT_EXTERNAL_DIFF=prog git stash show -p` runs prog); PAI_REAL_GIT=true stands in for git
        true = shutil.which("true")
        base = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
        for extra, rc in (({}, 0), ({"GIT_EXTERNAL_DIFF": "/opt/x"}, 2), ({"GIT_DIR": "/opt/x"}, 2)):
            with self.subTest(extra):
                p = subprocess.run([sys.executable, "-B", guard.__file__, "shim", "git", "stash", "show", "-p"],
                                   env=dict(base, PAI_REAL_GIT=true, **extra), capture_output=True, text=True)
                self.assertEqual(p.returncode, rc, p.stderr)

    def test_in_the_hook(self):
        with tempfile.TemporaryDirectory() as t:
            t = os.path.realpath(t)
            for cmd, rc in (("git tag | tail -3", 0), ("git stash list >/dev/null; git diff --stat | tail -1", 0),
                            ("git -C %s branch -a | head" % t, 0), ("git remote -v; git log --oneline | head -3", 0),
                            ("git tag --contains 46f7526 | head", 0), ("git tag v9", 2), ("git stash; git stash pop", 2),
                            ("git branch -D main", 2), ("git remote add o /opt/x", 2),
                            # PAIR42: a `$`, a backquote or a substitution anywhere, git not at the start of its command,
                            # or a GIT_* variable: refused as in 1.1.1
                            ("S=x; git branch --sort=$S", 2), ("git tag --format=$(cat o)", 2), ("git tag `ls`", 2),
                            ("$(git tag --format='git push')", 2), ("echo `git tag`", 2), ("cat <(git tag)", 2),
                            ("git tag -l # $x", 2), ("echo -D x | xargs git branch", 2), ("env git tag", 2),
                            ("GIT_DIR=/opt/x git tag", 2), ("LC_ALL=C git tag", 2), ("git tag; echo $HOME", 2),
                            ("sh -c 'git tag'", 2), ("(git tag)", 0), ("ls && git branch -a", 0),
                            # PAIR42 review: sort and uniq write files and run programs too (_git_pipe_words_ok)
                            ("git stash show -p | sort -S 1b --compress-program=pkill", 2),
                            ("git tag | sort --compress-prog=pkill", 2), ("git branch | sort -o /opt/x/f", 2),
                            ("git branch | sort '-o' /opt/x/f", 2), ("git branch | sort -uo/opt/x/f", 2),
                            ("git branch | sort --output=/opt/x/f", 2), ("git branch | sort -T /opt/x", 2),
                            ("git branch | uniq - /opt/x/f", 2), ("git branch | uniq 5 6", 2),
                            ("git branch | sort -k 2 -t / -rn | uniq -c", 0), ("git tag -l | sort -V | tail -3", 0),
                            ("git branch | uniq -f 1 -c", 0)):
                with self.subTest(cmd):
                    p = subprocess.run([sys.executable, "-B", guard.__file__, "bash", "--root", t],
                                       input=json.dumps({"tool_name": "Bash", "tool_input": {"command": cmd}, "cwd": t}),
                                       capture_output=True, text=True)
                    self.assertEqual(p.returncode, rc, p.stderr)


if __name__ == "__main__":
    unittest.main()
