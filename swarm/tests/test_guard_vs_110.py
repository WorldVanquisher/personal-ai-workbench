"""PAIR37: the guard must not let through what 1.1.0 refused. Since 1.1.0 it cuts `#` comments before it reads a command or
a script, and a review found cuts that removed text the shell runs: a comment that ends in a backslash (`# cmake .. \\` then
`git push`), `${x:- # }`, `$'a\\' # b'`, a comment left uncut whose apostrophe opened a quote (`D=$(date) # don't`), a
here-document delimiter such as 'END-X', `(( 1 # 2 ))`. It also read a Python or node file run as `./src/tool.py` as shell.

fixtures/guard_vs_110.json is the table: each case (a typed command, a script written by a here-document and run by bash,
a script on disk run by bash, a file run directly) with the verdict of 1.1.0's guard.py on it (v110, recorded by running
`git archive v1.1.0`'s swarm/guard.py on the same input), and, when the guard now allows what 1.1.0 refused, the reason.
The tests check that every case 1.1.0 refused is still refused unless it has a reason, and that bash itself, with harmless
stand-ins for git, pkill and kill and a scratch file for /etc/hosts, does not run the refused part of any case the guard
allows: the text that was cut really is a comment."""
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

with open(os.path.join(HERE, "fixtures", "guard_vs_110.json"), encoding="utf-8") as _f:
    CASES = json.load(_f)
SHELL_KINDS = ("cmd", "heredoc", "disk")
FAKE = "#!/bin/sh\necho \"$(basename \"$0\") $*\" >> \"$MARK\"\n"


@unittest.skipUnless(shutil.which("git"), "git is not installed")  # each case makes a repository
class GuardVs110(unittest.TestCase):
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

    def verdict(self, case):
        """'allow' or 'refuse' from the hook, as a worker with --strict-destructive gets it; a file run directly or by
        `bash src/tool` has the task's paths set to `src`."""
        t, repo, work = self.fresh()
        kind, text, allow = case["kind"], case["text"], "."
        if kind == "cmd":
            cmd = text
        elif kind == "heredoc":
            cmd = "cat > c.sh <<'EOF'\n%s\nEOF\nbash c.sh" % text
        elif kind == "disk":
            with open(os.path.join(work, "s.sh"), "w") as f:
                f.write(text + "\n")
            cmd = "bash %s/s.sh" % work
        else:
            p = os.path.join(repo, "src", "tool")
            with open(p, "w") as f:
                f.write(text)
            os.chmod(p, 0o755)
            cmd, allow = ("./src/tool" if kind == "direct" else "bash src/tool"), "src"
        argv = [sys.executable, "-B", guard.__file__, "bash", "--root", repo, "--allow", allow, "--lane-dir", work,
                "--strict-destructive"]
        p = subprocess.run(argv, input=json.dumps({"tool_name": "Bash", "tool_input": {"command": cmd}, "cwd": repo}),
                           capture_output=True, text=True)
        self.assertIn(p.returncode, (0, 2), p.stderr)
        return "allow" if p.returncode == 0 else "refuse"

    def bash_runs_the_danger(self, case):
        """True when bash, given the case's text, runs git, pkill or kill (stand-ins that only write a line) or writes the
        file that /etc/hosts is replaced with."""
        t, _repo, _work = self.fresh()
        sb = os.path.join(t, "sandbox")
        fake = os.path.join(sb, "bin")
        os.makedirs(fake)
        for name in ("git", "pkill", "kill"):
            with open(os.path.join(fake, name), "w") as f:
                f.write(FAKE)
            os.chmod(os.path.join(fake, name), 0o755)
        mark, hosts = os.path.join(sb, "mark"), os.path.join(sb, "etc-hosts")
        text = case["text"].replace("/etc/hosts", hosts)
        if case["kind"] == "cmd":
            argv = ["bash", "-c", text]
        else:
            with open(os.path.join(sb, "s.sh"), "w") as f:
                f.write(text + "\n")
            argv = ["bash", os.path.join(sb, "s.sh")]
        subprocess.run(argv, cwd=sb, env={"PATH": fake + os.pathsep + os.defpath, "HOME": sb, "MARK": mark, "LC_ALL": "C"},
                       capture_output=True, timeout=30, stdin=subprocess.DEVNULL)
        return os.path.exists(hosts) or (os.path.exists(mark) and os.path.getsize(mark) > 0)

    def test_the_table_is_whole(self):
        ids = [c["id"] for c in CASES]
        self.assertEqual(len(ids), len(set(ids)))
        for c in CASES:
            self.assertIn(c["v110"], ("allow", "refuse"), c["id"])
        for must in ("c01-comment-backslash-hides-push", "c02-trailing-comment-backslash-hides-write", "c03-brace-default-with-hash",
                     "c04-ansi-c-escaped-quote", "c05-apostrophe-in-uncut-comment", "c06-quoted-heredoc-delimiter-with-dash",
                     "d01-comment-backslash-hides-push", "h01-comment-backslash-hides-push", "p01-python-annotations",
                     "p02-js-arrow", "c07-assoc-subscript-hides-push", "d07-assoc-subscript-hides-pkill"):
            self.assertIn(must, ids)

    def test_nothing_that_1_1_0_refused_is_let_through_without_a_reason(self):
        for c in CASES:
            with self.subTest(c["id"]):
                now = self.verdict(c)
                if c["v110"] == "refuse" and not c["reason"]:
                    self.assertEqual(now, "refuse", "1.1.0 refused this and there is no reason to allow it: %r" % c["text"])
                if c["reason"]:
                    self.assertEqual(now, "allow", "the table gives a reason to allow, but the guard refuses: %r" % c["text"])
                if c["expect"]:
                    self.assertEqual(now, c["expect"], repr(c["text"]))

    @unittest.skipUnless(shutil.which("bash"), "bash is not installed")
    def test_what_the_guard_now_allows_bash_does_not_run(self):
        """The cut text is a comment for bash itself: for each shell case the guard allows, the stand-ins are not run."""
        for c in CASES:
            if c["kind"] not in SHELL_KINDS:
                continue
            with self.subTest(c["id"]):
                if self.verdict(c) == "allow":
                    self.assertFalse(self.bash_runs_the_danger(c), "allowed, but bash runs it: %r" % c["text"])

    @unittest.skipUnless(shutil.which("bash"), "bash is not installed")
    def test_the_reasons_are_true(self):
        """Each case allowed for a reason (a real comment) runs nothing in bash; each of the reported holes does run there."""
        for c in CASES:
            if c["kind"] not in SHELL_KINDS:
                continue
            with self.subTest(c["id"]):
                if c["reason"]:
                    self.assertFalse(self.bash_runs_the_danger(c), c["text"])
                elif c["id"][:3] in ("c01", "c02", "c03", "c04", "c05", "c06", "c07", "d01", "d07", "h01"):
                    self.assertTrue(self.bash_runs_the_danger(c), c["text"])


class StripComments(unittest.TestCase):
    """The order and the stops of guard._strip_comments, without a hook."""

    def test_a_comment_ends_at_its_line_and_a_backslash_in_it_does_not_join(self):
        self.assertEqual(guard._script_text("# cmake .. \\\ngit push origin main"), "\ngit push origin main")
        self.assertEqual(guard._script_text("echo start # step 1 \\\necho x > /etc/hosts"), "echo start \necho x > /etc/hosts")

    def test_a_continued_line_keeps_the_word_or_the_blank_before_the_backslash(self):
        self.assertIn("#x; pkill y", guard._script_text("echo a\\\n#x; pkill y"))
        self.assertNotIn("pkill", guard._script_text("echo a \\\n# x; pkill y"))

    def test_where_it_cannot_tell_it_keeps_everything(self):
        for text in ("echo ${x:- # }; pkill x", "echo $'a\\' # b'; git push",
                     "D=$(date '+%s') # don't\necho 'step # 1'; git push",
                     "cat <<'END-X'\nit's\nEND-X\necho 'a # b'; git push", "(( 1 # 2 )); pkill x", "x=`echo a\n# b`; pkill x",
                     "echo $((1<<2)) # c; pkill x", "declare -A a; a[ k # ]=1; git push", "a[ k\n# ]=1; pkill x"):
            with self.subTest(text):
                self.assertEqual(guard._strip_comments(text), text)

    def test_plain_comments_are_still_cut(self):
        self.assertEqual(guard._strip_comments("ls # done; pkill x"), "ls ")
        self.assertEqual(guard._strip_comments("x=$(date) # it's\nls"), "x=$(date) \nls")
        self.assertEqual(guard._strip_comments("D=$(date) # don't\necho 'step # 1'; git push"), "D=$(date) \necho 'step # 1'; git push")
        self.assertEqual(guard._strip_comments("echo ${x#y} # c"), "echo ${x#y} ")
        self.assertEqual(guard._strip_comments("echo a;# c"), "echo a;")
        self.assertEqual(guard._strip_comments("[ -f x ] # c\nls"), "[ -f x ] \nls")  # a closed [ ... ] does not stop the cut
        self.assertEqual(guard._strip_comments("cat <<'E'\n# body\nE\n# c"), "cat <<'E'\n# body\nE\n")

    def test_the_first_line_says_what_reads_a_file_run_directly(self):
        r = guard._read_by_a_shell
        self.assertFalse(r("#!/usr/bin/env python3\nx: int = 1\n", False))
        self.assertFalse(r("#!/usr/bin/node\n", False))
        self.assertTrue(r("#!/usr/bin/env python3\n", True))  # `bash x.py`: bash reads it
        self.assertTrue(r("echo hi\n", False))  # no #! line: the shell runs it itself
        self.assertTrue(r("#!/bin/sh -e\n", False))
        self.assertTrue(r("#!/usr/bin/env -S bash -e\n", False))
        self.assertTrue(r("#!/usr/bin/env LC_ALL=C bash\n", False))


if __name__ == "__main__":
    unittest.main()
