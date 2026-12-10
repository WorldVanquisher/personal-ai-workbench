"""The budget line (`[budget] pause_at_usd`) sends the same stop request a manual pause sends: a lane that is working
on a Block is asked, once, to finish it and stop. With the fake tmux server and fake claude of the pause tests; the
spending is a line in the lane's usage.jsonl."""
import json
import os
import sys
import time
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import test_round_pause_dispatch as _pd  # noqa: E402  (as a module: its test classes must not be collected again here)
import test_round_launch as _tl  # noqa: E402
import round_collect  # noqa: E402
import round_pause  # noqa: E402

CFG = {"budget": {"pause_at_usd": 0.1}}


@_tl.needs_tmux
class BudgetStop(unittest.TestCase):
    OLD = False
    base_setUp = _tl.Launch.setUp
    kill_fakes, behave, jsonl = _tl.Launch.kill_fakes, _tl.Launch.behave, _tl.Launch.jsonl
    launch, wait_until = _tl.Launch.launch, _tl.Launch.wait_until
    setUp, start, row, load = _pd._tp.Live.setUp, _pd._tp.Live.start, _pd._tp.Live.row, _pd._tp.Live.load
    texts, stops = _pd.Live.texts, _pd.Live.stops

    def spend(self, usd):
        os.makedirs(self.ln["work_dir"], exist_ok=True)
        with open(os.path.join(self.ln["work_dir"], "usage.jsonl"), "a", encoding="utf-8") as f:
            f.write(json.dumps({"at": "2026-12-07T00:00:00Z", "source": "rc-manual", "cost_usd": usd}) + "\n")

    def over(self):
        return round_collect.pause_if_over(self.load() | {"_path": self.path}, CFG, self.lines.append)

    def test_a_budget_pause_asks_the_working_lane_to_stop_once(self):
        self.start(busy=True)
        self.assertEqual(self.row()["state"], "running")
        self.spend(0.25)
        self.assertEqual(self.over(), "paused", self.lines)
        rec = round_pause.record(self.load())
        self.assertEqual(rec["reason"], "budget")
        self.assertEqual([x["lane"] for x in rec["stop_message"]["lanes"]], ["alpha"], rec)
        self.assertTrue(self.wait_until(lambda: len(self.stops()) == 1, 20), self.texts())
        self.assertEqual(self.stops()[0], round_pause.STOP_TEXT)
        self.assertIsNone(self.over(), "the same line fires once")
        time.sleep(0.5)
        self.assertEqual(len(self.stops()), 1, self.texts())

    def test_a_budget_pause_asks_nobody_when_no_lane_is_working(self):
        self.start()
        self.spend(0.25)
        self.assertEqual(self.over(), "paused", self.lines)
        self.assertEqual(round_pause.record(self.load())["stop_message"]["lanes"], [])
        time.sleep(0.5)
        self.assertEqual(self.stops(), [])


if __name__ == "__main__":
    unittest.main()
