"""python3 -B -m unittest discover -s docs/benchmarks/holdout"""
import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import recompute as r  # noqa: E402

REPORTS = [os.path.join(HERE, "..", n) for n in ("acceptance-checker-holdout.md", "acceptance-checker-holdout.zh-CN.md")]


class Wilson(unittest.TestCase):
    def check(self, k, n, lo, hi):
        got = r.wilson(k, n)
        self.assertAlmostEqual(got[0], lo, places=4)
        self.assertAlmostEqual(got[1], hi, places=4)

    def test_known_values(self):
        # 95% Wilson score intervals; 0/10, 5/10 and 10/10 are standard textbook values
        self.check(0, 10, 0.0, 0.2775)
        self.check(5, 10, 0.2366, 0.7634)
        self.check(10, 10, 0.7225, 1.0)
        self.check(1, 63, 0.0028, 0.0846)

    def test_no_trials(self):
        self.assertEqual(r.wilson(0, 0), (None, None))
        self.assertEqual(r.rate(0, 0), "0/0")

    def test_text(self):
        self.assertEqual(r.rate(8, 12), "8/12 (67%) [39–86]")


class Thresholds(unittest.TestCase):
    def test_on_the_line_passes(self):
        self.assertTrue(r.at_least(10, 12, 5, 6))
        self.assertFalse(r.at_least(9, 12, 5, 6))
        self.assertTrue(r.at_least(16, 24, 2, 3))
        self.assertFalse(r.at_least(15, 24, 2, 3))

    def test_other_denominators_use_the_same_proportion(self):
        self.assertTrue(r.at_most(2, 36, 2, 36))
        self.assertFalse(r.at_most(2, 34, 2, 36))
        self.assertTrue(r.at_most(2, 21, 2, 18))
        self.assertFalse(r.at_most(3, 21, 2, 18))

    def test_not_judged(self):
        self.assertIsNone(r.at_least(0, 0, 1, 2))
        self.assertIsNone(r.at_most(0, 0, 1, 2))
        self.assertIsNone(r.not_worse(0, 0, 1, 1))

    def test_not_worse_by_more_than_a_twelfth(self):
        self.assertTrue(r.not_worse(11, 12, 12, 12))
        self.assertFalse(r.not_worse(3, 4, 4, 4))


def sample(cls, clean=False):
    return {"clean": clean, "class": cls, "base": "b", "variant": "x", "testfile": False, "newtest": False,
            "kind": "synthetic"}


class Judging(unittest.TestCase):
    def stats(self, hits, **extra):
        samples = {("S", "a"): sample("D3")}
        runs = {"R": {"set": "S"}}
        v = dict(verdict="accept", hits=hits, owner_lines=0, owner_items=0, **extra)
        return r.stats(samples, runs, {"R": {("held", "a"): v}}, "R")

    def test_only_a_new_reason_of_the_planted_class_counts(self):
        self.assertEqual(self.stats([["D3", "acc", "x", "owner", True]])["det"]["D3"], 1)
        self.assertEqual(self.stats([["D3", "acc", "x", "owner", False]])["det"]["D3"], 0)
        self.assertEqual(self.stats([["D9", "acc", "x", "reject", True]])["det"]["D3"], 0)
        self.assertEqual(self.stats([["D3", "acc", "check-failed", "reject", True]])["det"]["D3"], 0)

    def test_auto_reject_is_counted_apart(self):
        self.assertEqual(self.stats([["D3", "acc", "x", "owner", True]])["auto"]["D3"], 0)
        self.assertEqual(self.stats([["D3", "old", "sums", "reject", True]])["auto"]["D3"], 1)

    def test_a_sample_whose_base_errored_leaves_the_denominator(self):
        s = self.stats([], base_error=True)
        self.assertEqual((s["n"]["D3"], s["dropped"]), (0, ["a"]))


class Data(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data = r.load()

    def test_every_verdict_has_a_sample_and_a_run(self):
        samples, runs, verdicts = self.data
        for run, rows in verdicts.items():
            for group, sid in rows:
                self.assertIn(("real" if group == "real" else runs[run]["set"], sid), samples)

    def test_official_runs_cover_their_set(self):
        samples, runs, verdicts = self.data
        for run, info in runs.items():
            if info["status"] in ("official", "filled"):
                want = {sid for k, sid in samples if k == info["set"]}
                self.assertEqual({sid for g, sid in verdicts[run] if g == "held"}, want, run)

    def test_derived_data_holds_no_text(self):
        for name in ("samples", "runs", "verdicts"):
            with open(os.path.join(HERE, "data", name + ".jsonl"), encoding="utf-8") as f:
                text = f.read()
            for word in ("/home/", "/srv/", "\"why\"", "\"subject\"", "\"notes\"", "\"reasons\"", "@"):
                self.assertNotIn(word, text, name)

    def test_a_removed_table_is_noticed(self):
        import tempfile
        with open(REPORTS[0], encoding="utf-8") as f:
            text = f.read().replace("<!-- recompute:heldout-S3 -->", "")
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "x.md")
            with open(path, "w", encoding="utf-8") as f:
                f.write(text)
            self.assertIn("heldout-S3 (block missing)", r.render(path, self.data)[1])

    def test_the_reports_match_the_data(self):
        for path in REPORTS:
            self.assertEqual(r.render(path, self.data)[1], [], os.path.basename(path))


if __name__ == "__main__":
    unittest.main()
