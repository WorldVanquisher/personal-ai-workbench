"""`rc cleanup --stop-running` while tmux is between two states: the worker's process has exited,
but its pane is not marked dead yet and reads as pid 0 (seen once in a loaded full run of
test_transfer: "NOT STOPPED: still the pane runs pid 0 ... after SIGTERM").

That moment cannot be timed, so a pass-through `tmux` (PAI_SWARM_TMUX) reproduces it: it runs
every command on the real tmux and rewrites what `list-panes` answers."""
import json
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import helpers  # noqa: E402

sys.path.insert(0, helpers.SWARM)
import rc  # noqa: E402
import wtlock  # noqa: E402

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
        self.m = self.manifest(lanes=("one",), command=["sh", "-c", 'sleep 1.5; exec "$@"', "sh", sys.executable, helpers.FAKE_RC,
                                                          "--remote-control", "--name", "{name}"])  # EXPERIMENT: a slow start
        self.up_and_verified()
        self.pid = self.starts(1)[0]["pid"]
        self.env["PAI_SWARM_TMUX"] = wrapper

    def up_and_verified(self, timeout=60):
        """`rc up` exits 1 while a lane is not healthy yet when its --settle window ends ("rc: unverified: Claude wrote no
        session record": the fake claude has not got that far, which happens on a loaded machine), so its exit status says
        nothing about the worker. Start it, then wait until `rc status` says every lane is up and verified."""
        up = self.rc("up", self.m, "--no-input", "--settle", "0.5")
        end, status = time.time() + timeout, None
        while time.time() < end:
            status = self.rc("status", self.m)
            if status.returncode == 0:
                return
            time.sleep(0.3)
        self.fail("the worker never came up and verified in %gs.\nrc up (exit %d):\n%s%s\nrc status (exit %d):\n%s%s" % (
            timeout, up.returncode, up.stdout, up.stderr, status.returncode, status.stdout, status.stderr))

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


@unittest.skipUnless(os.path.isdir("/proc"), "needs /proc")
class ExitingOrGone(unittest.TestCase):
    """On a real tmux the pid-less pane is mostly seen while the worker is still exiting or a zombie."""

    def test_running_zombie_and_reaped(self):
        p = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
        self.addCleanup(p.wait)
        self.addCleanup(p.kill)
        start = wtlock.proc_start(p.pid)
        self.assertFalse(rc.exiting_or_gone(p.pid, start))
        p.kill()
        os.waitid(os.P_PID, p.pid, os.WEXITED | os.WNOWAIT)  # exited, not reaped: a zombie
        self.assertTrue(rc.exiting_or_gone(p.pid, start))
        p.wait()
        self.assertTrue(rc.exiting_or_gone(p.pid, start))

    def test_cleanup_target_calls_a_zombie_worker_exiting_when_tmux_reads_pid_zero(self):
        import types
        p = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
        self.addCleanup(p.wait)
        self.addCleanup(p.kill)
        start = wtlock.proc_start(p.pid)
        p.kill()
        os.waitid(os.P_PID, p.pid, os.WEXITED | os.WNOWAIT)  # a zombie: the kernel still lists it
        rec = {"window_id": "@1", "pane_id": "%1", "session_id": "$1", "server_pid": "1", "pane_pid": p.pid,
               "pane_start": start}
        pane = {"window_id": "@1", "pane_id": "%1", "session_id": "$1", "session_name": "s", "window_name": "one",
                "pane_dead": "0", "pane_dead_status": "", "pane_pid": "0", "pid": "1"}
        m = types.SimpleNamespace(session="s")
        w = types.SimpleNamespace(lane="one", worktree=tempfile.gettempdir())
        saved = rc.same_server
        rc.same_server = lambda *a: True
        self.addCleanup(setattr, rc, "same_server", saved)
        t = rc.cleanup_target(m, None, w, {"lanes": {"one": rec}}, [pane], {})
        self.assertEqual(t["kind"], "exiting", t.get("detail"))


if __name__ == "__main__":
    unittest.main()
