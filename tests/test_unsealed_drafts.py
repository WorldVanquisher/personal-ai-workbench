"""NIGHT-20261130 PFX-015 (F22): `pai handoff seal` reports a draft in the work folder that was never sealed, and
refuses with --strict. Disposable folders only."""
import os
import sys
import tempfile
import shutil
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.dirname(HERE))
from test_pai import Fixture, run_cli  # noqa: E402
from test_handoff_v2 import BASE, HEAD, ITEMS, NEXT_PR  # noqa: E402


def wr(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)


class Drafts(unittest.TestCase):
    def setUp(self):
        self.t = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.t, True)
        self.f = Fixture(self.t)
        self.p = self.f.project()
        self.work = os.path.join(self.t, "work")
        wr(os.path.join(self.work, "items.txt"), ITEMS)
        self.q = os.path.join(self.work, "queue")
        for args in (("queue", "init", self.q, "--from", os.path.join(self.work, "items.txt"), "--checkpoint",
                      "PAI-R6-COR-002", "--write"),
                     ("queue", "mark", self.q, "PAI-R6-COR-001", "done", "--evidence", "tests/test_x.py")):
            self.ok(*args)
        out = self.ok("--config", str(self.f.cfg), "handoff", "new", "demo", "--task-id", "PAI-R6-COR-002",
                      "--round", "R7-T", "--lane", "rules", "--checkpoint", "cp-A", "--queue", self.q,
                      "--base-sha", BASE, "--head-sha", HEAD, "--summary", "Block A", "--implementation", "two items",
                      "--source", "implementation=real run", "--validation", "tests/ OK",
                      "--commit", "none (owner-only)", "--merge", "not merged (owner-only)",
                      "--deployment", "none", "--blocker", "none", "--next", "PAI-R6-COR-003")
        with open(out.strip(), encoding="utf-8") as f:
            body = f.read()
        self.src = os.path.join(self.work, "cp-A", "HANDOFF.md")
        wr(self.src, body)
        wr(os.path.join(self.work, "cp-A", "NEXT-PR.md"), NEXT_PR)

    def ok(self, *args):
        rc, out, err = run_cli(*args)
        self.assertEqual(rc, 0, out + err)
        return out

    def seal(self, *extra):
        return run_cli("--config", str(self.f.cfg), "handoff", "seal", "demo", self.src, "--queue", self.q, *extra)

    def sealed_dir(self):
        return os.path.join(self.p.inbox, "R7-T", "rules", "cp-A")

    def test_no_other_draft_no_warning(self):
        rc, out, err = self.seal("--strict")
        self.assertEqual(rc, 0, out + err)
        self.assertNotIn("unsealed draft", out + err)

    def test_a_forgotten_draft_is_a_warning_by_default(self):
        other = os.path.join(self.work, "cp-B", "HANDOFF.md")
        wr(other, "a draft nobody sealed\n")
        rc, out, err = self.seal()
        self.assertEqual(rc, 0, out + err)
        self.assertIn("WARNING unsealed draft: %s" % other, out)
        self.assertTrue(os.path.isdir(self.sealed_dir()))

    def test_strict_refuses_and_writes_nothing(self):
        wr(os.path.join(self.work, "cp-B", "NEXT-PR.md"), "unsealed\n")
        rc, out, err = self.seal("--strict")
        self.assertEqual(rc, 1, out + err)
        self.assertIn("unsealed draft", err)
        self.assertFalse(os.path.exists(self.sealed_dir()))

    def test_a_draft_that_was_sealed_before_is_not_reported_until_it_changes(self):
        self.ok("--config", str(self.f.cfg), "handoff", "seal", "demo", self.src, "--queue", self.q)
        from pai import handoff
        lane = os.path.join(self.p.inbox, "R7-T", "rules")
        self.assertEqual(handoff.unsealed_drafts(self.work, lane), [])
        with open(self.src, "a") as f:
            f.write("edited after sealing\n")
        self.assertEqual(handoff.unsealed_drafts(self.work, lane), [self.src])


if __name__ == "__main__":
    unittest.main()
