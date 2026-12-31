"""pai round launch / next with a fake `claude` on an isolated tmux server: the login-shell
command, idempotent starts, one bracketed prompt paste recorded as sending/typed/sent, never a
second paste, never a paste or Enter while the folder-trust dialog is up.

By tmux version: 3.8 and later report #{bracket_paste_flag}, so the paste goes through as
"reported by tmux". Below 3.8 the flag is unknown and the paste is let through only because the
pane runs Claude ("inferred from the command name"). LaunchTmux36 runs every test again through a
wrapper whose `tmux -V` says 3.6 and which blanks #{bracket_paste_flag}, as 3.6 does."""
import contextlib
import io
import json
import os
import re
import shlex
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
SWARM = os.path.dirname(HERE)
sys.path.insert(0, SWARM)
sys.path.insert(0, os.path.dirname(SWARM))
import rc  # noqa: E402
import round as rnd  # noqa: E402
import round_launch as rl  # noqa: E402
import round_status as rs  # noqa: E402

needs_tmux = unittest.skipUnless(shutil.which("tmux") and os.path.isdir("/proc") and shutil.which("bash"),
                                 "needs tmux, bash and /proc")


def tmux_version(binary):
    p = subprocess.run([binary, "-V"], capture_output=True, text=True)
    m = re.search(r"(\d+)\.(\d+)", p.stdout)
    return (int(m.group(1)), int(m.group(2))) if m else (0, 0)


OLD_TMUX = """#!%s
import os, sys
args = sys.argv[1:]
if args == ["-V"]:
    print("tmux 3.6")
    sys.exit(0)
os.execv(%r, [%r] + [a.replace("#{bracket_paste_flag}", "") for a in args])
"""


def fake_tmux_36(folder):
    """A `tmux` that reports 3.6 and cannot tell bracketed paste, around the real one."""
    real = shutil.which("tmux")
    path = os.path.join(folder, "tmux")
    with open(path, "w") as f:
        f.write(OLD_TMUX % (sys.executable, real, real))
    os.chmod(path, 0o755)
    return path


PROMPT = "你是 R9 的 worker。\n线名：alpha。\n第三行，带 \"引号\" 和 $HOME。\n"


def reap_when_killed(case, folder):
    """Whatever ends this test run, even SIGKILL or a runner's timeout (which skip every addCleanup), the tmux
    servers with a socket under FOLDER are stopped and FOLDER removed (also a tree sealed read-only). A detached process holds the read end of a
    pipe the test process keeps the write end of: when the test process is gone the pipe reaches end of file."""
    p = subprocess.Popen(["sh", "-c", 'cat >/dev/null; find "$1" -type s -exec tmux -S {} kill-server \\; '
                         '2>/dev/null; chmod -R u+w "$1" 2>/dev/null; rm -rf "$1"', "reaper", folder], stdin=subprocess.PIPE,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)

    def release():  # the normal end: the test has cleaned up itself, the reaper has nothing left to do
        p.stdin.close()
        p.wait(timeout=30)
    case.addCleanup(release)  # registered first of the cleanups that matter, so it runs after them


@needs_tmux
class ReapWhenKilled(unittest.TestCase):
    def test_a_killed_test_run_leaves_no_tmux_server_and_no_folder(self):
        folder = tempfile.mkdtemp(prefix="prlk", dir="/tmp")
        sock = os.path.join(folder, "s")
        self.addCleanup(shutil.rmtree, folder, True)
        self.addCleanup(subprocess.run, ["tmux", "-S", sock, "kill-server"], capture_output=True)
        sealed = os.path.join(folder, "inbox", "cp-A")  # a sealed checkpoint: read-only files in a read-only folder
        os.makedirs(sealed)
        with open(os.path.join(sealed, "SEAL.json"), "w") as f:
            f.write("{}\n")
        os.chmod(os.path.join(sealed, "SEAL.json"), 0o444)
        os.chmod(sealed, 0o555)

        def unseal():  # only when the reaper did not remove it: the test's own cleanup must be able to
            if os.path.isdir(sealed):
                os.chmod(sealed, 0o755)
        self.addCleanup(unseal)
        code = ("import os, signal, subprocess, sys, unittest\n"
                "sys.path.insert(0, %r)\nimport test_round_launch as t\n"
                "case = unittest.TestCase()\nt.reap_when_killed(case, %r)\n"
                "subprocess.run(['tmux', '-S', %r, '-f', os.devnull, 'new-session', '-d', 'sleep 120'], check=True)\n"
                "os.kill(os.getpid(), signal.SIGKILL)\n" % (HERE, folder, sock))
        p = subprocess.run([sys.executable, "-B", "-c", code], capture_output=True, text=True, timeout=60)
        self.assertEqual(p.returncode, -signal.SIGKILL, p.stderr)
        for _ in range(100):  # the reaper is a separate process: give it a moment
            if not os.path.exists(folder):
                break
            time.sleep(0.1)
        self.assertFalse(os.path.exists(folder), "the folder of a killed run was left behind")
        # not by asking the socket: a server whose socket was removed is alive and cannot be asked any more
        servers = [pid for pid, p in rs.processes().items() if "-S" in p["argv"] and sock in p["argv"]]
        self.addCleanup(lambda: [os.kill(pid, signal.SIGKILL) for pid in servers if os.path.exists("/proc/%d" % pid)])
        for _ in range(100):
            if not any(os.path.exists("/proc/%d" % pid) for pid in servers):
                break
            time.sleep(0.1)
        self.assertEqual([pid for pid in servers if os.path.exists("/proc/%d" % pid)], [],
                         "the tmux server of a killed run is still running")

    def test_a_killed_process_group_leaves_no_tmux_server_and_no_folder(self):
        # A runner's timeout (tools/full_checks.py does it) kills the whole process group, not one pid: the reaper
        # must not be in the group of the test process, or it dies with it and leaves the server behind.
        folder = tempfile.mkdtemp(prefix="prlk", dir="/tmp")
        sock = os.path.join(folder, "s")
        self.addCleanup(shutil.rmtree, folder, True)
        self.addCleanup(subprocess.run, ["tmux", "-S", sock, "kill-server"], capture_output=True)
        code = ("import os, subprocess, sys, time, unittest\n"
                "sys.path.insert(0, %r)\nimport test_round_launch as t\n"
                "case = unittest.TestCase()\nt.reap_when_killed(case, %r)\n"
                "subprocess.run(['tmux', '-S', %r, '-f', os.devnull, 'new-session', '-d', 'sleep 120'], check=True)\n"
                "time.sleep(120)\n" % (HERE, folder, sock))
        p = subprocess.Popen([sys.executable, "-B", "-c", code], start_new_session=True)
        self.addCleanup(p.wait)
        for _ in range(100):  # the server is up when its socket exists
            if os.path.exists(sock):
                break
            time.sleep(0.1)
        self.assertTrue(os.path.exists(sock), "the test run never started its tmux server")
        servers = [pid for pid, q in rs.processes().items() if "-S" in q["argv"] and sock in q["argv"]]
        self.assertEqual(len(servers), 1, servers)
        self.addCleanup(lambda: [os.kill(pid, signal.SIGKILL) for pid in servers if os.path.exists("/proc/%d" % pid)])
        os.killpg(p.pid, signal.SIGKILL)
        for _ in range(100):
            if not os.path.exists(folder) and not os.path.exists("/proc/%d" % servers[0]):
                break
            time.sleep(0.1)
        self.assertFalse(os.path.exists(folder), "the folder of a killed process group was left behind")
        self.assertFalse(os.path.exists("/proc/%d" % servers[0]), "the tmux server of a killed group is still running")

    def test_a_run_that_ends_normally_closes_the_reaper(self):
        folder = tempfile.mkdtemp(prefix="prlk", dir="/tmp")
        self.addCleanup(shutil.rmtree, folder, True)
        case = unittest.TestCase()
        reap_when_killed(case, folder)
        case.doCleanups()  # waits for the reaper to end: it does not stay behind
        self.assertFalse(os.path.exists(folder))


@needs_tmux
class Launch(unittest.TestCase):
    OLD = False  # True: run through the 3.6 wrapper

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="prl", dir="/tmp")
        reap_when_killed(self, self.tmp)
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.sock = os.path.join(self.tmp, "s")
        self.fake = os.path.join(self.tmp, "fake")
        os.makedirs(self.fake)
        bindir = os.path.join(self.tmp, "bin")
        os.makedirs(bindir)
        self.claude = os.path.join(bindir, "claude")
        shutil.copy(os.path.join(HERE, "fake_claude_round.py"), self.claude)
        os.chmod(self.claude, 0o755)
        env = {"PAI_ROUND_CLAUDE": self.claude, "PAI_ROUND_SHELL": shutil.which("bash"), "FAKE_ROUND_DIR": self.fake,
               "HOME": self.tmp, "PAI_SWARM_TMUX": shutil.which("tmux")}
        if getattr(self, "OLD", False):
            env["PAI_SWARM_TMUX"] = fake_tmux_36(bindir)
        self.old_tmux = tmux_version(env["PAI_SWARM_TMUX"]) < (3, 8)
        old = {k: os.environ.get(k) for k in env}
        os.environ.update(env)
        self.addCleanup(lambda: [os.environ.pop(k, None) if v is None else os.environ.__setitem__(k, v) for k, v in old.items()])
        self.addCleanup(self.kill_fakes)
        self.tmux = rc.Tmux(self.sock)  # after the environment: the tmux server inherits it
        self.addCleanup(lambda: subprocess.run(self.tmux.base + ["kill-server"], capture_output=True))
        self.wt = os.path.join(self.tmp, "wt")
        os.makedirs(self.wt)
        work = os.path.join(self.tmp, "work", "alpha")
        os.makedirs(work)
        self.prompt_file = os.path.join(work, "prompt.txt")
        with open(self.prompt_file, "w", encoding="utf-8") as f:
            f.write(PROMPT)
        self.ln = {"name": "alpha", "worktree": self.wt, "tmux_target": "r9:alpha", "session_name": "W R9 alpha",
                   "work_dir": work, "handoff_dir": os.path.join(self.tmp, "inbox", "alpha"),
                   "prompt_file": self.prompt_file, "prompt_sha256": rnd.sha256_file(self.prompt_file)}
        self.r = {"round": "R9", "project": "w", "lanes": [self.ln]}
        self.lines = []

    def kill_fakes(self):
        for pid, p in rs.processes().items():
            if p["argv"][1:2] == [self.claude] or (p["argv"][:1] == [self.claude]):
                try:
                    os.kill(pid, signal.SIGKILL)
                except OSError:
                    pass

    def behave(self, **kw):
        with open(os.path.join(self.fake, "behavior.json"), "w") as f:
            json.dump(kw, f)

    def jsonl(self, name):
        try:
            with open(os.path.join(self.fake, name)) as f:
                return [json.loads(l) for l in f]
        except FileNotFoundError:
            return []

    def launch(self, write=True, paste=False, wait=10.0):
        return rl.launch(self.r, self.ln, write, paste, wait, self.lines.append, tmux=self.tmux)

    def wait_until(self, fn, timeout=10.0):
        deadline = time.time() + timeout
        while time.time() < deadline:
            if fn():
                return True
            time.sleep(0.1)
        return False

    def test_preview_starts_nothing(self):
        self.assertEqual(self.launch(write=False), 0)
        text = "\n".join(self.lines)
        self.assertIn("--remote-control --name", text)
        self.assertIn("W R9 alpha", text)
        self.assertIn("-lc", text)
        self.assertIn("new session", text)
        self.assertFalse(self.tmux.has_session("r9"))

    def test_start_once_in_the_worktree_with_a_login_shell(self):
        self.assertEqual(self.launch(), 0, self.lines)
        starts = self.jsonl("starts.jsonl")
        self.assertEqual(len(starts), 1)
        self.assertEqual(starts[0]["argv"], ["--remote-control", "--name", "W R9 alpha",
                                             "--add-dir", self.ln["work_dir"],
                                             "--settings", os.path.join(self.ln["work_dir"], "guard-settings.json")])  # R7-RUL-029: no LANES.toml, existing folders only
        self.assertEqual(os.path.realpath(starts[0]["cwd"]), os.path.realpath(self.wt))
        self.assertEqual(self.launch(), 0)
        self.assertIn("already running", "\n".join(self.lines))
        self.assertEqual(len(self.jsonl("starts.jsonl")), 1)
        row = rs.lane_status(self.ln, self.tmux, rs.processes())
        self.assertEqual((row["state"], row["agent_name"], row["name_ok"]), ("idle", "W R9 alpha", True))

    def test_prompt_is_pasted_once_bracketed_then_entered(self):
        self.assertEqual(self.launch(paste=True), 0, self.lines)
        self.assertTrue(self.wait_until(lambda: self.jsonl("received.jsonl")))
        got = self.jsonl("received.jsonl")
        self.assertEqual(len(got), 1)
        self.assertTrue(got[0]["bracketed"])
        self.assertEqual(got[0]["text"].replace("\r", "\n"), PROMPT.rstrip("\n"))
        rec = rl.load_records(self.ln)["entries"]
        self.assertEqual([e["state"] for e in rec.values()], ["sent"])
        how = list(rec.values())[0]["bracketed_by"]
        if self.old_tmux:  # below 3.8: inferred from the program, and said so
            self.assertTrue(how.startswith("inferred from the command name"), how)
            self.assertIsNone(list(rec.values())[0]["bracketed"])
        else:
            self.assertEqual(how, "reported by tmux")
        # again: the record is final, nothing is pasted twice
        self.assertEqual(self.launch(paste=True), 1)
        self.assertIn("NOT SENT: this prompt was already sent", "\n".join(self.lines))
        time.sleep(0.8)
        self.assertEqual(len(self.jsonl("pasted.jsonl")), 1)

    def test_trust_dialog_is_reported_never_answered_never_pasted_into(self):
        self.behave(trust=True)
        self.assertEqual(self.launch(paste=True), 1)
        text = "\n".join(self.lines)
        self.assertIn("TRUST", text)
        self.assertIn("pai never answers it", text)
        time.sleep(0.5)
        self.assertEqual(self.jsonl("pasted.jsonl"), [])
        self.assertEqual(self.jsonl("received.jsonl"), [])
        self.assertEqual(rl.load_records(self.ln)["entries"], {})
        # a direct delivery is refused as well, and records nothing
        self.lines.clear()
        self.assertEqual(rl.deliver(self.tmux, self.ln, "1", "next", wait=0.5, log=self.lines.append), 1)
        self.assertIn("folder-trust dialog is on screen", "\n".join(self.lines))
        self.assertEqual(rl.load_records(self.ln)["entries"], {})
        row = rs.lane_status(self.ln, self.tmux, rs.processes())
        self.assertEqual(row["state"], "blocked-on-dialog")  # still waiting for the owner

    def test_an_unknown_record_is_never_resent(self):
        self.assertEqual(self.launch(), 0)
        key = "prompt:" + rnd.sha256_bytes(PROMPT.encode("utf-8"))[:16]
        rl.save_record(self.ln, key, state="unknown", why="test")
        self.assertEqual(rl.paste_lane_prompt(self.tmux, self.ln, 2.0, self.lines.append), 1)
        self.assertIn("never repeated", "\n".join(self.lines))
        self.assertEqual(self.jsonl("pasted.jsonl"), [])

    def test_a_changed_prompt_file_is_not_pasted(self):
        self.assertEqual(self.launch(), 0)
        with open(self.prompt_file, "a", encoding="utf-8") as f:
            f.write("tampered\n")
        self.assertEqual(rl.paste_lane_prompt(self.tmux, self.ln, 2.0, self.lines.append), 1)
        self.assertIn("changed since pai round new rendered it", "\n".join(self.lines))

    def test_an_old_claude_is_not_started(self):
        """PAIR47 P46CA-002: the window launch asks `claude --version` (preview too) and starts nothing below 2.1.295."""
        os.environ["FAKE_CLAUDE_VERSION"] = "2.1.290 (Claude Code)"
        self.addCleanup(os.environ.pop, "FAKE_CLAUDE_VERSION", None)
        for write in (False, True):
            self.lines = []
            self.assertEqual(self.launch(write=write, wait=1.0), 1, self.lines)
            self.assertIn("REFUSED: Claude Code 2.1.290 is too old", "\n".join(self.lines))
        self.assertFalse(os.path.exists(os.path.join(self.fake, "starts.jsonl")))
        self.assertFalse(os.path.exists(os.path.join(self.ln["work_dir"], "guard-settings.json")))

    def login_claudes(self, path_dir, login_dir):
        """PAIR48 P48A-001: `claude` found by name. PATH_DIR on this process's PATH, LOGIN_DIR on the login shell's (its
        ~/.bash_profile sets PATH whole); None: no claude there. No folder of the machine's own PATH that has a claude."""
        os.environ.pop("PAI_ROUND_CLAUDE", None)  # setUp's cleanup puts it back
        path0 = os.environ["PATH"]
        self.addCleanup(os.environ.__setitem__, "PATH", path0)
        clean = ":".join(x for x in path0.split(":") if x and not os.path.exists(os.path.join(x, "claude")))
        os.environ["PATH"] = ":".join(x for x in (path_dir, clean) if x)
        with open(os.path.join(self.tmp, ".bash_profile"), "w") as f:
            f.write("export PATH=%s\n" % shlex.quote(":".join(x for x in (login_dir, clean) if x)))

    def stand_in(self, name, version, first=""):
        """A claude in its own folder: `--version` prints FIRST (a wrapper's own line) and VERSION; else it writes its
        name to <tmp>/which and runs the fake claude."""
        d = os.path.join(self.tmp, name)
        os.makedirs(d)
        p = os.path.join(d, "claude")
        with open(p, "w") as f:
            f.write("#!/bin/bash\nif [ \"$1\" = --version ]; then %secho '%s (Claude Code)'; exit 0; fi\n"
                    "echo %s >> %s\nexec %s %s \"$@\"\n" % (first, version, name, shlex.quote(os.path.join(self.tmp, "which")),
                                                        shlex.quote(sys.executable), shlex.quote(self.claude)))
        os.chmod(p, 0o755)
        return d

    def started(self):
        try:
            with open(os.path.join(self.tmp, "which")) as f:
                return f.read().split()
        except FileNotFoundError:
            return []

    def test_the_claude_of_the_login_shell_is_asked_not_this_one(self):
        """P48A-001: an old claude in the login shell and a new one on this PATH: the window would start the old one."""
        self.login_claudes(self.stand_in("new", "2.1.332"), self.stand_in("old", "2.1.294"))
        for write in (False, True):
            self.lines = []
            self.assertEqual(self.launch(write=write, wait=1.0), 1, self.lines)
            self.assertIn("REFUSED: Claude Code 2.1.294 is too old", "\n".join(self.lines))
        self.assertEqual(self.started(), [])
        self.assertFalse(self.tmux.has_session("r9"))

    def test_no_claude_on_this_path_but_in_the_login_shell(self):
        """P48A-001: `ssh host` gives PAI a PATH without claude; the login shell of the window has a new one: it starts."""
        self.login_claudes(None, self.stand_in("new", "2.1.332"))
        self.assertEqual(self.launch(wait=4.0), 0, self.lines)
        self.assertIn("claude   Claude Code 2.1.295 or newer", "\n".join(self.lines))
        self.assertTrue(self.wait_until(lambda: self.started() == ["new"]), self.started())

    def test_no_claude_anywhere(self):
        self.login_claudes(None, None)
        self.assertEqual(self.launch(wait=1.0), 1, self.lines)
        text = "\n".join(self.lines)
        self.assertIn("REFUSED: could not tell which Claude Code this is: `claude` not found by the login shell", text)
        self.assertIn("install it", text)
        self.assertEqual(self.started(), [])
        self.assertFalse(self.tmux.has_session("r9"))

    def test_a_wrapper_that_prints_a_line_before_the_version(self):
        """P48A-003: a wrapper (nvm, a version manager) prints a line of its own before claude's answer."""
        self.login_claudes(None, self.stand_in("wrapper", "2.1.332", first="echo 'using node 22'; "))
        self.assertEqual(self.launch(wait=4.0), 0, self.lines)
        self.assertTrue(self.wait_until(lambda: self.started() == ["wrapper"]), self.started())

    def test_a_claude_that_exits_at_once_is_not_reported_as_started(self):
        """P29B-007: `launch --write` used to end with exit code 0 and "state exited" when claude died right after the
        start (not signed in, wrong command): the caller's `&&` went on as if the lane were up."""
        with open(self.claude, "w") as f:
            f.write("#!/bin/sh\n[ \"$1\" = --version ] && { echo '2.1.332 (Claude Code)'; exit 0; }\nexit 1\n")  # past the version check
        saved = rl.START_SEEN
        rl.START_SEEN = 0.5
        self.addCleanup(setattr, rl, "START_SEEN", saved)
        self.assertEqual(self.launch(wait=3.0), 1, self.lines)
        text = "\n".join(self.lines)
        self.assertIn("NOT RUNNING", text)
        self.assertIn("exited", text)

    def test_a_started_claude_is_not_reported_as_not_running_with_wait_zero(self):
        """`--wait 0` skips the wait for the input box, not the look at the pane: a lane that did start must not be
        judged by the row taken before the start (no window then), which printed NOT RUNNING and returned 1."""
        self.assertEqual(self.launch(wait=0.0), 0, self.lines)
        self.assertNotIn("NOT RUNNING", "\n".join(self.lines))

    def test_a_shell_only_window_is_respawned(self):
        self.assertEqual(self.launch(), 0)
        pid = self.jsonl("starts.jsonl")[0]["pid"]
        os.kill(pid, signal.SIGTERM)
        self.assertTrue(self.wait_until(lambda: rs.lane_status(self.ln, self.tmux, rs.processes())["state"] == "exited"))
        self.assertEqual(self.launch(), 0, self.lines)
        self.assertIn("respawn", "\n".join(self.lines))
        self.assertEqual(len(self.jsonl("starts.jsonl")), 2)

    def test_next_builds_and_sends_a_short_message(self):
        cp = os.path.join(self.ln["handoff_dir"], "cp-B")
        os.makedirs(cp)
        with open(os.path.join(cp, "RESTART.md"), "w", encoding="utf-8") as f:
            f.write("# RESTART\n\n有意停在 cp-B，下一个是 R9-ALP-025。\n")
        msg, nid, path = rl.next_message(self.r, self.ln)
        self.assertEqual(nid, "R9-ALP-025")
        self.assertIn(path, msg)
        self.assertIn("cp-B", msg)
        self.assertLess(len(msg), 400)
        self.assertEqual(self.launch(), 0)
        self.assertEqual(rl.deliver(self.tmux, self.ln, msg, "next", enter=False, wait=5, log=self.lines.append), 0)
        self.assertTrue(self.wait_until(lambda: self.jsonl("pasted.jsonl")))
        self.assertEqual(self.jsonl("received.jsonl"), [])  # typed, not submitted
        self.assertEqual([e["state"] for e in rl.load_records(self.ln)["entries"].values()], ["typed"])

    def test_next_without_restart(self):
        with self.assertRaises(rnd.RoundError) as c:
            rl.next_message(self.r, self.ln)
        # P33B: a lane that never started has nothing to resume from; the message must say what to do instead
        self.assertIn("pai round launch %s" % self.ln["name"], str(c.exception))


class LaunchTmux36(Launch):
    OLD = True


class NextAndNotes(unittest.TestCase):
    """pai-101 (A7): `pai round next` says on stderr that the lane has review notes its message does not carry;
    stdout stays the message alone."""

    def next_output(self, notes, round_note=False):
        tmp = tempfile.mkdtemp(prefix="prn")
        self.addCleanup(shutil.rmtree, tmp, True)
        folder = os.path.join(tmp, "Agent Inbox", "R9")
        cp = os.path.join(folder, "alpha", "cp-B")
        os.makedirs(cp)
        with open(os.path.join(cp, "RESTART.md"), "w", encoding="utf-8") as f:
            f.write("# RESTART\n\nnext R9-ALP-025\n")
        if notes:
            nd = os.path.join(folder, "_notes", "alpha", "cp-B")
            os.makedirs(nd)
            with open(os.path.join(nd, "20261203T000000Z-1.md"), "w") as f:
                f.write("---\nformat: pai-review-note/1\nlane: alpha\ncheckpoint: cp-B\nauthor: owner\n"
                        "at: 2026-12-03T00:00:00Z\n---\n\nname the test\n")
        if round_note:
            import review_notes
            os.makedirs(folder, exist_ok=True)
            review_notes.write_round_note(folder, "no new features")
        r = {"round": "R9", "project": "w", "_path": os.path.join(folder, "ROUND.json"),
             "lanes": [{"name": "alpha", "handoff_dir": os.path.join(folder, "alpha"), "work_dir": tmp}]}
        a = type("A", (), {"cmd": "next", "lane": "alpha", "send": False})()
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stderr(err):
            self.assertEqual(rl.main(a, r, {}, out), 0)
        return folder, out.getvalue(), err.getvalue()

    def test_open_notes_are_named_beside_the_message(self):
        folder, out, err = self.next_output(True)
        self.assertEqual(len(out.strip().splitlines()), 1, out)
        self.assertNotIn("review note", out)
        self.assertIn("1 open review note(s) for lane alpha are not in this message", err)
        self.assertIn("pai agents notes draft %s alpha" % shlex.quote(folder), err)

    def test_open_notes_on_the_whole_round_are_named_too(self):  # A7
        folder, out, err = self.next_output(False, round_note=True)
        self.assertNotIn("review note", out)
        self.assertIn("1 open note(s) on the whole round", err)
        self.assertIn("pai agents notes draft %s _round" % shlex.quote(folder), err)

    def test_no_notes_no_line(self):
        self.assertEqual(self.next_output(False)[2], "")


class Bracketing(unittest.TestCase):
    """rl.bracketing() decides without a pane: tmux's answer when it has one, else the program."""
    def decide(self, flag, cmd, agent_pid=None, allow=False):
        old = rl.panes.info, rl.pane_command
        self.addCleanup(lambda: (setattr(rl.panes, "info", old[0]), setattr(rl, "pane_command", old[1])))
        rl.panes.info = lambda tmux, pane: {"bracketed": flag}
        rl.pane_command = lambda tmux, pane: cmd
        return rl.bracketing(None, "%1", {"agent_pid": agent_pid}, allow)

    def test_tmux_38_answer_is_used_as_is(self):
        self.assertEqual(self.decide(True, "bash"), (False, "reported by tmux"))
        self.assertFalse(self.decide(False, "claude")[0])  # tmux says off: refused even for claude
        self.assertTrue(self.decide(False, "claude", allow=True)[0])

    def test_below_38_claude_node_codex_are_inferred(self):
        for cmd in ("claude", "node", "codex"):
            ok, how = self.decide(None, cmd)
            self.assertTrue(ok)
            self.assertIn("inferred from the command name (pane_current_command=%s" % cmd, how)
        ok, how = self.decide(None, "bash", agent_pid=4242)  # pai round launch: claude under a login shell
        self.assertTrue(ok)
        self.assertIn("Claude process pid 4242", how)

    def test_below_38_other_programs_need_allow_unbracketed(self):
        ok, why = self.decide(None, "vim")
        self.assertFalse(ok)
        self.assertIn("--allow-unbracketed", why)
        ok, how = self.decide(None, "vim", allow=True)
        self.assertTrue(ok)
        self.assertTrue(how.startswith("--allow-unbracketed"))

    def test_the_wrapper_reports_36(self):
        if not shutil.which("tmux"):
            self.skipTest("needs tmux")
        import tempfile as tf
        d = tf.mkdtemp(prefix="prl36", dir="/tmp")
        self.addCleanup(shutil.rmtree, d, True)
        self.assertEqual(tmux_version(fake_tmux_36(d)), (3, 6))


if __name__ == "__main__":
    unittest.main()
