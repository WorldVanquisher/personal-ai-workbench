"""pai round pause / resume (A18): dispatch is refused while a round is paused, the lanes that were already working
finish and are collected, `status --watch` holds and comes back, both commands are idempotent, `status --json` carries
the pause fields, and `--now` goes through `pai round stop`'s own checks. Temporary folders; the tmux cases use an
isolated tmux server and the fake claude of the launch tests."""
import contextlib
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.dirname(HERE))
sys.path.insert(0, os.path.dirname(os.path.dirname(HERE)))
import rc  # noqa: E402
import round as rnd  # noqa: E402
import round_board  # noqa: E402
import round_headless  # noqa: E402
import round_pause  # noqa: E402
import round_launch as rl  # noqa: E402
import round_report  # noqa: E402
import round_status as rs  # noqa: E402
import round_collect as rcl  # noqa: E402
import test_round_launch as _tl  # noqa: E402  (module import: its tests are not collected twice)

DF1 = os.path.join(HERE, "fixtures", "df1")
FIELDS = ("paused", "paused_at", "pending", "done", "resume_plan")
ROUND_ENV = ("PAI_ROUND", "PAI_ROUND_HOME", "PAI_ROUND_CONFIG", "VAULT", "PAI_ROUND_TMUX_SOCKET")


def clear_env(case, **extra):
    """The round variables of whoever runs the tests are dropped; HOME and `extra` are set; all restored."""
    patcher = mock.patch.dict(os.environ)
    patcher.start()
    case.addCleanup(patcher.stop)
    for k in ROUND_ENV:
        os.environ.pop(k, None)
    os.environ.update(extra)


def cli(*argv):
    """(exit code, stdout, stderr) of `pai round ARGV`."""
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = rnd.main(list(argv))
    return code, out.getvalue(), err.getvalue()


def seal_fixture(ln, name="cp-A"):
    shutil.copytree(os.path.join(DF1, "dispersion-cp-A"), os.path.join(ln["handoff_dir"], name))


def queue_fixture(ln, **states):
    """The lane's work queue: one item per keyword, in the state given (todo, doing, done)."""
    path = os.path.join(ln["work_dir"], "queue")
    ids = {k: "R9-ABC-%03d" % i for i, k in enumerate(states, 1)}
    with open(path, "w") as f:
        json.dump({"items": [{"id": i} for i in ids.values()]}, f)
    with open(path + ".log", "w") as f:
        for k, state in states.items():
            f.write(json.dumps({"event": "state", "id": ids[k], "state": state}) + "\n")


class Files(unittest.TestCase):
    """No Claude: a round on disk whose lanes have no tmux window."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="prz")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        server = rc.Tmux(os.path.join(self.tmp, "s"))
        if server.bin:  # a regressed refusal of an interactive launch would leave this test's tmux server behind
            self.addCleanup(lambda: subprocess.run(server.base + ["kill-server"], capture_output=True))
        no_claude = os.path.join(self.tmp, "no-claude")  # answers the version check before a launch, starts nothing (exit 1)
        with open(no_claude, "w") as f:
            f.write("#!/bin/sh\n[ \"$1\" = --version ] && { echo '2.1.332 (Claude Code)'; exit 0; }\nexit 1\n")
        os.chmod(no_claude, 0o755)
        clear_env(self, HOME=self.tmp, PAI_ROUND_TMUX_SOCKET=os.path.join(self.tmp, "s"),
                  PAI_ROUND_CLAUDE=no_claude)  # a regressed refusal must not start a real one
        vault = os.path.join(self.tmp, "vault")
        state = os.path.join(vault, "Agent Inbox", "R9")
        os.makedirs(state)
        lanes = []
        for name in ("alpha", "beta"):
            work = os.path.join(self.tmp, "work", name)
            wt = os.path.join(self.tmp, "wt", name)
            os.makedirs(work)
            os.makedirs(wt)
            prompt = os.path.join(work, "prompt.txt")
            with open(prompt, "w", encoding="utf-8") as f:
                f.write("线名：%s。\n" % name)
            lanes.append({"name": name, "worktree": wt, "branch": "worker/R9/" + name, "tmux_target": "r9:" + name,
                          "session_name": "W R9 " + name, "work_dir": work, "handoff_dir": os.path.join(state, name),
                          "prompt_file": prompt, "prompt_sha256": rnd.sha256_file(prompt)})
        self.path = os.path.join(state, "ROUND.json")
        rnd.write_atomic(self.path, rnd.dump_round({
            "format": "pai-round", "version": 1, "round": "R9", "project": "w", "base_sha": "0" * 40, "repo": self.tmp,
            "vault": vault, "state_dir": state, "work_root": os.path.join(self.tmp, "work"), "status": "open",
            "lanes": lanes}))
        self.message = os.path.join(self.tmp, "m.txt")
        with open(self.message, "w") as f:
            f.write("do the next item\n")

    def load(self):
        return rnd.load_round(self.path)

    def bytes(self):
        with open(self.path, "rb") as f:
            return f.read()

    def log_lines(self):
        return round_board.log_entries(self.load(), 100)

    def ok(self, *argv):
        code, out, err = cli(*argv)
        self.assertEqual(code, 0, out + err)
        return out

    def pause(self, *extra):
        return self.ok("pause", self.path, "--write", *extra)

    def resume(self):
        return self.ok("resume", self.path, "--write")

    def status_json(self):
        return json.loads(self.ok("status", self.path, "--json"))

    # -- preview ---------------------------------------------------------------
    def test_pause_without_write_changes_nothing(self):
        before = self.bytes()
        out = self.ok("pause", self.path)
        self.assertIn("preview", out)
        self.assertEqual(self.bytes(), before)
        self.assertEqual(self.log_lines(), [])

    def test_resume_without_write_changes_nothing(self):
        self.pause()
        before = self.bytes()
        out = self.ok("resume", self.path)
        self.assertIn("preview", out)
        self.assertEqual(self.bytes(), before)
        self.assertEqual(len(self.log_lines()), 1)

    # -- the record and status -------------------------------------------------
    def test_status_json_carries_the_fields_of_a_round_never_paused(self):
        d = self.status_json()
        self.assertEqual([d[k] for k in FIELDS], [False, None, [], [], []])

    def test_status_json_and_text_after_pause(self):
        seal_fixture(self.load()["lanes"][0])
        self.pause()
        d = self.status_json()
        for k in FIELDS:
            self.assertIn(k, d)
        self.assertTrue(d["paused"])
        self.assertRegex(d["paused_at"], r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ$")
        self.assertEqual(d["pending"], [])
        self.assertEqual([(x["lane"], x["checkpoint"]) for x in d["done"]], [("alpha", "cp-A")])
        self.assertEqual([(x["lane"], x["action"]) for x in d["resume_plan"]], [("alpha", "accept"), ("beta", "start")])
        self.assertEqual(d["resume_plan"][1]["commands"], ["pai round launch beta --paste-prompt --write"])
        rec = self.load()["pause"]
        for k in FIELDS:
            self.assertIn(k, rec)
        self.assertIn("PAUSED since %s" % d["paused_at"], self.ok("status", self.path))

    def test_resume_clears_the_pause_and_prints_the_recorded_order(self):
        seal_fixture(self.load()["lanes"][1])
        self.pause()
        out = self.resume()
        self.assertLess(out.index("pai round collect --accept --lane beta"), out.index("pai round launch alpha"))
        d = self.status_json()
        self.assertEqual([d[k] for k in FIELDS], [False, None, [], [], []])
        self.assertIn("resumed_at", self.load()["pause"])
        self.assertNotIn("PAUSED", self.ok("status", self.path))

    # -- idempotence -----------------------------------------------------------
    def test_pause_twice_writes_one_record(self):
        self.pause()
        before = self.bytes()
        out = self.pause()
        self.assertIn("already paused", out)
        self.assertEqual(self.bytes(), before)
        self.assertEqual(len(self.log_lines()), 1)
        out = self.pause("--now")  # nothing runs, so there is nothing to stop and nothing to record
        self.assertEqual(self.bytes(), before)
        self.assertEqual(len(self.log_lines()), 1)

    def test_resume_twice_and_resume_of_a_round_never_paused(self):
        before = self.bytes()
        self.assertIn("not paused", self.resume())
        self.assertEqual(self.bytes(), before)
        self.pause()
        self.resume()
        before = self.bytes()
        self.assertIn("not paused", self.resume())
        self.assertEqual(self.bytes(), before)
        self.assertEqual(len(self.log_lines()), 2)

    def test_a_finished_lane_is_continued_only_when_work_is_left(self):
        alpha, beta = self.load()["lanes"]
        seal_fixture(alpha, "cp-final")
        seal_fixture(beta, "cp-final")
        with open(os.path.join(beta["work_dir"], "queue"), "w") as f:
            json.dump({"items": [{"id": "R9-ABC-001"}]}, f)  # one item still todo
        self.pause()
        plan = {s["lane"]: s for s in self.load()["pause"]["resume_plan"]}
        self.assertEqual(plan["alpha"]["commands"], ["pai round collect --accept --lane alpha"])
        self.assertIn("pai round launch beta --write", plan["beta"]["commands"])
        self.assertIn("1 item(s) still todo", plan["beta"]["why"])

    def test_a_closed_round_cannot_be_paused(self):
        r = self.load()
        r["status"] = "closed"
        rnd.write_atomic(self.path, rnd.dump_round(r))
        code, out, err = cli("pause", self.path, "--write")
        self.assertEqual(code, 1, out + err)
        self.assertIn("closed", err)
        self.assertNotIn("pause", self.load())

    # -- refusals --------------------------------------------------------------
    def assert_refused(self, *argv):
        before = self.bytes()
        code, out, err = cli(*argv)
        self.assertEqual(code, 1, "%s: %s%s" % (argv, out, err))
        self.assertIn("REFUSED: round R9 is paused", err)
        self.assertIn("pai round resume --write", err)
        self.assertEqual(self.bytes(), before)
        return out

    def test_commands_that_open_new_work_are_refused(self):
        with open(os.path.join(self.load()["lanes"][0]["work_dir"], "RESTART.md"), "w") as f:
            f.write("下一个是 R9-ABC-001\n")
        self.pause()
        f = ("--round-file", self.path)
        self.assert_refused("launch", "alpha", "--write", *f)
        self.assert_refused("launch", "alpha", "--paste-prompt", "--write", *f)
        self.assert_refused("launch", "alpha", "--headless", "--max-budget-usd", "1", "--write", *f)
        self.assert_refused("inject", "alpha", "--file", self.message, *f)
        self.assert_refused("inject", "alpha", "--file", self.message, "--no-enter", *f)
        out = self.assert_refused("next", "alpha", "--send", *f)
        self.assertIn("R9-ABC-001", out)  # the message is still printed; only sending is refused

    @_tl.needs_tmux  # the preview of an interactive launch looks for tmux first (env-matrix nogit has none)
    def test_reading_and_previews_still_work_and_say_so(self):
        with open(os.path.join(self.load()["lanes"][0]["work_dir"], "RESTART.md"), "w") as f:
            f.write("下一个是 R9-ABC-001\n")
        self.pause()
        before = self.bytes()
        f = ("--round-file", self.path)
        self.assertIn("paused", self.ok("launch", "alpha", *f))
        self.assertIn("paused", self.ok("launch", "alpha", "--headless", "--max-budget-usd", "1", *f))
        code, out, err = cli("inject", "alpha", "--file", self.message, "--dry-run", *f)
        self.assertNotIn("REFUSED", err)
        self.assertIn("paused", out)
        self.assertIn("R9-ABC-001", self.ok("next", "alpha", *f))
        self.ok("status", self.path)
        self.ok("collect", self.path)
        self.ok("budget", self.path, "--no-write")
        self.assertEqual(self.bytes(), before)

    def test_dispatch_works_again_after_resume(self):
        self.pause()
        self.resume()
        code, out, err = cli("inject", "alpha", "--file", self.message, "--round-file", self.path, "--wait", "0")
        self.assertNotIn("paused", out + err)
        self.assertIn("does not exist", out)  # refused for the ordinary reason: no tmux window here

    def test_report_and_brief_say_paused(self):
        self.pause()
        r = self.load()
        lines = round_report.lines(r)
        self.assertLessEqual(len(lines), round_report.LIMIT)
        self.assertTrue(lines[1].startswith("PAUSED since "), lines)
        self.assertIn("pai round resume --write", lines[-1])
        self.assertIn("PAUSED since", round_board.brief(r)[0])
        self.assertIn("PAUSED since", round_board.board_block(r, rs.status(r)))
        self.resume()
        self.assertNotIn("PAUSED", "\n".join(round_report.lines(self.load())))
        self.assertNotIn("PAUSED since", round_board.brief(self.load())[0])
        self.assertNotIn("PAUSED since", round_board.board_block(self.load(), rs.status(self.load())))

    def test_new_does_not_overwrite_a_paused_round(self):
        self.pause()
        r = self.load()
        plan = {"round": {k: v for k, v in r.items() if not k.startswith("_")}, "missing": [], "actions": []}
        with self.assertRaises(rnd.RoundError) as cm:
            rnd.apply_new(plan, lambda s: None)
        self.assertIn("REFUSED: round R9 is paused", str(cm.exception))
        self.assertTrue(self.load()["pause"]["paused"])

    def test_a_writer_that_read_the_round_earlier_keeps_the_pause_on_disk(self):
        stale = self.load()
        self.pause()
        rnd.write_round(self.path, stale)
        self.assertTrue(self.load()["pause"]["paused"])
        paused = self.load()
        self.resume()
        rnd.write_round(self.path, paused)
        self.assertFalse(self.load()["pause"]["paused"])

    # -- what counts as working, and who writes the record ------------------------
    def headless_going(self, name="alpha"):
        held = round_headless.lock(rnd.lane(self.load(), name))
        self.addCleanup(held.close)

    def test_a_headless_run_going_is_pending(self):
        self.headless_going()
        self.pause("--no-stop-message")
        self.assertEqual([(x["lane"], x["state"]) for x in self.load()["pause"]["pending"]], [("alpha", "headless run")])

    def test_a_headless_lane_that_handed_in_is_accepted_not_restarted(self):
        # alpha ran headless, ended cleanly and left DONE; beta has not started. Resuming must not tell the owner to run alpha again.
        r = self.load()
        alpha = rnd.lane(r, "alpha")
        alpha["events"] = [{"kind": "headless-start"}, {"kind": "headless", "exit": 0, "cost_usd": 0.25}]
        alpha["headless"] = {"runs": 1}
        os.makedirs(alpha["handoff_dir"])
        with open(os.path.join(alpha["handoff_dir"], "DONE"), "w") as f:
            f.write("2026-12-13T06:00:00\n")
        rnd.write_round(self.path, r)
        said = self.pause("--no-stop-message")
        plan = {s["lane"]: s for s in self.load()["pause"]["resume_plan"]}
        self.assertEqual(plan["alpha"]["action"], "accept", plan["alpha"])
        self.assertNotIn("--headless", " ".join(plan["alpha"]["commands"]))
        self.assertEqual([x["lane"] for x in self.load()["pause"]["done"]], ["alpha"])
        self.assertIn("finished and sealed: alpha", said)

    def test_now_lists_a_headless_run_as_not_stopped(self):
        self.headless_going()
        code, out, err = cli("pause", self.path, "--now", "--write", "--no-stop-message")
        self.assertEqual(code, 1, out + err)
        self.assertIn("NOT STOPPED: lane alpha has a headless run going", out)
        self.assertIn("NOT STOPPED: session(s) still open: alpha", out)

    def test_a_pause_that_read_the_round_before_another_pause_writes_nothing(self):
        self.headless_going()
        stale = self.load()  # read before the other pause, as a second command holds it
        self.pause("--no-stop-message")
        before, said = self.bytes(), []
        self.assertEqual(round_pause.pause(stale, write=True, log=said.append), 0, said)
        self.assertIn("another pause came first", "\n".join(said))
        self.assertEqual((self.bytes(), len(self.log_lines())), (before, 1), said)

    def test_a_record_that_appears_before_the_write_is_not_replaced(self):
        # a writer that does not take the dispatch lock (an older PAI): only the check under ROUND.json's own lock sees it
        real = round_pause._plan_lines

        def other(*a, **k):
            cur = self.load()
            cur["pause"] = {"paused": True, "paused_at": "2026-01-01T00:00:00Z", "mode": "finish-block",
                            "resume_plan": [], "stopped": []}
            rnd.write_atomic(self.path, rnd.dump_round(cur))
            return real(*a, **k)

        with mock.patch.object(round_pause, "_plan_lines", other):
            round_pause.pause(self.load(), write=True, log=lambda s: None, stop_message=False)
        self.assertEqual(self.load()["pause"]["paused_at"], "2026-01-01T00:00:00Z")

    def test_the_record_is_written_under_the_lock_of_round_json(self):
        code = ("import fcntl, sys, time\n"
                "f = open(sys.argv[1], 'a')\n"
                "fcntl.flock(f, fcntl.LOCK_EX)\n"
                "print('held', flush=True)\n"
                "time.sleep(60)\n")
        p = subprocess.Popen([sys.executable, "-B", "-c", code, self.path + ".lock"], stdout=subprocess.PIPE)
        self.addCleanup(lambda: (p.kill(), p.wait(), p.stdout.close()))
        self.assertEqual(p.stdout.readline().strip(), b"held")
        before, writing, real = self.bytes(), threading.Event(), round_pause._plan_lines

        def planned(*a, **k):  # the last thing before the record is written
            real(*a, **k)
            writing.set()

        with mock.patch.object(round_pause, "_plan_lines", planned):
            t = threading.Thread(target=round_pause.pause, args=(self.load(),),
                                 kwargs={"write": True, "log": lambda s: None, "stop_message": False}, daemon=True)
            t.start()
            self.assertTrue(writing.wait(30))
            t.join(1.5)
        self.assertEqual((t.is_alive(), self.bytes()), (True, before), "pause wrote ROUND.json without its lock")
        p.kill()
        t.join(30)
        self.assertFalse(t.is_alive())
        self.assertTrue(self.load()["pause"]["paused"])

    # -- where a person sees the pause -------------------------------------------
    def test_status_text_shows_what_is_finished_and_the_order_to_resume_in(self):
        seal_fixture(self.load()["lanes"][0])
        self.assertNotIn("resume order", self.ok("status", self.path))
        self.pause()
        out = self.ok("status", self.path)
        self.assertIn("finished: alpha (cp-A)", out)
        self.assertIn("resume order: 1. accept alpha; 2. start beta", out)
        self.resume()
        self.assertNotIn("resume order", self.ok("status", self.path))

    def vault_note(self, *parts):
        with open(os.path.join(self.load()["vault"], "PAI", *parts), encoding="utf-8") as f:
            return f.read()

    def test_the_lane_notes_and_home_say_paused_until_resume(self):
        notes = (("rounds", "R9", "alpha.md"), ("rounds", "R9", "beta.md"), ("Home.md",))
        self.pause()
        self.ok("status", self.path, "--write-vault")
        for n in notes:
            self.assertIn("已暂停", self.vault_note(*n), n)
        self.assertIn("paused: true", self.vault_note("rounds", "R9", "alpha.md"))
        self.resume()
        self.ok("status", self.path, "--write-vault")
        for n in notes:
            text = self.vault_note(*n)
            self.assertNotIn("已暂停", text, n)
            self.assertNotIn("paused", text, n)

    # -- the timed refresh ------------------------------------------------------
    def test_watch_refreshes_once_then_holds_until_resume(self):
        writes, ticks = [], []

        def write_vault(r, rows, *a, **kw):
            writes.append((len(ticks), bool((r.get("pause") or {}).get("paused"))))
            return {}

        def sleep(_):
            ticks.append(1)
            if len(ticks) == 1:
                self.pause()
            if len(ticks) == 4:
                self.resume()

        import argparse
        import round_vault
        out = io.StringIO()
        with mock.patch.object(round_vault, "write_vault", write_vault):
            rnd.status_watch(argparse.Namespace(watch=1.0, round_file=self.path), out, sleep=sleep, count=6)
        # ticks 0 running, 1 the pause is noted once, 2 and 3 held, 4 and 5 running again
        self.assertEqual(writes, [(0, False), (1, True), (4, False), (5, False)], out.getvalue())
        self.assertIn("holding", out.getvalue())
        self.assertIn("resumed", out.getvalue())

    def test_watch_keeps_refreshing_a_paused_round_while_a_lane_works(self):
        writes, ticks = [], []
        self.headless_going()

        def write_vault(r, rows, *a, **kw):
            writes.append(len(ticks))
            return {}

        def sleep(_):
            ticks.append(1)
            if len(ticks) == 1:
                self.pause("--no-stop-message")

        import argparse
        import round_vault
        out = io.StringIO()
        with mock.patch.object(round_vault, "write_vault", write_vault):
            rnd.status_watch(argparse.Namespace(watch=1.0, round_file=self.path), out, sleep=sleep, count=4)
        self.assertEqual(writes, [0, 1, 2, 3], out.getvalue())
        self.assertNotIn("holding", out.getvalue())

    def test_the_round_note_in_the_vault_says_paused(self):
        self.pause()
        self.ok("status", self.path, "--write-vault")
        note = os.path.join(self.load()["vault"], "PAI", "rounds", "R9", "ROUND.md")
        with open(note, encoding="utf-8") as f:
            text = f.read()
        self.assertIn("paused: true", text)
        self.assertIn("已暂停", text)


@_tl.needs_tmux
class Live(unittest.TestCase):
    """With the fake tmux server and fake claude."""
    OLD = False
    base_setUp = _tl.Launch.setUp
    kill_fakes, behave, jsonl = _tl.Launch.kill_fakes, _tl.Launch.behave, _tl.Launch.jsonl
    launch = _tl.Launch.launch

    def wait_until(self, fn, timeout=60.0):
        """Poll fn until it holds. The default is only an upper bound, for a loaded machine (the launch tests' 10 s ran
        out at load 30 and more); a condition that holds returns at once."""
        return _tl.Launch.wait_until(self, fn, timeout)

    def setUp(self):
        clear_env(self)
        self.base_setUp()
        os.environ["PAI_ROUND_TMUX_SOCKET"] = self.sock
        vault = os.path.join(self.tmp, "vault")
        state = os.path.join(vault, "Agent Inbox", "R9")
        os.makedirs(state)
        self.path = os.path.join(state, "ROUND.json")
        self.r.update(format="pai-round", version=1, base_sha="0" * 40, vault=vault, state_dir=state,
                      work_root=os.path.join(self.tmp, "work"), status="open")
        rnd.write_atomic(self.path, rnd.dump_round(self.r))
        self.r["_path"] = self.path
        self.message = os.path.join(self.tmp, "m.txt")
        with open(self.message, "w") as f:
            f.write("one more item\n")

    def start(self, seal=False, **behavior):
        if behavior:
            self.behave(**behavior)
        if seal:
            seal_fixture(self.ln)
        self.assertEqual(self.launch(), 0, self.lines)
        self.assertTrue(self.wait_until(lambda: self.row()["state"] in ("idle", "running", "owner-draft")), self.row())
        self.lines.clear()

    def row(self):
        return rs.lane_status(self.ln, self.tmux, rs.processes())

    def load(self):
        return rnd.load_round(self.path)

    def window_gone(self):
        return rs.window(self.tmux, self.ln["tmux_target"]) is None

    def pause(self, *extra):
        # --exit-wait is how long `--now` waits for Claude to leave after /exit; it returns once the window is gone
        return cli("pause", self.path, "--write", "--wait", "1", "--exit-wait", "60", *extra)

    def status_json(self):
        code, out, err = cli("status", self.path, "--json")
        self.assertEqual(code, 0, err)
        return json.loads(out)

    def test_nothing_is_started_while_paused(self):
        self.assertEqual(self.pause()[0], 0)
        code, out, err = cli("launch", "alpha", "--write", "--round-file", self.path)
        self.assertEqual(code, 1, out + err)
        self.assertFalse(self.tmux.has_session("r9"))
        self.assertEqual(self.jsonl("starts.jsonl"), [])

    def test_a_job_running_at_pause_finishes_and_is_collected_then_resume_dispatches(self):
        self.start(hold_until_file="finish-job")  # busy until the test says so: no fixed number of seconds to race
        self.assertEqual(rl.inject(self.load(), self.ln, "the last block", log=self.lines.append, tmux=self.tmux), 0,
                         self.lines)
        self.assertTrue(self.wait_until(lambda: self.row()["state"] == "running"), self.row())
        code, out, err = self.pause("--no-stop-message")  # the stop request is tested in test_round_pause_dispatch
        self.assertEqual(code, 0, out + err)
        self.assertEqual([x["lane"] for x in self.load()["pause"]["pending"]], ["alpha"])
        self.assertEqual([x["lane"] for x in self.status_json()["pending"]], ["alpha"])
        self.assertEqual(self.row()["state"], "running", "the job is still running when the pause is on record")
        open(os.path.join(self.fake, "finish-job"), "w").close()  # the job ends
        self.assertTrue(self.wait_until(lambda: self.row()["state"] == "idle"), self.row())
        self.assertEqual([g["text"] for g in self.jsonl("received.jsonl")], ["the last block"])  # pause sent nothing
        seal_fixture(self.ln)  # what the finished worker does
        self.assertEqual(rcl.collect_lane(self.load(), self.ln, False)["sums"], "ok")
        code, out, err = cli("collect", self.path, "--write")
        self.assertEqual(code, 0, out + err)
        d = self.status_json()
        self.assertTrue(d["paused"])
        self.assertEqual((d["pending"], [x["lane"] for x in d["done"]]), ([], ["alpha"]))
        code, out, err = cli("inject", "alpha", "--file", self.message, "--round-file", self.path)
        self.assertEqual(code, 1, out + err)
        self.assertEqual(cli("resume", self.path, "--write")[0], 0)
        code, out, err = cli("inject", "alpha", "--file", self.message, "--round-file", self.path)
        self.assertEqual(code, 0, out + err)
        self.assertTrue(self.wait_until(lambda: len(self.jsonl("received.jsonl")) == 2), self.jsonl("received.jsonl"))

    def test_a_send_that_was_waiting_when_the_pause_came_sends_nothing(self):
        self.start()
        stale = self.load()  # read before the pause, as a command that is still waiting holds it
        self.assertEqual(self.pause()[0], 0)
        self.assertEqual(rl.deliver(self.tmux, self.ln, "late", "inject", wait=1.0, log=self.lines.append, r=stale), 1)
        self.assertIn("paused", "\n".join(self.lines))
        self.assertEqual(rl.paste_lane_prompt(self.tmux, self.ln, 1.0, self.lines.append, r=stale), 1)
        time.sleep(0.3)
        self.assertEqual(self.jsonl("pasted.jsonl"), [])
        self.assertEqual(rl.load_records(self.ln)["entries"], {})

    def test_a_lane_that_never_got_its_prompt_is_given_it_on_resume(self):
        self.behave()
        self.assertEqual(self.launch(), 0, self.lines)
        self.assertTrue(self.wait_until(lambda: self.row()["state"] == "idle"), self.row())
        with mock.patch.object(rs, "screen_flags", lambda screen: {"fresh": True, "update": False}):
            self.assertEqual(self.pause()[0], 0)
        self.assertEqual(self.load()["pause"]["resume_plan"][0]["commands"], ["pai round launch alpha --paste-prompt --write"])

    def test_now_preview_stops_nothing(self):
        self.start(seal=True)
        before = self.load()
        code, out, err = cli("pause", self.path, "--now")
        self.assertEqual(code, 0, out + err)
        self.assertIn("pai round stop alpha", out)
        self.assertIn("sealed   yes", out)
        time.sleep(0.3)
        self.assertEqual(self.jsonl("received.jsonl"), [])
        self.assertEqual(self.load().get("pause"), before.get("pause"))
        self.assertFalse(self.window_gone())

    def test_now_stops_a_sealed_idle_lane_through_stop(self):
        self.start(seal=True)
        code, out, err = self.pause("--now")
        self.assertEqual(code, 0, out + err)
        self.assertEqual([g["text"] for g in self.jsonl("received.jsonl")], ["/exit"])
        self.assertTrue(self.window_gone(), out)
        r = self.load()
        self.assertEqual((r["pause"]["mode"], r["pause"]["stopped"], r["pause"]["pending"]), ("now", ["alpha"], []))
        self.assertEqual((r["lanes"][0]["events"][-1]["kind"], r["lanes"][0]["events"][-1]["state"]), ("stop", "closed"))
        self.assertIn("pai round launch alpha --write", r["pause"]["resume_plan"][0]["commands"])

    def test_now_leaves_open_an_idle_lane_with_an_item_in_progress(self):
        queue_fixture(self.ln, a="done", b="doing")
        self.start(seal=True)  # cp-A is sealed, the block after it is not
        self.assertEqual(self.row()["queue"]["doing"], 1, self.row()["queue"])
        code, out, err = cli("pause", self.path, "--now")  # the preview says the same
        self.assertEqual(code, 1, out + err)
        self.assertIn("NOT STOPPED: lane alpha: an item is in progress", out)
        code, out, err = self.pause("--now")
        self.assertEqual(code, 1, out + err)
        self.assertIn("NOT STOPPED: lane alpha: an item is in progress", out)
        time.sleep(0.3)
        self.assertEqual(self.jsonl("received.jsonl"), [])
        self.assertFalse(self.window_gone())
        self.assertEqual(self.load()["pause"]["stopped"], [])

    def test_a_lane_held_by_a_dialog_is_pending(self):
        self.behave(dialog=True)
        self.launch()
        self.assertTrue(self.wait_until(lambda: self.row()["state"] == "blocked-on-dialog"), self.row())
        code, out, err = self.pause("--no-stop-message")
        self.assertEqual(code, 0, out + err)
        self.assertEqual([(x["lane"], x["state"]) for x in self.load()["pause"]["pending"]],
                         [("alpha", "blocked-on-dialog")])
        self.assertEqual(self.load()["pause"]["resume_plan"][0]["action"], "wait")

    def test_now_leaves_a_working_lane_running_and_says_so(self):
        self.start(busy=True)
        code, out, err = self.pause("--now", "--no-stop-message")
        self.assertEqual(code, 1, out + err)
        self.assertIn("NOT STOPPED", out)
        self.assertEqual(self.jsonl("received.jsonl"), [])
        self.assertFalse(self.window_gone())
        r = self.load()
        self.assertTrue(r["pause"]["paused"])
        self.assertEqual(([x["lane"] for x in r["pause"]["pending"]], r["pause"]["stopped"]), (["alpha"], []))

    def test_now_does_not_tell_to_ask_an_unsealed_idle_lane_that_a_pause_will_not_let_you_message(self):
        """a18 review R8: an idle lane that never sealed cannot be stopped, and while the round is paused a message to
        it is refused, so "ask it to (pai handoff seal)" could not be done; the way is to resume first."""
        self.start(seal=False)
        code, out, err = self.pause("--now", "--no-stop-message")
        self.assertEqual(code, 1, out + err)
        self.assertIn("has not sealed a checkpoint", out)
        self.assertNotIn("ask it to (pai handoff seal)", out)
        self.assertIn("paused", out.split("has not sealed a checkpoint", 1)[1].split("\n", 1)[0])
        self.assertIn("pai round resume", out.split("has not sealed a checkpoint", 1)[1].split("\n", 1)[0])
        self.assertTrue(self.load()["pause"]["paused"])
        self.assertFalse(self.window_gone())

    def test_now_after_a_plain_pause_stops_and_keeps_the_first_time(self):
        self.start(seal=True)
        self.assertEqual(self.pause()[0], 0)
        first = self.load()["pause"]["paused_at"]
        time.sleep(1.1)
        code, out, err = self.pause("--now")
        self.assertEqual(code, 0, out + err)
        rec = self.load()["pause"]
        self.assertEqual((rec["paused_at"], rec["mode"], rec["stopped"]), (first, "now", ["alpha"]))
        self.assertTrue(self.window_gone())

    def test_the_owner_can_still_stop_a_lane_while_paused(self):
        self.start(seal=True)
        self.assertEqual(self.pause()[0], 0)
        code, out, err = cli("stop", "alpha", "--write", "--round-file", self.path)
        self.assertEqual(code, 0, out + err)
        self.assertTrue(self.window_gone())


if __name__ == "__main__":
    unittest.main()
