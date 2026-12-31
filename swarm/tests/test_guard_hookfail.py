"""PAIR47 P46CA-001/002: a guard hook that times out or crashes blocks the call instead of letting it run.

Claude Code runs a command whose PreToolUse hook timed out or crashed (exit 1, a traceback) as if the hook had allowed it,
unless the hook says `"onFailure": "block"` (Claude Code 2.1.295 or newer). Checked by the mastermind on 2026-12-31 with
Claude Code 2.1.332: a 30 s sleep and a crash both let `touch` run without onFailure, neither did with it. Here:
  - every PreToolUse hook PAI writes (`pai round launch` guard-settings.json, `pai run` worker settings) has onFailure block
    and a timeout well above the slowest check measured (22.9 s) and well below Claude Code's default (600 s);
  - the launchers ask `claude --version` first and stop when it is older than 2.1.295 or cannot be told.
Every claude here is a stand-in script; the real one is never started."""
import json
import os
import shutil
import stat
import sys
import tempfile
import time
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
SWARM = os.path.dirname(HERE)
sys.path.insert(0, SWARM)
import pai_swarm  # noqa: E402
import round_guard  # noqa: E402

SLOWEST_CHECK = 22.9  # seconds: the slowest guard check measured for 1.1.2 (RELEASE_NOTES.md, Unreleased)
CLAUDE_DEFAULT_TIMEOUT = 600


def pre_tool_hooks(settings):
    for entry in settings["hooks"]["PreToolUse"]:
        for h in entry["hooks"]:
            yield entry["matcher"], h


class HookFields(unittest.TestCase):
    def assert_blocks_on_failure(self, settings):
        hooks = list(pre_tool_hooks(settings))
        self.assertEqual(sorted(m for m, _ in hooks), ["Bash", "Edit|Write|MultiEdit|NotebookEdit"])
        for matcher, h in hooks:
            with self.subTest(matcher=matcher):
                self.assertEqual(h.get("onFailure"), "block")
                t = h.get("timeout")
                self.assertIsInstance(t, int)
                self.assertNotIsInstance(t, bool)
                self.assertGreater(t, 2 * SLOWEST_CHECK)
                self.assertLessEqual(t, CLAUDE_DEFAULT_TIMEOUT / 4)

    def lane(self, tmp):
        return {"name": "alpha", "worktree": os.path.join(tmp, "wt"), "work_dir": os.path.join(tmp, "work"),
                "handoff_dir": os.path.join(tmp, "handoff"), "def": {"scope": {"write": ["swarm"]}}}

    def test_round_launch_guard_settings(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.assert_blocks_on_failure(round_guard.build_settings({}, self.lane(tmp)))

    def test_round_launch_guard_settings_file_as_written(self):
        with tempfile.TemporaryDirectory() as tmp:
            ln = self.lane(tmp)
            os.makedirs(ln["work_dir"])
            with open(round_guard.write_settings({}, ln)) as f:
                self.assert_blocks_on_failure(json.load(f))

    def test_round_launch_guard_settings_without_pai_swarm(self):
        """round_guard keeps a copy for when pai_swarm cannot be imported: the copy must say the same."""
        self.assertEqual(round_guard.HOOK_FAILURE_FALLBACK, pai_swarm.GUARD_HOOK_FIELDS)

    def test_pai_run_worker_settings(self):
        for paths, no_agents in (([], False), (["src"], True)):
            with self.subTest(paths=paths):
                self.assert_blocks_on_failure(pai_swarm.worker_settings("/nonexistent/repo", paths, no_agents))

    def test_the_hook_commands_are_unchanged(self):
        """Only the two fields are added: the command each hook runs stays what it was."""
        s = pai_swarm.worker_settings("/nonexistent/repo", ["src"])
        cmds = [h["command"] for _, h in pre_tool_hooks(s)]
        self.assertIn(" bash --root /nonexistent/repo --allow src", cmds[0])
        self.assertIn(" edit --root /nonexistent/repo --allow src", cmds[1])
        for _, h in pre_tool_hooks(s):
            self.assertEqual(sorted(h), ["command", "onFailure", "timeout", "type"])


FAKE_VERSION = """#!/bin/sh
if [ "$1" = "--version" ]; then
%s
fi
echo "started without --version" >&2
exit 99
"""


class ClaudeVersion(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(lambda: shutil.rmtree(self.tmp, ignore_errors=True))
        self.n = 0

    def claude(self, body):
        self.n += 1
        p = os.path.join(self.tmp, "claude%d" % self.n)
        with open(p, "w") as f:
            f.write(FAKE_VERSION % body)
        os.chmod(p, os.stat(p).st_mode | stat.S_IXUSR)
        return p

    def test_new_enough(self):
        for out in ("2.1.295 (Claude Code)", "2.1.332 (Claude Code)", "2.2.0 (Claude Code)", "3.0.0", "2.1.1000 (Claude Code)",
                    "2.1.326 (Claude Code) [fake]"):
            with self.subTest(out=out):
                self.assertIsNone(pai_swarm.claude_version_problem(self.claude("echo '%s'; exit 0" % out)))

    def test_too_old(self):
        for out, shown in (("2.1.294 (Claude Code)", "2.1.294"), ("2.0.999 (Claude Code)", "2.0.999"), ("1.9.400", "1.9.400"),
                           ("2.1.29 (Claude Code)", "2.1.29")):
            with self.subTest(out=out):
                why = pai_swarm.claude_version_problem(self.claude("echo '%s'; exit 0" % out))
                self.assertIsNotNone(why)
                self.assertIn(shown, why)
                self.assertIn("2.1.295 or newer", why)
                self.assertIn("claude update", why)

    def test_cannot_tell(self):
        for body in ("echo 'Claude Code'; exit 0", "echo; exit 0", "echo '2.1.332 (Claude Code)'; exit 1",
                     "echo 'error: unknown option' >&2; exit 2", "echo 'v2.1.332'; exit 0"):
            with self.subTest(body=body):
                why = pai_swarm.claude_version_problem(self.claude(body))
                self.assertIsNotNone(why)
                self.assertIn("could not tell", why)
                self.assertIn("2.1.295 or newer", why)

    def test_missing_claude(self):
        why = pai_swarm.claude_version_problem(os.path.join(self.tmp, "nonexistent", "claude"))
        self.assertIsNotNone(why)
        self.assertIn("could not tell", why)
        self.assertIn("not found", why)

    def test_a_claude_that_hangs_is_given_up_on(self):
        prog = self.claude("sleep 30")
        t = time.time()
        why = pai_swarm.claude_version_problem(prog, timeout=0.5)
        self.assertLess(time.time() - t, 5.0)
        self.assertIn("timed out", why)

    def test_parse(self):
        self.assertEqual(pai_swarm.parse_claude_version("2.1.332 (Claude Code)\n"), (2, 1, 332))
        self.assertEqual(pai_swarm.parse_claude_version("  2.1.295\n"), (2, 1, 295))
        self.assertIsNone(pai_swarm.parse_claude_version("Claude Code 2.1.332"))
        self.assertIsNone(pai_swarm.parse_claude_version(""))

    def test_parse_a_wrapper_that_prints_lines_of_its_own(self):  # PAIR48 P48A-003: a wrapper or a login shell talks first
        self.assertEqual(pai_swarm.parse_claude_version("using node 22\n2.1.332 (Claude Code)\n"), (2, 1, 332))
        self.assertEqual(pai_swarm.parse_claude_version("\n2.1.332 (Claude Code)\n"), (2, 1, 332))
        self.assertEqual(pai_swarm.parse_claude_version("Welcome\n\n2.1.294 (Claude Code)\nbye\n"), (2, 1, 294))
        self.assertIsNone(pai_swarm.parse_claude_version("using node 22\n2.1.332\n"))  # a bare number is believed only first
        # PAIR48 review: a bare number is believed only as the whole answer; with other lines it may be a profile's own
        self.assertIsNone(pai_swarm.parse_claude_version("5.2.1\n2.1.294\n"))
        self.assertIsNone(pai_swarm.parse_claude_version("3.0.0\nbye\n"))
        self.assertEqual(pai_swarm.parse_claude_version("5.2.1\n2.1.294 (Claude Code)\n"), (2, 1, 294))

    def test_a_wrapper_that_prints_a_line_first(self):  # P48A-003
        self.assertIsNone(pai_swarm.claude_version_problem(self.claude("echo 'using node 22'; echo '2.1.332 (Claude Code)'; exit 0")))
        why = pai_swarm.claude_version_problem(self.claude("echo 'using node 22'; echo '2.1.294 (Claude Code)'; exit 0"))
        self.assertIn("Claude Code 2.1.294 is too old", why)


class AskThroughTheLoginShell(unittest.TestCase):
    """PAIR48 P48A-001: the window starts `claude` from a login shell, whose PATH may name another claude than this
    process's PATH, or the only one. With shell=..., the version is asked through `SHELL -lc` the same way."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="pvs")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.bash = shutil.which("bash")
        if not self.bash:
            self.skipTest("needs bash")
        # this process's PATH without any folder that has a claude, so the machine's own claude is never asked
        self.clean = ":".join(x for x in os.environ.get("PATH", "").split(":") if x and not os.path.exists(os.path.join(x, "claude")))

    def put(self, name, out):
        d = os.path.join(self.tmp, name)
        os.makedirs(d)
        p = os.path.join(d, "claude")
        with open(p, "w") as f:
            f.write("#!/bin/sh\n%s\nexit 0\n" % out)
        os.chmod(p, 0o755)
        return d

    def ask(self, path_dir, login_dir):
        with open(os.path.join(self.tmp, ".bash_profile"), "w") as f:  # sets PATH whole: /etc/profile adds nothing of its own
            f.write("export PATH=%s\n" % ":".join(x for x in (login_dir, self.clean) if x))
        env = dict(os.environ, HOME=self.tmp, PATH=":".join(x for x in (path_dir, self.clean) if x))
        return pai_swarm.claude_version_problem("claude", env=env, shell=self.bash)

    def test_the_login_shell_decides(self):
        new, old = self.put("new", "echo '2.1.332 (Claude Code)'"), self.put("old", "echo '2.1.294 (Claude Code)'")
        self.assertIn("Claude Code 2.1.294 is too old", self.ask(new, old))
        self.assertIsNone(self.ask(None, new))
        self.assertIsNone(self.ask(old, new))

    def test_no_claude_anywhere(self):
        why = self.ask(None, None)
        self.assertIn("could not tell", why)
        self.assertIn("not found by the login shell", why)
        self.assertIn("nothing was started", why)

    def test_a_profile_that_prints_a_line(self):
        new = self.put("new", "echo 'using node 22'; echo '2.1.332 (Claude Code)'")
        with open(os.path.join(self.tmp, ".bash_profile"), "w") as f:
            f.write("echo 'Welcome to the NAS'\nexport PATH=%s:%s\n" % (new, self.clean))
        self.assertIsNone(pai_swarm.claude_version_problem("claude", env=dict(os.environ, HOME=self.tmp, PATH=self.clean),
                                                           shell=self.bash))

    def test_a_profile_that_prints_a_bare_number_before_an_old_claude(self):  # PAIR48 review: not read as the version
        old = self.put("old", "echo '2.1.294'")
        with open(os.path.join(self.tmp, ".bash_profile"), "w") as f:
            f.write("echo '5.2.1'\nexport PATH=%s:%s\n" % (old, self.clean))
        why = pai_swarm.claude_version_problem("claude", env=dict(os.environ, HOME=self.tmp, PATH=self.clean), shell=self.bash)
        self.assertIsNotNone(why, "the profile's 5.2.1 must not pass for the version of the old claude")
        self.assertIn("could not tell", why)


if __name__ == "__main__":
    unittest.main()
