"""wisoallowrev F1: `git diff/log/show --output FILE` writes FILE anywhere, and headless runs allow `Bash(git log:*)` and
`Bash(git show:*)` by default (round_headless.DEFAULT_ALLOW; an owner may add `git diff`), so claude no longer asks. The guard refuses
the option; the same output through `> FILE` stays allowed inside the repository and is checked like any redirection."""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import guard  # noqa: E402

ROOT = "/opt/wt"


class GitOutputOption(unittest.TestCase):
    def test_output_option_is_refused(self):
        for cmd in ("git diff --output=/nonexistent/x", "git diff --output /nonexistent/x",
                    "git log -p --output=/nonexistent/x", "git show --output /nonexistent/x HEAD",
                    "git -C /opt/wt diff --stat --output=/opt/wt/x", "git diff-tree -p --output=/nonexistent/x HEAD",
                    "git whatchanged --output=/nonexistent/x", "git diff --no-index --output=/nonexistent/x a b"):
            with self.subTest(cmd=cmd):
                self.assertIn("--output", guard.check_command(cmd) or "")

    def test_reads_stay_allowed(self):
        for cmd in ("git diff", "git diff --stat", "git log --oneline -5", "git show HEAD",
                    "git diff --output-indicator-new=+ HEAD", "git status --porcelain", "git apply --check p.patch",
                    "git log -- --output", "git grep -e --output"):
            with self.subTest(cmd=cmd):
                self.assertIsNone(guard.check_command(cmd))

    def test_redirect_inside_is_fine_outside_is_not(self):
        self.assertIsNone(guard.check_write_targets("git diff > /opt/wt/d.patch", ROOT, [ROOT], ROOT))
        self.assertIsNotNone(guard.check_write_targets("git diff > /nonexistent/d.patch", ROOT, [ROOT], ROOT))

    def test_default_allow_matches_the_commands_checked_here(self):
        import round_headless
        subs = {r[len("Bash(git "):].split()[0].rstrip(":*)") for r in round_headless.DEFAULT_ALLOW}
        self.assertLessEqual(subs, {"apply", "status", "diff", "log", "show"})  # a new default needs a look here


if __name__ == "__main__":
    unittest.main()
