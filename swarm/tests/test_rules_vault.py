"""PAI/rules/<ROUND>-<lane>.md, the managed Obsidian notes of the rules (R7-INB-017): shown, never decided there."""
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.dirname(HERE))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "mdserver"))
import helpers  # noqa: E402
import round as rnd  # noqa: E402
import rules_vault  # noqa: E402

PAI = os.path.join(os.path.dirname(helpers.SWARM), "bin", "pai.py")


def slurp(p):
    with open(p, encoding="utf-8") as f:
        return f.read()


class RulesNotes(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = os.path.realpath(tempfile.mkdtemp(prefix="pai-rules-vault-"))
        tools = [os.path.dirname(shutil.which(t)) for t in ("git", "ps") if shutil.which(t)]
        env = {"HOME": os.path.join(cls.tmp, "h"), "PATH": os.pathsep.join(dict.fromkeys(tools + ["/usr/bin", "/bin"])),
               "LANG": "C.UTF-8"}
        os.makedirs(env["HOME"])
        cls.demo = os.path.join(cls.tmp, "demo")
        code = ("import argparse, sys; sys.path.insert(0, %r); import guide; sys.exit(guide.main(argparse.Namespace("
                "dir=%r, cleanup=None, round=True, recovery=False, handoff=None)))" % (helpers.SWARM, cls.demo))
        p = subprocess.run([sys.executable, "-B", "-c", code], env=dict(env, PYTHONPATH=os.path.dirname(helpers.SWARM)),
                           cwd=env["HOME"], capture_output=True, text=True, stdin=subprocess.DEVNULL, timeout=240)
        assert p.returncode == 0, p.stdout + p.stderr
        cls.rdir = os.path.join(cls.demo, "vault", "Agent Inbox", "R-DEMO")

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, True)

    def setUp(self):
        self.r = rnd.load_round(os.path.join(self.rdir, "ROUND.json"))
        shutil.rmtree(os.path.join(self.r["vault"], "PAI", "rules"), True)
        self.logs = []

    def test_preview_writes_nothing_then_write_creates_one_note_per_lane_and_again_changes_nothing(self):
        res = rules_vault.write_notes(self.r, False)
        self.assertEqual(set(res.values()), {"preview"})
        self.assertFalse(os.path.exists(os.path.join(self.r["vault"], "PAI", "rules")))
        res = rules_vault.write_notes(self.r, True, self.logs.append)
        self.assertEqual(sorted(os.path.basename(p) for p in res), ["R-DEMO-alpha.md", "R-DEMO-beta.md"])
        self.assertEqual(set(res.values()), {"created"})
        before = {p: slurp(p) for p in res}
        self.assertEqual(set(rules_vault.write_notes(self.r, True, self.logs.append).values()), {"unchanged"})
        self.assertEqual({p: slurp(p) for p in res}, before, "the same state twice changes no byte")

    def test_the_note_shows_the_waiting_proposal_and_has_no_way_to_decide(self):
        rules_vault.write_notes(self.r, True, self.logs.append)
        text = slurp(rules_vault.note_path(self.r, "alpha"))
        self.assertIn('pai_managed: "rules/1"', text)
        self.assertIn("proposals_waiting: 1", text)
        self.assertIn("DEM-A-P001", text)
        self.assertIn("alpha, beta", text)
        self.assertIn("CLAUDE.local.md", text)
        for field in ("choice:", "approved:", "status: answered"):
            self.assertNotIn(field, text, "no box to tick: approving needs the sealed sha256 on the page")
        self.assertIn("/rules", text)

    def test_a_note_edited_by_hand_or_not_ours_is_left_alone(self):
        rules_vault.write_notes(self.r, True, self.logs.append)
        p = rules_vault.note_path(self.r, "alpha")
        with open(p, "a", encoding="utf-8") as f:
            f.write("my own remark\n")
        mine = slurp(p)
        os.remove(rules_vault.note_path(self.r, "beta"))
        with open(rules_vault.note_path(self.r, "beta"), "w", encoding="utf-8") as f:
            f.write("# written by the owner\n")
        res = rules_vault.write_notes(self.r, True, self.logs.append)
        self.assertEqual(res[p], "SKIPPED edited")
        self.assertEqual(res[rules_vault.note_path(self.r, "beta")], "SKIPPED unmanaged")
        self.assertEqual(slurp(p), mine)

    def test_a_lane_whose_worktree_is_missing_still_gets_a_note_that_says_so(self):
        r = dict(self.r, lanes=[dict(self.r["lanes"][0], worktree=os.path.join(self.tmp, "nowhere"))])
        rules_vault.write_notes(r, True, self.logs.append)
        text = slurp(rules_vault.note_path(r, "alpha"))
        self.assertIn("readable: false", text)
        self.assertIn("not on this machine", text)

    def test_the_command_previews_and_writes(self):
        env = dict(os.environ)
        out = subprocess.run([sys.executable, "-B", PAI, "agents", "vault", self.rdir], env=env, capture_output=True,
                             text=True, stdin=subprocess.DEVNULL, timeout=120)
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertIn("would write", out.stdout)
        self.assertFalse(os.path.exists(os.path.join(self.r["vault"], "PAI", "rules")))


if __name__ == "__main__":
    unittest.main()
