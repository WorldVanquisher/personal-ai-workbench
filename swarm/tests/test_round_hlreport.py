"""PAIR21 hlreport: `pai round report`, `brief`, `budget`, `close` and `metrics` in a round whose lanes all ran headless
(no tmux window, no checkpoint, a RESULTS.md + patches/ + DONE handoff). Disposable repositories and synthetic rounds only.

HLR_DUMP=1 prints every command's output (the R1 evidence); without it the tests only assert."""
import fcntl
import json
import os
import re
import sys
import time
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import helpers  # noqa: E402
from test_round_new import RoundFixture, needs_git, rnd  # noqa: E402

LANES = ["okdone", "nodone", "failed", "login", "running", "never", "review"]


@needs_git
class Headless(RoundFixture):
    """Seven lanes of one all-headless round: finished with DONE, finished without DONE, exit 1, signed out, going now,
    never started, and a review lane."""

    def setUp(self):
        helpers.short_tmpdir(self)
        super().setUp()
        os.environ["PAI_ROUND_TMUX_SOCKET"] = os.path.join(self.tmp, "no-tmux-here")
        self.addCleanup(os.environ.pop, "PAI_ROUND_TMUX_SOCKET", None)
        args = []
        for n in LANES:
            args += ["--lane", n]
        code, out, err = self.new(*args)
        self.assertEqual(code, 0, err)
        self.file = os.path.join(self.vault, "Agent Inbox", "R9-TEST", "ROUND.json")
        self.r = rnd.load_round(self.file)
        self.ln = {x["name"]: x for x in self.r["lanes"]}
        self.run_("okdone", 0, 0.5)
        self.run_("nodone", 0, 0.25)
        self.run_("failed", 1, 0.125)
        self.run_("login", 1, None, {"text": "Invalid API key", "login": True})
        self.run_("running", 0, 0.25)
        self.run_("review", 0, 0.75)
        for n in ("okdone", "review"):
            self.handoff(n, done=True)
        self.handoff("nodone", done=False)
        self.save()

    def run_(self, name, code, cost, reason=None):
        """What `round_headless.record` leaves behind for one finished run."""
        ln = self.ln[name]
        h = ln.get("headless") or {"runs": 0, "usd": 0.0, "unknown_cost_runs": 0}
        ev = {"kind": "headless", "at": "2026-12-13T01:10:00Z", "exit": code, "cost_usd": cost,
              "output": os.path.join(ln["work_dir"], "out-%d.json" % (h["runs"] + 1))}
        if reason:
            ev["reason"] = reason
        ln["events"] = (ln.get("events") or []) + [ev]
        h.update(runs=h["runs"] + 1, usd=round(h["usd"] + (cost or 0), 6), unknown_cost_runs=h["unknown_cost_runs"] + (cost is None),
                 last_exit=code)
        ln["headless"] = h
        os.makedirs(ln["work_dir"], exist_ok=True)
        if cost is not None:
            with open(os.path.join(ln["work_dir"], "usage.jsonl"), "a") as f:
                f.write(json.dumps({"source": "claude -p headless", "total_cost_usd": cost}) + "\n")

    def handoff(self, name, done):
        folder = self.ln[name]["handoff_dir"]
        os.makedirs(os.path.join(folder, "patches"), exist_ok=True)
        with open(os.path.join(folder, "RESULTS.md"), "w") as f:
            f.write("# results\n")
        if done:
            with open(os.path.join(folder, "DONE"), "w") as f:
                f.write("2026-12-13T02:00:00\n")

    def save(self):
        with open(self.file, "w", encoding="utf-8") as f:
            f.write(rnd.dump_round(self.r))

    def hold_running_lane(self):
        """The `running` lane holds its headless lock and has a live heartbeat, as a run does."""
        wd = self.ln["running"]["work_dir"]
        with open(os.path.join(wd, "headless.beat.json"), "w") as f:
            json.dump({"run_id": "x", "started_at": time.time() - 60, "timeout_s": 3600, "launcher_pid": os.getpid(),
                       "output": os.path.join(wd, "o.json")}, f)
        lk = open(os.path.join(wd, "headless.lock"), "a")
        fcntl.flock(lk, fcntl.LOCK_EX)
        self.addCleanup(lk.close)

    def cmd(self, *argv):
        code, out, err = self.run_round(*(list(argv) + [self.file]))
        if os.environ.get("HLR_DUMP"):
            print("\n$ pai round %s ROUND.json\n%s%s(exit %d)" % (" ".join(argv), out, err, code))
        return code, out + err


class Commands(Headless):
    def setUp(self):
        super().setUp()
        self.hold_running_lane()

    def test_report_names_each_state_in_at_most_ten_lines(self):
        code, out = self.cmd("report", "--short")
        self.assertEqual(code, 0, out)
        self.assertLessEqual(len(out.splitlines()), 10, out)
        self.assertIn("not finished", out)
        self.assertIn("headless: 2 done, 1 ended without DONE (nodone), 1 failed (failed), 1 sign-in expired (login), "
                      "1 running (running), 1 not started (never); 1.8750 USD so far + 1 run(s) of unknown cost", out)
        self.assertIn("login: headless exit 1, sign-in expired (Invalid API key); no DONE", out)
        self.assertIn("nodone: headless exit 0, 0.2500 USD, no DONE", out)
        self.assertIn("sign in to claude again, then relaunch login", out)
        self.assertIn("wait for running", out)
        for stale in ("sealed and complete", "no queue", "no checkpoint", "nothing to accept yet"):
            self.assertNotIn(stale, out)

    def test_report_of_a_round_whose_lanes_all_have_done_asks_for_the_review(self):
        for n in ("nodone", "failed", "login", "running", "never"):
            self.ln[n]["headless"] = None
            self.ln[n]["events"] = []
            self.run_(n, 0, 0.125)
            self.handoff(n, done=True)
        self.save()
        os.remove(os.path.join(self.ln["running"]["work_dir"], "headless.lock"))  # no run is going: the lock is only a file
        code, out = self.cmd("report", "--short")
        self.assertIn("all lanes done (DONE there)", out)
        self.assertIn("review and commit (yours)", out)
        self.assertNotIn("not finished", out)

    def test_brief_says_the_headless_state_and_does_not_tell_to_relaunch_a_running_lane(self):
        code, out = self.cmd("brief")
        self.assertEqual(code, 0, out)
        self.assertIn("| okdone | 无头：已交（有 DONE） |", out)
        self.assertIn("| running | 无头：正在跑 |", out)
        self.assertNotIn("no-window", out)
        self.assertNotIn("预览重启", out)
        self.assertIn("`pai round wait running` 等它结束；不要重启", out)
        self.assertIn("login：claude 登录失效", out)
        self.assertIn("nodone：无头运行退出码 0 但没有 DONE", out)
        self.assertIn("累计花费 1.8750 USD，另有 1 次运行花费未知", out)

    def test_a_lane_that_handed_in_and_then_failed_a_rerun_is_not_said_to_lack_DONE(self):
        # okdone ran well and has DONE (setUp); the owner started it again and that run exited 1: DONE is still there
        self.run_("okdone", 1, 0.125)
        self.save()
        for argv in (("brief",), ("report", "--short")):
            code, out = self.cmd(*argv)
            self.assertEqual(code, 0, out)
            for line in out.splitlines():
                if "okdone" in line and "退出码 1" in line:
                    self.assertNotIn("没有 DONE", line)
        code, out = self.cmd("report", "--short")
        self.assertIn("okdone: headless exit 1, 0.1250 USD, DONE there", out)
        self.assertNotRegex(out, r"without DONE: pai round wait [^\n]*okdone")

    def test_budget_total_is_unchanged_and_has_no_made_up_per_item_figure(self):
        code, out = self.cmd("budget", "--no-write", "--remaining", "5")
        self.assertEqual(code, 0, out)
        self.assertIn("total 1.8750 USD; headless lanes have no queue items, so there is no per-item figure", out)
        self.assertIn("1 of unknown cost (not in the sum)", out)
        self.assertIn("the run going now is not in the sum yet", out)
        self.assertIn("no item count for headless lanes", out)
        self.assertNotIn("per item (default", out)
        self.assertNotIn("next batch", out)
        code, js = self.cmd("budget", "--no-write", "--json")
        d = json.loads(js)
        self.assertEqual(d["total_usd"], 1.875)
        self.assertEqual(d["unknown_cost_runs"], 1)
        self.assertEqual(d["headless"]["login"], {"state": "login", "unknown_cost_runs": 1})
        self.assertEqual(d["headless"]["running"]["state"], "running")
        import round_collect
        self.assertEqual(round_collect.round_total(rnd.load_round(self.file), {}), (1.875, 1))

    def test_close_asks_a_headless_lane_for_done_not_for_a_checkpoint(self):
        code, out = self.cmd("close")
        self.assertEqual(code, 1, out)  # one worktree is kept: the lane that is running
        for stale in ("SEAL.json", "NEXT-PR.md", "queue 没有 todo/doing", "分支上有提交", "最新 checkpoint"):
            self.assertNotIn(stale, out)
        block = lambda n: re.split(r"\n  (?=\S)", out.split("\n  %s\n" % n)[1])[0]  # noqa: E731
        self.assertIn("[x] 有 DONE", block("okdone"))
        self.assertIn("[ ] 有 DONE", block("nodone"))
        self.assertIn("[ ] 无头运行已经结束", block("running"))
        self.assertIn("claude sign-in expired", block("login"))
        self.assertIn("[ ] 有 DONE", block("never"))
        self.assertRegex(out, r"keep +\S+/running .*headless run of the lane is going")
        self.assertEqual(len(re.findall(r"(?m)^  would remove /", out)), 6)  # all but the lane that is running

    def test_metrics_says_why_the_table_is_empty(self):
        code, out = self.cmd("metrics")
        self.assertEqual(code, 0, out)
        self.assertIn("no checkpoints: the metrics are per checkpoint, and headless lanes (", out)


@needs_git
class Legacy(RoundFixture):
    """R3: a round that never ran headless says nothing about headless lanes."""

    def test_no_headless_words_anywhere(self):
        os.environ["PAI_ROUND_TMUX_SOCKET"] = os.path.join(self.tmp, "no-tmux-here")
        self.addCleanup(os.environ.pop, "PAI_ROUND_TMUX_SOCKET", None)
        self.assertEqual(self.new("--lane", "alpha", "--lane", "beta")[0], 0)
        f = os.path.join(self.vault, "Agent Inbox", "R9-TEST", "ROUND.json")
        for argv in (("report", "--short"), ("brief",), ("budget", "--no-write"), ("close",), ("metrics",)):
            code, out, err = self.run_round(*(list(argv) + [f]))
            self.assertIn(code, (0, 1), out + err)
            self.assertNotIn("headless:", out.lower(), argv)
            self.assertNotIn("无头", out)
        code, out, err = self.run_round("close", f)
        self.assertIn("最新 checkpoint 有 HANDOFF.md", out)
        self.assertIn("queue 没有 todo/doing", out)
        code, out, err = self.run_round("budget", "--no-write", f)
        self.assertIn("USD per item (", out)
        self.assertIn("USD UNKNOWN (no conversation folder found)", out)
        self.assertEqual(json.loads(self.run_round("budget", "--no-write", "--json", f)[1]).get("headless"), {})


class Dump(Headless):
    def test_dump_the_five_commands(self):
        self.hold_running_lane()
        for c in (("status",), ("report", "--short"), ("brief",), ("budget",), ("budget", "--json", "--no-write"), ("close",),
                  ("metrics",)):
            self.cmd(*c)


if __name__ == "__main__":
    unittest.main()
