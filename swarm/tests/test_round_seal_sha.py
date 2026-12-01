"""GTE-003 (b2 F3): the handoff_sha256 that SEAL.json records is checked, also when body_sha256 is there.
Approval rewrites the front matter only, so the check restores the approval keys before it compares."""
import json
import os
import shutil
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
sys.path.insert(0, os.path.dirname(os.path.dirname(HERE)))
import round_collect as rc  # noqa: E402
from pai import handoff  # noqa: E402

SOURCE = ("---\nformat: pai-handoff/2\nstatus: draft\napproved: false\nlane: x\n---\n\n# t\n\n## Summary\n\nok\n")


class HandoffSha(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp(prefix="seal-")
        self.addCleanup(shutil.rmtree, self.d)
        body = handoff.body_sha(SOURCE)
        self.sealed = handoff.with_front_matter(SOURCE, {"status": "sealed", "sealed_sha256": body,
                                                         "approval": "pending"})
        self.seal = {"format": "pai-seal/1", "body_sha256": body,
                     "handoff_sha256": rc.rnd.sha256_bytes(self.sealed.encode())}
        self.write(self.sealed)

    def write(self, text):
        with open(os.path.join(self.d, "HANDOFF.md"), "w", encoding="utf-8", newline="") as f:
            f.write(text)
        with open(os.path.join(self.d, "SEAL.json"), "w") as f:
            json.dump(self.seal, f)

    def test_as_sealed(self):
        self.assertEqual(rc.check_seal(self.d), ("ok", []))
        self.assertEqual(rc.handoff_sha_state(self.d, self.seal), "ok")

    def test_a_wrong_handoff_sha_is_a_mismatch(self):
        h = self.seal["handoff_sha256"]
        for bad in (h[:10] + ("0" if h[10] != "0" else "1") + h[11:], h[:16]):
            self.seal["handoff_sha256"] = bad
            self.write(self.sealed)
            state, names = rc.check_seal(self.d)
            self.assertEqual(state, "MISMATCH")
            self.assertIn("handoff_sha256", " ".join(names))

    def test_approval_in_the_front_matter_is_still_ok(self):
        for decision, approved in (("approved", "true"), ("rejected", "false")):
            self.write(handoff.with_front_matter(self.sealed, {"status": decision, "approved": approved,
                                                               "approval": decision}))
            self.assertEqual(rc.check_seal(self.d), ("ok", []))
        self.write(handoff.with_front_matter(self.sealed, {"approved": "true"}))  # ticked in Obsidian, not recorded yet
        self.assertEqual(rc.check_seal(self.d), ("ok", []))

    def test_another_front_matter_change_before_any_decision_is_a_mismatch(self):
        self.write(self.sealed.replace("lane: x", "lane: y"))
        self.assertEqual(rc.check_seal(self.d)[0], "MISMATCH")

    def test_after_a_decision_a_rewritten_front_matter_is_reported_as_unverifiable_not_as_tampering(self):
        text = handoff.with_front_matter(self.sealed, {"status": "approved", "approved": "true", "approval": "approved"})
        self.write(text.replace("lane: x", 'lane: "x"'))  # Obsidian rewrote the properties
        with open(os.path.join(self.d, "DECISION.json"), "w") as f:
            json.dump({"decision": "approved", "body_sha256": self.seal["body_sha256"]}, f)
        self.assertEqual(rc.check_seal(self.d), ("ok", []))
        self.assertEqual(rc.handoff_sha_state(self.d, self.seal), "unverifiable")

    def test_a_ticked_approval_does_not_excuse_a_wrong_sha_without_a_decision(self):
        self.seal["handoff_sha256"] = "0" * 64
        self.write(handoff.with_front_matter(self.sealed, {"approved": "true"}))
        self.assertEqual(rc.check_seal(self.d)[0], "MISMATCH")

    def test_a_seal_without_handoff_sha_still_checks_the_body(self):
        del self.seal["handoff_sha256"]
        self.write(self.sealed)
        self.assertEqual(rc.check_seal(self.d), ("ok", []))


if __name__ == "__main__":
    unittest.main()
