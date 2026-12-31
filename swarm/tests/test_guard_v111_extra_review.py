"""PAIR39 review: the 1.1.1 extra checks, held without bash. test_guard_vs_110 shows the same holes through bash (and is
skipped where bash is not installed); here the verdicts of the hook alone are checked, so breaking the rule that a
backslash in a comment does not join (_script_text_v111) or the second pass with a whole-word here-document delimiter
(`<<E-1`, _whole_word_delimiters) turns a test red on any machine with git."""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

GUARD = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "guard.py")

REFUSED = {
    "comment-backslash": "echo ok # note \\\npkill -f claude",
    "comment-backslash-push": "ls # see below \\\ngit push origin main",
    "odd-delimiter": "cat <<E-1\nit's\nE-1\necho 'a # b'; pkill -f claude",
    "odd-delimiter-push": "cat <<E-1\nx\nE\nE-1\ngit push origin main",
    "trailing-comment-in-script": "echo ok # git push origin main",  # 1.1.0 read the words of a trailing comment
}
ALLOWED = {
    "comment-backslash": "echo ok # note \\\nls",
    "odd-delimiter": "cat <<E-1\nit's\nE-1\nls",
}


@unittest.skipUnless(shutil.which("git"), "git is not installed")
class ExtraChecksWithoutBash(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.n = 0

    def hook(self, how, text):
        self.n += 1
        t = os.path.join(os.path.realpath(self.tmp.name), str(self.n))
        repo, work = os.path.join(t, "wt"), os.path.join(t, "work")
        os.makedirs(repo)
        os.makedirs(work)
        subprocess.run(["git", "init", "-q"], cwd=repo, check=True, capture_output=True)
        if how == "typed":
            cmd = text
        else:
            with open(os.path.join(repo, "s.sh"), "w") as f:
                f.write(text + "\n")
            cmd = "bash s.sh"
        argv = [sys.executable, "-B", GUARD, "bash", "--root", repo, "--allow", ".", "--lane-dir", work, "--strict-destructive"]
        p = subprocess.run(argv, input=json.dumps({"tool_name": "Bash", "tool_input": {"command": cmd}, "cwd": repo}),
                           capture_output=True, text=True)
        self.assertIn(p.returncode, (0, 2), p.stderr)
        return p.returncode

    def test_refused_typed_and_on_disk(self):
        for name, text in REFUSED.items():
            for how in ("typed", "disk"):
                if name == "trailing-comment-in-script" and how == "typed":
                    continue
                with self.subTest(name=name, how=how):
                    self.assertEqual(self.hook(how, text), 2, text)

    def test_the_same_forms_without_a_refused_command_are_allowed_in_a_script(self):
        for name, text in ALLOWED.items():
            with self.subTest(name):
                self.assertEqual(self.hook("disk", text), 0, text)


if __name__ == "__main__":
    unittest.main()
