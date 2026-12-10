"""The headless runner leaves a handed-off note alone, like `pai run` and `pai next`: it would
start the work again on a fresh base instead of the head it was handed off at."""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import helpers  # noqa: E402
from test_prep import read  # noqa: E402


@helpers.needs_git
class HeadlessHandoff(helpers.Fixture):
    def test_a_handed_off_note_is_not_run_even_by_name(self):
        tasks = os.path.join(self.vault, "Tasks")
        handed = self.note("handed", priority=9, extra="handed_off_from: s1/a@0123456789ab\n")
        before = read(handed)
        for task_id, extra in (("t1", ()), ("t2", ("--only", "handed"))):
            p = self.cli("run", "--repo", self.repo, "--tasks", tasks, "--task-id", task_id,
                         "--claude-bin", helpers.FAKE_HEADLESS, "--dry-run", *extra)
            out = self.assert_ok(p)
            self.assertIn("handed was handed off", out)
            self.assertIn("No tasks with status: todo", out)
        self.assertEqual(read(handed), before)


if __name__ == "__main__":
    unittest.main()
