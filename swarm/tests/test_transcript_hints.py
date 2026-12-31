"""examples/two-lane-round/TRANSCRIPT.txt shows the `pai run` hints the code prints (run_hint): one worker while at most
one note is todo, the plain command from two on."""
import os
import re
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.dirname(HERE))
import helpers  # noqa: E402
import workbench  # noqa: E402

ROOT = os.path.dirname(helpers.SWARM)


class TranscriptHints(unittest.TestCase):
    def setUp(self):
        with open(os.path.join(ROOT, "examples", "two-lane-round", "TRANSCRIPT.txt"), encoding="utf-8") as f:
            self.text = f.read()

    def test_saved_lines_follow_the_todo_count(self):
        saved = re.findall(r"^saved\. Next: (.*)$", self.text, re.M)
        self.assertEqual(len(saved), 2)
        for todo, line in enumerate(saved, 1):
            dry, real = workbench.run_hint(todo)
            self.assertEqual(line, "%s   (then %s)" % (dry, real), "after note %d" % todo)

    def test_init_next_steps_name_one_worker_while_no_note_exists(self):
        dry, real = workbench.run_hint(0)
        self.assertRegex(self.text, r"(?m)^  %s$\n^  %s$" % (re.escape(dry), re.escape(real)))

    def test_task_list_hint_for_two_todo_notes(self):
        self.assertIn("Next: %s\n" % workbench.run_hint(2)[0], self.text)


if __name__ == "__main__":
    unittest.main()
