"""pai round pause and dispatch: the round's dispatch lock (a pause cannot land between a command's check and the
moment it starts or sends something) and the one stop request a pause sends to each working lane. The race cases insert
a second pause at a chosen point of a launch or a send. Temporary folders; the tmux cases use an isolated tmux server
and the fake claude of the launch tests, the headless cases a stand-in script."""
import argparse
import contextlib
import fcntl
import json
import os
import subprocess
import sys
import threading
import time
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.dirname(HERE))
sys.path.insert(0, os.path.dirname(os.path.dirname(HERE)))
import round as rnd  # noqa: E402
import round_guard  # noqa: E402
import round_headless  # noqa: E402
import round_launch as rl  # noqa: E402
import round_pause  # noqa: E402
import round_status as rs  # noqa: E402
import test_round_pause as _tp  # noqa: E402  (module imports: their tests are not collected twice)
import test_round_launch as _tl  # noqa: E402

STOP_TEXT = round_pause.STOP_TEXT
MARK = "【PAI 停下指令】"
INSIDE = 1.5  # seconds a pause inserted into a dispatch gets before the dispatch goes on

STAND_IN = """#!%s
import json, sys, time
if sys.argv[1:2] == ["--version"]:
    print("2.1.332 (Claude Code)")
    sys.exit(0)
sys.stdin.read()
time.sleep(4)
print(json.dumps({"type": "result", "session_id": "s-1", "total_cost_usd": 0.01}))
"""


def paused_on_disk(path):
    return bool(round_pause.record(rnd.load_round(path)))


class Inserted:
    """A `pai round pause --write` run from another thread, as another process would, at the point `fire` is called."""

    def __init__(self, path, **kw):
        self.path, self.kw, self.lines, self.error, self.thread = path, kw, [], None, None
        self.written_inside = None

    def run(self):
        try:
            round_pause.pause(rnd.load_round(self.path), write=True, wait=1.0, log=self.lines.append, **self.kw)
        except Exception as e:  # noqa: BLE001
            self.error = e

    def fire(self):
        if self.thread:
            return
        self.thread = threading.Thread(target=self.run, daemon=True)
        self.thread.start()
        self.thread.join(INSIDE)
        self.written_inside = paused_on_disk(self.path)

    def finish(self, case):
        case.assertIsNotNone(self.thread, "the insertion point was never reached")
        self.thread.join(30)
        case.assertFalse(self.thread.is_alive(), "the inserted pause never ended")
        case.assertIsNone(self.error, self.lines)


@contextlib.contextmanager
def watching_the_lock(when):
    """An event set once a command for which when(what) holds is really waiting for the dispatch lock: it asked, and
    its non-blocking attempt was refused because another process holds it (the lock reads the holder's note then).
    The event is not set before that, so what follows needs no fixed sleep. The lock must be held by someone else."""
    reached, real, real_holder = threading.Event(), round_pause.dispatch_lock, round_pause._holder
    asking = set()

    def asked(r, what, *a, **k):
        if when(what):
            asking.add(threading.get_ident())
        return real(r, what, *a, **k)

    def holder(*a, **k):
        if threading.get_ident() in asking:
            reached.set()
        return real_holder(*a, **k)

    with mock.patch.object(round_pause, "dispatch_lock", asked), mock.patch.object(round_pause, "_holder", holder):
        yield reached


def around(fn, before=None, after=None, when=lambda *a, **k: True):
    def wrapped(*a, **k):
        hit = when(*a, **k)
        if hit and before:
            before()
        out = fn(*a, **k)
        if hit and after:
            after()
        return out
    return wrapped


def hold_lock(case, path, what="pai round launch --write", lane="alpha", since="T"):
    """Another process holding the dispatch lock, with the note a holder leaves. -> Popen."""
    code = ("import fcntl, json, os, sys, time\n"
            "f = open(sys.argv[1], 'a+')\n"
            "fcntl.flock(f, fcntl.LOCK_EX)\n"
            "f.truncate(0)\n"
            "f.write(json.dumps({'pid': os.getpid(), 'what': sys.argv[2], 'lane': sys.argv[3], 'since': sys.argv[4]}))\n"
            "f.flush()\n"
            "print('held', flush=True)\n"
            "time.sleep(60)\n")
    p = subprocess.Popen([sys.executable, "-B", "-c", code, path + ".dispatch.lock", what, lane, since], stdout=subprocess.PIPE)
    case.addCleanup(lambda: (p.kill(), p.wait(), p.stdout.close()))
    case.assertEqual(p.stdout.readline().strip(), b"held")
    return p


class Files(unittest.TestCase):
    """A round on disk whose lanes have no tmux window."""
    setUp = _tp.Files.setUp
    load, bytes, log_lines = _tp.Files.load, _tp.Files.bytes, _tp.Files.log_lines

    # -- headless ----------------------------------------------------------------
    def headless(self):
        stand_in = os.path.join(self.tmp, "claude")
        with open(stand_in, "w") as f:
            f.write(STAND_IN % sys.executable)
        os.chmod(stand_in, 0o755)
        os.environ["PAI_ROUND_CLAUDE"] = stand_in
        r = self.load()
        a = argparse.Namespace(write=True, no_guard=False, paste_prompt=False, max_budget_usd=1.0, allow_stale_l2=False,
                               resume=False, timeout=60.0)
        self.lines, self.started = [], []
        real = subprocess.Popen

        def popen(argv, *x, **k):
            if argv[:1] == [stand_in] and argv[1:3] != ["auth", "status"] and argv[1:2] != ["--version"]:  # not the checks before
                if self.at_popen:
                    self.at_popen()
                self.started.append(paused_on_disk(self.path))
            return real(argv, *x, **k)

        with mock.patch.object(subprocess, "Popen", popen):
            try:
                return round_headless.launch(r, rnd.lane(r, "alpha"), a, {}, self.lines.append)
            except rnd.RoundError as e:
                self.lines.append(str(e))
                return 1

    def test_headless_a_pause_after_the_entry_check_starts_nothing(self):
        self.at_popen = None
        pause = Inserted(self.path)
        with mock.patch.object(rl, "l2_gate", around(rl.l2_gate, after=pause.fire)):
            code = self.headless()
        pause.finish(self)
        self.assertEqual((code, self.started), (1, []), self.lines)
        self.assertIn("paused", "\n".join(self.lines))

    def test_headless_a_pause_during_the_start_waits_and_records_the_run(self):
        pause = Inserted(self.path)
        self.at_popen = pause.fire
        code = self.headless()
        pause.finish(self)
        self.assertEqual(code, 0, self.lines)
        self.assertEqual((pause.written_inside, self.started), (False, [False]), pause.lines)
        rec = self.load()["pause"]
        self.assertEqual([x["lane"] for x in rec["pending"]], ["alpha"], rec)
        # a headless run takes no message: said, not hidden
        self.assertEqual([(x["lane"], x["state"]) for x in rec["stop_message"]["lanes"]], [("alpha", "not-sent")])
        self.assertIn("headless", rec["stop_message"]["lanes"][0]["detail"])

    # -- new ---------------------------------------------------------------------
    def test_new_holds_off_a_pause_until_it_has_written(self):
        r = self.load()
        plan = {"round": {k: v for k, v in r.items() if not k.startswith("_")}, "missing": [], "actions": [],
                "prompts": {}, "core": None, "queues": {}}
        plan["round"]["created"] = rnd.now()
        pause = Inserted(self.path)
        with mock.patch.object(rnd, "l2_write_all", around(lambda *a: [], before=pause.fire)):
            rnd.apply_new(plan, lambda s: None)
        pause.finish(self)
        self.assertFalse(pause.written_inside)
        self.assertTrue(paused_on_disk(self.path))

    # -- the lock ----------------------------------------------------------------
    def test_pause_gives_up_and_names_the_holder(self):
        p = hold_lock(self, self.path)
        before = self.bytes()
        t = time.time()
        code, out, err = _tp.cli("pause", self.path, "--write", "--lock-wait", "0.5")
        self.assertEqual(code, 1, out + err)
        self.assertLess(time.time() - t, 20)
        for word in ("pai round launch --write", "lane alpha", "pid %d" % p.pid, "NOT recorded"):
            self.assertIn(word, err)
        self.assertEqual(self.bytes(), before)
        self.assertEqual(self.log_lines(), [])

    def test_the_lock_of_a_killed_holder_is_free(self):
        p = hold_lock(self, self.path)
        p.kill()
        p.wait()
        code, out, err = _tp.cli("pause", self.path, "--write", "--lock-wait", "0.5")
        self.assertEqual(code, 0, out + err)
        self.assertTrue(paused_on_disk(self.path))

    def test_a_dispatch_recorded_before_the_pause_began_to_wait_is_pending(self):
        since = rnd.now()
        rl.record_event(self.load(), "alpha", {"kind": "launch", "state": "started"})
        p = hold_lock(self, self.path, since=since)  # still holding, its record already written
        with watching_the_lock(lambda what: True) as reached:  # let go only once the pause is waiting for the lock
            threading.Thread(target=lambda: reached.wait(60) and p.kill(), daemon=True).start()
            self.assertEqual(_tp.cli("pause", self.path, "--write")[0], 0)
        self.assertEqual([(x["lane"], x["state"]) for x in self.load()["pause"]["pending"]], [("alpha", "just started")])

    def test_resume_waits_for_the_lock_too(self):
        self.assertEqual(_tp.cli("pause", self.path, "--write")[0], 0)
        hold_lock(self, self.path, "pai round pause --write", "-")
        code, out, err = _tp.cli("resume", self.path, "--write", "--lock-wait", "0.3")
        self.assertEqual(code, 1, out + err)
        self.assertIn("pai round pause --write", err)
        self.assertTrue(paused_on_disk(self.path))

    def test_a_headless_run_going_gets_no_message_and_the_record_says_so(self):
        held = round_headless.lock(self.load()["lanes"][0])
        self.addCleanup(held.close)
        code, out, err = _tp.cli("pause", self.path, "--write")
        self.assertEqual(code, 1, out + err)
        self.assertIn("stop request NOT SENT to alpha", out)
        rec = self.load()["pause"]
        self.assertTrue(rec["paused"])
        self.assertEqual([(x["lane"], x["state"]) for x in rec["stop_message"]["lanes"]], [("alpha", "not-sent")])

    def test_lanes_that_are_not_working_are_sent_nothing(self):
        code, out, err = _tp.cli("pause", self.path, "--write")
        self.assertEqual(code, 0, out + err)
        self.assertEqual(self.load()["pause"]["stop_message"]["lanes"], [])
        self.assertIn("stop request: no lane was working", out)


@_tl.needs_tmux
class Live(unittest.TestCase):
    """With the fake tmux server and fake claude."""
    OLD = False
    base_setUp = _tl.Launch.setUp
    kill_fakes, behave, jsonl = _tl.Launch.kill_fakes, _tl.Launch.behave, _tl.Launch.jsonl
    launch, wait_until = _tl.Launch.launch, _tp.Live.wait_until
    setUp, start, row, load = _tp.Live.setUp, _tp.Live.start, _tp.Live.row, _tp.Live.load
    pause, window_gone = _tp.Live.pause, _tp.Live.window_gone

    def texts(self):
        return [g["text"] for g in self.jsonl("received.jsonl")]

    def stops(self):
        return [t for t in self.texts() if t.startswith(MARK)]

    def start_held(self, **kw):
        """start() with every job the fake is given held busy until the returned release() is called: the lane is still
        working when the pause looks at it, however slow the machine is (a fixed busy_after_submit could run out).
        -> release"""
        path = os.path.join(self.fake, "finish-job")

        def release():
            try:
                open(path, "w").close()
            except OSError:  # the fixture's folder is already gone
                pass

        self.addCleanup(release)  # runs before the fixture's cleanups: a held fake is let go first
        self.start(hold_until_file="finish-job", **kw)
        return release

    def send(self, text="new work", **kw):
        return rl.inject(self.load(), self.ln, text, log=self.lines.append, tmux=self.tmux, wait=2.0, **kw)

    # -- the race: interactive launch ---------------------------------------------
    def test_launch_a_pause_after_the_entry_check_starts_nothing(self):
        pause = Inserted(self.path)
        with mock.patch.object(rl, "l2_gate", around(rl.l2_gate, after=pause.fire)):
            try:
                code = rl.launch(self.load(), self.ln, True, False, 10.0, self.lines.append, tmux=self.tmux)
            except rnd.RoundError as e:
                code = 1
                self.lines.append(str(e))
        pause.finish(self)
        time.sleep(0.5)
        self.assertEqual((code, self.jsonl("starts.jsonl")), (1, []), self.lines)
        self.assertFalse(self.tmux.has_session("r9"))

    def test_launch_a_pause_during_the_start_waits_and_records_the_lane(self):
        pause = Inserted(self.path)
        with mock.patch.object(round_guard, "write_settings", around(round_guard.write_settings, after=pause.fire)):
            code = rl.launch(self.load(), self.ln, True, False, 10.0, self.lines.append, tmux=self.tmux)
        pause.finish(self)
        self.assertEqual(code, 0, self.lines)
        self.assertFalse(pause.written_inside, "the pause was written while the launch was between check and start")
        rec = self.load()["pause"]
        self.assertEqual([x["lane"] for x in rec["pending"]], ["alpha"], rec)
        self.assertEqual(rec["stop_message"]["lanes"], [])  # started with no prompt: nothing to ask it to stop

    # -- the race: a send ---------------------------------------------------------
    def test_send_a_pause_after_the_send_check_waits_for_the_enter(self):
        release = self.start_held()
        pause = Inserted(self.path)
        with mock.patch.object(rl, "bracketing", around(rl.bracketing, after=pause.fire,
                                                        when=lambda *a, **k: not pause.thread)):
            code = self.send()
        pause.finish(self)
        self.assertEqual(code, 0, self.lines)
        self.assertFalse(pause.written_inside, "the pause was written between the send's check and its Enter")
        rec = self.load()["pause"]
        self.assertEqual([x["lane"] for x in rec["pending"]], ["alpha"], rec)
        self.assertEqual([x["lane"] for x in rec["stop_message"]["lanes"]], ["alpha"], rec)
        release()  # the job ends: the fake reads the stop request that waited behind it
        self.assertTrue(self.wait_until(lambda: len(self.texts()) == 2), self.texts())
        self.assertEqual(self.texts()[0], "new work")
        self.assertTrue(self.texts()[1].startswith(MARK))

    def test_send_a_pause_between_paste_and_enter_waits(self):
        self.start_held()
        pause = Inserted(self.path)
        real = rl.panes.paste
        with mock.patch.object(rl.panes, "paste", around(real, after=pause.fire, when=lambda *a, **k: not pause.thread)):
            code = self.send()
        pause.finish(self)
        self.assertEqual(code, 0, self.lines)
        self.assertFalse(pause.written_inside)
        self.assertEqual([x["lane"] for x in self.load()["pause"]["pending"]], ["alpha"])

    def test_send_a_pause_before_the_send_check_sends_nothing(self):
        self.start()
        pause = Inserted(self.path)
        with mock.patch.object(rl, "gate", around(rl.gate, before=pause.fire, when=lambda *a, **k: not pause.thread)):
            code = self.send()
        pause.finish(self)
        time.sleep(0.5)
        self.assertEqual((code, self.texts()), (1, []), self.lines)

    def test_now_leaves_open_a_lane_that_was_handed_a_message_while_it_waited(self):
        self.start_held(seal=True)
        pause = Inserted(self.path, now=True)
        with mock.patch.object(rl.panes, "paste", around(rl.panes.paste, after=pause.fire,
                                                        when=lambda *a, **k: not pause.thread)):
            self.assertEqual(self.send(), 0, self.lines)
        pause.finish(self)
        self.assertIn("was handed a message", "\n".join(pause.lines))
        self.assertEqual(self.load()["pause"]["stopped"], [])
        self.assertNotIn("/exit", self.texts())
        self.assertFalse(self.window_gone())

    # -- the stop request ---------------------------------------------------------
    def test_a_working_lane_is_asked_once_to_stop_after_its_block(self):
        self.start(busy=True)
        code, out, err = self.pause()
        self.assertEqual(code, 0, out + err)
        self.assertIn("stop request sent to alpha", out)
        self.assertTrue(self.wait_until(lambda: self.stops()), self.texts())
        said = self.stops()[0]
        for word in ("Block", "pai handoff seal", "不要开始下一个 Block"):
            self.assertIn(word, said)
        rec = self.load()["pause"]["stop_message"]
        self.assertTrue(rec["requested"])
        self.assertEqual(rec["text"].strip(), said.replace("\r", "\n").strip())
        self.assertEqual([(x["lane"], x["state"]) for x in rec["lanes"]], [("alpha", "sent")])
        self.assertRegex(rec["lanes"][0]["at"], r"^\d{4}-\d\d-\d\dT")
        self.assertIn("alpha", self.load()["pause"]["pending"][0]["lane"])
        before = self.load()["pause"]
        for extra in ((), ("--now",)):
            self.pause(*extra)
        time.sleep(0.5)
        self.assertEqual(len(self.stops()), 1, self.texts())
        self.assertEqual(self.load()["pause"]["stop_message"], before["stop_message"])

    def test_a_pause_after_a_resume_asks_again(self):
        self.start(busy=True)
        self.assertEqual(self.pause()[0], 0)
        code, out, err = _tp.cli("resume", self.path, "--write")
        self.assertEqual(code, 0, out + err)
        self.assertIn("stop request", out)
        self.assertEqual(self.pause()[0], 0)
        self.assertTrue(self.wait_until(lambda: len(self.stops()) == 2), self.texts())

    def test_the_preview_names_who_would_be_asked_and_sends_nothing(self):
        self.start(busy=True)
        code, out, err = _tp.cli("pause", self.path)
        self.assertEqual(code, 0, out + err)
        self.assertIn("a stop request would be sent to: alpha", out)
        time.sleep(0.5)
        self.assertEqual(self.jsonl("pasted.jsonl"), [])

    def test_no_stop_message(self):
        self.start(busy=True)
        code, out, err = self.pause("--no-stop-message")
        self.assertEqual(code, 0, out + err)
        time.sleep(0.5)
        self.assertEqual(self.jsonl("pasted.jsonl"), [])
        self.assertEqual(self.load()["pause"]["stop_message"], {"requested": False, "lanes": []})
        self.assertIn("--no-stop-message", out)

    def test_idle_and_sealed_idle_lanes_are_sent_nothing(self):
        self.start(seal=True)
        code, out, err = self.pause()
        self.assertEqual(code, 0, out + err)
        time.sleep(0.5)
        self.assertEqual(self.jsonl("pasted.jsonl"), [])
        self.assertEqual(self.load()["pause"]["stop_message"]["lanes"], [])

    def test_a_busy_lane_with_everything_sealed_is_sent_nothing(self):
        _tp.seal_fixture(self.ln, "cp-final")
        self.start(busy=True)
        self.assertEqual(self.pause()[0], 0)
        time.sleep(0.5)
        self.assertEqual(self.jsonl("pasted.jsonl"), [])

    def test_a_busy_lane_that_sealed_a_block_and_goes_on_is_asked(self):
        self.start(seal=True, busy=True)  # cp-A, not a final checkpoint
        self.assertEqual(self.pause()[0], 0)
        self.assertTrue(self.wait_until(lambda: self.stops()), self.texts())

    def rework_after_final(self, kind):
        _tp.seal_fixture(self.ln, "cp-final")
        self.start_held()  # busy until the test ends: no 60 s window to outlast
        self.assertEqual(self.send("rework: three review findings, one Block each", kind=kind), 0, self.lines)
        self.assertTrue(self.wait_until(lambda: self.row()["state"] == "running"), self.row())
        code, out, err = self.pause()
        self.assertEqual(code, 0, out + err)
        self.assertIn("stop request sent to alpha", out)
        self.assertEqual([(x["lane"], x["state"]) for x in self.load()["pause"]["stop_message"]["lanes"]],
                         [("alpha", "sent")])

    def test_a_busy_lane_given_rework_after_its_final_is_asked(self):
        self.rework_after_final("inject")

    def test_a_busy_lane_given_next_after_its_final_is_asked(self):
        self.rework_after_final("next")

    def test_a_message_from_before_the_final_checkpoint_does_not_count(self):
        _tp.seal_fixture(self.ln, "cp-final")
        seal = os.path.join(self.ln["handoff_dir"], "cp-final", "SEAL.json")
        with open(seal, encoding="utf-8") as f:
            d = json.load(f)
        d["sealed_at"] = "2099-01-01T00:00:00Z"  # sealed after the message below
        with open(seal, "w", encoding="utf-8") as f:
            json.dump(d, f)
        self.start_held()  # busy until the test ends: no 60 s window to outlast
        self.assertEqual(self.send("write the final checkpoint"), 0, self.lines)
        self.assertTrue(self.wait_until(lambda: self.row()["state"] == "running"), self.row())
        self.assertEqual(self.pause()[0], 0)
        self.assertEqual(self.load()["pause"]["stop_message"]["lanes"], [])
        self.assertEqual(self.stops(), [])

    def test_an_idle_lane_given_rework_after_its_final_is_sent_nothing(self):
        _tp.seal_fixture(self.ln, "cp-final")
        self.start(busy_after_submit=0)
        self.assertEqual(self.send("one more look"), 0, self.lines)
        self.assertTrue(self.wait_until(lambda: len(self.texts()) == 1 and self.row()["state"] == "idle"), self.row())
        self.assertEqual(self.pause()[0], 0)
        self.assertEqual(self.load()["pause"]["stop_message"]["lanes"], [])

    # -- two launches of one lane ---------------------------------------------------
    def slow_shell(self, seconds=2.0):
        """A login shell that takes a while to get to claude."""
        path = os.path.join(self.tmp, "slowshell")
        with open(path, "w") as f:
            f.write("#!/bin/sh\nsleep %s\nexec %s \"$@\"\n" % (seconds, os.environ["PAI_ROUND_SHELL"]))
        os.chmod(path, 0o755)
        os.environ["PAI_ROUND_SHELL"] = path

    def second_launch(self):
        """-> (fire, finish): another `pai round launch alpha --write` from another thread, and its (code, lines)."""
        said, out = [], []

        def run():
            try:
                out.append(rl.launch(self.load(), self.ln, True, False, 10.0, said.append, tmux=self.tmux))
            except Exception as e:  # noqa: BLE001
                out.append(repr(e))

        t = threading.Thread(target=run, daemon=True)

        def fire():
            with watching_the_lock(lambda what: threading.current_thread() is t) as reached:
                t.start()
                self.assertTrue(reached.wait(30), said)  # it has had its first look at the pane and wants the lock

        def finish():
            t.join(30)
            self.assertFalse(t.is_alive())
            return out[0], "\n".join(said)

        return fire, finish

    def one_claude(self, finish, first):
        code, said = finish()
        self.assertEqual(first, 0, self.lines)
        self.assertTrue(self.wait_until(lambda: self.row()["agent_pid"]), self.row())
        time.sleep(2.5)  # a second window or a respawn would have started claude by now
        self.assertEqual(len(self.jsonl("starts.jsonl")), 1, said)
        self.assertEqual(code, 1, said)
        return said

    def test_a_launch_that_began_during_another_does_not_restart_the_pane(self):
        self.slow_shell()
        fire, finish = self.second_launch()
        with mock.patch.object(rl, "START_SEEN", 0.0, create=True), mock.patch.object(
                round_guard, "write_settings", around(round_guard.write_settings, after=fire, when=lambda *a: not
                                                      threading.current_thread().daemon)):
            first = rl.launch(self.load(), self.ln, True, False, 0.0, self.lines.append, tmux=self.tmux)
        self.assertIn("another launch of this lane", self.one_claude(finish, first))

    def test_a_launch_that_begins_before_claude_shows_waits_for_it(self):
        self.slow_shell()
        fire, finish = self.second_launch()
        with mock.patch.object(rl, "record_event", around(rl.record_event, after=fire, when=lambda *a: not
                                                          threading.current_thread().daemon)):
            first = rl.launch(self.load(), self.ln, True, False, 10.0, self.lines.append, tmux=self.tmux)
        self.assertIn("appeared while this command waited", self.one_claude(finish, first))

    def test_launch_looks_for_claude_again_under_the_lock(self):
        holder = hold_lock(self, self.path)
        out = []
        t = threading.Thread(target=lambda: out.append(rl.launch(self.load(), self.ln, True, False, 10.0,
                                                                self.lines.append, tmux=self.tmux)), daemon=True)
        with watching_the_lock(lambda what: threading.current_thread() is t) as reached:
            t.start()
            self.assertTrue(reached.wait(30), self.lines)
            self.tmux.run("new-session", "-d", "-s", "r9", "-n", "alpha", "-c", self.ln["worktree"],
                          rl.window_command(self.ln))  # started by hand meanwhile: nothing on record
            self.assertTrue(self.wait_until(lambda: self.row()["agent_pid"]), self.row())
            holder.kill()
            t.join(30)
        self.assertEqual(out, [1], self.lines)
        self.assertIn("appeared while this command waited", "\n".join(self.lines))
        self.assertEqual(len(self.jsonl("starts.jsonl")), 1)

    # -- a send looks again under the lock -------------------------------------------
    def send_held_up(self, meanwhile):
        """A send that found its lane ready and then waits for the dispatch lock; meanwhile() runs before it gets it."""
        holder = hold_lock(self, self.path)
        looked, out = threading.Event(), []
        with mock.patch.object(rl, "gate", around(rl.gate, after=looked.set)):
            t = threading.Thread(target=lambda: out.append(self.send("new work")), daemon=True)
            t.start()
            self.assertTrue(looked.wait(20), self.lines)
            meanwhile()
            holder.kill()
            t.join(30)
        self.assertFalse(t.is_alive())
        time.sleep(0.5)
        self.assertEqual((out, self.jsonl("pasted.jsonl")), ([1], []), self.lines)
        return "\n".join(self.lines)

    def test_a_send_looks_at_the_lane_again_under_the_lock(self):
        self.start()

        def leave():
            self.tmux.run("send-keys", "-t", self.ln["tmux_target"], "-l", "/exit")
            self.tmux.run("send-keys", "-t", self.ln["tmux_target"], "Enter")
            self.assertTrue(self.wait_until(lambda: self.row()["state"] == "exited"), self.row())

        self.assertIn("NOT SENT: no Claude runs", self.send_held_up(leave))
        self.assertEqual(rl.load_records(self.ln)["entries"], {})

    def test_a_send_looks_at_the_record_again_under_the_lock(self):
        self.start()
        key = "inject:" + rnd.sha256_bytes(b"new work")[:16]
        said = self.send_held_up(lambda: rl.save_record(self.ln, key, state="sent", pid=1))  # the same text, sent meanwhile
        self.assertIn("already sent", said)

    def test_a_lane_just_handed_a_message_counts_as_working_before_its_screen_shows_it(self):
        self.start(busy_after_submit=0)  # the screen is idle again at once
        pause = Inserted(self.path)
        with watching_the_lock(lambda what: what.startswith("pai round pause")) as waiting:
            def insert():
                pause.fire()
                self.assertTrue(waiting.wait(30), pause.lines)

            with mock.patch.object(rl.panes, "paste", around(rl.panes.paste, after=insert,
                                                             when=lambda *a, **k: not pause.thread)):
                self.assertEqual(self.send(), 0, self.lines)
        pause.finish(self)
        self.assertEqual([x["lane"] for x in self.load()["pause"]["stop_message"]["lanes"]], ["alpha"], pause.lines)

    def test_the_worker_prompt_knows_the_stop_request_by_its_opening(self):
        opening = STOP_TEXT[:STOP_TEXT.index("】") + 1]
        self.assertEqual(opening, MARK)
        with open(os.path.join(os.path.dirname(os.path.dirname(HERE)), "pai", "prompts", "worker-base.md"),
                  encoding="utf-8") as f:
            self.assertIn('例外：收到以"%s"开头的消息' % opening, f.read())

    def test_only_the_working_one_of_two_lanes_is_asked(self):
        self.start(busy=True)
        work = os.path.join(self.tmp, "work", "beta")
        wt = os.path.join(self.tmp, "wt-beta")
        os.makedirs(work)
        os.makedirs(wt)
        beta = dict(self.ln, name="beta", tmux_target="r9:beta", session_name="W R9 beta", work_dir=work, worktree=wt,
                    handoff_dir=os.path.join(self.tmp, "inbox", "beta"))
        r = self.load()
        r["lanes"].append(beta)
        rnd.write_atomic(self.path, rnd.dump_round(r))
        self.behave()
        r = self.load()
        self.assertEqual(rl.launch(r, rnd.lane(r, "beta"), True, False, 10.0, self.lines.append, tmux=self.tmux), 0)
        self.assertTrue(self.wait_until(lambda: rs.lane_status(beta, self.tmux, rs.processes())["state"] == "idle"))
        self.assertEqual(self.pause()[0], 0)
        self.assertEqual([x["lane"] for x in self.load()["pause"]["stop_message"]["lanes"]], ["alpha"])
        time.sleep(0.5)
        self.assertEqual(len(self.jsonl("pasted.jsonl")), 1)
        self.assertEqual(rl.load_records(beta)["entries"], {})

    def test_a_draft_in_the_box_is_left_alone_and_the_pause_still_holds(self):
        self.start(busy=True, draft="half a thought")
        code, out, err = self.pause()
        self.assertEqual(code, 1, out + err)
        self.assertIn("stop request NOT SENT to alpha", out)
        time.sleep(0.5)
        self.assertEqual(self.jsonl("pasted.jsonl"), [])
        rec = self.load()["pause"]
        self.assertTrue(rec["paused"])
        self.assertEqual([(x["lane"], x["state"]) for x in rec["stop_message"]["lanes"]], [("alpha", "not-sent")])
        self.assertIn("unsent text", rec["stop_message"]["lanes"][0]["detail"])

    def test_a_send_that_fails_half_way_is_recorded_unknown(self):
        self.start(busy=True)
        with mock.patch.object(rl.panes, "paste", side_effect=OSError("boom")):
            code, out, err = self.pause()
        self.assertEqual(code, 1, out + err)
        rec = self.load()["pause"]
        self.assertTrue(rec["paused"])
        self.assertEqual([x["state"] for x in rec["stop_message"]["lanes"]], ["unknown"])

    def test_an_error_while_sending_does_not_undo_the_pause(self):
        self.start(busy=True)
        with mock.patch.object(rl, "deliver", side_effect=RuntimeError("boom")):
            code, out, err = self.pause()
        self.assertEqual(code, 1, out + err)
        rec = self.load()["pause"]
        self.assertTrue(rec["paused"])
        self.assertIn("boom", rec["stop_message"]["lanes"][0]["detail"])

    def test_a_pause_killed_while_sending_leaves_the_lane_on_record(self):
        self.start(busy=True)
        with mock.patch.object(rl, "deliver", side_effect=KeyboardInterrupt), self.assertRaises(KeyboardInterrupt):
            round_pause.pause(self.load(), write=True, log=self.lines.append)
        rec = self.load()["pause"]
        self.assertTrue(rec["paused"])
        self.assertEqual([(x["lane"], x["state"]) for x in rec["stop_message"]["lanes"]], [("alpha", "unknown")])
        with open(self.path + ".dispatch.lock", "a") as f:
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)

    def test_no_process_keeps_the_lock_after_a_launch(self):
        r = self.load()
        self.assertEqual(rl.launch(r, self.ln, True, False, 10.0, self.lines.append, tmux=self.tmux), 0, self.lines)
        with open(self.path + ".dispatch.lock", "a") as f:
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)  # raises when tmux or the shell inherited the lock


if __name__ == "__main__":
    unittest.main()
