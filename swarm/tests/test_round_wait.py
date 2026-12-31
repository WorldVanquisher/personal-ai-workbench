"""PAIR3-20261208 hlwait (O7b): `pai round wait` waits for headless runs and reads only. Runs are made by the same stand-in
claude as test_round_headless (no model, no network); background runs are started with --detach and every test ends
what it started (by pid, never by name)."""
import json
import os
import re
import signal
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
import round_headless  # noqa: E402
import round_wait  # noqa: E402

# The stand-in of test_round_headless, plus {"hold": NAME}: after its sleep it keeps going until the file
# $FAKE_HEADLESS/NAME exists (at most 300 s), so a test can make a run outlast a slow `pai round wait` however loaded the
# machine is, instead of hoping a fixed sleep is long enough.
_SLEEP = 'time.sleep(b.get("sleep", 0))\n'
_HOLD = ('_until = time.time() + 300\n'
         'while b.get("hold") and not os.path.exists(os.path.join(d, b["hold"])) and time.time() < _until:\n'
         '    time.sleep(0.02)\n')
assert HEADLESS_FAKE.count(_SLEEP) == 1, "test_round_headless.FAKE changed: put the hold back after its sleep"
FAKE = HEADLESS_FAKE.replace(_SLEEP, _SLEEP + _HOLD)


@needs_git
@unittest.skipIf(os.name == "nt", "headless runs use POSIX process groups and file locks")
class Wait(L2Fixture):
    def lanes_file(self, round_id="R9-TEST", where=None):
        path = where or os.path.join(self.tmp, "LANES.toml")
        with open(path, "w") as f:
            f.write((LANES % round_id).replace('agent = "codex"', 'agent = "claude"'))  # two claude lanes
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
        self.pids = []
        self.addCleanup(self.end_background)

    # ---- helpers ---------------------------------------------------------------------------------------------------------
    def lane(self, name="alpha"):
        return rnd.lane(rnd.load_round(self.file), name)

    def behave(self, **b):
        with open(os.path.join(self.fake, "behavior.json"), "w") as f:
            json.dump(b, f)

    def calls(self):
        p = os.path.join(self.fake, "calls.jsonl")
        return len(read_text(p).splitlines()) if os.path.exists(p) else 0

    def go(self, lane, *extra):
        return self.run_round("launch", lane, "--round-file", self.file, "--headless", "--max-budget-usd", "1", "--write", *extra)

    def wait(self, *extra):
        return self.run_round("wait", "--round-file", self.file, *extra)

    def detach(self, lane, **behavior):
        """Start a background run (behaviour of the stand-in as given) and return once the stand-in has been called and
        has read its behaviour (it writes pids.json after that), so the next detach cannot hand it another one."""
        before = self.calls()
        read = os.path.join(self.fake, "pids.json")
        if os.path.exists(read):
            os.remove(read)
        self.behave(**behavior)
        code, out, err = self.go(lane, "--detach")
        self.assertEqual(code, 0, out + err)
        pid = int(re.search(r"detached pid (\d+)", out).group(1))
        self.pids.append(pid)
        deadline = time.time() + 60  # an upper bound only: the loop ends as soon as the stand-in has read its behaviour
        while time.time() < deadline and (self.calls() == before or not os.path.exists(read)):
            time.sleep(0.02)
        self.assertGreater(self.calls(), before, "claude did not start")
        self.assertTrue(os.path.exists(read), "claude did not read its behaviour")
        return pid

    def release(self, hold):
        """End the hold of every stand-in started with hold=`hold`."""
        open(os.path.join(self.fake, hold), "w").close()

    def release_once_wait_has_chosen(self, hold, after=0.0):
        """Release `hold` only once `pai round wait` has settled which lanes it waits for (it asks for their live output
        right after that), `after` seconds later. Until then the held runs are going, whatever the load."""
        real, fired = round_wait.live_output, []

        def spy(ln):
            out = real(ln)
            if not fired:
                fired.append(1)
                t = threading.Timer(after, self.release, (hold,))
                t.start()
                self.addCleanup(t.join)
            return out
        patcher = mock.patch.object(round_wait, "live_output", spy)
        patcher.start()
        self.addCleanup(patcher.stop)
        return fired  # [1] once the release point was reached: a test checks it, so a main() that no longer asks for
        # live output fails here instead of passing silently once the 300 s cap of the hold has run out

    def end_background(self):
        """Every background run this test started ends before the test does: TERM to the launcher's pid, then wait for it."""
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

    def end_lines(self, out):
        return [x for x in out.splitlines() if x.startswith(("  ended ", "  cost ", "  reaped "))]

    # ---- tests -----------------------------------------------------------------------------------------------------------
    def test_with_nothing_going_it_returns_at_once(self):
        code, out, err = self.wait()
        self.assertEqual((code, err), (0, ""), out)
        self.assertIn("no headless run is going", out)

    def test_an_ended_run_is_reported_at_once_like_the_end_of_a_foreground_launch(self):
        code, launch_out, err = self.go("alpha")
        self.assertEqual(code, 0, launch_out + err)
        started = time.time()
        code, out, err = self.wait("alpha")
        self.assertEqual((code, err), (0, ""), out)
        self.assertLess(time.time() - started, 30)
        self.assertEqual(self.end_lines(out), self.end_lines(launch_out))
        self.assertEqual(len(self.end_lines(out)), 3)
        self.assertIn("0.2500 USD", out)
        self.assertIn("DONE not there", out)
        with open(os.path.join(self.lane()["handoff_dir"], "DONE"), "w") as f:
            f.write("x\n")
        self.assertIn("DONE present", self.wait("alpha")[1])

    def test_a_failed_run_and_a_run_of_unknown_cost_are_exit_1(self):
        self.behave(exit=3)
        self.assertEqual(self.go("alpha")[0], 1)
        code, out, err = self.wait("alpha")
        self.assertEqual(code, 1, out + err)
        self.assertIn("exit 3", out)
        self.assertIn("NOT OK", out)
        self.behave(silent=True)
        self.assertEqual(self.go("beta")[0], 1)
        code, out, err = self.wait("beta")
        self.assertEqual(code, 1, out + err)
        self.assertIn("UNKNOWN", out)

    def test_a_run_that_timed_out_is_reported_with_its_partial_line_and_is_exit_1(self):
        """PAIR6-20261208 roundminor (hlwait review #4): the `partial` line of the end summary, as a foreground launch prints it."""
        self.behave(sleep=30)
        code, launch_out, err = self.go("alpha", "--timeout", "1", "--grace", "1")
        self.assertEqual(code, 1, launch_out + err)
        partial = self.lane()["events"][-1]["partial"]
        self.assertTrue(os.path.isfile(partial))
        code, out, err = self.wait("alpha")
        self.assertEqual((code, err), (1, ""), out)
        self.assertIn("  partial  %s " % partial, out)
        self.assertIn("timeout after 1s", out)
        ends = lambda t: [x for x in t.splitlines() if x.startswith(("  ended ", "  cost ", "  reaped ", "  partial  "))]  # noqa: E731
        self.assertEqual(ends(out), ends(launch_out))
        self.assertEqual(len([x for x in ends(out) if x.startswith("  partial  ")]), 1)
        self.assertIn("NOT OK", out)

    def test_a_run_killed_without_a_record_is_not_reported_as_the_earlier_run_that_did_have_one(self):
        self.assertEqual(self.go("alpha")[0], 0)  # an earlier run, recorded: 0.25 USD, exit 0
        pid = self.detach("alpha", sleep=4)
        os.kill(pid, signal.SIGKILL)  # the launcher dies without writing the record (claude is left to end by itself)
        deadline = time.time() + 20
        while time.time() < deadline and round_headless.running(self.lane()):
            time.sleep(0.05)
        code, out, err = self.wait("alpha")
        self.assertEqual(code, 1, out + err)
        self.assertIn("no run is recorded", out)
        self.assertNotIn("0.2500 USD", out)

    def test_a_lane_whose_run_left_no_record_is_exit_1(self):
        code, out, err = self.wait("alpha")
        self.assertEqual(code, 1, out + err)
        self.assertIn("no run is recorded", out)

    def test_it_waits_for_a_running_run_and_then_reports_it(self):
        self.detach("alpha", hold="go")
        self.assertTrue(round_headless.running(self.lane()))
        fired = self.release_once_wait_has_chosen("go", after=1.0)  # the run goes on for 1 s after the wait has begun
        started = time.time()
        code, out, err = self.wait("alpha")
        self.assertEqual(fired, [1], "pai round wait never asked for live output: the hold was not released")
        self.assertEqual((code, err), (0, ""), out)
        self.assertGreater(time.time() - started, 0.5)  # it did wait
        self.assertFalse(round_headless.running(self.lane()))
        self.assertIn("0.2500 USD", out)
        self.assertEqual(self.lane()["headless"]["runs"], 1)

    def test_no_name_waits_for_every_lane_that_is_going_and_several_names_for_those(self):
        self.detach("alpha", hold="go")
        self.detach("beta", hold="go", cost=0.5)
        fired = self.release_once_wait_has_chosen("go")  # both are going when the wait picks the lanes, however slow
        code, out, err = self.wait()
        self.assertEqual(fired, [1], "pai round wait never asked for live output: the hold was not released")
        self.assertEqual((code, err), (0, ""), out)
        self.assertIn("lane alpha", out)
        self.assertIn("lane beta", out)
        self.assertIn("0.2500 USD", out)
        self.assertIn("0.5000 USD", out)
        self.assertFalse(round_headless.running(self.lane("alpha")) or round_headless.running(self.lane("beta")))
        self.detach("alpha", sleep=1)
        self.detach("beta", sleep=1)
        code, out, err = self.wait("alpha", "beta")
        self.assertEqual(code, 0, out + err)
        self.assertEqual(out.count("  ended    exit 0"), 2)

    def test_one_failure_among_several_is_exit_1_and_every_lane_is_still_reported(self):
        self.detach("alpha", sleep=2)
        self.detach("beta", sleep=2, exit=3)
        code, out, err = self.wait("alpha", "beta")
        self.assertEqual(code, 1, out + err)
        self.assertIn("lane alpha", out)
        self.assertIn("lane beta", out)
        self.assertIn("exit 3", out)

    def test_the_wait_running_out_is_exit_2_and_leaves_the_run_going(self):
        self.detach("alpha", hold="never")  # going until the test ends it
        started = time.time()
        code, out, err = self.wait("alpha", "--timeout", "1")
        self.assertEqual(code, 2, out + err)
        self.assertLess(time.time() - started, 60)
        self.assertIn("timeout; still going: alpha", out)
        self.assertTrue(round_headless.running(self.lane()))

    def test_a_wait_that_gets_a_round_file_argument_and_a_bad_lane_or_timeout(self):
        code, out, err = self.run_round("wait", self.file, "alpha")
        self.assertEqual(code, 1, out + err)  # no run recorded, but the file argument was understood
        code, out, err = self.wait("nosuch")
        self.assertEqual(code, 2, out + err)
        self.assertIn("nosuch", err)
        self.assertEqual(self.wait("alpha", "--timeout", "-1")[0], 2)

    def snapshot(self):
        files = [self.file, os.path.join(self.lane()["work_dir"], "headless.lock"),
                 os.path.join(self.lane()["work_dir"], "headless.beat.json"),
                 os.path.join(self.lane()["work_dir"], "usage.jsonl"), self.file + ".lock"]
        snap = {}
        for p in files:
            if os.path.exists(p):
                st = os.stat(p)
                snap[p] = (st.st_mtime_ns, st.st_size, read_text(p))
        for root, dirs, names in os.walk(os.path.dirname(self.lane()["work_dir"])):
            snap.setdefault("tree", []).extend(sorted(os.path.join(root, n) for n in names + dirs))
        snap["tree"] = sorted(snap.get("tree", []))
        return snap

    def test_wait_writes_nothing_while_a_run_goes_and_after_it_ended(self):
        pid = self.detach("alpha", hold="never")  # going until the test ends it
        before = self.snapshot()
        code, out, err = self.wait("alpha", "--timeout", "1")
        self.assertEqual(code, 2, out + err)
        self.assertEqual(self.snapshot(), before)  # still going: no file written, touched or created
        os.kill(pid, signal.SIGTERM)
        deadline = time.time() + 60
        while time.time() < deadline and round_headless.running(self.lane()):
            time.sleep(0.05)
        before = self.snapshot()
        self.assertIn(self.wait("alpha")[0], (0, 1))
        self.assertEqual(self.snapshot(), before)  # ended: the same

    def test_wait_does_not_create_the_lock_file_of_a_lane_that_never_ran(self):
        lock = os.path.join(self.lane("beta")["work_dir"], "headless.lock")
        self.assertFalse(os.path.exists(lock))
        self.wait()
        self.wait("beta")
        self.assertFalse(os.path.exists(lock))

    def test_a_run_that_did_not_fail_but_has_no_cost_is_still_not_ok(self):
        ln = dict(self.lane(), events=[{"kind": "headless", "failed": False, "exit": 0, "cost_usd": None, "output": "o",
                                        "reaped": {}}])
        lines, ok = round_wait.summary({}, ln)
        self.assertFalse(ok)
        self.assertIn("UNKNOWN", "\n".join(lines))
        ln["events"][0]["cost_usd"] = 0.1
        self.assertTrue(round_wait.summary({}, ln)[1])

    def test_going_follows_the_heartbeat_and_the_lock(self):
        ln = self.lane()
        self.assertFalse(round_wait.going(ln))
        self.detach("alpha", hold="never")  # going until the test ends it
        self.assertTrue(round_wait.going(ln))
        held = round_headless.lock(self.lane("beta"))  # a run that holds the lock and has no heartbeat yet
        try:
            self.assertTrue(round_wait.going(self.lane("beta")))
        finally:
            held.close()
        self.assertFalse(round_wait.going(self.lane("beta")))


if __name__ == "__main__":
    unittest.main()
