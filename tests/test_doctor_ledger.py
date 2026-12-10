"""C15: both `pai doctor` say where the JEV usage ledger is and which setting decided it. The ledger follows neither
PAI_HOME nor the workbench folders (F15), so a rehearsal that isolates those still writes the default one. Doctor only
names the place: it never opens, prints or creates the file. Temporary folders only."""
import contextlib
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "swarm"))
import jev  # noqa: E402
from pai import cli, doctor  # noqa: E402

VARS = ("PAI_JEV_USAGE_LOG", "PAI_SWARM_HOME", "PAI_HOME", "PAI_CONFIG", "PAI_ROUND_CONFIG", "PAI_ROUND_HOME",
        "PAI_WORKBENCH_HOME", "XDG_CONFIG_HOME", "XDG_DATA_HOME")
SECRET = "ledger-content-doctor-must-not-print"
HINT = "tests and rehearsals: set PAI_SWARM_HOME or PAI_JEV_USAGE_LOG"


class Ledger(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory(prefix="pai-doctor-ledger-")
        self.addCleanup(t.cleanup)
        self.t = os.path.realpath(t.name)
        env = {k: v for k, v in os.environ.items() if k not in VARS}
        env.update(HOME=self.t, USERPROFILE=self.t)
        p = mock.patch.dict(os.environ, env, clear=True)
        p.start()
        self.addCleanup(p.stop)

    def states(self):
        """(extra variables, the ledger's path, the source doctor names) for the three ways it is decided."""
        swarm, log = os.path.join(self.t, "swarm"), os.path.join(self.t, "usage.jsonl")
        return (({}, os.path.join(self.t, ".cache", "pai-swarm", "jev-usage.jsonl"), "default"),
                ({"PAI_SWARM_HOME": swarm}, os.path.join(swarm, "jev-usage.jsonl"), "PAI_SWARM_HOME"),
                ({"PAI_SWARM_HOME": swarm, "PAI_JEV_USAGE_LOG": log}, log, "PAI_JEV_USAGE_LOG"))

    def each(self, check):
        """check(path, source) in each state."""
        for extra, path, source in self.states():
            with self.subTest(source), mock.patch.dict(os.environ, extra):
                self.assertEqual(os.path.normpath(jev.usage_log_path()), os.path.normpath(path),
                                 "the place pai itself writes to")
                check(jev.usage_log_path(), source)

    def check(self, line, path, source):
        self.assertIn(path, line)
        self.assertIn("(from %s" % ("the default" if source == "default" else source), line)
        self.assertEqual(HINT in line, source == "default", line)

    def test_pais_own_doctor(self):
        def one(path, source):
            out = io.StringIO()
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
                cli.main(["--config", os.path.join(self.t, "absent.toml"), "doctor"])
            lines = [l for l in out.getvalue().splitlines() if "JEV usage ledger" in l]
            self.assertEqual(len(lines), 1, out.getvalue())
            self.assertTrue(lines[0].startswith("info "), lines[0])
            self.check(lines[0], path, source)
        self.each(one)

    def test_the_workbench_doctor(self):
        empty = os.path.join(self.t, "empty-path")  # no git, tmux or agent: only the row asked for matters here
        os.makedirs(empty)

        def one(path, source):
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "w") as f:
                f.write(SECRET + "\n")
            p = subprocess.run([sys.executable, "-B", os.path.join(ROOT, "swarm", "pai_swarm.py"), "doctor", "--json"],
                               env=dict(os.environ, PATH=empty), cwd=self.t, capture_output=True, text=True, timeout=120,
                               stdin=subprocess.DEVNULL)
            rows = [r for r in json.loads(p.stdout) if r["tool"] == "jev ledger"]
            self.assertEqual(len(rows), 1, p.stdout + p.stderr)
            self.assertEqual((rows[0]["state"], rows[0]["need"]), ("info", "info"), "never a failure")
            self.check(rows[0]["detail"], path, source)
            self.assertNotIn(SECRET, p.stdout + p.stderr, "doctor printed what is in the ledger")
        self.each(one)

    def test_the_ledger_is_neither_read_nor_made(self):
        path = os.path.join(self.t, ".cache", "pai-swarm", "jev-usage.jsonl")
        self.assertIn(path, doctor.ledger_line())
        self.assertFalse(os.path.exists(os.path.join(self.t, ".cache")))
        os.makedirs(os.path.dirname(path))
        with open(path, "w") as f:
            f.write(SECRET + "\n")
        real = open
        with mock.patch("builtins.open", lambda f, *a, **k: self.fail("opened %s" % f) if f == path else real(f, *a, **k)):
            self.assertNotIn(SECRET, doctor.ledger_line())


if __name__ == "__main__":
    unittest.main()
