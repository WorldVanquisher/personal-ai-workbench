"""R7-RUL-001: workbench commands with their own parser come from one registry (swarm/subcommands.py);
pai/launch.py routes them and swarm/workbench.py dispatches and lists them without a per-command edit."""
import contextlib
import io
import os
import sys
import tempfile
import types
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
SWARM = os.path.dirname(HERE)
ROOT = os.path.dirname(SWARM)
for p in (SWARM, ROOT):
    if p not in sys.path:
        sys.path.insert(0, p)
import subcommands  # noqa: E402
import workbench  # noqa: E402
from pai import launch  # noqa: E402


class Registry(unittest.TestCase):
    def test_every_entry_names_a_module_with_main(self):
        for name, (module, text) in subcommands.COMMANDS.items():
            self.assertTrue(os.path.isfile(os.path.join(SWARM, module + ".py")), name)
            self.assertTrue(text and "\n" not in text, name)
            self.assertTrue(callable(__import__(module).main), name)

    def test_the_pre_r7_commands_are_registered(self):
        self.assertTrue({"worktree", "plan", "round", "decide"} <= set(subcommands.names()))

    def test_launch_routes_every_registered_command(self):
        for name in subcommands.names():
            self.assertIn(name, launch.WORKBENCH)
            self.assertEqual(launch.workbench_command([name, "--help"]), name)

    def test_launch_reads_a_new_line_without_an_edit(self):
        with tempfile.TemporaryDirectory() as d:
            with open(os.path.join(d, "subcommands.py"), "w") as f:
                f.write('COMMANDS = {"round": ("round", "r"), "zzz-new": ("zzzmod", "a new command")}\n')
            self.assertEqual(launch.registered(d), {"round", "zzz-new"})
            self.assertEqual(launch.registered(os.path.join(d, "missing")), set())

    def test_help_lists_registered_commands_not_named_by_hand(self):
        real = launch.registered
        try:
            launch.registered = lambda d=None: {"round", "plan"}
            self.assertEqual(launch._more(), "")
            launch.registered = lambda d=None: {"round", "rules", "agents"}
            self.assertEqual(launch._more(), "    agents, rules (`pai COMMAND --help`)\n")
        finally:
            launch.registered = real

    def test_workbench_dispatches_and_lists_a_registered_command(self):
        fake = types.ModuleType("zzz_fake_cmd")
        seen = []
        fake.main = lambda argv: seen.append(argv) or 7
        sys.modules["zzz_fake_cmd"] = fake
        subcommands.COMMANDS["zzz-new"] = ("zzz_fake_cmd", "a new command for the test")
        try:
            self.assertEqual(workbench.main(["zzz-new", "--x", "1"]), 7)
            self.assertEqual(seen, [["--x", "1"]])
            out = io.StringIO()
            with contextlib.redirect_stdout(out), self.assertRaises(SystemExit):
                workbench.parser().parse_args(["--help"])
            self.assertIn("zzz-new", out.getvalue())
            self.assertIn("a new command for the test", out.getvalue())
        finally:
            del subcommands.COMMANDS["zzz-new"]
            del sys.modules["zzz_fake_cmd"]


if __name__ == "__main__":
    unittest.main()
