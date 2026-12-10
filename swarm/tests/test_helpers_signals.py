"""swarm/tests/helpers.py starts its subprocesses with HUP, INT and TERM at their default action, even when
the test run itself ignores them (nohup, `trap '' HUP`)."""
import os
import signal
import sys
import unittest

from helpers import Fixture, default_signals, git

PROBE = ("import re; m = open('/proc/self/status').read(); "
         "print(int(re.search(r'SigIgn:\\s+(\\w+)', m).group(1), 16))")
MASK = sum(1 << (s - 1) for s in (signal.SIGHUP, signal.SIGINT, signal.SIGTERM))


@unittest.skipUnless(os.path.exists("/proc/self/status"), "needs /proc")
class DefaultSignals(unittest.TestCase):
    def setUp(self):
        self.saved = {s: signal.getsignal(s) for s in (signal.SIGHUP, signal.SIGTERM)}
        for s in self.saved:
            signal.signal(s, signal.SIG_IGN)
            self.addCleanup(signal.signal, s, self.saved[s])

    def test_a_child_of_the_helper_does_not_inherit_ignored_signals(self):
        import subprocess
        bad = subprocess.run([sys.executable, "-c", PROBE], capture_output=True, text=True)
        self.assertNotEqual(int(bad.stdout) & MASK, 0, "the setUp must have made the child inherit the ignore")
        good = subprocess.run([sys.executable, "-c", PROBE], capture_output=True, text=True, preexec_fn=default_signals)
        self.assertEqual(int(good.stdout) & MASK, 0)

    def test_the_git_cli_and_tmux_helpers_pass_it(self):
        from unittest import mock
        import helpers
        fx = Fixture("run")
        fx.env, fx.socket, fx.tmp = {}, "/nonexistent/sock", "/nonexistent"
        done = mock.Mock(returncode=0, stdout="", stderr="")
        with mock.patch.object(helpers.subprocess, "run", return_value=done) as run:
            git("/nonexistent", "status")
            fx.cli("status")
            fx.tmux("list-sessions")
        self.assertEqual(run.call_count, 3)
        for call in run.call_args_list:
            self.assertIs(call.kwargs.get("preexec_fn"), default_signals, call.args)


if __name__ == "__main__":
    unittest.main()
