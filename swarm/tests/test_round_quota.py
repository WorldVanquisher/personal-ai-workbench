"""PAIR26 quota (P26A-001..004): the 5-hour and weekly usage that claude reports in its `rate_limit_event` lines, read from
a round's headless logs, shown by status / budget / wait, used by `launch --headless --stop-at-5h / --stop-at-week`, and
the "quota used up" end of a run. The events here are built by the test from the fields of the real ones
(unifiedWindows.five_hour.utilization, resetsAt, status); the rejected ones are MADE UP (no real log has one)."""
import contextlib
import io
import json
import math
import os
import re
import shlex
import stat
import sys
import time
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from test_round_headless import FAKE  # noqa: E402
from test_round_l2 import LANES, L2Fixture, read_text  # noqa: E402
from test_round_new import needs_git, rnd  # noqa: E402
import round_budget  # noqa: E402

NOW = 1797140000  # an arbitrary "now"
R5, RW = NOW + 3600, NOW + 86400  # resets: in 1 hour, in 1 day


def event(five=0.32, week=0.13, r5=R5, rw=RW, status="allowed", **top):
    info = {"status": status, "resetsAt": r5, "rateLimitType": "five_hour", "overageStatus": "rejected", "isUsingOverage": False,
            "unifiedWindows": {"five_hour": {"utilization": five, "resetsAt": r5, "status": status},
                               "seven_day": {"utilization": week, "resetsAt": rw, "status": status}}}
    info.update(top)
    return {"type": "rate_limit_event", "rate_limit_info": info}


def log_text(*events, junk=True):
    lines = [json.dumps({"type": "system", "subtype": "init"})]
    for e in events:
        lines.append(json.dumps(e) if isinstance(e, dict) else e)
        if junk:
            lines.append(json.dumps({"type": "assistant", "message": {"content": []}}))
    return "\n".join(lines) + "\n"


def put_log(work, name, text, mtime):
    folder = os.path.join(work, "headless")
    os.makedirs(folder, exist_ok=True)
    p = os.path.join(folder, name)
    with open(p, "w") as f:
        f.write(text)
    os.utime(p, (mtime, mtime))
    return p


class Reader(unittest.TestCase):
    """Q1."""
    def setUp(self):
        import tempfile
        self.d = tempfile.mkdtemp(prefix="quota-")
        self.addCleanup(__import__("shutil").rmtree, self.d, True)
        self.r = {"lanes": [{"name": "a", "work_dir": os.path.join(self.d, "a")}, {"name": "b", "work_dir": os.path.join(self.d, "b")}]}

    def w(self, lane):
        return os.path.join(self.d, lane)

    def test_no_logs_no_reading(self):
        self.assertIsNone(round_budget.quota_latest(self.r, now=NOW))
        self.assertIsNone(round_budget.quota_latest({"lanes": []}, now=NOW))

    def test_the_last_event_of_a_log_counts_and_percent_is_read_as_a_fraction(self):
        put_log(self.w("a"), "20261213T000000Z-x.jsonl", log_text(event(0.32, 0.13), event(0.34, 0.14)), NOW - 60)
        q = round_budget.quota_latest(self.r, now=NOW)
        self.assertEqual((q["lane"], q["at"]), ("a", NOW - 60))
        self.assertEqual(q["windows"]["five_hour"]["used"], 0.34)
        self.assertEqual(q["windows"]["seven_day"]["used"], 0.14)
        self.assertEqual(q["windows"]["five_hour"]["resets_at"], R5)
        self.assertFalse(q["windows"]["five_hour"]["expired"])
        self.assertTrue(q["output"].endswith("x.jsonl"))

    def test_the_log_written_last_wins_across_runs_and_lanes_and_a_lane_can_be_asked_for(self):
        put_log(self.w("a"), "20261213T000000Z-1.jsonl", log_text(event(0.50)), NOW - 600)
        put_log(self.w("b"), "20261213T000100Z-2.jsonl", log_text(event(0.70)), NOW - 300)
        self.assertEqual(round_budget.quota_latest(self.r, now=NOW)["lane"], "b")
        self.assertEqual(round_budget.quota_latest(self.r, lane="a", now=NOW)["windows"]["five_hour"]["used"], 0.50)
        put_log(self.w("a"), "20261213T000200Z-3.jsonl", log_text(event(0.10)), NOW - 10)
        self.assertEqual(round_budget.quota_latest(self.r, now=NOW)["lane"], "a")
        self.assertEqual(round_budget.quota_latest(self.r, now=NOW)["windows"]["five_hour"]["used"], 0.10)

    def test_a_newer_log_without_a_usable_event_does_not_hide_an_older_reading(self):
        put_log(self.w("a"), "20261213T000000Z-1.jsonl", log_text(event(0.50)), NOW - 600)
        put_log(self.w("a"), "20261213T000100Z-2.jsonl", log_text(event(0.1, r5=None, rw=None)), NOW - 5)
        q = round_budget.quota_latest(self.r, now=NOW)
        self.assertEqual(q["windows"]["five_hour"]["used"], 0.50)

    def test_bad_numbers_and_missing_fields_are_unknown_not_guesses_and_never_an_error(self):
        bad = [event(five="0.5"), event(five=True), event(five=-0.1), event(five=1.5), event(five=float("nan")),
               event(five=None), event(r5=None), event(r5="soon"), event(r5=0), event(r5=-5), event(r5=True), event(r5=10 ** 15)]
        for e in bad:
            w = round_budget.quota_event(e, NOW)
            self.assertIsNone(w["five_hour"], e)
            self.assertEqual(w["seven_day"]["used"], 0.13)  # the other window is judged on its own
        for e in ({"type": "rate_limit_event"}, {"type": "rate_limit_event", "rate_limit_info": 5},
                  {"type": "rate_limit_event", "rate_limit_info": {"unifiedWindows": []}},
                  {"type": "rate_limit_event", "rate_limit_info": {"unifiedWindows": {"five_hour": 3}}}, [], "x", None, 3):
            self.assertEqual(round_budget.quota_event(e, NOW), {"five_hour": None, "seven_day": None}, e)

    def test_a_log_of_junk_gives_no_reading(self):
        put_log(self.w("a"), "20261213T000000Z-1.jsonl",
                'rate_limit_event {not json\n{"type": "rate_limit_event", "rate_limit_info": {"unifiedWi\n\x00\xff\n', NOW)
        self.assertIsNone(round_budget.quota_latest(self.r, now=NOW))

    def test_the_boundaries_zero_and_one_are_reasonable(self):
        w = round_budget.quota_event(event(0.0, 1.0), NOW)
        self.assertEqual((w["five_hour"]["used"], w["seven_day"]["used"]), (0.0, 1.0))

    def test_a_window_whose_reset_has_passed_is_expired(self):
        put_log(self.w("a"), "20261213T000000Z-1.jsonl", log_text(event(0.9, 0.2, r5=NOW - 1, rw=RW)), NOW - 7200)
        q = round_budget.quota_latest(self.r, now=NOW)
        self.assertTrue(q["windows"]["five_hour"]["expired"])
        self.assertFalse(q["windows"]["seven_day"]["expired"])
        self.assertIn("expired", round_budget.quota_line(q, NOW))

    def test_the_line_says_both_windows_the_resets_the_time_and_the_lane_and_that_it_is_the_whole_account(self):
        put_log(self.w("a"), "20261213T000000Z-1.jsonl", log_text(event(0.32, 0.13)), NOW - 120)
        q = round_budget.quota_latest(self.r, now=NOW)
        text = round_budget.quota_line(q, NOW)
        self.assertTrue(text.startswith("  quota "), text)
        for part in ("5 h 32%", "week 13%", "resets", "lane a", "account"):
            self.assertIn(part, text)
        self.assertNotIn("this round", text.replace("not this round", ""))
        self.assertEqual(text.count("\n"), 0)
        js = round_budget.quota_json(q, NOW)
        self.assertEqual(js["five_hour"], {"used_percent": 32, "resets_at": R5, "expired": False})
        self.assertEqual((js["lane"], js["read_at"], js["scope"]), ("a", NOW - 120, "account"))

    def test_a_warning_is_not_an_exhaustion_and_a_made_up_rejection_is(self):
        self.assertIsNone(round_budget.quota_exhausted_in(log_text(event(status="allowed"), event(0.9, status="allowed_warning"))))
        self.assertIsNone(round_budget.quota_exhausted_in(log_text(event(), '{"type": "result", "is_error": true, "result": "usage limit reached"}')))
        ex = round_budget.quota_exhausted_in(log_text(event(0.99, status="rejected", resetsAt=R5)))
        self.assertEqual((ex["window"], ex["status"], ex["resets_at"]), ("five_hour", "rejected", R5))
        self.assertIsNone(round_budget.quota_exhausted_in(log_text(event(status="rejected"), event(0.1, status="allowed"))))  # the run's last word counts
        self.assertIsNone(round_budget.quota_exhausted_in(log_text(event(status=None))))  # no status: not a guess

    def test_a_status_on_a_window_only_also_counts(self):
        e = event()
        e["rate_limit_info"]["unifiedWindows"]["seven_day"]["status"] = "rejected"
        e["rate_limit_info"]["rateLimitType"] = "seven_day"
        ex = round_budget.quota_exhausted_in(log_text(e))
        self.assertEqual((ex["window"], ex["resets_at"]), ("seven_day", RW))

    def test_an_empty_status_is_not_an_exhaustion(self):
        self.assertIsNone(round_budget.quota_exhausted_in(log_text(event(0.5, 0.2, status=""))))
        self.assertIsNone(round_budget.quota_exhausted_in(log_text(event(0.5, 0.2, status="  "))))

    def test_the_window_that_says_rejected_is_named_even_when_the_event_is_about_the_other_one(self):
        e = event(0.5, 1.0, status="rejected")  # the event's own status is rejected, five_hour is fine, seven_day is the one that ran out
        e["rate_limit_info"]["unifiedWindows"]["five_hour"]["status"] = "allowed"
        e["rate_limit_info"]["unifiedWindows"]["seven_day"]["status"] = "rejected"
        ex = round_budget.quota_exhausted_in(log_text(e))
        self.assertEqual((ex["window"], ex["resets_at"]), ("seven_day", RW))


class Gate(unittest.TestCase):
    def reading(self, five=0.5, week=0.5, r5=R5, rw=RW):
        return {"lane": "a", "at": NOW - 90, "output": "/nonexistent/x.jsonl", "status": "allowed",
                "windows": {"five_hour": round_budget.quota_event(event(five, week, r5, rw), NOW)["five_hour"],
                            "seven_day": round_budget.quota_event(event(five, week, r5, rw), NOW)["seven_day"]}}

    def test_reached_refuses_below_passes_and_the_message_names_reading_time_lane_and_reset(self):
        stop, notes = round_budget.quota_gate(self.reading(0.92), 92.0, None, NOW)
        self.assertIn("92%", stop)
        for part in ("--stop-at-5h", "lane a", "resets", "account"):
            self.assertIn(part, stop)
        self.assertEqual(round_budget.quota_gate(self.reading(0.9199), 92.0, None, NOW)[0], None)
        self.assertIn("week", round_budget.quota_gate(self.reading(0.1, 0.95), 92.0, 90.0, NOW)[0])
        self.assertIsNone(round_budget.quota_gate(self.reading(0.99, 0.1), None, 90.0, NOW)[0])  # the 5 h option was not given

    def test_no_option_no_question(self):
        self.assertEqual(round_budget.quota_gate(None, None, None, NOW), (None, []))

    def test_no_reading_or_an_expired_one_lets_it_through_and_says_unknown(self):
        stop, notes = round_budget.quota_gate(None, 92.0, None, NOW)
        self.assertIsNone(stop)
        self.assertIn("unknown", " ".join(notes))
        stop, notes = round_budget.quota_gate(self.reading(0.99, r5=NOW - 1), 92.0, None, NOW)
        self.assertIsNone(stop)
        self.assertIn("unknown", " ".join(notes))
        self.assertIn("expired", " ".join(notes))
        stop, notes = round_budget.quota_gate({"lane": "a", "at": NOW, "output": "x", "status": "allowed",
                                        "windows": {"five_hour": None, "seven_day": None}}, 92.0, None, NOW)
        self.assertIsNone(stop)
        self.assertIn("unknown", " ".join(notes))

    def test_percent_must_be_above_0_and_at_most_100(self):
        for bad in (0, -1, 101, float("nan"), float("inf")):
            with self.assertRaises(rnd.RoundError):
                round_budget.quota_percent("--stop-at-5h", bad)
        self.assertEqual(round_budget.quota_percent("--stop-at-5h", 100), 100)


@needs_git
@unittest.skipIf(os.name == "nt", "headless launch uses POSIX process groups and file locks")
class Wired(L2Fixture):
    """Q2-Q4 through the real commands, with the stand-in claude."""
    def setUp(self):
        super().setUp()
        path = os.path.join(self.tmp, "LANES.toml")
        with open(path, "w") as f:
            f.write((LANES % "R9-TEST").replace('agent = "codex"', 'agent = "claude"'))
        code, o, e = self.new("--lanes", path)
        self.assertEqual(code, 0, o + e)
        self.file = os.path.join(self.vault, "Agent Inbox", "R9-TEST", "ROUND.json")
        self.fake = os.path.join(self.tmp, "fake")
        os.makedirs(self.fake)
        prog = os.path.join(self.fake, "claude")
        with open(prog, "w") as f:
            f.write(FAKE % sys.executable)
        os.chmod(prog, os.stat(prog).st_mode | stat.S_IXUSR)
        env = mock.patch.dict(os.environ, {"PAI_ROUND_CLAUDE": prog, "FAKE_HEADLESS": self.fake, "CLAUDECODE": "1",
                                           "PAI_ROUND_TMUX_SOCKET": os.path.join(self.tmp, "no-tmux.sock")})
        env.start()
        self.addCleanup(env.stop)

    def lane(self, name="alpha"):
        return rnd.lane(rnd.load_round(self.file), name)

    def behave(self, **b):
        with open(os.path.join(self.fake, "behavior.json"), "w") as f:
            json.dump(b, f)

    def calls(self):
        p = os.path.join(self.fake, "calls.jsonl")
        return len(read_text(p).splitlines()) if os.path.exists(p) else 0

    def seed(self, lane="alpha", e=None, age=60, name="20261213T000000Z-seed.jsonl"):
        put_log(self.lane(lane)["work_dir"], name, log_text(e or event(0.32, 0.13, r5=int(time.time()) + 3600, rw=int(time.time()) + 86400)),
                time.time() - age)

    def go(self, *extra, lane="alpha"):
        return self.run_round("launch", lane, "--round-file", self.file, "--headless", "--max-budget-usd", "1", *extra)

    # Q2
    def test_without_a_headless_log_status_budget_and_wait_are_as_before(self):
        for argv in (("status",), ("status", "--json"), ("budget", "--no-write"), ("budget", "--no-write", "--json")):
            code, out, err = self.run_round(*argv, "--round-file", self.file)
            self.assertEqual(code, 0, out + err)
            self.assertNotIn("quota", out, argv)

    def test_status_budget_and_json_carry_the_reading_and_keep_the_old_fields(self):
        before = {a: json.loads(self.run_round(*a, "--round-file", self.file)[1]) for a in (("status", "--json"), ("budget", "--no-write", "--json"))}
        self.seed()
        for argv, text_key in ((("status",), "5 h 32%"), (("budget", "--no-write"), "5 h 32%")):
            code, out, err = self.run_round(*argv, "--round-file", self.file)
            self.assertEqual(code, 0, out + err)
            line = [x for x in out.splitlines() if x.startswith("  quota ")]
            self.assertEqual(len(line), 1, out)
            self.assertIn(text_key, line[0])
            self.assertIn("lane alpha", line[0])
        for argv, old in before.items():
            new = json.loads(self.run_round(*argv, "--round-file", self.file)[1])
            self.assertEqual(new["quota"]["five_hour"]["used_percent"], 32)
            self.assertEqual(new["quota"]["seven_day"]["used_percent"], 13)
            self.assertEqual(new["quota"]["lane"], "alpha")
            del new["quota"]
            self.assertEqual(new, old)

    def test_wait_ends_with_the_quota_line(self):
        self.behave(rate_events=[event(0.41, 0.2, r5=int(time.time()) + 3600, rw=int(time.time()) + 86400)])
        self.assertEqual(self.go("--write")[0], 0)
        code, out, err = self.run_round("wait", "alpha", "--round-file", self.file)
        self.assertEqual(code, 0, out + err)
        self.assertRegex(out, r"(?m)^  quota .*5 h 41%.*week 20%.*lane alpha")

    # Q3
    def test_stop_at_5h_refuses_a_launch_when_reached_and_starts_nothing(self):
        self.seed(e=event(0.93, 0.2, r5=int(time.time()) + 3600, rw=int(time.time()) + 86400))
        for extra in ((), ("--write",)):
            code, out, err = self.go("--stop-at-5h", "92", *extra)
            self.assertEqual(code, 1, out + err)
            self.assertIn("REFUSED", out)
            self.assertIn("93%", out)
            self.assertIn("lane alpha", out)
            self.assertIn("resets", out)
        self.assertEqual(self.calls(), 0)
        self.assertEqual(self.lane("alpha").get("events") or [], [])
        code, out, err = self.go("--stop-at-5h", "94", "--write")
        self.assertEqual(code, 0, out + err)
        self.assertEqual(self.calls(), 1)

    def test_a_percent_sign_is_accepted_as_the_output_prints_it(self):
        # P33B: the quota line says `--stop-at-5h 92%: usage unknown`; typing `92%` back was a usage error ("invalid float value")
        self.seed(e=event(0.93, 0.2, r5=int(time.time()) + 3600, rw=int(time.time()) + 86400))
        code, out, err = self.go("--stop-at-5h", "92%")
        self.assertEqual(code, 1, out + err)
        self.assertIn("REFUSED", out)
        self.assertEqual(self.go("--stop-at-week", "95%")[0], 0)

    def test_a_bad_percent_is_named_a_percent_not_by_the_helper_function(self):
        # P33R: argparse prints the type's __name__: "invalid _percent_arg value" named a private function to the user
        for bad in ("%", "92%%", "abc"):
            err = io.StringIO()
            with contextlib.redirect_stderr(err), self.assertRaises(SystemExit) as c:  # what the command line does: usage error, exit 2
                rnd.parser().parse_args(["launch", "alpha", "--headless", "--stop-at-5h", bad])
            self.assertEqual(c.exception.code, 2)
            self.assertIn("invalid percent value", err.getvalue())
            self.assertNotIn("_percent_arg", err.getvalue())
            self.assertEqual(self.calls(), 0)

    def test_stop_at_week_and_both_options(self):
        self.seed(e=event(0.1, 0.8, r5=int(time.time()) + 3600, rw=int(time.time()) + 86400))
        self.assertEqual(self.go("--stop-at-week", "80", "--write")[0], 1)
        self.assertEqual(self.go("--stop-at-5h", "50", "--stop-at-week", "81", "--write")[0], 0)

    def test_no_reading_or_an_expired_one_launches_and_says_unknown(self):
        code, out, err = self.go("--stop-at-5h", "1", "--write")
        self.assertEqual(code, 0, out + err)
        self.assertRegex(out, r"quota .*unknown")
        self.assertEqual(self.calls(), 1)
        self.seed(lane="beta", e=event(0.99, r5=int(time.time()) - 5, rw=int(time.time()) + 86400), name="20261213T000100Z-e.jsonl")
        code, out, err = self.go("--stop-at-5h", "1", "--write", lane="beta")
        self.assertEqual(code, 0, out + err)
        self.assertIn("expired", out)

    def test_a_bad_percent_and_the_option_without_headless_are_refused(self):
        for bad in ("0", "101"):
            code, out, err = self.go("--stop-at-5h", bad)
            self.assertEqual(code, 2, out + err)
            self.assertIn("--stop-at-5h", err)
        with self.assertRaises(SystemExit):  # argparse: not a number
            self.go("--stop-at-5h", "x")
        self.assertEqual(self.calls(), 0)
        code, out, err = self.run_round("launch", "alpha", "--round-file", self.file, "--stop-at-5h", "50")
        self.assertEqual(code, 2, out + err)
        self.assertIn("--headless", err)

    def test_a_batch_that_meets_the_line_starts_none_and_names_the_lanes_not_started(self):
        self.seed(e=event(0.95, 0.1, r5=int(time.time()) + 3600, rw=int(time.time()) + 86400))
        code, out, err = self.run_round("launch", "alpha", "beta", "--round-file", self.file, "--headless", "--max-budget-usd", "1",
                                        "--write", "--detach", "--stop-at-5h", "90")
        self.assertEqual(code, 1, out + err)
        self.assertIn("not started", out)
        self.assertIn("alpha", out)
        self.assertIn("beta", out)
        self.assertIn("95%", out)
        self.assertEqual(self.calls(), 0)

    def test_a_batch_that_reaches_the_line_after_the_first_lane_starts_that_one_and_not_the_rest(self):
        # The line is asked again before each lane: the first answer is the seeded low reading, the next ones are "reached".
        self.seed(e=event(0.30, 0.1, r5=int(time.time()) + 3600, rw=int(time.time()) + 86400))
        real, asked = round_budget.quota_latest, []

        def latest(r, lane=None, now=None):
            asked.append(1)
            q = real(r, lane, now)
            if len(asked) > 1:
                q["windows"]["five_hour"] = round_budget._quota_window({"utilization": 0.95, "resetsAt": int(time.time()) + 3600}, time.time())
            return q
        self.behave(sleep=2)
        with mock.patch.object(round_budget, "quota_latest", latest):
            code, out, err = self.run_round("launch", "alpha", "beta", "--round-file", self.file, "--headless", "--max-budget-usd", "1",
                                            "--write", "--detach", "--stop-at-5h", "90")
        self.assertEqual(code, 1, out + err)
        self.assertRegex(out, r"(?m)^  started  alpha$")
        self.assertRegex(out, r"(?m)^  not started  beta: the quota line was reached")
        self.assertNotIn("NOT started", out)
        deadline = time.time() + 30
        while time.time() < deadline and self.calls() < 1:
            time.sleep(0.05)
        self.assertEqual(self.calls(), 1)  # alpha ran, beta never did
        import round_headless
        while time.time() < deadline and round_headless.running(self.lane("alpha")):
            time.sleep(0.05)

    def test_a_run_that_is_going_is_not_touched_by_the_option(self):
        import round_headless
        self.behave(sleep=3)
        code, out, err = self.go("--write", "--detach")
        self.assertEqual(code, 0, out + err)
        pid = int(re.search(r"detached pid (\d+)", out).group(1))
        self.addCleanup(lambda: os.path.exists("/proc/%d" % pid) and os.kill(pid, 15))
        self.seed(lane="beta", e=event(0.99, r5=int(time.time()) + 3600, rw=int(time.time()) + 86400))
        self.assertEqual(self.go("--write", "--stop-at-5h", "50", lane="beta")[0], 1)
        self.assertTrue(round_headless.running(self.lane("alpha")))
        deadline = time.time() + 30
        while time.time() < deadline and round_headless.running(self.lane("alpha")):
            time.sleep(0.05)

    # Q4
    def test_a_run_that_ends_on_a_made_up_rejected_event_says_quota_used_up_with_the_reset_and_the_resume_command(self):
        reset = int(time.time()) + 7200
        self.behave(rate_events=[event(1.0, 0.4, r5=reset, rw=reset + 86400, status="rejected")], is_error=True, exit=1,
                    result="You've hit your limit")
        code, out, err = self.go("--write")
        self.assertEqual(code, 1, out + err)
        self.assertRegex(out, r"(?m)^  quota +USED UP")
        self.assertIn("five_hour", out)
        self.assertIn("pai round launch alpha --headless --resume", out)
        ev = [e for e in self.lane()["events"] if e["kind"] == "headless"][-1]
        self.assertTrue(ev["quota_exhausted"]["resume"].startswith("pai round launch alpha --headless --resume"))
        self.assertEqual(ev["quota_exhausted"]["resets_at"], reset)
        code, out2, err = self.run_round("wait", "alpha", "--round-file", self.file)
        self.assertIn("USED UP", out2)
        self.assertIn("pai round launch alpha --headless --resume", out2)
        code, st, err = self.run_round("status", "--round-file", self.file)
        self.assertIn("quota used up", st)

    def test_the_resume_command_can_be_pasted_when_the_round_path_has_a_space(self):
        # the real vault folder is "Agent Inbox": a command printed with the path as it is falls apart in two words
        link = os.path.join(self.tmp, "Agent Inbox")
        os.symlink(os.path.dirname(self.file), link)
        self.file = os.path.join(link, "ROUND.json")
        reset = int(time.time()) + 7200
        self.behave(rate_events=[event(1.0, 0.4, r5=reset, rw=reset + 86400, status="rejected")], is_error=True, exit=1,
                    result="You've hit your limit")
        code, out, err = self.go("--write")
        self.assertEqual(code, 1, out + err)
        line = re.search(r"continue with: (.*)", out).group(1)
        self.assertEqual(shlex.split(line)[-1], self.file, line)
        ev = [e for e in self.lane()["events"] if e["kind"] == "headless"][-1]
        self.assertEqual(shlex.split(ev["quota_exhausted"]["resume"])[-1], self.file)

    def test_the_words_of_the_result_alone_are_not_taken_for_a_used_up_quota(self):
        self.behave(is_error=True, exit=1, result="usage limit reached, rate limit, quota used up")
        code, out, err = self.go("--write")
        self.assertEqual(code, 1, out + err)
        self.assertNotIn("USED UP", out)
        ev = [e for e in self.lane()["events"] if e["kind"] == "headless"][-1]
        self.assertNotIn("quota_exhausted", ev)

    def test_a_warning_event_does_not_end_as_used_up(self):
        self.behave(rate_events=[event(0.95, 0.4, r5=int(time.time()) + 100, rw=int(time.time()) + 1000, status="allowed_warning")])
        code, out, err = self.go("--write")
        self.assertEqual(code, 0, out + err)
        self.assertNotIn("USED UP", out)


if __name__ == "__main__":
    unittest.main()
