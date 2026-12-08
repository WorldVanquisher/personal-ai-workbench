"""PAIR8-20261208 waitref (W4 and the end-to-end of W1/W2): `pai round wait` checks a lane's handoff folder when DONE is there
(patches/N.patch <-> commit-messages/N.txt, files NEXT-PR.md / RESULTS.md name), --strict-handoff makes that the exit code, and
a real (stand-in claude) run writes <run>.refusals.jsonl that `wait --refusals` lists. Own isolation: the caller's environment
(tools/strict_unittest.CALLER_ENV) is dropped and HOME is a temporary folder."""
import json
import os
import sys
import tempfile
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
SWARM = os.path.dirname(HERE)
sys.path.insert(0, SWARM)
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(os.path.dirname(SWARM), "tools"))
from strict_unittest import CALLER_ENV  # noqa: E402
import round_wait  # noqa: E402
import test_round_wait as trw  # noqa: E402


def put(root, rel, text="x\n"):
    p = os.path.join(root, rel)
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, "w") as f:
        f.write(text)


class Gaps(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.h = os.path.join(self.tmp.name, "lane")
        os.makedirs(self.h)

    def test_a_whole_handoff_has_no_gap(self):
        put(self.h, "patches/1.patch")
        put(self.h, "commit-messages/1.txt")
        put(self.h, "proposals/AGENTS-x.md")
        put(self.h, "NEXT-PR.md", "`git apply patches/1.patch`, message `commit-messages/1.txt`; see $HANDOFF/proposals/AGENTS-x.md.\n"
                                  "Placeholders patches/N.patch, commit-messages/<N>.txt, patches/*.patch and proposals/ are not files.\n")
        self.assertEqual(round_wait.handoff_gaps(self.h), [])

    def test_no_code_and_an_empty_folder_are_whole(self):
        self.assertEqual(round_wait.handoff_gaps(self.h), [])
        put(self.h, "NEXT-PR.md", "无代码提交\n")
        self.assertEqual(round_wait.handoff_gaps(self.h), [])
        self.assertEqual(round_wait.handoff_gaps(os.path.join(self.h, "nope")), [])

    def test_a_patch_without_its_message_and_the_reverse(self):
        put(self.h, "patches/1.patch")
        put(self.h, "patches/2.patch")
        put(self.h, "commit-messages/2.txt")
        put(self.h, "commit-messages/3.txt")
        self.assertEqual(round_wait.handoff_gaps(self.h), ["commit-messages/1.txt missing (patches/1.patch is there)",
                                                          "patches/3.patch missing (commit-messages/3.txt is there)"])

    def test_a_file_named_in_next_pr_or_results_that_is_not_there(self):
        put(self.h, "NEXT-PR.md", "1. `commit-messages/1.txt`\n| patches/1.patch. | proposals/a.patch, |\n**proposals/b.md**\n")
        put(self.h, "RESULTS.md", "see ${HANDOFF}/proposals/c.md and %s/proposals/d.md and ./patches/e.patch\n" % self.h)
        self.assertEqual(round_wait.handoff_gaps(self.h), [
            "commit-messages/1.txt missing (named in NEXT-PR.md)", "patches/1.patch missing (named in NEXT-PR.md)",
            "proposals/a.patch missing (named in NEXT-PR.md)", "proposals/b.md missing (named in NEXT-PR.md)",
            "proposals/c.md missing (named in RESULTS.md)", "proposals/d.md missing (named in RESULTS.md)",
            "patches/e.patch missing (named in RESULTS.md)"])

    def test_a_path_in_another_folder_is_not_this_handoffs_gap(self):
        put(self.h, "NEXT-PR.md", "other lane: /srv/x/other/proposals/AGENTS-y.patch and ../other/patches/1.patch\n")
        self.assertEqual(round_wait.handoff_gaps(self.h), [])


class EndToEnd(trw.Wait):
    """The stand-in claude of test_round_wait; only the tests below run (the inherited ones are switched off)."""

    def setUp(self):
        env = mock.patch.dict(os.environ)
        env.start()
        self.addCleanup(env.stop)
        for k in CALLER_ENV:
            os.environ.pop(k, None)
        os.environ["HOME"] = tempfile.mkdtemp()
        super().setUp()

    def done(self, lane="alpha"):
        put(self.lane(lane)["handoff_dir"], "DONE", "now\n")

    def test_a_run_writes_its_refusals_file_and_the_record_points_at_it(self):
        guard = "PreToolUse:Bash hook error: [python3 /x/round_guard.py --a --b]: pai-swarm guard: `git add` is disabled [Bash]"
        self.behave(refusals=[guard, "Permission for this command was denied by a built-in Claude Code safety check: nope",
                              "Permission to use Bash with command x has been denied."])
        code, out, err = self.go("alpha")
        self.assertEqual(code, 0, out + err)
        self.assertIn("  refused  guard 1, permission 1, classifier 0, builtin 1", out)
        ref = self.lane()["events"][-1]["refused"]
        self.assertEqual((ref["guard"], ref["permission"], ref["classifier"], ref["builtin"]), (1, 1, 0, 1))
        self.assertRegex(ref["file"], r"^headless/[^/]+\.refusals\.jsonl$")
        with open(os.path.join(self.lane()["work_dir"], ref["file"])) as f:
            recs = [json.loads(x) for x in f]
        self.assertEqual([r["kind"] for r in recs], ["guard", "builtin", "permission"])
        self.assertEqual(recs[0]["command"], "SECRET-COMMAND")  # the stand-in's command
        self.assertEqual(recs[0]["tool"], "Bash")

    def test_wait_lists_every_refusal_only_with_the_flag(self):
        self.behave(refusals=["pai-swarm guard: a%d [Bash]" % i for i in range(5)] + ["Permission for this command was denied by a built-in Claude Code safety check"])
        code, launch_out, err = self.go("alpha")
        self.assertEqual(code, 0, launch_out + err)
        code, plain, err = self.wait("alpha")
        self.assertEqual((code, err), (0, ""))
        self.assertNotIn("refusals", plain)
        self.assertEqual(len([x for x in plain.splitlines() if x.startswith("           ")]), 3)  # the first three, as before
        code, out, err = self.wait("alpha", "--refusals")
        self.assertEqual((code, err), (0, ""))
        self.assertTrue(out.startswith(plain.rstrip("\n").rsplit("\n", 1)[0]) or plain.splitlines()[0] in out)
        self.assertIn("  refusals 6", out)
        self.assertIn("    5. [guard] a4 [Bash]", out)
        self.assertIn("    6. [builtin] Permission for this command was denied", out)
        self.assertIn("       Bash: SECRET-COMMAND", out)

    def test_an_incomplete_handoff_is_a_line_and_only_strict_changes_the_exit(self):
        code, out, err = self.go("alpha")
        self.assertEqual(code, 0, out + err)
        h = self.lane()["handoff_dir"]
        put(h, "NEXT-PR.md", "message: commit-messages/1.txt\n")
        code, early, err = self.wait("alpha", "--strict-handoff")
        self.assertEqual(code, 0, early)  # no DONE yet: nothing is checked
        self.assertNotIn("INCOMPLETE", early)
        self.done()
        code, out, err = self.wait("alpha")
        self.assertEqual(code, 0, out)
        lines = out.splitlines()
        i = lines.index(next(x for x in lines if x.startswith("  handoff  DONE present")))
        self.assertEqual(lines[i + 1], "  handoff  INCOMPLETE: commit-messages/1.txt missing (named in NEXT-PR.md)")
        code, out, err = self.wait("alpha", "--strict-handoff")
        self.assertEqual(code, 1, out)
        put(h, "commit-messages/1.txt")
        put(h, "patches/1.patch")
        code, out, err = self.wait("alpha", "--strict-handoff")
        self.assertEqual(code, 0, out)
        self.assertNotIn("INCOMPLETE", out)


for _name in [n for n in dir(trw.Wait) if n.startswith("test")]:  # the inherited tests belong to test_round_wait
    setattr(EndToEnd, _name, None)

if __name__ == "__main__":
    unittest.main()
