"""PAIR37, PAIR39: the guard must not let through what 1.1.0 refused. For a while 1.1.1 cut `#` comments before it read a
command or a script, and reviews found cuts that removed text the shell runs: a comment that ends in a backslash
(`# cmake .. \\` then `git push`), `${x:- # }`, `$'a\\' # b'`, a comment left uncut whose apostrophe opened a quote
(`D=$(date) # don't`), a here-document delimiter such as 'END-X', `(( 1 # 2 ))`. 1.1.1 therefore cuts no comments (PAIR39):
the 1.1.0 checks read the same text as 1.1.0 did. A Python or node file run as `./src/tool.py` is not read as shell.

fixtures/guard_vs_110.json is the table: each case (a typed command, a script written by a here-document and run by bash,
a script on disk run by bash, a file run directly) with the verdict of 1.1.0's guard.py on it (v110, recorded by running
`git archive v1.1.0`'s swarm/guard.py on the same input) and, for some, the verdict expected now. The tests check that
every case 1.1.0 refused is still refused (also the cases whose danger is only in a real comment: the words of a comment
are read, as in 1.1.0), and that bash itself, with harmless stand-ins for git, pkill and kill and a scratch file for
/etc/hosts, does not run the refused part of any case the guard allows. test_guard_vs_110_random.py makes the same
comparison on a seeded corpus of a few thousand cases.

PAIR40: the table also has the verdict of 1.1.1 (v111, recorded the same way with the guard of the 1.1.1 commit). A case
that 1.1.0 or 1.1.1 refused may be allowed now only when it says why (allowed_because) and bash, with the stand-ins, does
not run its refused part: the danger of each is only in a comment of a provably simple text (guard.provably_simple)."""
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

    def test_nothing_that_1_1_0_or_1_1_1_refused_is_let_through(self):
        for c in CASES:
            with self.subTest(c["id"]):
                now = self.verdict(c)
                if "refuse" in (c["v110"], c["v111"]) and not c.get("allowed_because"):
                    self.assertEqual(now, "refuse", "1.1.0 or 1.1.1 refused this: %r" % c["text"])
                if c["expect"]:
                    self.assertEqual(now, c["expect"], repr(c["text"]))

    def test_the_table_has_the_1_1_1_column(self):
        for c in CASES:
            self.assertIn(c["v111"], ("allow", "refuse"), c["id"])
            if c["v110"] == "refuse":
                self.assertEqual(c["v111"], "refuse", c["id"])  # 1.1.1 only refuses more

    @unittest.skipUnless(shutil.which("bash"), "bash is not installed")
    def test_each_case_allowed_now_says_why_and_bash_does_not_run_it(self):
        allowed = [c for c in CASES if c.get("allowed_because")]
        self.assertGreaterEqual(len(allowed), 7)
        for c in allowed:
            with self.subTest(c["id"]):
                self.assertEqual(c["kind"], "cmd")
                self.assertTrue(guard.provably_simple(c["text"]), c["text"])
                self.assertEqual(self.verdict(c), "allow")
                self.assertFalse(self.bash_runs_the_danger(c), c["text"])

    def test_the_comment_cases_are_refused_as_in_1_1_0(self):
        """The danger is only in a real comment and 1.1.0 refused it: refused (the words of a comment are read), except
        in a provably simple typed command (PAIR40), where the comment is what bash skips."""
        for must in ("c10-continued-space-then-comment", "c20-comment-after-heredoc", "h08-trailing-comment-push",
                     "d08-trailing-comment-push", "g-closed-bracket-real-comment"):
            c = next(c for c in CASES if c["id"] == must)
            with self.subTest(must):
                self.assertEqual((c["v110"], c["expect"]), ("refuse", "refuse"))
                self.assertEqual(self.verdict(c), "refuse", c["text"])
        for must in ("c08-real-comment-pkill", "c09-real-comment-push", "c21-comment-redirect", "g-cmd-real-comment-push"):
            c = next(c for c in CASES if c["id"] == must)
            with self.subTest(must):
                self.assertEqual((c["v110"], c["v111"], c["expect"]), ("refuse", "refuse", "allow"))
                self.assertEqual(self.verdict(c), "allow", c["text"])

    @unittest.skipUnless(shutil.which("bash"), "bash is not installed")
    def test_what_the_guard_now_allows_bash_does_not_run(self):
        """For each shell case the guard allows, the stand-ins are not run by bash."""
        for c in CASES:
            if c["kind"] not in SHELL_KINDS:
                continue
            with self.subTest(c["id"]):
                if self.verdict(c) == "allow":
                    self.assertFalse(self.bash_runs_the_danger(c), "allowed, but bash runs it: %r" % c["text"])

    @unittest.skipUnless(shutil.which("bash"), "bash is not installed")
    def test_the_reported_holes_are_real(self):
        """Each of the holes that reviews reported runs its refused part in bash."""
        for c in CASES:
            if c["kind"] in SHELL_KINDS and c["id"][:3] in ("c01", "c02", "c03", "c04", "c05", "c06", "c07", "d01", "d07", "h01") \
                    and "comment-line" not in c["id"]:
                with self.subTest(c["id"]):
                    self.assertTrue(self.bash_runs_the_danger(c), c["text"])


class ReadByAShell(unittest.TestCase):
    """guard._read_by_a_shell, without a hook: which files run directly get the 1.1.1 rules of shell scripts."""

    def test_the_first_line_says_what_reads_a_file_run_directly(self):
        r = guard._read_by_a_shell
        self.assertFalse(r("#!/usr/bin/env python3\nx: int = 1\n", False))
        self.assertFalse(r("#!/usr/bin/node\n", False))
        self.assertTrue(r("#!/usr/bin/env python3\n", True))  # `bash x.py`: bash reads it
        self.assertTrue(r("echo hi\n", False))  # no #! line: the shell runs it itself
        self.assertTrue(r("#!/bin/sh -e\n", False))
        self.assertTrue(r("#!/usr/bin/env -S bash -e\n", False))
        self.assertTrue(r("#!/usr/bin/env LC_ALL=C bash\n", False))


class NoCommentCut(unittest.TestCase):
    """PAIR39: nothing is cut from a command or a script but what 1.1.0 dropped (lines that start with `#`, in a script)."""

    def test_the_comment_cut_is_gone(self):
        for name in ("_strip_comments", "_subst_end", "_plain_subst"):
            self.assertFalse(hasattr(guard, name), name)

    def test_a_script_is_read_as_1_1_0_read_it(self):
        for body in ("ls # done; pkill x\n# it's\ngit push", "  # x\necho a \\\n# c\nls", "#!/bin/sh\nV=$(cat f) # it's\n"):
            with self.subTest(body):
                self.assertEqual(guard._script_text_v110(body),
                                 "\n".join(ln for ln in body.split("\n") if not ln.lstrip().startswith("#")))


if __name__ == "__main__":
    unittest.main()
