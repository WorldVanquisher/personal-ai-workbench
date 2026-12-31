"""PAIR19-20261213 preflight: `pai round launch ... --headless` asks `claude auth status` before it starts anything (preview and
--write alike, once for a batch). A claude that says it is not signed in refuses the launch (exit 1, `claude auth login`);
a check that cannot be made (no such subcommand, a timeout, an output nobody knows) only warns; a credential in the
environment is looked at by name only; a lane whose last run ended on an expired sign-in is mentioned in the preview.
The claude here is the stand-in of test_round_headless: no model, no network, never the real claude."""
import json
import os
import re
import signal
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
import round_headless  # noqa: E402

EMAIL = "someone@example.invalid"  # what the stand-in's `auth status` prints; it must never reach the output
SECRET = "sk-ant-NOT-A-REAL-VALUE-12345"
NOT_IN = json.dumps({"loggedIn": False, "authMethod": "none", "email": EMAIL})
CRED_VARS = ("CLAUDE_CODE_OAUTH_TOKEN", "ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "CLAUDE_CODE_USE_BEDROCK",
             "CLAUDE_CODE_USE_VERTEX", "CLAUDE_CODE_USE_FOUNDRY")


@needs_git
@unittest.skipIf(os.name == "nt", "headless runs use POSIX process groups and file locks")
class Signin(L2Fixture):
    def setUp(self):
        super().setUp()
        path = os.path.join(self.tmp, "LANES.toml")
        with open(path, "w") as f:
            f.write((LANES % "R9-TEST").replace('agent = "codex"', 'agent = "claude"'))  # two claude lanes
        self.assertEqual(self.new("--lanes", path)[0], 0)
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
        for v in CRED_VARS:
            os.environ.pop(v, None)  # restored by the patch.dict above
        self.pids = []
        self.addCleanup(self.end_background)

    def end_background(self):
        for pid in self.pids:
            try:
                os.kill(pid, signal.SIGTERM)
            except OSError:
                pass
        deadline = time.time() + 60
        for pid in self.pids:
            while time.time() < deadline and os.path.exists("/proc/%d" % pid):
                try:
                    os.waitpid(pid, os.WNOHANG)
                except ChildProcessError:
                    pass
                time.sleep(0.05)

    def behave(self, **b):
        with open(os.path.join(self.fake, "behavior.json"), "w") as f:
            json.dump(b, f)

    def log_of(self, name):
        p = os.path.join(self.fake, name)
        return [json.loads(x) for x in read_text(p).splitlines()] if os.path.exists(p) else []

    def go(self, *extra, lane="alpha"):
        return self.run_round("launch", lane, "--round-file", self.file, "--headless", "--max-budget-usd", "1", *extra)

    def batch(self, *lanes):
        code, out, err = self.run_round("launch", *lanes, "--round-file", self.file, "--headless", "--max-budget-usd", "1",
                                        "--detach", "--write")
        for m in re.finditer(r"detached pid (\d+)", out):
            self.pids.append(int(m.group(1)))
        return code, out, err

    # ---- P1 ---------------------------------------------------------------------------------------------------------------
    def test_not_signed_in_refuses_the_preview_and_the_launch(self):
        self.behave(auth={"out": NOT_IN, "exit": 1})
        for extra in ((), ("--write",)):
            code, out, err = self.go(*extra)
            self.assertEqual(code, 1, (extra, out, err))
            self.assertIn("REFUSED", out)
            self.assertIn("claude auth login", out)
            self.assertNotIn(EMAIL, out + err)
        self.assertEqual(self.log_of("calls.jsonl"), [], "claude must not have been started")
        self.assertEqual(len(self.log_of("auth.jsonl")), 2)
        self.assertEqual([x["argv"] for x in self.log_of("auth.jsonl")], [["auth", "status"]] * 2)

    def test_not_signed_in_is_explicit_even_when_the_exit_code_is_0(self):
        self.behave(auth={"out": NOT_IN, "exit": 0})
        self.assertEqual(self.go()[0], 1)

    def test_signed_in_goes_on_and_prints_nothing_of_the_answer(self):
        code, out, err = self.go("--write")
        self.assertEqual(code, 0, out + err)
        self.assertRegex(out, r"sign-in .*signed in")
        self.assertNotIn(EMAIL, out + err)
        self.assertNotIn("claude.ai", out)
        self.assertEqual(len(self.log_of("calls.jsonl")), 1)
        self.assertEqual(len(self.log_of("auth.jsonl")), 1)

    def test_a_check_that_cannot_be_made_only_warns(self):
        for auth in ({"out": "error: unknown command 'auth'", "exit": 1},  # an old claude without the subcommand
                     {"out": "Not logged in? who knows", "exit": 0},  # an output nobody knows
                     {"out": "", "exit": 3},
                     {"out": "[1, 2]", "exit": 0},
                     {"out": json.dumps({"somethingElse": True}), "exit": 0}):  # no loggedIn at all
            with self.subTest(auth=auth):
                self.behave(auth=auth)
                code, out, err = self.go()
                self.assertEqual(code, 0, out + err)
                self.assertRegex(out, r"sign-in .*could not be checked")
                self.assertNotIn("Not logged in? who knows", out)  # the output is not printed

    def test_a_slow_check_times_out_and_only_warns(self):
        self.behave(auth={"sleep": 5})
        with mock.patch.object(round_headless, "SIGNIN_TIMEOUT", 0.3):
            t = time.time()
            code, out, err = self.go("--write")
        self.assertEqual(code, 0, out + err)
        self.assertLess(time.time() - t, 4.5)
        self.assertRegex(out, r"sign-in .*could not be checked.*(timed out|timeout)")
        self.assertEqual(len(self.log_of("calls.jsonl")), 1)

    def test_signed_in_with_a_failing_exit_code_is_not_taken_for_signed_in(self):
        self.behave(auth={"out": json.dumps({"loggedIn": True}), "exit": 1})
        code, out, err = self.go()
        self.assertEqual(code, 0, out + err)
        self.assertRegex(out, r"sign-in .*could not be checked")

    def test_a_timeout_is_not_held_up_by_a_grandchild_that_keeps_the_pipe(self):
        prog = os.path.join(self.fake, "claude-daemon")
        with open(prog, "w") as f:  # leaves the process group (setsid) and holds stdout for 4 s
            f.write("#!%s\nimport os, time\nif os.fork() == 0:\n    os.setsid()\n    time.sleep(4)\n    os._exit(0)\ntime.sleep(30)\n"
                    % sys.executable)
        os.chmod(prog, 0o755)
        with mock.patch.dict(os.environ, {"PAI_ROUND_CLAUDE": prog}), mock.patch.object(round_headless, "SIGNIN_TIMEOUT", 0.3):
            t = time.time()
            state, why = round_headless.signin_state(os.environ)
            took = time.time() - t
        self.assertEqual(state, "unknown")
        self.assertRegex(why, "timed out")
        self.assertLess(took, 3.0, "the check must give up after its timeout, not when the last holder of the pipe is gone")
        time.sleep(4)  # the grandchild ends by itself

    def test_a_missing_claude_only_warns_here_and_the_old_refusal_stays_elsewhere(self):
        with mock.patch.dict(os.environ, {"PAI_ROUND_CLAUDE": os.path.join(self.tmp, "nonexistent", "claude")}):
            state, why = round_headless.signin_state(os.environ)
        self.assertEqual(state, "unknown")
        self.assertNotIn(self.tmp, why)

    # ---- PAIR47 P46CA-002: Claude Code 2.1.295+ (the guard hooks' onFailure block) ----------------------------------------
    def test_an_old_or_unknown_claude_refuses_the_launch_and_starts_nothing(self):
        for version, said in (("2.1.294 (Claude Code)", "Claude Code 2.1.294 is too old"), ("nonsense", "could not tell")):
            for extra in ((), ("--write",)):
                with self.subTest(version=version, extra=extra), mock.patch.dict(os.environ, {"FAKE_CLAUDE_VERSION": version}):
                    code, out, err = self.go(*extra)
                    self.assertEqual(code, 1, out + err)
                    self.assertIn("REFUSED: " + said, out)
                    self.assertIn("2.1.295 or newer", out)
                    self.assertEqual(self.log_of("calls.jsonl"), [])
        with mock.patch.dict(os.environ, {"FAKE_CLAUDE_VERSION": "2.1.295 (Claude Code)"}):
            code, out, err = self.go()
        self.assertEqual(code, 0, out + err)
        self.assertIn("claude   Claude Code 2.1.295 or newer", out)

    # ---- P2 ---------------------------------------------------------------------------------------------------------------
    def test_a_credential_in_the_environment_is_not_refused_and_its_value_is_not_read_out(self):
        self.behave(auth={"out": NOT_IN, "exit": 1})
        for var in CRED_VARS:
            with self.subTest(var=var), mock.patch.dict(os.environ, {var: SECRET}):
                code, out, err = self.go()
                self.assertEqual(code, 0, out + err)
                self.assertIn(var, out)
                self.assertNotIn(SECRET, out + err)
        self.assertEqual(self.log_of("auth.jsonl"), [], "claude auth status says nothing about a token in the environment")

    def test_an_empty_variable_counts_as_not_set(self):
        self.behave(auth={"out": NOT_IN, "exit": 1})
        with mock.patch.dict(os.environ, {"ANTHROPIC_API_KEY": "", "CLAUDE_CODE_OAUTH_TOKEN": "  "}):
            self.assertEqual(self.go()[0], 1)

    def test_credential_variables_are_found_by_name_only(self):
        state, why = round_headless.signin_state({"ANTHROPIC_API_KEY": SECRET, "PATH": os.environ.get("PATH", "")})
        self.assertEqual(state, "env")
        self.assertIn("ANTHROPIC_API_KEY", why)
        self.assertNotIn(SECRET, why)

    # ---- batch: once --------------------------------------------------------------------------------------------------------
    def test_a_batch_asks_once_and_a_refusal_starts_nothing(self):
        self.behave(auth={"out": NOT_IN, "exit": 1})
        code, out, err = self.batch("alpha", "beta")
        self.assertEqual(code, 1, out + err)
        self.assertIn("claude auth login", out)
        self.assertIn("nothing was started", out)
        self.assertEqual(len(self.log_of("auth.jsonl")), 1)
        self.assertEqual(self.log_of("calls.jsonl"), [])
        self.assertNotIn(EMAIL, out + err)

    def test_a_batch_that_is_signed_in_asks_once_for_all_lanes(self):
        self.behave(cost=0.1)
        code, out, err = self.batch("alpha", "beta")
        self.assertEqual(code, 0, out + err)
        self.assertEqual(len(self.log_of("auth.jsonl")), 1, "one check, not one per lane or per background run")
        deadline = time.time() + 60
        while time.time() < deadline and len(self.log_of("calls.jsonl")) < 2:
            time.sleep(0.1)
        self.assertEqual(len(self.log_of("calls.jsonl")), 2)
        self.assertEqual(len(self.log_of("auth.jsonl")), 1)

    def test_a_single_detach_refuses_through_its_own_check(self):
        self.behave(auth={"out": NOT_IN, "exit": 1})
        code, out, err = self.run_round("launch", "alpha", "--round-file", self.file, "--headless", "--max-budget-usd", "1",
                                        "--detach", "--write")
        self.assertEqual(code, 1, out + err)
        self.assertIn("claude auth login", out)
        self.assertEqual(self.log_of("calls.jsonl"), [])

    # ---- P3 / P4 ----------------------------------------------------------------------------------------------------------
    def expired_run(self, lane="alpha"):
        self.behave(is_error=True, exit=1, result="Invalid API key · Please run /login", auth_failed=True)
        code, out, err = self.go("--write", lane=lane)
        self.assertEqual(code, 1, out + err)
        self.assertTrue(self.lane_of(lane)["events"][-1]["reason"]["login"])

    def lane_of(self, name):
        return rnd.lane(rnd.load_round(self.file), name)

    def test_the_preview_says_when_the_last_run_ended_on_the_sign_in(self):
        self.expired_run()
        self.behave(auth={"out": json.dumps({"loggedIn": True})})  # P3: `auth status` may still say yes
        code, out, err = self.go()
        self.assertEqual(code, 0, out + err)  # only a note
        self.assertRegex(out, r"sign-in .*last run.*not signed in")
        self.assertIn("claude auth login", out)

    def test_the_note_is_for_the_whole_round_and_goes_with_a_later_success(self):
        self.expired_run("alpha")
        code, out, err = self.go(lane="beta")
        self.assertEqual(code, 0, out + err)
        self.assertRegex(out, r"sign-in .*last run")
        self.behave()
        self.assertEqual(self.go("--write", lane="beta")[0], 0)
        code, out, err = self.go(lane="alpha")
        self.assertEqual(code, 0, out + err)
        self.assertNotRegex(out, r"last run")

    def test_no_note_without_a_login_failure(self):
        self.behave(is_error=True, exit=1, result="boom")
        self.assertEqual(self.go("--write")[0], 1)
        code, out, err = self.go()
        self.assertEqual(code, 0, out + err)
        self.assertNotRegex(out, r"last run")

    def test_the_prior_failure_is_judged_from_the_events_alone(self):
        ev = lambda at, **k: dict(kind="headless", at=at, exit=k.pop("exit", 1), **k)  # noqa: E731
        login = {"text": "x", "login": True}
        r = {"lanes": [{"name": "a", "events": [ev("2026-12-13T01:00:00", reason=login)]},
                       {"name": "b", "events": [ev("2026-12-13T02:00:00", exit=0, failed=False)]}]}
        self.assertIsNone(round_headless.prior_login_failure(r))
        r["lanes"][1]["events"][0]["at"] = "2026-12-13T00:30:00"
        self.assertEqual(round_headless.prior_login_failure(r), "a")
        r["lanes"][1]["events"][0].update(exit=0, failed=True)  # a run that exited 0 but is marked failed is no success
        r["lanes"][1]["events"][0]["at"] = "2026-12-13T03:00:00"
        self.assertEqual(round_headless.prior_login_failure(r), "a")
        self.assertIsNone(round_headless.prior_login_failure({"lanes": [{"name": "a"}, {"name": "b", "events": None}]}))


if __name__ == "__main__":
    unittest.main()
