"""PAIR6-20261208 roundminor (O4): what the resume plan of `pai round pause` / `pai round resume` tells for a headless lane. A
lane that ran headless has no tmux window to paste into: the next step is a new background run, not --paste-prompt."""
import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
import round_pause  # noqa: E402


def row(**kw):
    base = {"state": "gone", "agent_pid": None, "queue": {}, "checkpoint": None}
    base.update(kw)
    return base


class ResumeHint(unittest.TestCase):
    def commands(self, ln, r):
        return round_pause.step(ln, r)["commands"]

    def test_a_lane_that_ran_headless_is_told_to_start_a_background_run_not_to_paste_a_prompt(self):
        for ln in ({"name": "alpha", "headless": {"runs": 1, "session_id": "s-1"}},
                   {"name": "alpha", "events": [{"kind": "headless-start"}]}):
            cmds = self.commands(ln, row(queue={"doing": "X"}))
            self.assertEqual(len(cmds), 1, cmds)
            self.assertTrue(cmds[0].startswith("pai round launch alpha --headless --detach --write"), cmds)
            self.assertNotIn("--paste-prompt", cmds[0])

    def test_a_lane_that_is_not_headless_keeps_the_paste_prompt_hint(self):
        self.assertEqual(self.commands({"name": "beta"}, row()), ["pai round launch beta --paste-prompt --write"])


if __name__ == "__main__":
    unittest.main()
