"""pai round review LANE [REVLANE] [--write]: wait for the lane, build the review input, start the review lane, wait for it.
Every step is the existing command's own function (wait, review-input, launch --headless --detach); this file checks the
order, the stops, and that a second run does the rest and nothing twice. The review runs with the stand-in claude of
test_round_headless (no model, no network); every background run ends before its test does."""
import json
import os
import re
import stat
import sys
import threading
import time
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from test_round_headless import FAKE as HEADLESS_FAKE  # noqa: E402
from test_round_l2 import LANES, L2Fixture, read_text  # noqa: E402
from test_round_new import needs_git, rnd  # noqa: E402
import round_wait  # noqa: E402

# the stand-in, plus: {"hold": NAME} keeps the run going until $FAKE_HEADLESS/NAME exists (at most 300 s), and
# {"finish": DIR} then writes REVIEW.md and DONE into DIR, as a review lane does when it is finished
_SLEEP = 'time.sleep(b.get("sleep", 0))\n'
_EXTRA = ('_until = time.time() + 300\n'
          'while b.get("hold") and not os.path.exists(os.path.join(d, b["hold"])) and time.time() < _until:\n'
          '    time.sleep(0.02)\n'
          'if b.get("finish"):\n'
          '    open(os.path.join(b["finish"], "REVIEW.md"), "w").write("review\\n")\n'
          '    open(os.path.join(b["finish"], "DONE"), "w").write("now\\n")\n')
assert HEADLESS_FAKE.count(_SLEEP) == 1, "test_round_headless.FAKE changed"
FAKE = HEADLESS_FAKE.replace(_SLEEP, _SLEEP + _EXTRA)

PATCH = """diff --git a/swarm/alpha.py b/swarm/alpha.py
new file mode 100644
--- /dev/null
+++ b/swarm/alpha.py
@@ -0,0 +1 @@
+x = 1
"""


@needs_git
@unittest.skipIf(os.name == "nt", "headless runs use POSIX process groups and file locks")
class Review(L2Fixture):
    def lanes_file(self, round_id="R9-TEST", where=None):
        path = where or os.path.join(self.tmp, "LANES.toml")
        text = (LANES % round_id).replace('agent = "codex"', 'agent = "claude"')
        text = text.replace("[lanes.alpha]\n", "[lanes.alpha]\nreview = true\n")
        with open(path, "w") as f:
            f.write(text)
        return path

    def setUp(self):
        super().setUp()
        code, o, e = self.new("--lanes", self.lanes_file())
        self.assertEqual(code, 0, o + e)
        self.file = os.path.join(self.vault, "Agent Inbox", "R9-TEST", "ROUND.json")
        self.fake = os.path.join(self.tmp, "fake")
        os.makedirs(self.fake)
        prog = os.path.join(self.fake, "claude")
        with open(prog, "w") as f:
            f.write(FAKE % sys.executable)
        os.chmod(prog, os.stat(prog).st_mode | stat.S_IXUSR)
        env = mock.patch.dict(os.environ, {"PAI_ROUND_CLAUDE": prog, "FAKE_HEADLESS": self.fake,
                                           "PAI_ROUND_TMUX_SOCKET": os.path.join(self.tmp, "no-tmux.sock")})
        env.start()
        self.addCleanup(env.stop)
        mock.patch.object(round_wait, "POLL", 0.05).start()
        self.addCleanup(mock.patch.stopall)
        self.spec = os.path.join(self.tmp, "spec.md")
        with open(self.spec, "w") as f:
            f.write("the task of alpha\n")
        self.a, self.rev = self.lane("alpha"), self.lane("alpharev")
        self.input = os.path.join(self.rev["work_dir"], "input")
        self.behave(finish=self.rev["handoff_dir"])

    # ---- helpers ---------------------------------------------------------------------------------------------------------
    def lane(self, name):
        return rnd.lane(rnd.load_round(self.file), name)

    def behave(self, **b):
        with open(os.path.join(self.fake, "behavior.json"), "w") as f:
            json.dump(b, f)

    def calls(self):
        p = os.path.join(self.fake, "calls.jsonl")
        return len(read_text(p).splitlines()) if os.path.exists(p) else 0

    def argv_of_calls(self):
        return [json.loads(x)["argv"] for x in read_text(os.path.join(self.fake, "calls.jsonl")).splitlines()]

    def finish_alpha(self, patch=PATCH):
        h = self.a["handoff_dir"]
        os.makedirs(os.path.join(h, "patches"), exist_ok=True)
        os.makedirs(os.path.join(h, "commit-messages"), exist_ok=True)
        with open(os.path.join(h, "patches", "1.patch"), "w") as f:
            f.write(patch)
        with open(os.path.join(h, "commit-messages", "1.txt"), "w") as f:
            f.write("feat: alpha\n")
        os.makedirs(os.path.join(self.a["worktree"], "swarm"), exist_ok=True)
        with open(os.path.join(self.a["worktree"], "swarm", "alpha.py"), "w") as f:
            f.write("x = 1\n")
        with open(os.path.join(h, "DONE"), "w") as f:
            f.write("now\n")

    def review(self, *extra, write=True, lane="alpha", rev=()):
        argv = ["review", lane, *rev, "--round-file", self.file, "--spec", self.spec, "--max-budget-usd", "1"]
        if write:
            argv += ["--write"]
        return self.run_round(*(argv + list(extra)))

    def no_half_input(self):
        w = self.rev["work_dir"]
        self.assertEqual([x for x in os.listdir(w) if x.startswith(".review-input")] if os.path.isdir(w) else [], [])

    # ---- V1 --------------------------------------------------------------------------------------------------------------
    def test_preview_changes_nothing_and_says_where_it_stands(self):
        self.finish_alpha()
        code, out, err = self.review(write=False)
        self.assertEqual(code, 0, out + err)
        for word in ("alpha", "alpharev", "preview", "--write"):
            self.assertIn(word, out)
        self.assertFalse(os.path.lexists(self.input))
        self.assertEqual(self.calls(), 0)
        self.assertFalse(os.path.exists(os.path.join(self.rev["handoff_dir"], "DONE")))

    def test_preview_of_a_lane_that_is_not_done_says_so(self):
        code, out, err = self.review(write=False)
        self.assertEqual(code, 0, out + err)  # --write would wait for it: not a stop
        self.assertIn("no DONE", out)

    def test_no_review_lane_is_refused_with_the_reason(self):
        code, out, err = self.review(lane="beta")
        self.assertEqual(code, 2, out + err)
        self.assertIn("review = true", err)
        self.assertEqual(self.calls(), 0)

    def test_revlane_can_be_named_and_must_be_another_lane(self):
        self.finish_alpha()
        code, out, err = self.review(write=False, rev=("beta",))
        self.assertEqual(code, 0, out + err)
        self.assertIn("beta", out)
        self.assertEqual(self.review(write=False, rev=("alpha",))[0], 2)
        self.assertEqual(self.review(write=False, lane="nosuch")[0], 2)

    # ---- V2 --------------------------------------------------------------------------------------------------------------
    def test_write_runs_the_four_steps_and_ends_with_a_summary(self):
        self.finish_alpha()
        code, out, err = self.review()
        self.assertEqual(code, 0, out + err)
        self.assertTrue(os.path.isfile(os.path.join(self.input, "lane.diff")))
        self.assertEqual(self.calls(), 1)
        self.assertTrue(os.path.isfile(os.path.join(self.rev["handoff_dir"], "REVIEW.md")))
        tail = out.strip().splitlines()[-8:]
        text = "\n".join(tail)
        self.assertIn(os.path.join(self.rev["handoff_dir"], "REVIEW.md"), text)
        self.assertIn("0.2500", text)  # the review's cost, as the run recorded it
        self.assertIn("no patch", text)  # the review left none
        self.no_half_input()

    def test_the_summary_says_when_the_review_proposes_a_patch(self):
        self.finish_alpha()
        os.makedirs(os.path.join(self.rev["handoff_dir"], "proposals"))
        with open(os.path.join(self.rev["handoff_dir"], "proposals", "1-fix.patch"), "w") as f:
            f.write("x\n")
        code, out, err = self.review()
        self.assertEqual(code, 0, out + err)
        self.assertRegex(out, r"patch(es)?\s+1 ")

    def test_a_lane_without_done_stops_and_writes_nothing(self):
        code, out, err = self.review()
        self.assertEqual(code, 1, out + err)
        self.assertIn("no DONE", out)
        self.assertFalse(os.path.lexists(self.input))
        self.assertEqual(self.calls(), 0)

    def test_the_relaunch_hint_of_a_lane_without_done_names_the_budget(self):
        # P33B: `pai round launch LANE --headless --write` alone exits 2 ("a headless run needs a budget"), so the hint must not stop at it
        code, out, err = self.review()
        hint = [l for l in out.splitlines() if "to go on:" in l]
        self.assertEqual(len(hint), 1, out)
        self.assertIn("--max-budget-usd N", hint[0])

    def test_a_patch_that_does_not_apply_stops_before_the_launch(self):
        self.finish_alpha(PATCH.replace("new file mode 100644\n", "").replace("--- /dev/null", "--- a/nothing.txt"))
        code, out, err = self.review()
        self.assertEqual(code, 1, out + err)
        self.assertIn("stopped", out)
        self.assertEqual(self.calls(), 0)
        self.assertFalse(os.path.lexists(self.input))
        self.no_half_input()

    def test_a_paused_round_stops_before_anything_is_written(self):
        self.finish_alpha()
        self.assertEqual(self.run_round("pause", "--round-file", self.file, "--write", "--no-stop-message")[0], 0)
        code, out, err = self.review()
        self.assertEqual(code, 1, out + err)
        self.assertIn("paus", out.lower())
        self.assertIn("resume", out)
        self.assertFalse(os.path.lexists(self.input))
        self.assertEqual(self.calls(), 0)

    def test_no_budget_stops_and_names_the_option(self):
        self.finish_alpha()
        code, out, err = self.run_round("review", "alpha", "--round-file", self.file, "--spec", self.spec, "--write")
        self.assertEqual(code, 1, out + err)
        self.assertIn("--max-budget-usd", out)
        self.assertFalse(os.path.lexists(self.input))
        self.assertEqual(self.calls(), 0)

    def test_not_signed_in_stops_and_says_what_to_do(self):
        self.finish_alpha()
        self.behave(auth={"out": json.dumps({"loggedIn": False})}, finish=self.rev["handoff_dir"])
        code, out, err = self.review()
        self.assertEqual(code, 1, out + err)
        self.assertIn("claude auth login", out)
        self.assertEqual(self.calls(), 0)

    def test_a_review_that_reaches_its_budget_stops_and_says_how_to_go_on(self):
        self.finish_alpha()
        self.behave(exit=1, is_error=True, subtype="error_max_budget_usd", result="budget reached")
        code, out, err = self.review()
        self.assertEqual(code, 1, out + err)
        self.assertIn("--max-budget-usd", out)
        self.assertIn("--resume", out)
        self.assertTrue(os.path.isdir(self.input))  # the input stays: the next run reuses it

    def test_ctrl_c_leaves_no_half_input_and_no_second_review(self):
        self.finish_alpha()
        with mock.patch("round_review.apply_all", side_effect=KeyboardInterrupt):
            code, out, err = self.review()
        self.assertEqual(code, 1, out + err)
        self.assertIn("Rerun", out)
        self.assertFalse(os.path.lexists(self.input))
        self.no_half_input()
        self.assertEqual(self.calls(), 0)
        code, out, err = self.review()  # the same command again
        self.assertEqual(code, 0, out + err)
        self.assertEqual(self.calls(), 1)

    # ---- V3 --------------------------------------------------------------------------------------------------------------
    def test_a_second_run_after_the_review_is_done_only_prints_the_summary(self):
        self.finish_alpha()
        self.assertEqual(self.review()[0], 0)
        stamp = os.stat(self.input).st_mtime_ns
        code, out, err = self.review()
        self.assertEqual(code, 0, out + err)
        self.assertEqual(self.calls(), 1)
        self.assertEqual(os.stat(self.input).st_mtime_ns, stamp)
        self.assertIn("REVIEW.md", out)
        self.assertEqual(self.review(write=False)[0], 0)  # the preview agrees

    def test_a_rerun_after_a_failed_review_reuses_the_input_and_starts_again(self):
        self.finish_alpha()
        self.behave(exit=1, is_error=True, result="boom")
        self.assertEqual(self.review()[0], 1)
        stamp = os.stat(self.input).st_mtime_ns
        self.behave(finish=self.rev["handoff_dir"])
        code, out, err = self.review()
        self.assertEqual(code, 0, out + err)
        self.assertEqual(os.stat(self.input).st_mtime_ns, stamp)
        self.assertEqual(self.calls(), 2)

    def test_an_input_that_differs_from_the_patches_is_not_replaced(self):
        self.finish_alpha()
        self.behave(exit=1, is_error=True, result="boom")
        self.assertEqual(self.review()[0], 1)
        h = os.path.join(self.a["handoff_dir"], "patches", "1.patch")
        with open(h, "a") as f:
            f.write("\n")
        self.behave(finish=self.rev["handoff_dir"])
        before = read_text(os.path.join(self.input, "lane.diff"))
        code, out, err = self.review()
        self.assertEqual(code, 1, out + err)
        self.assertIn("differs", out)
        self.assertIn("not replaced", out)
        self.assertEqual(read_text(os.path.join(self.input, "lane.diff")), before)
        self.assertEqual(self.calls(), 1)

    def test_a_review_that_is_going_is_waited_for_not_started_twice(self):
        self.finish_alpha()
        self.assertEqual(self.review()[0], 0)
        os.remove(os.path.join(self.rev["handoff_dir"], "DONE"))
        self.behave(hold="go", finish=self.rev["handoff_dir"])
        code, out, err = self.run_round("launch", "alpharev", "--round-file", self.file, "--headless", "--max-budget-usd", "1",
                                        "--write", "--detach")
        self.assertEqual(code, 0, out + err)
        pid = int(re.search(r"detached pid (\d+)", out).group(1))
        self.addCleanup(lambda: os.path.exists("/proc/%d" % pid) and os.kill(pid, 15))
        deadline = time.time() + 60
        while time.time() < deadline and self.calls() < 2:
            time.sleep(0.02)
        self.assertEqual(self.calls(), 2)
        t = threading.Timer(1.0, lambda: open(os.path.join(self.fake, "go"), "w").close())
        t.start()
        self.addCleanup(t.join)
        code, out, err = self.review()
        self.assertEqual(code, 0, out + err)
        self.assertEqual(self.calls(), 2)  # no third run
        self.assertIn("already running", out)

    # ---- V4 / V5 ---------------------------------------------------------------------------------------------------------
    def test_launch_options_go_through(self):
        self.finish_alpha()
        code, out, err = self.run_round("review", "alpha", "--round-file", self.file, "--spec", self.spec, "--write",
                                        "--max-budget-usd", "3", "--timeout", "77")
        self.assertEqual(code, 0, out + err)
        argv = self.argv_of_calls()[0]
        self.assertEqual(argv[argv.index("--max-budget-usd") + 1], "3")
        self.assertEqual(rnd.lane(rnd.load_round(self.file), "alpharev")["headless"]["runs"], 1)
        beat = json.loads(read_text(os.path.join(self.rev["work_dir"], "headless.beat.json")))
        self.assertEqual(beat["timeout_s"], 77)

    def test_resume_goes_through(self):
        self.finish_alpha()
        self.behave(exit=1, is_error=True, result="boom")
        self.assertEqual(self.review()[0], 1)
        self.behave(finish=self.rev["handoff_dir"])
        code, out, err = self.review("--resume")
        self.assertEqual(code, 0, out + err)
        self.assertIn("--resume", self.argv_of_calls()[1])

    def test_usage_errors_are_exit_2(self):
        with self.assertRaises(SystemExit) as c:
            self.run_round("review")
        self.assertEqual(c.exception.code, 2)

    def test_it_never_changes_the_repository_or_the_reviewed_lane(self):
        self.finish_alpha()
        before = {n: read_text(os.path.join(self.a["handoff_dir"], n)) for n in ("DONE", "patches/1.patch")}
        head = self.run_git(self.repo, "rev-parse", "HEAD")
        status = self.run_git(self.a["worktree"], "status", "--porcelain")
        self.assertEqual(self.review()[0], 0)
        self.assertEqual({n: read_text(os.path.join(self.a["handoff_dir"], n)) for n in before}, before)
        self.assertEqual(self.run_git(self.repo, "rev-parse", "HEAD"), head)
        self.assertEqual(self.run_git(self.a["worktree"], "status", "--porcelain"), status)

    # ---- review of the review (PAIR26 revrunrev) ------------------------------------------------------------------------
    def test_the_rerun_line_can_be_pasted_and_keeps_the_options(self):
        import shlex
        self.finish_alpha()
        self.behave(exit=1, is_error=True, result="boom")
        code, out, err = self.review("--timeout", "99", "--resume")
        self.assertEqual(code, 1, out + err)
        line = [x for x in out.splitlines() if "run again" in x and "pai round review" in x][-1]
        argv = shlex.split(line[line.index("pai round review"):])
        self.assertEqual(argv[:5], ["pai", "round", "review", "alpha", "alpharev"])
        self.assertEqual(argv[argv.index("--round-file") + 1], self.file)  # the path has a space in it: it is quoted
        self.assertEqual(argv[argv.index("--max-budget-usd") + 1], "1.0")
        self.assertEqual(argv[argv.index("--timeout") + 1], "99.0")
        self.assertEqual(argv[argv.index("--spec") + 1], self.spec)
        for flag in ("--resume", "--write"):
            self.assertIn(flag, argv)

    def test_a_background_run_that_cannot_start_is_a_stop_not_a_usage_error(self):
        import round_headless
        self.finish_alpha()
        with mock.patch.object(round_headless, "detach", side_effect=rnd.RoundError("cannot start the background run: x")):
            code, out, err = self.review()
        self.assertEqual(code, 1, out + err)
        self.assertIn("STOPPED", out)
        self.assertIn("cannot start", out)
        self.assertTrue(os.path.isdir(self.input))  # kept for the rerun

    def test_a_bad_budget_or_timeout_is_exit_2_and_starts_nothing(self):
        self.finish_alpha()
        for extra in (["--max-budget-usd", "0"], ["--max-budget-usd", "-3"], ["--timeout", "0"], ["--timeout", "-1"]):
            code, out, err = self.run_round("review", "alpha", "--round-file", self.file, "--spec", self.spec, "--write", *extra)
            self.assertEqual(code, 2, "%s: %s" % (extra, out + err))
        self.assertEqual(self.calls(), 0)
        self.assertFalse(os.path.lexists(self.input))

    def test_a_review_with_done_but_no_review_md_is_exit_1(self):
        self.finish_alpha()
        os.makedirs(self.rev["handoff_dir"], exist_ok=True)
        with open(os.path.join(self.rev["handoff_dir"], "DONE"), "w") as f:
            f.write("now\n")
        code, out, err = self.review()
        self.assertEqual(code, 1, out + err)
        self.assertIn("NOT there", out)
        self.assertEqual(self.calls(), 0)

    def test_the_round_file_can_be_given_as_a_positional_too(self):
        self.finish_alpha()
        more = ["--spec", self.spec, "--max-budget-usd", "1"]
        for argv in (["review", self.file, "alpha"], ["review", "alpha", self.file], ["review", "alpha", "alpharev", self.file]):
            code, out, err = self.run_round(*argv, *more)
            self.assertEqual(code, 0, "%s: %s" % (argv, out + err))
            self.assertIn("alpha -> alpharev", out)
        code, out, err = self.run_round("review", "alpha", "alpharev", "beta", "--round-file", self.file)
        self.assertEqual(code, 2, out + err)
        self.assertEqual(self.calls(), 0)

    def run_git(self, cwd, *args):
        from test_round_new import git
        return git(cwd, *args)


if __name__ == "__main__":
    unittest.main()
