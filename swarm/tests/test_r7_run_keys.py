"""R7 integration: the workbench project keys run.add_dirs and run.guard (A6, F1, F5).

The fix lane's `pai run` reads both (R7-FIX-010/011, swarm/workbench.py); fix/proposals/wbconfig-run-add-dirs-guard.patch
adds them to wbconfig's schema, so a project file that sets them is accepted and passed through instead of refused as
an unknown setting."""

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import helpers  # noqa: E402
from test_workbench import WB, needs_311  # noqa: E402

sys.path.insert(0, helpers.SWARM)
import agents  # noqa: E402
import wbconfig  # noqa: E402


class Schema(unittest.TestCase):
    def test_both_keys_are_known_and_typed(self):
        self.assertEqual(wbconfig.validate({"run": {"add_dirs": ["/srv/frontend", "~/open"], "guard": False}}), [])
        bad = wbconfig.validate({"run": {"add_dirs": "/srv/frontend", "guard": "no"}})
        self.assertIn(("run.add_dirs", "must be a list of strings"), bad)
        self.assertIn(("run.guard", "must be true or false"), bad)

    def test_flat_passes_them_to_pai_run(self):
        d = wbconfig.flat({"run": {"add_dirs": ["/srv/frontend"], "guard": False}})
        self.assertEqual((d["add_dirs"], d["guard"]), (["/srv/frontend"], False))
        d = wbconfig.flat({})
        self.assertEqual((d["add_dirs"], d["guard"]), (None, None))  # unset: pai run's own defaults (guard on)

    def test_agent_value_problem_checks_each_setting_against_the_adapter(self):
        claude = agents.get("claude")
        p = wbconfig.agent_value_problem
        self.assertIsNone(p(claude, "mode", claude.modes[-1]))
        msg = p(claude, "mode", "tui")
        self.assertIn("has no launch mode 'tui'", msg)
        self.assertIn("(it supports: %s)" % ", ".join(claude.modes), msg)
        self.assertIsNone(p(claude, "model", "sonnet"))
        self.assertIn("is not a model name", p(claude, "model", "-rf"))
        self.assertIsNone(p(claude, "effort", claude.efforts[0]))
        self.assertIn("does not take reasoning effort 'huge'", p(claude, "effort", "huge"))
        self.assertEqual(p(claude, "colour", "red"), "unknown setting")


@needs_311
@helpers.needs_tmux  # pai run starts real tmux and git: skipped where they are missing (env-matrix nogit)
class ProjectFile(WB):
    """Set in the project file, the keys reach the Claude argv of `pai run` (fake Claude, real tmux)."""

    def run_one(self, updates):
        self.note("task-a", priority=9)
        self.env["PAI_DISPATCH_SETTLE"] = helpers.FAKE_SETTLE
        self.init()
        self.set_config(updates)
        p = self.pai("run", "--workers", "1", "--agent", "claude", "--yes", "--wait", "6")
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        return self.starts(wait_for=1)[0]["argv"]

    def test_add_dirs_from_the_project_file(self):
        extra = os.path.join(self.tmp, "frontend-open")
        os.makedirs(extra)
        argv = self.run_one({("run", "add_dirs"): [extra, os.path.join(self.tmp, "absent")]})
        dirs = [argv[i + 1] for i, x in enumerate(argv) if x == "--add-dir"]
        self.assertEqual(dirs, [os.path.realpath(self.tasks), os.path.realpath(extra)],
                         "the notes folder first, then the configured folders that exist")
        self.assertIn("--settings", argv, "the guard is on when run.guard is unset")

    def test_guard_false_in_the_project_file(self):
        argv = self.run_one({("run", "guard"): False})
        self.assertNotIn("--settings", argv)
        self.assertIn("--remote-control", argv)


if __name__ == "__main__":
    unittest.main()
