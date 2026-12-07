"""After a handoff, nothing is dispatched again by `pai next`.

`pai recover --continue LANE --write` puts the task note back to `status: todo` with
`handed_off_from`, and marks the lane handed off: only `pai run --continue NOTE` may take the
work up, from the handed-off head. `pai run` already left such notes alone (R6-COR-013,
test_rc_assign); the queue of `rc next` / `pai next` looked at `status: todo` alone, and it
also rolled a handed-off lane over to a new task.

Fakes only (fake Claude on an isolated tmux server)."""
import os
import re
import shutil
import sys
import tempfile
import types
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import helpers  # noqa: E402
from helpers import commit, git  # noqa: E402
from helpers import SWARM  # noqa: E402
from test_workbench import WB, needs_311  # noqa: E402

sys.path.insert(0, SWARM)
import rc  # noqa: E402


class Message(unittest.TestCase):
    def test_the_refusal_of_pai_run_names_the_note_to_continue_not_the_marker(self):
        d = tempfile.mkdtemp(prefix="pai-handoff-")
        self.addCleanup(shutil.rmtree, d, ignore_errors=True)
        with open(os.path.join(d, "handed.md"), "w") as f:
            f.write("---\nstatus: todo\nhanded_off_from: run1/api@0123456789ab\n---\n# handed\n")
        w = types.SimpleNamespace(lane="api", task="handed", note=None)
        problems = rc.assign_tasks(types.SimpleNamespace(tasks_dir=d, workers=[w], data={}))
        self.assertIn("`pai run --continue handed`", problems[0])

    def test_a_note_whose_continuation_was_used_is_not_sent_to_pai_run_again(self):
        # `pai run` refuses such a note ("already used"), so no message may tell anyone to run it.
        d = tempfile.mkdtemp(prefix="pai-handoff-")
        self.addCleanup(shutil.rmtree, d, ignore_errors=True)
        with open(os.path.join(d, "used.md"), "w") as f:
            f.write("---\nstatus: todo\nhanded_off_from: run1/api@0123456789ab\n"
                    "continued_marker: run1/api@0123456789ab\ncontinued_in: s2/a\n---\n# used\n")
        w = types.SimpleNamespace(lane="api", task="used", note=None)
        problems = rc.assign_tasks(types.SimpleNamespace(tasks_dir=d, workers=[w], data={}))
        self.assertIn("already continued in s2/a", problems[0])
        self.assertIn("remove handed_off_from", problems[0])
        self.assertNotIn("pai run --continue", problems[0])

    def test_the_hint_for_a_used_note_names_everything_to_remove(self):
        # Removing handed_off_from alone leaves the `## Continuation from` section and its marker comment in the
        # note, and continuation.latest() still finds that marker: the hint must name both.
        import continuation
        mk = {"run": "run1", "lane": "api", "at": "t", "agent": "claude", "branch": "b", "head": "0123456789abcdef",
              "id": "run1/api@0123456789ab"}
        block = continuation.section({"marker": mk, "commits": [], "evidence": [], "handoff": "", "decisions": []})
        self.assertTrue(block.startswith("## Continuation from "))
        self.assertIn(continuation.MARK, block.rstrip().splitlines()[-1])
        t = types.SimpleNamespace(name="used", meta={"handed_off_from": "m1", "continued_marker": "m1",
                                                     "continued_in": "s2/a"})
        hint = rc.continue_hint(t)
        self.assertIn("remove handed_off_from", hint)
        self.assertIn("`## Continuation from` section", hint)
        self.assertIn("`<!-- pai-continuation`", hint)
        # the marker line the hint points at is the one the section really ends with: take the text from the hint
        hint_marker = re.search(r"`(<!-- pai-continuation[^`]*)`", hint).group(1)
        self.assertTrue(block.rstrip().splitlines()[-1].startswith(hint_marker), block.rstrip().splitlines()[-1])
        self.assertNotIn("pai run --continue", hint)

    def test_the_hint_for_a_note_not_yet_continued_or_continued_from_an_older_marker(self):
        for meta in ({"handed_off_from": "m1"}, {"handed_off_from": "m2", "continued_marker": "m1"},
                     {"handed_off_from": "m1", "continued_marker": ""}):
            with self.subTest(meta=meta):
                t = types.SimpleNamespace(name="n1", meta=meta)
                self.assertEqual(rc.continue_hint(t), "continue it with `pai run --continue n1`")
        t = types.SimpleNamespace(name="n1", meta={"handed_off_from": "m1", "continued_marker": "m1"})
        self.assertIn("already continued in an earlier run", rc.continue_hint(t))


@helpers.needs_tmux
@needs_311
class NextAfterAHandoff(WB):
    def setUp(self):
        super().setUp()
        self.note("task-a", priority=9)
        self.note("task-b", priority=8)
        self.env["PAI_DISPATCH_CONFIRM_SECONDS"] = "2"
        self.init()
        p = self.pai("run", "--workers", "2", "--agent", "claude", "--yes", "--wait", "8", "--run-id", "s1")
        self.assertIn(p.returncode, (0, 1), p.stdout + p.stderr)
        rows, _ = self.status("s1")
        self.wt = {lane: rows[lane]["worktree"] for lane in ("a", "b")}
        self.assertEqual((rows["a"]["note"], rows["b"]["note"]), ("task-a", "task-b"))

    def text(self, name):
        with open(os.path.join(self.tasks, name + ".md"), encoding="utf-8") as f:
            return f.read()

    def hand_off(self, lane):
        commit(self.wt[lane], "STEP-%s.md" % lane, "step 1\n", "step 1 of lane %s" % lane)
        self.assert_ok(self.pai("cleanup", "--run", "s1", "--lane", lane, "--apply", "--stop-running"))
        self.assert_ok(self.pai("recover", "--run", "s1", "--continue", lane, "--write"))
        note = self.text("task-" + lane)
        self.assertIn("status: todo", note)
        self.assertIn("handed_off_from:", note)

    def merge(self, lane):
        """The lane's commit reaches main on the remote, as a merge by hand would."""
        commit(self.wt[lane], "DONE-%s.md" % lane, "done\n", "finish lane %s" % lane)
        git(self.wt[lane], "push", "-q", "origin", "HEAD:main")

    def pai_next(self, lane, *args):
        return self.pai("next", lane, "--run", "s1", "--confirm-merged", "--wait", "4", *args)

    def state(self, lane):
        rows, _ = self.status("s1")
        return rows[lane]["note"], git(self.wt[lane], "symbolic-ref", "--short", "HEAD")

    def test_next_takes_the_queued_note_not_the_handed_off_one(self):
        self.hand_off("b")  # task-b: priority 8
        self.note("task-c", priority=1)
        before = self.text("task-b")
        self.merge("a")
        p = self.pai_next("a")
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertEqual(self.state("a")[0], "task-c", p.stdout)
        self.assertEqual(self.text("task-b"), before, "the handed-off note is not touched")
        self.assertIn("task-b was handed off", p.stdout)

    def test_a_queue_of_only_handed_off_notes_prepares_nothing(self):
        self.hand_off("b")
        self.merge("a")
        before = self.state("a"), self.text("task-b")
        p = self.pai_next("a")
        self.assertIn("no task is queued", p.stdout, p.stdout + p.stderr)
        self.assertIn("pai run --continue task-b", p.stdout)
        self.assertEqual((self.state("a"), self.text("task-b")), before)

    def test_naming_the_handed_off_note_is_refused(self):
        self.hand_off("b")
        self.merge("a")
        before = self.state("a"), self.text("task-b")
        for extra in ((), ("--dry-run",)):
            p = self.pai_next("a", "--task", "task-b", *extra)
            self.assert_refused(p, "task-b was handed off", "pai run --continue")
        self.assertEqual((self.state("a"), self.text("task-b")), before)

    def use_up_the_continuation(self, name):
        """What `pai run --continue` leaves on the note, and then the note is put back to todo by hand."""
        path = os.path.join(self.tasks, name + ".md")
        text = self.text(name)
        marker = next(l.split(":", 1)[1].strip() for l in text.splitlines() if l.startswith("handed_off_from:"))
        with open(path, "w", encoding="utf-8") as f:
            f.write(text.replace("handed_off_from:", "continued_marker: %s\ncontinued_in: s2/a\nhanded_off_from:" % marker, 1))

    def test_a_note_whose_continuation_was_used_is_not_offered_to_pai_run_again(self):
        self.hand_off("b")
        self.use_up_the_continuation("task-b")
        self.merge("a")
        p = self.pai_next("a")
        self.assertIn("already continued in s2/a", p.stdout, p.stdout + p.stderr)
        self.assertNotIn("pai run --continue task-b", p.stdout + p.stderr)
        p = self.pai_next("a", "--task", "task-b", "--dry-run")
        self.assert_refused(p, "already continued in s2/a")
        self.assertNotIn("pai run --continue task-b", p.stdout + p.stderr)

    def test_a_handed_off_lane_is_not_given_a_new_task(self):
        self.note("task-c", priority=1)
        self.merge("a")
        commit(self.wt["a"], "HANDOFF.md", "next: the rest\n", "handoff")
        git(self.wt["a"], "push", "-q", "origin", "HEAD:main")  # its work is merged, and then it is handed off
        self.hand_off_without_a_commit("a")
        before = self.state("a"), self.text("task-c"), git(self.wt["a"], "rev-parse", "HEAD")
        for extra in (("--dry-run",), ()):
            p = self.pai_next("a", *extra)
            self.assert_refused(p, "handed off", "pai run --continue task-a")
        self.assertEqual((self.state("a"), self.text("task-c"), git(self.wt["a"], "rev-parse", "HEAD")), before,
                         "the worktree stays on the handed-off head, for `pai run --continue`")

    def hand_off_without_a_commit(self, lane):
        self.assert_ok(self.pai("cleanup", "--run", "s1", "--lane", lane, "--apply", "--stop-running"))
        self.assert_ok(self.pai("recover", "--run", "s1", "--continue", lane, "--write"))


if __name__ == "__main__":
    unittest.main()
