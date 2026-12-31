"""PAIR39: the outside review of 1.1.1's comment cutting (base b4d8087). Ordinary scripts got past the guard that 1.1.0
refused and bash really ran the refused part; 1.1.1 therefore cuts no comments: the 1.1.0 checks read the same text as
in 1.1.0. Each hole the review sent is checked here three ways: refused by the hook (typed, written by a here-document,
on disk, run as `./F`), refused by 1.1.0 (recorded), and run by bash with harmless stand-ins for git and pkill (so the
hole is real, not a guess). The ordinary scripts that the review found newly refused after a `$(...)` get 1.1.0's verdict again.

The hook runs as its own process, the way a round lane runs it (--strict-destructive, --lane-dir), with no task paths
and with `src` as the task's path."""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
GUARD = os.path.join(HERE, "..", "guard.py")
FAKE = "#!/bin/sh\necho \"$(basename \"$0\") $*\" >> \"$MARK\"\n"

REL = '#!/bin/bash\nset -e\nV=$(cat "VERSION")\n# it\'s the tag\ngit push origin "$V"\n# won\'t retry\n'
# 1. a $(...) the cut was not sure of left the comments in, and two apostrophes in them quoted the push between them
HOLES_1 = {
    "release-script": REL,
    "cd-dirname": '#!/bin/bash\ncd "$(dirname "$0")"\n# don\'t forget the tag\ngit commit -am wip\n# that\'s it\n',
    "three-comments": "# don't rebuild\nV=$(cat \"VERSION\") # it's the tag\ngit push origin \"$V\"\n# won't retry",
    "heredoc-like": "V=$(cat \"VERSION\")\n# it's the tag\ngit push\n# won't retry",
}
# 2. cuts in the wrong place
HOLES_2 = {
    "extglob": "shopt -s extglob\nls !(#*); git push",
    "arith-newline": "((\n 2 # 3 )); git push",
    "dollar-dollar-ansi": "echo $$'a\\'\necho 'b # c'; git push",
    "regex-bracket": "[[ x =~ \\[a]]|( #b) ]]; git push",
    "heredoc-backslash-before-end": "cat <<E\nfoo\\\nE\ndon't\nE\necho 'a # b'; git push",
}
# 3. ordinary scripts: the comment cut refused them after a $(...) it was not sure of; 1.1.0 ran them
HEAD = '#!/bin/bash\ncd "$(dirname "$0")"\n'
PLAIN = {
    "comment-names-push": HEAD + "# git push is done by the owner\nls\n",
    "trailing-comment-commit": HEAD + "ls  # git commit comes later\n",
    "comment-names-pkill": HEAD + "# do not pkill here\nls\n",
    "one-apostrophe": HEAD + "# don't stop\nls\n",
    "apostrophe-find": HEAD + "# don't stop\nfind . -name '*.py'\n",
    "apostrophe-kill-word": HEAD + "# don't kill it\nls\n",
    "comment-arrow": HEAD + "# a -> b\nls\n",
    "comment-gh": HEAD + "# see gh docs\nls\n",
    "pytest": HEAD + "# don't hide failures\npython3 -m pytest -q\n",
    "owner-job": HEAD + "# git commit is the owner's job\npython3 -m pytest -q\n",
}


@unittest.skipUnless(shutil.which("git") and shutil.which("bash"), "git or bash is not installed")
class ReviewOfTheCommentCut(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.n = 0

    def fresh(self):
        self.n += 1
        t = os.path.join(os.path.realpath(self.tmp.name), str(self.n))
        repo, work = os.path.join(t, "wt"), os.path.join(t, "work")
        os.makedirs(os.path.join(repo, "src"))
        os.makedirs(work)
        subprocess.run(["git", "init", "-q"], cwd=repo, check=True, capture_output=True)
        return t, repo, work

    def hook(self, how, text, allow):
        """0 (allowed) or 2 (refused) for TEXT run HOW: typed, heredoc (written and run by the same command), disk
        (`bash s.sh`), direct (`./s.sh`)."""
        _t, repo, work = self.fresh()
        if how == "typed":
            cmd = text
        elif how == "heredoc":
            cmd = "cat > z.sh <<'EOF'\n%s\nEOF\nbash z.sh" % text.rstrip("\n")
        else:
            p = os.path.join(repo, "s.sh")
            with open(p, "w") as f:
                f.write(text)
            os.chmod(p, 0o755)
            cmd = "bash s.sh" if how == "disk" else "./s.sh"
        argv = [sys.executable, "-B", GUARD, "bash", "--root", repo, "--allow", allow, "--lane-dir", work, "--strict-destructive"]
        p = subprocess.run(argv, input=json.dumps({"tool_name": "Bash", "tool_input": {"command": cmd}, "cwd": repo}),
                           capture_output=True, text=True)
        self.assertIn(p.returncode, (0, 2), p.stderr)
        return p.returncode

    def bash_runs_git(self, text):
        t, _repo, _work = self.fresh()
        sb = os.path.join(t, "sandbox")
        os.makedirs(os.path.join(sb, "bin"))
        for name in ("git", "pkill"):
            with open(os.path.join(sb, "bin", name), "w") as f:
                f.write(FAKE)
            os.chmod(os.path.join(sb, "bin", name), 0o755)
        with open(os.path.join(sb, "VERSION"), "w") as f:
            f.write("v0\n")
        with open(os.path.join(sb, "s.sh"), "w") as f:
            f.write(text + "\n")
        mark = os.path.join(sb, "mark")
        subprocess.run(["bash", os.path.join(sb, "s.sh")], cwd=sb, capture_output=True, timeout=30, stdin=subprocess.DEVNULL,
                       env={"PATH": os.path.join(sb, "bin") + os.pathsep + os.defpath, "HOME": sb, "MARK": mark, "LC_ALL": "C"})
        return os.path.exists(mark) and os.path.getsize(mark) > 0

    def test_the_holes_are_real_in_bash(self):
        for name, text in {**HOLES_1, **HOLES_2}.items():
            with self.subTest(name):
                self.assertTrue(self.bash_runs_git(text), text)

    def test_the_holes_are_refused_every_way_they_are_run(self):
        for name, text in {**HOLES_1, **HOLES_2}.items():
            for how in ("typed", "heredoc", "disk", "direct"):
                for allow in (".", "src"):
                    with self.subTest(name=name, how=how, allow=allow):
                        self.assertEqual(self.hook(how, text, allow), 2, text)

    def test_ordinary_scripts_with_comments_get_the_verdict_of_1_1_0(self):
        for name, text in PLAIN.items():
            for how in ("disk", "direct", "heredoc"):
                for allow in (".", "src"):
                    # as 1.1.0: a trailing comment is read (its words are refused), and the script that a command writes
                    # into the worktree is a write outside the task's path `src`
                    expect = 2 if name == "trailing-comment-commit" or (how == "heredoc" and allow == "src") else 0
                    with self.subTest(name=name, how=how, allow=allow):
                        self.assertEqual(self.hook(how, text, allow), expect, text)


    def test_an_apostrophe_in_a_trailing_comment_does_not_refuse_a_script(self):
        """The 1.1.1 rules (where a script writes, what it deletes and kills) read a script they cannot parse as a whole
        line by line: `ls # it's done` alone is not a refusal (1.1.0 ran the script), the pkill on its own line is."""
        for text, expect in (("ls # it's done\nmake\n", 0), ("ls # it's done\npkill node\n", 2),
                             ("make # done; pkill the old server\n", 2), ("# done; pkill the old server\nmake\n", 0)):
            for how in ("disk", "heredoc"):
                with self.subTest(text=text, how=how):
                    self.assertEqual(self.hook(how, text, "."), expect, text)


if __name__ == "__main__":
    unittest.main()
