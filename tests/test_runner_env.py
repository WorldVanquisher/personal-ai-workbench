"""PWR-001/002: what the caller's process leaves behind must not decide a test result.

Ctrl-C: a script that starts `tools/verify.py &` (or any `cmd &` in a non-interactive shell) makes it ignore SIGINT, and every
child inherits that: the tests that press Ctrl-C then wait for a command that can never be interrupted.
Variables: a run started from an agent session, or from a shell with its own pai configuration variables, made tests
take the agent's side of `pai decide` or read the caller's files."""
import os
import signal
import subprocess
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PROBE = textwrap.dedent('''
    import signal, subprocess, sys, unittest

    class Probe(unittest.TestCase):
        def test_a_child_can_be_interrupted(self):
            code = "import signal; print(signal.getsignal(signal.SIGINT) is signal.default_int_handler)"
            out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=60).stdout
            self.assertEqual(out.strip(), "True")
''')


CALLER = ("CLAUDECODE", "CLAUDE_CODE_ENTRYPOINT", "CLAUDE_CODE_SESSION_ID", "CODEX_SANDBOX", "PAI_CONFIG", "PAI_HOME",
          "PAI_WORKBENCH_HOME", "PAI_ROUND_HOME", "PAI_ROUND_CONFIG", "PAI_VAULT_DIR", "PAI_ROUND_CLAUDE",
          "PAI_ROUND_TMUX_SOCKET", "PAI_SWARM_HOME", "PAI_JEV_USAGE_LOG", "PAI_WORKBENCH_DATA", "PAI_ROUND_JEV_USAGE",
          "PAI_CLAUDE_BIN", "PAI_SWARM_GH")
ENV_PROBE = textwrap.dedent('''
    import os, unittest

    class Probe(unittest.TestCase):
        def test_nothing_of_the_caller_is_left(self):
            self.assertEqual([k for k in %r if k in os.environ and k != "PAI_SWARM_HOME"], [])
            self.assertNotEqual(os.environ.get("PAI_SWARM_HOME"), "/nonexistent/caller")  # the runner's own, below
            self.assertEqual(os.environ.get("PAI_INSTALLED"), "kept")  # an opt-in of the suites, not the caller's setup
''') % (CALLER,)
# a test that records JEV usage and forgets to say where
LEDGER_PROBE = textwrap.dedent('''
    import os, sys, unittest
    sys.path.insert(0, %r)
    import jev

    class Probe(unittest.TestCase):
        def test_usage_goes_to_the_runners_folder(self):
            jev.record_usage("probe", {"input_tokens": 1}, 0.0)
            path = jev.usage_log_path()
            self.assertTrue(os.path.isfile(path))
            with open(os.environ["PROBE_OUT"], "w") as f:
                f.write(os.environ["PAI_SWARM_HOME"])
''') % str(ROOT / "swarm")


class CallersVariables(unittest.TestCase):
    ENV = dict({k: "/nonexistent/caller" for k in CALLER}, PAI_INSTALLED="kept")

    def test_strict_unittest_drops_them(self):
        with tempfile.TemporaryDirectory(prefix="pai-env-") as d:
            with open(os.path.join(d, "test_env_probe.py"), "w") as f:
                f.write(ENV_PROBE)
            p = subprocess.run([sys.executable, "-B", str(ROOT / "tools" / "strict_unittest.py"), d], cwd=ROOT,
                               env=dict(os.environ, **self.ENV), capture_output=True, text=True, timeout=300,
                               stdin=subprocess.DEVNULL)
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)

    def test_strict_unittest_keeps_usage_out_of_the_users_ledger(self):
        """PT-JEV: the runner drops the caller's PAI_SWARM_HOME, so without one of its own a test that records usage
        writes the real ~/.cache/pai-swarm/jev-usage.jsonl. HOME here is a temporary folder. C14: such a test now
        also fails the run, which names the ledger."""
        with tempfile.TemporaryDirectory(prefix="pai-led-") as d:
            suite, home, out = os.path.join(d, "suite"), os.path.join(d, "home"), os.path.join(d, "out")
            os.makedirs(suite)
            os.makedirs(home)
            with open(os.path.join(suite, "test_ledger_probe.py"), "w") as f:
                f.write(LEDGER_PROBE)
            env = {k: v for k, v in os.environ.items() if k not in CALLER}
            env.update(HOME=home, USERPROFILE=home, PROBE_OUT=out)
            for argv in ([suite], [suite, "--jobs", "2"]):
                p = subprocess.run([sys.executable, "-B", str(ROOT / "tools" / "strict_unittest.py")] + argv, cwd=ROOT,
                                   env=env, capture_output=True, text=True, timeout=300, stdin=subprocess.DEVNULL)
                self.assertEqual(p.returncode, 1, p.stdout + p.stderr)
                self.assertIn("wrote $PAI_SWARM_HOME/jev-usage.jsonl", p.stdout + p.stderr)
                self.assertNotIn("FAIL:", p.stdout + p.stderr, "the probe's own assertion passed: only the guard fails it")
                self.assertFalse(os.path.exists(os.path.join(home, ".cache")), "the default ledger was written")
                with open(out) as f:
                    self.assertFalse(os.path.exists(f.read()), "the runner's temporary folder is removed afterwards")

    def test_verify_drops_them_for_every_step(self):
        code = ("import os, runpy, sys; sys.argv = ['verify.py', '--list']\n"
                "try: runpy.run_path('tools/verify.py', run_name='__main__')\n"
                "except SystemExit: pass\n"
                "print('left', sorted(k for k in %r if k in os.environ), os.environ.get('PAI_INSTALLED'))") % (CALLER,)
        p = subprocess.run([sys.executable, "-B", "-c", code], cwd=ROOT, env=dict(os.environ, **self.ENV),
                           capture_output=True, text=True, timeout=300, stdin=subprocess.DEVNULL)
        self.assertIn("left [] kept", p.stdout, p.stdout + p.stderr)


@unittest.skipIf(os.name == "nt", "POSIX signal inheritance")
class IgnoredSigint(unittest.TestCase):
    def run_ignoring_sigint(self, argv):
        return subprocess.run(argv, cwd=ROOT, capture_output=True, text=True, timeout=300, stdin=subprocess.DEVNULL,
                              preexec_fn=lambda: signal.signal(signal.SIGINT, signal.SIG_IGN))

    def test_strict_unittest(self):
        with tempfile.TemporaryDirectory(prefix="pai-sig-") as d:
            with open(os.path.join(d, "test_probe.py"), "w") as f:
                f.write(PROBE)
            p = self.run_ignoring_sigint([sys.executable, "-B", str(ROOT / "tools" / "strict_unittest.py"), d])
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)

    def test_verify(self):
        code = ("import runpy, signal, sys; sys.argv = ['verify.py', '--list']\n"
                "try: runpy.run_path('tools/verify.py', run_name='__main__')\n"
                "except SystemExit: pass\n"
                "print('restored', signal.getsignal(signal.SIGINT) is signal.default_int_handler)")
        p = self.run_ignoring_sigint([sys.executable, "-B", "-c", code])
        self.assertIn("restored True", p.stdout, p.stdout + p.stderr)


if __name__ == "__main__":
    unittest.main()
