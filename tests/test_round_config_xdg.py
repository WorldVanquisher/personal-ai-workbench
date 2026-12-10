"""PAIR12-20261210 wisoallow I2: round.toml's default place follows XDG_CONFIG_HOME, the way pai's own config.toml
already does: ${XDG_CONFIG_HOME:-~/.config}/pai/round.toml. A headless worker gets a private, empty XDG_CONFIG_HOME
(swarm/round_headless.py private_dirs), so the pai it runs does not read the owner's ~/.config/pai/round.toml.

The three places that decide the path must agree: swarm/round.py config_path (what `pai round` reads),
pai/config.py round_config_path (what `pai doctor` and `pai init` show) and pai/initcfg.py paths (where one-step init
writes). Without XDG_CONFIG_HOME the path is the same as before, character for character. HOME is a fake folder here;
the `pai.*` git pointers are switched off so the repository around the test cannot decide."""
import contextlib
import io
import os
import shutil
import sys
import tempfile
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "swarm"))
import round as rnd  # noqa: E402
from pai import config, initcfg  # noqa: E402

DROP = ("PAI_ROUND_HOME", "PAI_ROUND_CONFIG", "PAI_HOME", "PAI_CONFIG", "PAI_WORKBENCH_HOME", "XDG_CONFIG_HOME")


class RoundConfigXdg(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="pai-xdg-")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.home = os.path.join(self.tmp, "home")
        self.owner_file = os.path.join(self.home, ".config", "pai", "round.toml")  # the owner's real file, in a fake HOME
        os.makedirs(os.path.dirname(self.owner_file))
        with open(self.owner_file, "w") as f:
            f.write('vault = "/nonexistent/owner-vault"\n[headless]\nmax_budget_usd = 99\n')
        self.xdg = os.path.join(self.tmp, "worker.tmp", "xdg")  # what a worker gets: empty
        os.makedirs(self.xdg, mode=0o700)
        env = {k: v for k, v in os.environ.items() if k not in DROP}
        env["HOME"] = self.home
        env["USERPROFILE"] = self.home  # what expanduser reads on Windows
        patch = mock.patch.dict(os.environ, env, clear=True)
        patch.start()
        self.addCleanup(patch.stop)
        pointers = mock.patch.object(config, "git_pointers", return_value={})
        pointers.start()
        self.addCleanup(pointers.stop)

    def readers(self):
        """(swarm/round.py, pai/config.py, pai/initcfg.py) answers for round.toml with the current os.environ."""
        return (rnd.config_path(), config.round_config_path(self.tmp)[0],
                initcfg.paths("demo", self.tmp, dict(os.environ))["round"])

    def test_an_empty_xdg_config_home_hides_the_owners_round_toml(self):
        os.environ["XDG_CONFIG_HOME"] = self.xdg
        want = os.path.join(self.xdg, "pai", "round.toml")
        self.assertEqual(self.readers(), (want, want, want))
        cfg, path = rnd.load_config()
        self.assertEqual(cfg, {})  # a missing default file is an empty configuration
        self.assertNotEqual(path, self.owner_file)
        self.assertEqual(config.round_config_path(self.tmp)[1], "built-in default")

    def test_a_round_toml_under_xdg_config_home_is_read(self):
        os.environ["XDG_CONFIG_HOME"] = self.xdg
        os.makedirs(os.path.join(self.xdg, "pai"))
        with open(os.path.join(self.xdg, "pai", "round.toml"), "w") as f:
            f.write('vault = "/nonexistent/xdg-vault"\n')
        cfg, path = rnd.load_config()
        self.assertEqual((cfg.get("vault"), path), ("/nonexistent/xdg-vault", os.path.join(self.xdg, "pai", "round.toml")))

    def test_without_xdg_config_home_the_path_is_unchanged(self):
        want = os.path.join(self.home, ".config", "pai", "round.toml")
        self.assertEqual(self.readers(), (want, want, want))
        self.assertEqual(rnd.default_config(), "~/.config/pai/round.toml")  # what messages show, as before
        cfg, path = rnd.load_config()
        self.assertEqual(cfg["vault"], "/nonexistent/owner-vault")

    def test_an_empty_xdg_config_home_value_counts_as_unset(self):
        os.environ["XDG_CONFIG_HOME"] = ""
        want = os.path.join(self.home, ".config", "pai", "round.toml")
        self.assertEqual(self.readers(), (want, want, want))

    def test_round_home_and_round_config_still_come_first(self):
        os.environ["XDG_CONFIG_HOME"] = self.xdg
        os.environ["PAI_ROUND_HOME"] = os.path.join(self.tmp, "rh")
        want = os.path.join(self.tmp, "rh", "round.toml")
        self.assertEqual(self.readers(), (want, want, want))
        os.environ["PAI_ROUND_CONFIG"] = os.path.join(self.tmp, "explicit.toml")
        want = os.path.join(self.tmp, "explicit.toml")
        self.assertEqual(self.readers(), (want, want, want))

    def test_messages_and_help_name_the_xdg_place(self):
        os.environ["XDG_CONFIG_HOME"] = self.xdg
        self.assertEqual(rnd.default_config(), os.path.join(self.xdg, "pai", "round.toml"))
        out = io.StringIO()
        with contextlib.redirect_stdout(out), self.assertRaises(SystemExit):
            rnd.main(["--help"])
        self.assertIn("XDG_CONFIG_HOME", " ".join(out.getvalue().split()))


if __name__ == "__main__":
    unittest.main()
