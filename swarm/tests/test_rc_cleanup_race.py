"""`rc cleanup --stop-running` while tmux is between two states: the worker's process has exited,
but its pane is not marked dead yet and reads as pid 0 (seen once in a loaded full run of
test_transfer: "NOT STOPPED: still the pane runs pid 0 ... after SIGTERM").

That moment cannot be timed, so a pass-through `tmux` (PAI_SWARM_TMUX) reproduces it: it runs
every command on the real tmux and rewrites what `list-panes` answers."""
import json
import os
import shutil
import signal
import sys
import time
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import helpers  # noqa: E402

sys.path.insert(0, helpers.SWARM)
import rc  # noqa: E402

DEAD, STATUS, PID = (rc.Tmux.FIELDS.index(f) for f in ("pane_dead", "pane_dead_status", "pane_pid"))

WRAPPER = """#!%(python)s
import json, os, subprocess, sys
p = subprocess.run([%(tmux)r] + sys.argv[1:], capture_output=True, text=True)
out = p.stdout
try:
    with open(%(plan)r) as f:
        plan = json.load(f)
except (OSError, ValueError):
    plan = None
if plan and "list-panes" in sys.argv:
    rows = [l.split("\\t") for l in out.splitlines()]
    hit = False
    for r in rows:
        if plan["when"] == "alive" and r[%(dead)d] != "1":
            r[%(pid)d] = "0"
            hit = True
        elif plan["when"] == "dead" and r[%(dead)d] == "1" and plan["times"] > 0:
            r[%(dead)d], r[%(status)d], r[%(pid)d] = "0", "", "0"
            hit = True
    if hit:
        plan["times"] -= 1
        plan["shown"] = plan.get("shown", 0) + 1
        with open(%(plan)r, "w") as f:
            json.dump(plan, f)
    out = "".join("\\t".join(r) + "\\n" for r in rows)
sys.stdout.write(out)
sys.stderr.write(p.stderr)
sys.exit(p.returncode)
"""


@helpers.needs_tmux
class PaneReadsPidZero(helpers.Fixture):
    def setUp(self):
        super().setUp()
        self.plan = os.path.join(self.tmp, "pid-zero.json")
        wrapper = os.path.join(self.tmp, "tmux-pid-zero")
        with open(wrapper, "w") as f:
            f.write(WRAPPER % {"python": sys.executable, "tmux": shutil.which("tmux"), "plan": self.plan,
                               "dead": DEAD, "status": STATUS, "pid": PID})
        os.chmod(wrapper, 0o755)
        self.m = self.manifest(lanes=("one",))
        self.assert_ok(self.rc("up", self.m, "--no-input", "--settle", "0.5"))
        self.pid = self.starts(1)[0]["pid"]
        self.env["PAI_SWARM_TMUX"] = wrapper

    def reads_zero(self, when, times=1000):
        with open(self.plan, "w") as f:
            json.dump({"when": when, "times": times}, f)

    def shown(self):
        with open(self.plan) as f:
            return json.load(f).get("shown", 0)

    def alive(self):
        try:
            with open("/proc/%d/stat" % self.pid) as f:
                return f.read().rsplit(")", 1)[1].split()[0] != "Z"
        except OSError:
            return False

    def wait_exited(self):
        end = time.time() + 10
        while time.time() < end:
            if any(w[0] == "1" for w in self.windows("t-run1").values()):
                return
            time.sleep(0.05)
        self.fail("the worker's pane never became dead")

    def test_pid_zero_right_after_sigterm_is_waited_out_and_the_lane_is_closed(self):
        self.reads_zero("dead", times=3)
        out = self.assert_ok(self.rc("cleanup", self.m, "--apply", "--stop-running"))
        self.assertEqual(self.shown(), 3, "the in-between state was really shown to cleanup")
        self.assertNotIn("NOT STOPPED", out)
        self.assertIn("stopped: the worker exited", out)
        self.assertIn("closed window", out)
        self.assertIn("lock released", out)
        self.assertNotIn("one", self.windows("t-run1"))

    def test_pid_zero_of_an_exited_worker_is_exiting_not_mismatched(self):
        os.kill(self.pid, signal.SIGTERM)
        self.wait_exited()
        self.reads_zero("dead")
        out = self.assert_ok(self.rc("cleanup", self.m, "--apply"))
        self.assertIn("keep: the worker is exiting right now", out)
        self.assertNotIn("REFUSED", out)
        self.assertNotIn("closed window", out, "a pane tmux has not marked dead is not closed")
        self.assertIn("one", self.windows("t-run1"))

    def test_pid_zero_while_the_recorded_worker_still_runs_is_still_refused(self):
        self.reads_zero("alive")
        p = self.rc("cleanup", self.m, "--apply", "--stop-running")
        self.assert_refused(p, "the pane runs pid 0, not the recorded worker pid %d" % self.pid,
                            "REFUSED: nothing is closed, stopped or released")
        self.assertTrue(self.alive(), "the worker was not signalled")
        self.assertIn("one", self.windows("t-run1"))


if __name__ == "__main__":
    unittest.main()
