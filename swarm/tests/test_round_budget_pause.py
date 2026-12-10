"""Z1: `[budget] pause_at_usd` in round.toml pauses the round (A18's pause --write) once the recorded spending reaches it."""
import json
import os
import stat
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_round_headless as th  # noqa: E402  (as a module: its test class must not be collected again here)
from test_round_l2 import L2Fixture  # noqa: E402
from test_round_new import needs_git, rnd  # noqa: E402
import round_pause  # noqa: E402


@needs_git
@unittest.skipIf(os.name == "nt", "headless launch uses POSIX process groups and file locks")
class BudgetPause(L2Fixture):
    def setUp(self):  # th.Headless.setUp, which cannot be borrowed (it calls super())
        super().setUp()
        self.assertEqual(self.new("--lanes", self.lanes_file())[0], 0)
        self.file = os.path.join(self.vault, "Agent Inbox", "R9-TEST", "ROUND.json")
        self.fake = os.path.join(self.tmp, "fake")
        os.makedirs(self.fake)
        prog = os.path.join(self.fake, "claude")
        with open(prog, "w") as f:
            f.write(th.FAKE % sys.executable)
        os.chmod(prog, os.stat(prog).st_mode | stat.S_IXUSR)
        env = mock.patch.dict(os.environ, {"PAI_ROUND_CLAUDE": prog, "FAKE_HEADLESS": self.fake, "CLAUDECODE": "1",
                                           "PAI_ROUND_TMUX_SOCKET": os.path.join(self.tmp, "no-tmux.sock")})
        env.start()
        self.addCleanup(env.stop)

    calls = th.Headless.calls
    behave = th.Headless.behave
    lane = th.Headless.lane

    def config(self, line):
        path = os.path.join(self.tmp, "budget.toml")
        with open(path, "w") as f:
            f.write("[budget]\n%s\n" % line if line else "")
        return path

    def go(self, cfg, *extra):
        return self.run_round("--config", cfg, "launch", "alpha", "--round-file", self.file, "--headless",
                              "--max-budget-usd", "2", *extra)

    def run_to(self, cfg, total, resume=True):
        """One run after which claude reports `total` as the session's cost so far."""
        self.behave(cost=total)
        return self.go(cfg, "--write", *(["--resume"] if resume else []))

    def round(self):
        return rnd.load_round(self.file)

    def test_without_a_line_nothing_changes(self):
        cfg = self.config("")
        code, out, err = self.run_to(cfg, 5.0, resume=False)
        self.assertEqual(code, 0, out + err)
        r = self.round()
        self.assertNotIn("pause", r)
        self.assertNotIn("budget_pause", r)
        self.assertNotIn("USD line", out)
        self.assertEqual(self.go(cfg, "--write")[0], 0)

    def test_crossing_the_line_pauses_and_the_next_launch_is_refused(self):
        cfg = self.config("pause_at_usd = 0.5")
        code, out, err = self.run_to(cfg, 0.25, resume=False)
        self.assertEqual(code, 0, out + err)
        self.assertIsNone(round_pause.record(self.round()))
        code, out, err = self.run_to(cfg, 0.5)  # the session's total so far: this run cost 0.25, the round 0.5
        self.assertEqual(code, 0, out + err)
        self.assertIn("reached the 0.5 USD line", out)
        r = self.round()
        p = round_pause.record(r)
        self.assertEqual(p["reason"], "budget")
        self.assertEqual((p["trigger"]["total_usd"], p["trigger"]["threshold_usd"]), (0.5, 0.5))
        self.assertEqual(r["budget_pause"]["threshold_usd"], 0.5)
        n = len(self.calls())
        code, out, err = self.go(cfg, "--write", "--resume")
        self.assertNotEqual(code, 0)
        self.assertIn("paused", out + err)
        self.assertEqual(len(self.calls()), n)  # claude was not started
        text = "\n".join(round_pause.status_lines(r, []))
        self.assertIn("budget: 0.5000 USD, line 0.5 USD", text)

    def test_one_line_fires_once_and_a_higher_line_fires_again(self):
        cfg = self.config("pause_at_usd = 0.5")
        self.run_to(cfg, 0.25, resume=False)
        self.run_to(cfg, 0.5)
        self.assertTrue(round_pause.record(self.round()))
        code, out, err = self.run_round("resume", self.file, "--write")
        self.assertEqual(code, 0, out + err)
        code, out, err = self.run_to(cfg, 0.75)  # over the line, and the line has fired
        self.assertEqual(code, 0, out + err)
        self.assertIsNone(round_pause.record(self.round()))
        self.assertNotIn("reached the", out)
        cfg = self.config("pause_at_usd = 1.0")
        code, out, err = self.run_to(cfg, 1.0)
        self.assertEqual(code, 0, out + err)
        r = self.round()
        self.assertEqual(round_pause.record(r)["trigger"]["total_usd"], 1.0)
        self.assertEqual(r["budget_pause"]["threshold_usd"], 1.0)

    def test_a_run_of_unknown_cost_adds_nothing_and_is_said(self):
        cfg = self.config("pause_at_usd = 0.2")
        self.behave(silent=True)
        code, out, err = self.go(cfg, "--write")
        self.assertEqual(code, 1, out + err)  # no result: a failed run, as before
        self.assertIsNone(round_pause.record(self.round()))
        code, out, err = self.run_round("--config", cfg, "budget", self.file)
        self.assertEqual(code, 0, out + err)
        self.assertIn("1 headless run(s) of unknown cost", out)
        self.assertIsNone(round_pause.record(self.round()))

    def test_pai_round_budget_pauses_too_but_not_with_no_write(self):
        cfg = self.config("pause_at_usd = 0.3")
        self.run_to(cfg, 0.25, resume=False)
        code, out, err = self.run_round("--config", cfg, "budget", self.file, "--add", "alpha", "0.1",
                                        "--note", "rc", "--no-write")
        self.assertEqual(code, 0, out + err)
        self.assertIsNone(round_pause.record(self.round()))
        code, out, err = self.run_round("--config", cfg, "budget", self.file)
        self.assertEqual(code, 0, out + err)
        self.assertIn("reached the 0.3 USD line", out)
        self.assertEqual(round_pause.record(self.round())["trigger"]["total_usd"], 0.35)

    def test_json_output_stays_json_when_the_line_fires(self):
        cfg = self.config("pause_at_usd = 0.2")
        self.run_to(cfg, 0.25, resume=False)  # pauses here already, in launch
        self.run_round("resume", self.file, "--write")
        cfg = self.config("pause_at_usd = 0.3")
        self.run_round("--config", cfg, "budget", self.file, "--add", "alpha", "0.1", "--note", "rc")
        self.run_round("resume", self.file, "--write")
        code, out, err = self.run_round("--config", cfg, "budget", self.file, "--json")
        self.assertEqual(code, 0, err)
        self.assertEqual(json.loads(out)["total_usd"], 0.35)

    def test_a_bad_line_is_said_and_ignored(self):
        for bad in ('"5"', "0", "-1", "true", "nan", "inf", "0.005", "5000000"):  # the last two: outside what `pai doctor` accepts
            cfg = self.config("pause_at_usd = %s" % bad)
            code, out, err = self.run_to(cfg, 5.0, resume=False)
            self.assertEqual(code, 0, out + err)
            self.assertIn("pause_at_usd", out)
            self.assertIsNone(round_pause.record(self.round()))
            self.behave(cost=5.0)

    def test_the_line_pai_doctor_accepts_is_the_line_the_round_uses(self):
        sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
        from pai import config  # noqa: E402
        import round_collect  # noqa: E402
        for v in ("0.005", "0.01", "20", "1000000", "5000000", "0", "-1"):
            with self.subTest(pause_at_usd=v):
                doctor_ok = not config.check_round("[budget]\npause_at_usd = %s\n" % v)
                runtime_ok = round_collect.pause_line({"budget": {"pause_at_usd": float(v)}})[0] is not None
                self.assertEqual(doctor_ok, runtime_ok)

    def test_doctor_and_the_round_agree_on_raw_toml_values_that_are_not_plain_numbers(self):
        # the TOML text goes through the round's own loader (round.load_config), not float(): a string, a bool,
        # nan and inf reach pause_line as TOML gives them, and both sides must say the same thing about each
        sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
        from pai import config  # noqa: E402
        import round_collect  # noqa: E402
        cases = (('"5"', False), ("true", False), ("false", False), ("nan", False), ("inf", False), ("+inf", False),
                 ("-inf", False), ("-nan", False), ('"nan"', False), ("[5]", False), ("1000000.01", False),
                 ("0.0099", False), ("5", True), ("5.0", True), ("1e6", True), ("0.01", True), ("1_000", True))
        for raw, accepted in cases:
            with self.subTest(pause_at_usd=raw):
                text = "[budget]\npause_at_usd = %s\n" % raw
                doctor_ok = not config.check_round(text)
                cfg, _ = rnd.load_config(self.config("pause_at_usd = %s" % raw))
                line, problem = round_collect.pause_line(cfg)
                self.assertEqual(doctor_ok, accepted)
                self.assertEqual(line is not None, accepted)
                self.assertEqual(problem is None, accepted)  # a rejected value is said, not silently dropped

    def test_resume_says_when_the_total_is_already_over_a_line_that_never_fired(self):
        cfg = self.config("pause_at_usd = 0.3")
        self.run_to(cfg, 0.25, resume=False)
        self.assertEqual(self.run_round("pause", self.file, "--write")[0], 0)  # the owner pauses first
        self.run_round("--config", cfg, "budget", self.file, "--add", "alpha", "0.1", "--note", "rc")  # 0.35, over
        self.assertNotIn("budget_pause", self.round())
        for extra in ((), ("--write",)):
            code, out, err = self.run_round("--config", cfg, "resume", self.file, *extra)
            self.assertEqual(code, 0, out + err)
            self.assertIn("0.3500 USD is already over the 0.3 USD line", out)
            self.assertIn("pauses the round again", out)
        self.assertIsNone(round_pause.record(self.round()))
        # no line, or a line above the total: nothing to say
        for line in ("", "pause_at_usd = 0.4"):
            self.run_round("pause", self.file, "--write")
            code, out, err = self.run_round("--config", self.config(line), "resume", self.file, "--write")
            self.assertEqual(code, 0, out + err)
            self.assertNotIn("already over", out)
        # a line that did fire (this pause is the budget's own): the preview does not warn
        cfg = self.config("pause_at_usd = 0.3")
        self.run_round("--config", cfg, "budget", self.file)
        self.assertEqual(round_pause.record(self.round())["reason"], "budget")
        code, out, err = self.run_round("--config", cfg, "resume", self.file)
        self.assertEqual(code, 0, out + err)
        self.assertNotIn("already over", out)

    def test_resume_warns_when_the_total_is_exactly_the_line(self):
        # pause_if_over fires at total >= line, so the note must too (a `>` here would stay silent and the next look would pause)
        cfg = self.config("pause_at_usd = 0.3")
        self.run_to(cfg, 0.25, resume=False)
        self.assertEqual(self.run_round("pause", self.file, "--write")[0], 0)
        self.run_round("--config", cfg, "budget", self.file, "--add", "alpha", "0.05", "--note", "rc")  # 0.30 = the line
        code, out, err = self.run_round("--config", cfg, "resume", self.file)
        self.assertEqual(code, 0, out + err)
        self.assertIn("already over the 0.3 USD line", out)

    def test_a_round_that_is_already_paused_is_left_alone(self):
        cfg = self.config("pause_at_usd = 0.1")
        self.assertEqual(self.run_round("pause", self.file, "--write")[0], 0)
        before = self.round()["pause"]
        # a run cannot be launched into a paused round: record the spending by hand and look at the budget
        self.run_round("--config", cfg, "budget", self.file, "--add", "alpha", "0.5", "--note", "x")
        r = self.round()
        self.assertEqual(r["pause"], before)
        self.assertNotIn("budget_pause", r)


    def test_json_budget_with_no_write_does_not_pause(self):
        cfg = self.config("pause_at_usd = 0.3")
        self.run_to(cfg, 0.25, resume=False)
        self.run_round("--config", cfg, "budget", self.file, "--add", "alpha", "0.1", "--note", "rc", "--no-write")
        code, out, err = self.run_round("--config", cfg, "budget", self.file, "--json", "--no-write")
        self.assertEqual(code, 0, err)
        self.assertEqual(json.loads(out)["total_usd"], 0.35)
        self.assertIsNone(round_pause.record(self.round()))

    def test_the_line_is_recorded_not_the_total(self):
        cfg = self.config("pause_at_usd = 0.3")
        self.run_to(cfg, 0.25, resume=False)
        self.run_round("--config", cfg, "budget", self.file, "--add", "alpha", "0.1", "--note", "rc")
        r = self.round()
        self.assertEqual(r["budget_pause"]["threshold_usd"], 0.3)  # the line, so that this line is not fired twice
        self.assertEqual(r["budget_pause"]["total_usd"], 0.35)

    def test_a_pause_that_cannot_be_recorded_fails_the_launch_and_the_next_look_retries(self):
        cfg = self.config("pause_at_usd = 0.2")
        with mock.patch.object(round_pause, "pause", side_effect=rnd.RoundError("REFUSED: no lock")):
            code, out, err = self.run_to(cfg, 0.25, resume=False)
        self.assertEqual(code, 1, out + err)
        self.assertIn("NOT PAUSED", out)
        self.assertIsNone(round_pause.record(self.round()))
        code, out, err = self.run_round("--config", cfg, "budget", self.file)
        self.assertEqual(code, 0, out + err)
        self.assertEqual(round_pause.record(self.round())["reason"], "budget")

    def test_pai_round_budget_exits_1_when_the_pause_was_due_and_not_recorded(self):
        # a script that runs `pai round budget` must be able to see that the brake did not take hold
        self.run_to(self.config("pause_at_usd = 0.2"), 0.25, resume=False)  # pauses in launch
        self.assertEqual(self.run_round("resume", self.file, "--write")[0], 0)
        for extra, line in (((), 0.3), (("--json",), 0.4)):  # a higher line each time: one line fires once
            with self.subTest(extra=extra):
                cfg = self.config("pause_at_usd = %s" % line)
                self.run_round("--config", cfg, "budget", self.file, "--no-write", "--add", "alpha", "0.1", "--note", "rc")
                with mock.patch.object(round_pause, "pause", side_effect=rnd.RoundError("REFUSED: no lock")):
                    code, out, err = self.run_round("--config", cfg, "budget", self.file, *extra)
                self.assertEqual(code, 1, out + err)
                self.assertIn("NOT PAUSED", out + err)
                if extra:
                    self.assertIn("total_usd", json.loads(out))  # stdout is still the JSON
                self.assertIsNone(round_pause.record(self.round()))
                self.assertEqual(self.run_round("--config", cfg, "budget", self.file)[0], 0)  # the next look pauses
                self.assertEqual(round_pause.record(self.round())["reason"], "budget")
                self.assertEqual(self.run_round("resume", self.file, "--write")[0], 0)

    def test_a_round_that_is_not_open_is_not_paused(self):
        cfg = self.config("pause_at_usd = 0.2")
        self.run_to(cfg, 0.1, resume=False)
        d = self.round()
        d["status"] = "closed"
        rnd.write_atomic(self.file, rnd.dump_round(d))
        code, out, err = self.run_round("--config", cfg, "budget", self.file, "--add", "alpha", "0.5", "--note", "x")
        self.assertEqual(code, 0, out + err)
        self.assertNotIn("NOT PAUSED", out)
        self.assertIsNone(round_pause.record(self.round()))


if __name__ == "__main__":
    unittest.main()
