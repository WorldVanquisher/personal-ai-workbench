"""PAIR8-20261208 waitrefrev (review of waitref): what the review found missing. A key that is the user of a URL, an AWS-style
secret that holds `/`, a stream line with an id that is not a string, a placeholder in NEXT-PR.md, a handoff file that cannot
be read, and the mode of refusals.jsonl. The real shape is used: the reason sits behind a hook command line of 500+
characters. Own isolation: the caller's variables are dropped (tools/strict_unittest.CALLER_ENV) and HOME is a temporary folder."""
import json
import os
import stat
import sys
import tempfile
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
SWARM = os.path.dirname(HERE)
sys.path.insert(0, SWARM)
sys.path.insert(0, os.path.join(os.path.dirname(SWARM), "tools"))
from strict_unittest import CALLER_ENV  # noqa: E402
import round_headless as rh  # noqa: E402
import round_wait  # noqa: E402

HOOK = ("PreToolUse:Bash hook error: [/usr/bin/python3 -B /home/someone/pai-run-a2b249e/swarm/round_guard.py bash --root "
        "/home/someone/bench/pai-round-home/workers/PAIR8-20261208/waitrefrev --extra '/srv/data/obsidian/MainVault/Agent Inbox/"
        "PAIR8-20261208/waitrefrev' --extra /home/someone/bench/pai-round-home/cache/pai-PAIR8-20261208/waitrefrev --allow "
        "review-scratch-nothing-here --allow another-scope/with/a/long/path --allow yet-another-scope/with/a/long/path "
        "--more-flags-to-make-this-line-as-long-as-the-real-ones]: pai-swarm guard: ")
AWS = "wJalrXUtnFEMI/K7MDENG/bPxRfiCYEXAMPLEKEY"
GHP = "ghp_abcdefghijklmnopqrstuvwxyz0123456789"


class Isolated(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        env = mock.patch.dict(os.environ, {"HOME": self.tmp.name})
        env.start()
        self.addCleanup(env.stop)
        for k in CALLER_ENV:
            os.environ.pop(k, None)


class Masking(Isolated):
    def test_a_key_that_is_the_user_of_a_url_is_masked_wherever_the_prefix_stands(self):
        for text in ("git clone https://%s@github.com/x/y" % GHP, "git clone https://sk-abcdefghijklmnop@host/x",
                     "cat /tmp/%s" % GHP, "echo gho_abcdefghijklmnopqrst > f"):
            got = rh.mask_secrets(text)
            self.assertIn("[redacted]", got, text)
            self.assertNotIn("abcdefghijkl", got, text)

    def test_an_aws_style_secret_with_slashes_is_masked_but_paths_stay(self):
        for text in ("aws_secret_access_key %s" % AWS, "echo %s | aws configure" % AWS, "x=%s" % AWS):
            got = rh.mask_secrets(text)
            self.assertNotIn("K7MDENG", got, text)
            self.assertIn("[redacted]", got, text)
        for text in ("writes /srv/data/obsidian/MainVault/Agent Inbox/PAIR8-20261208/waitref/NEXT-PR-long-name-0123456789.md",
                     "cd /home/a/cache/pai-PAIR7-20261208/roundfix/nogit-bin/'$n'",
                     "reads swarm/tests/test_round_handoff_check_with_a_very_long_name_0123.py",
                     "rm /A1b2C3d4E5f6G7h8I9j0K1l2M3n4O5p6/Q7r8S9t0"):
            self.assertEqual(rh.mask_secrets(text), text)

    def test_behind_a_real_hook_line_the_reason_keeps_its_path_and_loses_the_key(self):
        self.assertGreater(len(HOOK), 500)
        found = rh.refusal_full(HOOK + "`git clone https://%s@github.com/x/y` writes to /home/someone/cache/pai-PAIR7-20261208/"
                                "roundfix/nogit-bin/$n [Bash]" % GHP)
        self.assertEqual(found[0], "guard")
        self.assertNotIn("abcdefghijkl", found[1])
        self.assertIn("/home/someone/cache/pai-PAIR7-20261208/roundfix/nogit-bin/$n", found[1])


class Records(Isolated):
    def stream(self, use_id, result_id):
        return "\n".join([
            json.dumps({"type": "assistant", "message": {"content": [{"type": "tool_use", "id": use_id, "name": "Bash",
                                                                      "input": {"command": "git push"}}]}}),
            json.dumps({"type": "user", "message": {"content": [{"type": "tool_result", "tool_use_id": result_id, "is_error": True,
                                                                 "content": "Permission to use Bash has been denied."}]}})])

    def test_an_id_that_is_not_a_string_does_not_raise(self):
        for bad in ([1], {}, 3, None):
            text = self.stream("a", bad)
            self.assertEqual([r["kind"] for r in rh.refusal_records(text)], ["permission"])
            self.assertEqual(rh.refusals_in(text)["permission"], 1)

    def test_the_file_is_private_like_the_output(self):
        path = os.path.join(self.tmp.name, "r.refusals.jsonl")
        self.assertTrue(rh.write_refusals(path, [{"kind": "guard", "reason": "x", "command": "y", "tool": "Bash"}]))
        self.assertEqual(stat.S_IMODE(os.stat(path).st_mode) & 0o077, 0)


class Handoff(Isolated):
    def folder(self, files):
        d = os.path.join(self.tmp.name, "handoff")
        for rel, text in files.items():
            os.makedirs(os.path.dirname(os.path.join(d, rel)), exist_ok=True)
            with open(os.path.join(d, rel), "w") as f:
                f.write(text)
        return d

    def test_a_placeholder_in_a_name_is_not_a_missing_file(self):
        d = self.folder({"NEXT-PR.md": "rule changes: proposals/AGENTS-<topic>.patch and `proposals/AGENTS-<topic>.md`\n"
                                       "real one: proposals/gone.patch\n"})
        self.assertEqual(round_wait.handoff_gaps(d), ["proposals/gone.patch missing (named in NEXT-PR.md)"])

    @unittest.skipIf(os.name == "nt" or os.geteuid() == 0, "needs a file that its owner cannot read")
    def test_a_file_or_folder_that_cannot_be_read_is_a_gap_not_a_pass(self):
        d = self.folder({"NEXT-PR.md": "patches/9.patch\n", "patches/1.patch": "x", "commit-messages/1.txt": "m"})
        os.chmod(os.path.join(d, "NEXT-PR.md"), 0)
        os.chmod(os.path.join(d, "patches"), 0)
        self.addCleanup(os.chmod, os.path.join(d, "patches"), 0o755)
        self.addCleanup(os.chmod, os.path.join(d, "NEXT-PR.md"), 0o644)
        gaps = round_wait.handoff_gaps(d)
        self.assertTrue(any(g.startswith("NEXT-PR.md cannot be read") for g in gaps), gaps)
        self.assertTrue(any(g.startswith("patches/ cannot be read") for g in gaps), gaps)


if __name__ == "__main__":
    unittest.main()
