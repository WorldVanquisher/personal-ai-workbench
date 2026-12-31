"""PAIR42, PAIR44: nothing 1.1.1 refused is allowed now, on a seeded corpus. No exceptions.

The cases (guard_v111_corpus.cases(): the 1.1.0 comparison's corpus and pools of deletes, writes and git commands from
the outside check of PAIR40) are made from a fixed seed; the verdicts of 1.1.1's swarm/guard.py (the guard of 446fd95)
on them are recorded in fixtures/guard_vs_111_random.json (see guard_v111_corpus for how to record them again). This
guard runs in-process on every case. Each case that 1.1.1 refused must be refused now: PAIR44 took out the two kinds
PAIR42 let through (a comment in a provably simple typed command, the list forms of git)."""
import json
import os
import shutil
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import guard_v111_corpus as corpus  # noqa: E402
import guard_v110_corpus as v110  # noqa: E402

FIXTURE_PATH = os.path.join(HERE, "fixtures", "guard_vs_111_random.json")
RECORD = os.environ.get("PAI_GUARD_RECORD_V111")


@unittest.skipUnless(shutil.which("git") and shutil.which("bash"), "git or bash is not installed")
class RandomVs111(unittest.TestCase):
    @unittest.skipUnless(RECORD, "set PAI_GUARD_RECORD_V111 and PAI_GUARD_RECORD_OUT to record the 1.1.1 verdicts")
    def test_record(self):
        n, refused = corpus.record(RECORD, os.environ["PAI_GUARD_RECORD_OUT"])
        print("%d cases, 1.1.1 refused %d" % (n, refused))

    @classmethod
    def fixture(cls):
        with open(FIXTURE_PATH, encoding="utf-8") as f:
            return json.load(f)

    @unittest.skipIf(RECORD, "recording")
    def test_the_fixture_is_the_corpus(self):
        fx = self.fixture()
        self.assertEqual(fx["seed"], corpus.SEED)
        made = [[c["kind"], c["allow"], c["text"]] for c in corpus.cases()]
        self.assertEqual(made, [r[:3] for r in fx["cases"]], "the corpus changed: record the 1.1.1 verdicts again")
        self.assertGreater(len(made), 7000)
        self.assertGreater(sum(r[3] == "refuse" for r in fx["cases"]), 3000)

    @unittest.skipIf(RECORD, "recording")
    def test_nothing_that_1_1_1_refused_is_allowed(self):
        guard = v110.load_guard(os.path.join(HERE, "..", "guard.py"))
        v = corpus.Verdicts(guard)
        self.addCleanup(v.close)
        holes, refused = [], 0
        for kind, allow, text, v111 in self.fixture()["cases"]:
            if v111 != "refuse":
                continue
            refused += 1
            if v.verdict({"kind": kind, "allow": allow, "text": text}) == "allow":
                holes.append((kind, allow, text))
        self.assertEqual(holes, [], "%d case(s) that 1.1.1 refused are allowed now, first: %r" % (len(holes), holes[:5]))
        self.assertGreater(refused, 3000)

if __name__ == "__main__":
    unittest.main()
