"""Review of H2/H3: what the first tests of the lane did not pin. A round where EVERY lane has DONE and one still has an item
`doing` is not "all lanes done" (the other lane being `never` hid it), and the brief's table row says it."""
import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.dirname(HERE))
sys.path.insert(0, os.path.dirname(os.path.dirname(HERE)))
import round_report  # noqa: E402
import round_wait  # noqa: E402
import test_round_pause_headless_rest as lane  # noqa: E402  (module import: its tests are not collected twice)
import test_round_pause as base  # noqa: E402


Files = lane.HeadlessRest.__mro__[1]  # test_round_pause.Files, which the lane's module removes from `base` so it is not collected twice


class AllDone(Files):
    handed_in = lane.HeadlessRest.handed_in

    def test_every_lane_has_DONE_one_has_an_item_doing(self):
        alpha = self.handed_in("alpha")
        self.handed_in("beta")
        r = dict(self.load(), trusted_root="/opt/repo")
        self.assertIn("all lanes done", round_report.lines(r)[0])  # nothing doing: finished
        base.queue_fixture(alpha, a="done", b="doing")
        r = dict(self.load(), trusted_root="/opt/repo")
        head = round_report.lines(r)[0]
        self.assertNotIn("all lanes done", head)
        self.assertIn("not finished", head)

    def test_the_brief_table_row_says_it(self):
        base.queue_fixture(self.handed_in("alpha"), a="done", b="doing")
        row = [ln for ln in self.ok("brief", self.path).splitlines() if ln.startswith("| alpha |")]
        self.assertEqual(len(row), 1, row)
        self.assertIn("1 条 doing", row[0])

    def test_the_wait_line_says_it(self):
        base.queue_fixture(self.handed_in("alpha"), a="done", b="doing")
        st = round_wait.hl_state(lane.rnd.lane(self.load(), "alpha"))
        self.assertTrue(round_wait.hl_text("alpha", st).endswith("still marked doing"), round_wait.hl_text("alpha", st))



for _name in dir(Files):  # the fixture's own tests are not run again here
    if _name.startswith("test") and _name not in AllDone.__dict__:
        setattr(AllDone, _name, None)
del Files  # not collected a second time from this module
if __name__ == "__main__":
    unittest.main()
