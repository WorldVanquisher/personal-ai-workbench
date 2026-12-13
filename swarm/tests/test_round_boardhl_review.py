"""boardhlrev: what test_round_boardhl.py did not pin. A sign-in reason that holds `|` keeps the round note's table whole;
a headless lane with items left is not "session no-window with N items left"; the section level on the board and in the note."""
import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.dirname(HERE))
from test_round_boardhl import BOARD, NOTES, Headless, Pages  # noqa: E402
import round_vault  # noqa: E402


class Review(Pages, Headless):
    def setUp(self):
        super().setUp()
        self.hold_running_lane()

    def test_a_pipe_in_the_sign_in_reason_does_not_split_the_round_note_table(self):
        self.ln["login"]["events"][-1]["reason"]["text"] = "bad | key"
        self.save()
        text = self.write_pages()[os.path.join(NOTES, "ROUND.md")]
        row = [x for x in text.splitlines() if x.startswith("| [[PAI/rounds/R9-TEST/login")][0]
        self.assertIn("bad \\| key", row)
        self.assertEqual(row.replace("\\|", "").count("|"), 7, row)  # 6 cells: the same as the header row

    def test_items_left_do_not_make_a_headless_lane_a_missing_window(self):
        row = {"lane": "x", "state": "no-window", "queue": {"todo": 3}}
        self.assertEqual(round_vault.lane_facts(row, None, {"state": "never", "reason": None})["needs_owner"], False)
        self.assertEqual(round_vault.lane_facts(row, None)["needs_owner_why"], ["session no-window with 3 item(s) left"])

    def test_the_section_is_one_level_below_the_board_title_and_a_chapter_in_the_note(self):
        got = self.write_pages()
        self.assertIn("\n### 无头 lane（7）\n", got[BOARD])
        self.assertIn("\n## 无头 lane（7）\n", got[os.path.join(NOTES, "ROUND.md")])


if __name__ == "__main__":
    unittest.main()
