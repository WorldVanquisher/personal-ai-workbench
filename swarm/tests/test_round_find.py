"""PN-003 (a12 F8): a command that names no round finds the newest open one in the vault the round configuration names,
not only in $VAULT. Temporary folders only."""
import contextlib
import io
import json
import os
import sys
import tempfile
import time
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
import round as rnd  # noqa: E402


def write_round(vault, name, status="open", age=0):
    d = os.path.join(vault, "Agent Inbox", name)
    os.makedirs(d)
    p = os.path.join(d, "ROUND.json")
    with open(p, "w") as f:
        json.dump({"format": rnd.FORMAT, "version": rnd.VERSION, "round": name, "status": status, "project": "p", "base_sha": "a" * 40, "lanes": []}, f)
    t = time.time() - age
    os.utime(p, (t, t))
    return p


class FindRound(unittest.TestCase):
    def setUp(self):
        self.t = tempfile.mkdtemp(prefix="pnfind")
        self.addCleanup(__import__("shutil").rmtree, self.t, True)
        self.vault = os.path.join(self.t, "vault")
        os.makedirs(os.path.join(self.vault, "Agent Inbox"))
        env = {k: v for k, v in os.environ.items() if k not in ("VAULT", "PAI_ROUND")}
        p = mock.patch.dict(os.environ, env, clear=True)
        p.start()
        self.addCleanup(p.stop)

    def test_the_configured_vault_is_searched_when_VAULT_is_not_set(self):
        old = write_round(self.vault, "R1", age=50)
        new = write_round(self.vault, "R2")
        self.assertEqual(rnd.find_round(None, cfg={"vault": self.vault}), new)
        self.assertNotEqual(old, new)

    def test_VAULT_still_wins_over_the_configuration(self):
        other = os.path.join(self.t, "other")
        os.makedirs(os.path.join(other, "Agent Inbox"))
        mine = write_round(other, "R9")
        write_round(self.vault, "R1")
        with mock.patch.dict(os.environ, {"VAULT": other}):
            self.assertEqual(rnd.find_round(None, cfg={"vault": self.vault}), mine)

    def test_closed_rounds_are_skipped_and_no_round_still_says_how_to_name_one(self):
        write_round(self.vault, "R1", status="closed")
        with self.assertRaises(rnd.RoundError) as cm:
            rnd.find_round(None, cfg={"vault": self.vault})
        self.assertIn("which round?", str(cm.exception))
        self.assertIn("round.toml", str(cm.exception))

    def test_the_command_line_uses_the_configuration_of_round_toml(self):
        path = write_round(self.vault, "R3")
        cfgfile = os.path.join(self.t, "round.toml")
        with open(cfgfile, "w") as f:
            f.write('vault = "%s"\n' % self.vault)
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err), mock.patch.dict(os.environ, {"PAI_ROUND_CONFIG": cfgfile}):
            rnd.main(["status"])
        self.assertNotIn("which round?", out.getvalue() + err.getvalue())
        self.assertTrue(path)


if __name__ == "__main__":
    unittest.main()
