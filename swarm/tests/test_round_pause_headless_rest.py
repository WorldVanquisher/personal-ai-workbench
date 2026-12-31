"""H2 and H3 of the PAIR32 hunt-rest lane.

H2: in a round that runs headless, the resume order for a lane that never started is the headless launch, not the window launch
    (`--paste-prompt`); in a round with windows it stays the window launch.
H3: a lane that has DONE but whose queue still has an item `doing` is not "finished": pause, wait, report, brief and night say so
    (DONE there, but N item(s) still doing) instead of counting it as done."""
import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.dirname(HERE))
sys.path.insert(0, os.path.dirname(os.path.dirname(HERE)))
import round as rnd  # noqa: E402
import round_board  # noqa: E402
import round_night  # noqa: E402
import round_report  # noqa: E402
import round_wait  # noqa: E402
import test_round_pause as base  # noqa: E402  (module import: its tests are not collected twice)


class HeadlessRest(base.Files):
    def handed_in(self, name="alpha"):
        r = self.load()
        ln = rnd.lane(r, name)
        ln["events"] = [{"kind": "headless-start"}, {"kind": "headless", "exit": 0, "cost_usd": 0.25}]
        ln["headless"] = {"runs": 1}
        os.makedirs(ln["handoff_dir"], exist_ok=True)
        with open(os.path.join(ln["handoff_dir"], "DONE"), "w") as f:
            f.write("2026-12-30T06:00:00\n")
        rnd.write_round(self.path, r)
        return rnd.lane(self.load(), name)

    def plan(self):
        return {s["lane"]: s for s in self.load()["pause"]["resume_plan"]}

    # H2
    def test_a_never_started_lane_in_a_headless_round_is_started_headless(self):
        self.handed_in()
        self.pause("--no-stop-message")
        beta = self.plan()["beta"]
        self.assertEqual(beta["action"], "start", beta)
        self.assertEqual(len(beta["commands"]), 1)
        self.assertIn("pai round launch beta --headless", beta["commands"][0])
        self.assertNotIn("--paste-prompt", beta["commands"][0])

    def test_a_never_started_lane_in_a_window_round_gets_the_window_launch(self):
        self.pause("--no-stop-message")
        self.assertIn("--paste-prompt", self.plan()["beta"]["commands"][0])

    def test_the_resume_preview_and_brief_print_the_headless_command_too(self):
        self.handed_in()
        self.pause("--no-stop-message")
        out = self.ok("resume", self.path)
        self.assertIn("pai round launch beta --headless", out)
        self.assertNotIn("--paste-prompt", out)
        brief = self.ok("brief", self.path)
        self.assertNotIn("--paste-prompt", brief)

    # H3
    def test_DONE_with_an_item_still_doing_is_not_finished_in_the_pause(self):
        ln = self.handed_in()
        base.queue_fixture(ln, a="done", b="doing")
        said = self.pause("--no-stop-message")
        alpha = self.plan()["alpha"]
        self.assertNotEqual(alpha["action"], "accept", alpha)
        self.assertIn("DONE is there, but the queue has 1 item(s) still doing", alpha["why"])
        self.assertNotIn("finished and sealed: alpha", said)

    def test_the_other_commands_say_the_same(self):
        ln = self.handed_in()
        base.queue_fixture(ln, a="done", b="doing")
        r = self.load()
        st = round_wait.hl_state(rnd.lane(r, "alpha"))
        self.assertEqual((st["state"], st["doing"]), ("done", 1))
        self.assertIn("1 item(s) in its queue are still marked doing", round_wait.hl_text("alpha", st))
        self.assertNotIn("all lanes done", round_report.lines(r)[0])
        self.assertIn("队列里还有 1 条 doing", self.ok("brief", self.path))
        rows, unfinished, *_ = round_night.round_rows(r, {})
        self.assertTrue(any("alpha" in u and "still marked doing" in u for u in unfinished), unfinished)

    def test_DONE_without_a_queue_or_with_nothing_doing_is_still_done(self):
        ln = self.handed_in()
        self.assertEqual(round_wait.hl_state(ln)["doing"], 0)
        base.queue_fixture(ln, a="done", b="done")
        self.assertEqual(round_wait.hl_state(ln)["doing"], 0)
        self.pause("--no-stop-message")
        self.assertEqual(self.plan()["alpha"]["action"], "accept")


del base.Files  # not collected a second time from this module
if __name__ == "__main__":
    unittest.main()
