"""Review of PAIR21 hlreport: a lane that was killed once and run again is judged by its newest run."""
import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from test_round_hlreport import Headless  # noqa: E402


class KilledThenRerun(Headless):
    def test_a_rerun_that_ended_well_after_a_killed_run_is_done(self):
        # launch 1: start, killed (no end). launch 2: start, end (exit 0), DONE handed in.
        self.ln["okdone"]["events"] = [{"kind": "headless-start"}, {"kind": "headless-start"}] + self.ln["okdone"]["events"]
        self.save()
        code, out = self.cmd("report", "--short")
        self.assertNotIn("killed", out)
        self.assertIn("2 done", out)
        code, out = self.cmd("brief")
        self.assertIn("| okdone | 无头：已交（有 DONE） |", out)
        self.assertNotIn("被杀", out)

    def test_a_run_started_after_a_good_one_and_never_ended_is_killed(self):
        self.ln["okdone"]["events"] = [{"kind": "headless-start"}] + self.ln["okdone"]["events"] + [{"kind": "headless-start"}]
        self.save()
        code, out = self.cmd("report", "--short")
        self.assertIn("okdone: a headless run was started and has no end record (killed)", out)


class ReviewLane(Headless):
    def test_close_takes_review_md_for_a_review_lane(self):
        folder = self.ln["review"]["handoff_dir"]
        os.rename(os.path.join(folder, "RESULTS.md"), os.path.join(folder, "REVIEW.md"))
        code, out = self.cmd("close")
        block = out.split("\n  review\n")[1].split("\n  would")[0].split("\n== ")[0]
        self.assertIn("[x] 有 RESULTS.md（复核线：REVIEW.md）", block)
        os.remove(os.path.join(folder, "REVIEW.md"))
        code, out = self.cmd("close")
        self.assertIn("[ ] 有 RESULTS.md（复核线：REVIEW.md）", out.split("\n  review\n")[1].split("\n== ")[0])


if __name__ == "__main__":
    unittest.main()
