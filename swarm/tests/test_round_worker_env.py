"""PAIR9-20261208 launchenv: the claude that `pai round launch --headless` starts does not get the caller's PAI_*
configuration variables (nor VAULT): a test or script run by the worker must not find the coordinator's real configuration
and vault through them. A stand-in claude writes its own environment to a file and calls the guard hook the way claude
does (the command in its --settings file). No model, no network."""
import json
import os
import re
import signal
import stat
import subprocess
import sys
import time
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from test_round_l2 import L2Fixture, read_text  # noqa: E402
from test_round_new import needs_git, rnd  # noqa: E402
import round_headless  # noqa: E402
from round_headless import pai_config  # noqa: E402

CALLER = {"PAI_ROUND_HOME": "/nonexistent/round-home", "PAI_ROUND_CONFIG": "/nonexistent/round.toml",
          "PAI_CONFIG": "/nonexistent/pai.toml", "PAI_VAULT_DIR": "/nonexistent/vault", "PAI_SWARM_HOME": "/nonexistent/swarm",
          "VAULT": "/nonexistent/VAULT", "PAI_FOO": "1", "PAI_ROUND": "R0", "PAI_BUILD": "b-42"}
GONE = [k for k in CALLER if k != "PAI_BUILD"]
PRIVATE = ("PAI_SWARM_HOME",)  # set again by the launch, to a folder of the run's own

FAKE = '''#!%s
import json, os, subprocess, sys
d = os.environ["FAKE_WORKER"]
argv = sys.argv[1:]
if argv[:1] == ["--version"]:  # the version check before a launch (Claude Code 2.1.295+ for the guard's onFailure)
    print("2.1.332 (Claude Code)")
    sys.exit(0)
sys.stdin.read()
settings = json.load(open(argv[argv.index("--settings") + 1]))
hooks = {h["matcher"]: h["hooks"][0]["command"] for h in settings["hooks"]["PreToolUse"]}
def hook(matcher, payload):  # the hook as claude runs it: the command line through a shell, the call as JSON on stdin
    p = subprocess.run(hooks[matcher], shell=True, input=json.dumps(payload), capture_output=True, text=True)
    return p.returncode
wt = os.getcwd()
# a path outside the lane and outside /tmp (the guard lets anyone write in the shared /tmp, so a probe under a
# /tmp temp dir would be judged allowed); it is only judged, never written
OUTSIDE = "/nonexistent/pai-worker-env-outside.txt"
judged = {
    "edit_inside": hook("Edit|Write|MultiEdit|NotebookEdit", {"tool_name": "Write", "cwd": wt, "tool_input": {"file_path": os.path.join(wt, "src/alpha/x.txt")}}),
    "edit_outside": hook("Edit|Write|MultiEdit|NotebookEdit", {"tool_name": "Write", "cwd": wt, "tool_input": {"file_path": OUTSIDE}}),
    "bash_inside": hook("Bash", {"tool_name": "Bash", "cwd": wt, "tool_input": {"command": "echo x > src/alpha/x.txt"}}),
    "bash_outside": hook("Bash", {"tool_name": "Bash", "cwd": wt, "tool_input": {"command": "echo x > " + OUTSIDE}}),
}
with open(os.path.join(d, "seen.jsonl"), "a") as f:
    dirs = {v: [os.path.isdir(os.environ[v]), oct(os.stat(os.environ[v]).st_mode & 0o777), sorted(os.listdir(os.environ[v]))]
            for v in ("PAI_SWARM_HOME", "XDG_CONFIG_HOME") if v in os.environ and os.path.isdir(os.environ[v])}
    f.write(json.dumps({"env": dict(os.environ), "judged": judged, "dirs": dirs}) + "\\n")
print(json.dumps({"type": "system", "subtype": "init", "session_id": "s-1"}), flush=True)
print(json.dumps({"type": "result", "subtype": "success", "is_error": False, "session_id": "s-1", "num_turns": 1,
                  "total_cost_usd": 0.25, "result": "done"}), flush=True)
'''


@needs_git
@unittest.skipIf(os.name == "nt", "headless launch uses POSIX process groups and file locks")
class WorkerEnv(L2Fixture):
    def setUp(self):
        super().setUp()
        self.assertEqual(self.new("--lanes", self.lanes_file())[0], 0)
        self.file = os.path.join(self.vault, "Agent Inbox", "R9-TEST", "ROUND.json")
        self.fake = os.path.join(self.tmp, "fake")
        os.makedirs(self.fake)
        prog = os.path.join(self.fake, "claude")
        with open(prog, "w") as f:
            f.write(FAKE % sys.executable)
        os.chmod(prog, os.stat(prog).st_mode | stat.S_IXUSR)
        cfg = os.path.join(self.tmp, "caller-round.toml")  # the launcher itself still needs its configuration
        with open(cfg, "w") as f:
            f.write("[run]\n")
        env = mock.patch.dict(os.environ, dict(CALLER, PAI_ROUND_CONFIG=cfg, XDG_CONFIG_HOME="/nonexistent/caller-xdg",
                                               PAI_ROUND_CLAUDE=prog, FAKE_WORKER=self.fake,
                                               PAI_ROUND_TMUX_SOCKET=os.path.join(self.tmp, "no-tmux.sock")))
        env.start()
        self.addCleanup(env.stop)

    def lanes_file(self, round_id="R9-TEST", where=None):  # beta is a codex lane in the fixture: make it a claude lane
        path = super().lanes_file(round_id, where)
        with open(path) as f:
            lanes = f.read().replace('agent = "codex"', 'agent = "claude"')
        with open(path, "w") as f:
            f.write(lanes)
        return path

    def seen(self, timeout=60):
        p = os.path.join(self.fake, "seen.jsonl")
        deadline = time.time() + timeout
        # the stand-in opens the file (so it exists) before it writes its line: wait for the whole line, as
        # test_several_lanes_started_together_get_none_either does (a loaded machine read an empty file here)
        while time.time() < deadline and not (os.path.exists(p) and read_text(p).endswith("\n")):
            time.sleep(0.05)
        self.assertTrue(os.path.exists(p), "the stand-in claude was not run")
        (one,) = [json.loads(x) for x in read_text(p).splitlines()]
        return one

    def check(self, seen):
        self.check_env(seen["env"])
        # PAIR12 wisoallow I1/I2: the private folders exist, are empty and only the user's when claude starts
        self.assertEqual(seen["dirs"], {"PAI_SWARM_HOME": [True, "0o700", []], "XDG_CONFIG_HOME": [True, "0o700", []]})
        self.assertTrue(seen["env"]["PAI_RUN_ID"].startswith("alpha/"))
        # the guard hook judges as before, with none of those variables to help it
        self.assertEqual(seen["judged"], {"edit_inside": 0, "edit_outside": 2, "bash_inside": 0, "bash_outside": 2})

    def lane_worktree(self):
        return rnd.lane(rnd.load_round(self.file), "alpha")["worktree"]

    def check_env(self, env):
        for k in GONE:
            if k in PRIVATE:
                self.assertNotEqual(env.get(k), CALLER[k])
            else:
                self.assertNotIn(k, env)
        self.assertEqual([k for k in env if k.startswith("PAI_") and k not in ("PAI_RUN_ID", "PAI_BUILD", "PAI_SWARM_HOME", "PAI_NO_GIT_POINTERS")], [])
        # D4: the pai.* keys of the worker's own repository (it is shared by every worktree) are not followed
        self.assertEqual(env["PAI_NO_GIT_POINTERS"], os.path.realpath(pai_config.git_common_dir(self.lane_worktree())))
        # PAIR12 wisoallow I1/I2: a private PAI_SWARM_HOME (never the real ~/.cache/pai-swarm: JEV ledger, wtlock) and a
        # private, empty XDG_CONFIG_HOME (so pai in the worker never reads ~/.config/pai), both inside the run's TMPDIR
        self.assertEqual(env["PAI_SWARM_HOME"], os.path.join(env["TMPDIR"], "pai-swarm"))
        self.assertEqual(env["XDG_CONFIG_HOME"], os.path.join(env["TMPDIR"], "xdg"))
        self.assertEqual(env["HOME"], os.environ["HOME"])  # HOME is not changed
        self.assertNotIn("PAI_ROUND_CLAUDE", env)
        self.assertIn("/", env["PAI_RUN_ID"])
        self.assertEqual(env["PAI_BUILD"], "b-42")  # the one other variable that is kept
        self.assertNotIn("VAULT", env)

    def go(self, *extra):
        return self.run_round("launch", "alpha", "--round-file", self.file, "--headless", "--max-budget-usd", "1", "--write", *extra)

    def test_foreground_run_gets_no_pai_configuration_and_the_guard_still_judges(self):
        code, out, err = self.go()
        self.assertEqual(code, 0, out + err)
        self.check(self.seen())

    def test_detached_run_gets_none_either_and_its_accounting_and_reaping_work(self):
        code, out, err = self.go("--detach")
        self.assertEqual(code, 0, out + err)
        pid = int(re.search(r"detached pid (\d+)", out).group(1))
        self.addCleanup(lambda: os.path.exists("/proc/%d" % pid) and os.kill(pid, signal.SIGTERM))
        self.check(self.seen())
        lane = rnd.lane(rnd.load_round(self.file), "alpha")
        deadline = time.time() + 60
        while time.time() < deadline and round_headless.running(lane):
            time.sleep(0.05)
            lane = rnd.lane(rnd.load_round(self.file), "alpha")
        self.assertFalse(round_headless.running(lane))
        self.assertEqual((lane["headless"]["usd"], lane["headless"]["runs"]), (0.25, 1))  # cost recorded by the background run

    def test_several_lanes_started_together_get_none_either(self):
        code, out, err = self.run_round("launch", "alpha", "beta", "--round-file", self.file, "--headless", "--max-budget-usd", "1",
                                        "--write", "--detach")
        self.assertEqual(code, 0, out + err)
        p = os.path.join(self.fake, "seen.jsonl")
        deadline = time.time() + 60
        while time.time() < deadline and not (os.path.exists(p) and len(read_text(p).splitlines()) == 2
                                                    and read_text(p).endswith("\n")):
            time.sleep(0.05)
        rows = [json.loads(x) for x in read_text(p).splitlines()]
        self.assertEqual(sorted(r["env"]["PAI_RUN_ID"].split("/")[0] for r in rows), ["alpha", "beta"])
        for row in rows:
            self.check_env(row["env"])

    def test_worker_env_keeps_only_the_listed_pai_variables(self):
        got = round_headless.worker_env(dict(CALLER, PATH="/bin", HOME="/h", CLAUDECODE="1", TMUX="x", PAI_RUN_ID="old"))
        self.assertEqual(sorted(got), ["HOME", "PAI_BUILD", "PAI_RUN_ID", "PATH"])
        self.assertEqual(round_headless.WORKER_KEEP, ("PAI_RUN_ID", "PAI_BUILD"))

    def test_the_pointers_of_the_workers_repository_are_off_and_those_of_another_one_are_not(self):
        config = pai_config
        repos = {}
        for name in ("mine", "other"):
            repos[name] = os.path.join(self.tmp, name)
            git = os.path.join(repos[name], ".git")
            os.makedirs(os.path.join(repos[name], "sub"))
            os.makedirs(git)
            with open(os.path.join(git, "config"), "w", encoding="utf-8") as f:
                f.write("[pai]\n\tconfig = /owner/core.toml\n\troundconfig = /owner/round.toml\n\tworkbenchhome = /owner/wb\n")
        linked = os.path.join(self.tmp, "linked")  # a lane's worktree: .git is a file and the keys are in the shared folder
        admin = os.path.join(repos["mine"], ".git", "worktrees", "linked")
        os.makedirs(linked)
        os.makedirs(admin)
        for path, text in ((os.path.join(linked, ".git"), "gitdir: %s\n" % admin), (os.path.join(admin, "commondir"), "../..\n")):
            with open(path, "w", encoding="utf-8") as f:
                f.write(text)
        env = round_headless.no_pointers_env(linked)
        self.assertEqual(env, {config.NO_POINTERS_VAR: os.path.realpath(os.path.join(repos["mine"], ".git"))})
        self.assertEqual(sorted(config.discover_env(linked, {})), ["PAI_CONFIG", "PAI_ROUND_CONFIG", "PAI_WORKBENCH_HOME"])
        for where in (linked, repos["mine"], os.path.join(repos["mine"], "sub")):
            self.assertEqual(config.discover_env(where, env), {}, where)
        self.assertEqual(config.discover_env(repos["other"], env)["PAI_CONFIG"][0], "/owner/core.toml")
        away = os.path.join(self.tmp, "no-repository")
        os.makedirs(away)
        with mock.patch.object(config, "git_common_dir", return_value=None):
            self.assertEqual(round_headless.no_pointers_env(away), {})

    def test_private_dirs_are_made_empty_and_0700_inside_the_run_tmpdir(self):
        tmpdir = os.path.join(self.tmp, "run.tmp")
        os.makedirs(tmpdir)
        old = os.umask(0o022)
        try:
            got = round_headless.private_dirs(tmpdir)
        finally:
            os.umask(old)
        self.assertEqual(got, {"PAI_SWARM_HOME": os.path.join(tmpdir, "pai-swarm"), "XDG_CONFIG_HOME": os.path.join(tmpdir, "xdg")})
        for d in got.values():
            self.assertEqual((stat.S_IMODE(os.stat(d).st_mode), os.listdir(d)), (0o700, []))


if __name__ == "__main__":
    unittest.main()
