"""PAIR39: a seeded random comparison with 1.1.0's guard. Nothing that 1.1.0 refused may be allowed now.

The cases (guard_v110_corpus.cases(): ordinary script lines with comments and apostrophes, odd shell forms, the holes an
outside review found in the comment cutting that 1.1.1 had for a while, each with a refused payload, as a typed command,
as a script written by a here-document and as a script on disk) are made from a fixed seed; the verdicts of `git archive
v1.1.0`'s swarm/guard.py on them are recorded in fixtures/guard_vs_110_random.json (see guard_v110_corpus for how to record
them again). This guard runs in-process on every case; the run takes a few seconds. PAIR40: a case 1.1.0 refused may be allowed now
only as a typed command that is provably simple (guard.provably_simple) and in which bash, with stand-ins, does not run
the payload (it is in a comment)."""
import json
import os
import shutil
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import guard_v110_corpus as corpus  # noqa: E402

with open(os.path.join(HERE, "fixtures", "guard_vs_110_random.json"), encoding="utf-8") as _f:
    FIXTURE = json.load(_f)


@unittest.skipUnless(shutil.which("git"), "git is not installed")  # the corpus runs in a repository
class RandomVs110(unittest.TestCase):
    def test_the_fixture_is_the_corpus(self):
        self.assertEqual(FIXTURE["seed"], corpus.SEED)
        made = [[c["kind"], c["allow"], c["text"]] for c in corpus.cases()]
        self.assertEqual(made, [r[:3] for r in FIXTURE["cases"]], "the corpus changed: record the 1.1.0 verdicts again")
        self.assertGreater(len(made), 3000)
        self.assertGreater(sum(r[3] == "refuse" for r in FIXTURE["cases"]), 1000)

    def test_nothing_that_1_1_0_refused_is_allowed(self):
        guard = corpus.load_guard(os.path.join(HERE, "..", "guard.py"))
        v = corpus.Verdicts(guard)
        self.addCleanup(v.close)
        holes, allowed = [], 0
        for kind, allow, text, v110 in FIXTURE["cases"]:
            if v110 == "refuse" and v.verdict({"kind": kind, "allow": allow, "text": text}) == "allow":
                # PAIR40: only a typed command that is provably simple, whose payload is only in a comment, which bash
                # (with stand-ins) does not run
                if kind == "cmd" and guard.provably_simple(text) and shutil.which("bash") \
                        and not corpus.bash_runs_the_payload(text):
                    allowed += 1
                else:
                    holes.append((kind, allow, text))
        self.assertEqual(holes, [], "%d case(s) that 1.1.0 refused are allowed now, first: %r" % (len(holes), holes[:5]))


if __name__ == "__main__":
    unittest.main()
