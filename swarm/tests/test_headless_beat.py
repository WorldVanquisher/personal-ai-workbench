"""NIGHT-20261207 Z2: the heartbeat of a headless run. `pai round status` shows how long a running headless run has gone,
how much of its --timeout is left and how long ago anything moved, and says QUIET after `[headless] quiet_after_s`.
A display only. Stand-in claude from test_round_headless (with the hold of test_round_wait); no model, no network.

The Run tests do not race fixed sleeps (PAIR17 beatquiet): the stand-in is held until the test releases it (the
{"hold": NAME} of test_round_wait), so a run cannot end before the test is done with it however loaded the machine is,
and the pause is read on a clock the test sets instead of being waited for."""
import json
import os
import stat
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from test_round_wait import FAKE  # noqa: E402  (test_round_headless.FAKE plus {"hold": NAME})
from test_round_l2 import L2Fixture, read_text  # noqa: E402
from test_round_new import needs_git, rnd  # noqa: E402
import round_headless  # noqa: E402
import round_status  # noqa: E402

WAIT_S = 60  # seconds: the most a Run test waits for something the run does (a cap for a loaded machine, not a pace)


class Folder(unittest.TestCase):
    """beat_view on a record the test writes itself, with a clock the test sets."""
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="beat-", dir=os.environ.get("TMPDIR") or None)
        self.addCleanup(__import__("shutil").rmtree, self.tmp, True)
        self.work, self.handoff = os.path.join(self.tmp, "work"), os.path.join(self.tmp, "handoff")
        os.makedirs(os.path.join(self.work, "headless"))
        os.makedirs(self.handoff)
        self.ln = {"name": "alpha", "work_dir": self.work, "handoff_dir": self.handoff}
        self.out, self.err = (os.path.join(self.work, "headless", n) for n in ("r.json", "r.err"))
        self.t0 = 1_000_000.0
        os.utime(self.handoff, (self.t0 - 1000, self.t0 - 1000))  # the test's clock is its own: nothing is newer unless it says so

    def beat(self, **kw):
        doc = dict({"run_id": "alpha/r", "started_at": self.t0, "timeout_s": 600, "grace_s": 30, "output": self.out,
                    "err": self.err, "ended_at": None}, **kw)
        self.assertIsNone(round_headless.write_beat(self.ln, doc))

    def touch(self, path, t, text="x"):
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w") as f:
            f.write(text)
        os.utime(path, (t, t))

    def test_elapsed_remaining_and_the_newest_thing_that_moved(self):
        self.beat()
        self.touch(self.err, self.t0 + 10)
        self.touch(os.path.join(self.handoff, "STATUS.md"), self.t0 + 100)
        os.utime(self.handoff, (self.t0 + 100, self.t0 + 100))
        v = round_status.beat_view(self.ln, now=self.t0 + 130)
        self.assertEqual((v["ok"], v["elapsed_s"], v["remaining_s"], v["timeout_s"]), (True, 130.0, 470.0, 600.0))
        self.assertEqual((v["last_activity_s"], v["last_activity_in"], v["quiet"]), (30.0, "STATUS.md", False))

    def test_quiet_from_the_threshold_on(self):
        self.beat()
        self.touch(self.err, self.t0 + 10)
        self.assertFalse(round_status.beat_view(self.ln, now=self.t0 + 10 + 899, quiet_s=900)["quiet"])
        v = round_status.beat_view(self.ln, now=self.t0 + 10 + 900, quiet_s=900)
        self.assertTrue(v["quiet"])
        self.assertIn("QUIET 15 min", round_status.beat_text(v))

    def test_nothing_moved_counts_from_the_start_and_older_files_do_not_count(self):
        self.beat()
        self.touch(os.path.join(self.handoff, "old.md"), self.t0 - 5000)
        os.utime(self.handoff, (self.t0 - 5000, self.t0 - 5000))
        v = round_status.beat_view(self.ln, now=self.t0 + 1000)
        self.assertEqual((v["last_activity_s"], v["last_activity_in"], v["quiet"]), (1000.0, None, True))
        self.assertIn("none since the start", round_status.beat_text(v))

    def test_the_worktree_and_deep_folders_are_not_walked(self):
        self.beat()
        wt = os.path.join(self.tmp, "worktree")
        self.touch(os.path.join(wt, "src", "a.py"), self.t0 + 500)
        self.ln["worktree"] = wt
        self.touch(os.path.join(self.handoff, "cp-1", "deep", "f.md"), self.t0 + 500)  # two levels down
        for d in (self.handoff, os.path.join(self.handoff, "cp-1")):
            os.utime(d, (self.t0 + 5, self.t0 + 5))
        os.utime(os.path.join(self.handoff, "cp-1", "deep"), (self.t0 + 500, self.t0 + 500))  # the folder two levels down moved
        v = round_status.beat_view(self.ln, now=self.t0 + 600)
        self.assertEqual(v["last_activity_s"], 595.0)

    def test_the_folder_itself_counts_when_a_file_was_removed_from_it(self):
        self.beat()
        self.touch(os.path.join(self.handoff, "a.md"), self.t0 + 5)
        os.utime(self.handoff, (self.t0 + 5, self.t0 + 5))
        os.utime(os.path.join(self.handoff, "a.md"), (self.t0 + 5, self.t0 + 5))
        os.utime(self.handoff, (self.t0 + 90, self.t0 + 90))  # what removing (or renaming) a file does: only the folder moves
        v = round_status.beat_view(self.ln, now=self.t0 + 100)
        self.assertEqual((v["last_activity_s"], v["last_activity_in"]), (10.0, "handoff"))

    def test_only_the_first_entries_of_a_big_folder_are_looked_at(self):
        self.beat()
        for i in range(12):
            self.touch(os.path.join(self.handoff, "f%02d.md" % i), self.t0 + 5)
        os.utime(self.handoff, (self.t0 - 1000, self.t0 - 1000))
        real, seen = os.stat, []

        def counting(path, *a, **k):
            seen.append(str(path))
            return real(path, *a, **k)

        with mock.patch.object(round_status, "BEAT_SCAN_MAX", 3), mock.patch.object(round_status.os, "stat", counting):
            round_status.newest_activity([], self.handoff)
        files = [p for p in seen if p.startswith(self.handoff + os.sep)]
        self.assertEqual(len(files), 3, files)  # three entries and then the folder itself, which is stat'ed on its own
        self.assertEqual(len([p for p in seen if p == self.handoff]), 1)

    def test_a_threshold_under_a_minute_is_shown_in_seconds(self):
        self.beat()
        self.touch(self.err, self.t0 + 10)
        v = round_status.beat_view(self.ln, now=self.t0 + 10 + 45, quiet_s=30)
        self.assertTrue(v["quiet"])
        text = round_status.beat_text(v)
        self.assertIn("QUIET 45 s", text)
        self.assertNotIn("0 min", text)
        v = round_status.beat_view(self.ln, now=self.t0 + 10 + 130, quiet_s=30)
        self.assertIn("QUIET 2 min", round_status.beat_text(v))

    def test_past_the_timeout_and_no_timeout(self):
        self.beat(timeout_s=60)
        v = round_status.beat_view(self.ln, now=self.t0 + 90)
        self.assertEqual(v["remaining_s"], -30.0)
        self.assertIn("PAST --timeout by 0m30s (ending: grace 30s)", round_status.beat_text(v))
        self.beat(timeout_s=None)
        v = round_status.beat_view(self.ln, now=self.t0 + 90)
        self.assertIsNone(v["remaining_s"])
        self.assertIn("no timeout", round_status.beat_text(v))

    def test_a_clock_that_went_back_is_not_a_negative_time(self):
        self.beat()
        v = round_status.beat_view(self.ln, now=self.t0 - 50)
        self.assertEqual((v["elapsed_s"], v["last_activity_s"]), (0.0, 0.0))

    def test_a_missing_or_broken_record_is_said_so(self):
        v = round_status.beat_view(self.ln, now=self.t0)
        self.assertFalse(v["ok"])
        self.assertIn("no heartbeat record", v["problem"])
        path = round_headless.beat_path(self.ln)
        for text in ("{not json", "[]", "null", '{"started_at": "yesterday"}', '{"started_at": true}',
                     '{"started_at": 5, "timeout_s": "soon"}', ""):
            with open(path, "w") as f:
                f.write(text)
            v = round_status.beat_view(self.ln, now=self.t0)
            self.assertFalse(v["ok"], text)
            self.assertIn(path, v["problem"])
            self.assertTrue(round_status.beat_text(v).startswith("heartbeat unknown"))
        os.remove(path)
        os.mkdir(path)  # unreadable: a folder
        self.assertFalse(round_status.beat_view(self.ln, now=self.t0)["ok"])

    def test_a_record_of_a_killed_run_is_not_shown_as_the_running_one(self):
        gone = subprocess.Popen([sys.executable, "-c", "pass"])
        gone.wait()  # its pid is free now (reaped)
        self.beat(launcher_pid=gone.pid)
        v = round_status.beat_view(self.ln, now=self.t0 + 50)
        self.assertFalse(v["ok"])
        self.assertIn("earlier run", v["problem"])
        self.beat(launcher_pid=os.getpid())
        self.assertTrue(round_status.beat_view(self.ln, now=self.t0 + 50)["ok"])

    def test_a_record_of_a_run_that_ended_is_not_shown_as_running(self):
        self.beat(ended_at=self.t0 + 5, ended_by="exit")
        v = round_status.beat_view(self.ln, now=self.t0 + 50)
        self.assertEqual(v, {"ok": True, "between": True})
        self.assertNotIn("running 0m", round_status.beat_text(v))

    def test_quiet_after_from_the_configuration(self):
        self.assertEqual(round_status.quiet_after({}), (900, None))
        self.assertEqual(round_status.quiet_after({"headless": {"quiet_after_s": 120}}), (120.0, None))
        for bad in (0, -5, "10", True, float("nan")):
            sec, why = round_status.quiet_after({"headless": {"quiet_after_s": bad}})
            self.assertEqual(sec, 900)
            self.assertIn("quiet_after_s", why)
        for bad in (5, "x", [1], True, 0, False, "", []):  # `headless = 5` in round.toml: no traceback, the default is used
            sec, why = round_status.quiet_after({"headless": bad})
            self.assertEqual(sec, 900, bad)
            self.assertIn("[headless]", why)


@needs_git
@unittest.skipIf(os.name == "nt", "headless launch uses POSIX process groups and file locks")
class Run(L2Fixture):
    """A real headless run with the stand-in claude, and `pai round status` while it goes."""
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
        self.config = os.path.join(self.tmp, "round.toml")
        with open(self.config, "w") as f:
            f.write("[headless]\nquiet_after_s = 2\n")
        env = mock.patch.dict(os.environ, {"PAI_ROUND_CLAUDE": prog, "FAKE_HEADLESS": self.fake, "CLAUDECODE": "1",
                                           "PAI_ROUND_CONFIG": self.config,
                                           "PAI_ROUND_TMUX_SOCKET": os.path.join(self.tmp, "no-tmux.sock")})
        env.start()
        self.addCleanup(env.stop)

    def lane(self):
        return rnd.load_round(self.file)["lanes"][0]

    def behave(self, **b):
        with open(os.path.join(self.fake, "behavior.json"), "w") as f:
            json.dump(b, f)

    def start(self, *extra):
        p = subprocess.Popen([sys.executable, "-B", rnd.__file__, "launch", "alpha", "--round-file", self.file, "--headless",
                              "--max-budget-usd", "1", "--write", *extra], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.addCleanup(self.end, p)
        self.addCleanup(self.release)  # before the end (clean-ups run last first): a held stand-in goes on its own
        beat = round_headless.beat_path(self.lane())
        self.until(lambda: os.path.exists(os.path.join(self.fake, "calls.jsonl")), "claude did not start")
        return p, beat

    def until(self, cond, what):
        """Wait until cond() is true, at most WAIT_S seconds, else fail with `what`."""
        deadline = time.monotonic() + WAIT_S
        while not cond():
            if time.monotonic() > deadline:
                self.fail("%s (after %d s)" % (what, WAIT_S))
            time.sleep(0.05)

    def release(self):
        """End the hold of the stand-in (behave(hold="go")): it then says its result and exits 0."""
        open(os.path.join(self.fake, "go"), "w").close()

    def settled(self, rec):
        """Wait until the held stand-in has written all it writes before its hold (the init event to its output, its
        err line), so nothing of the run moves any more until the test releases it. Returns (mtime, name) of the newest."""
        def written(path, text):
            try:
                with open(path) as f:
                    return text in f.read()
            except OSError:
                return False
        self.until(lambda: written(rec["output"], '"init"') and written(rec["err"], "claude started"),
                   "the stand-in did not write its init event and err line")
        return round_status.newest_activity([rec["output"], rec["err"]], self.lane()["handoff_dir"])

    def clock(self, now):
        """`pai round status` reads the heartbeat at `now` (a time the test sets) instead of time.time(). Returns the list
        of the times it was read at."""
        real, reads = round_status.beat_view, []

        def at(ln, now=None, quiet_s=round_status.QUIET_AFTER_S):
            reads.append(clock_now[0])
            return real(ln, now=clock_now[0], quiet_s=quiet_s)

        clock_now = [now]
        p = mock.patch.object(round_status, "beat_view", at)
        p.start()
        self.addCleanup(p.stop)
        self.set_clock = lambda t: clock_now.__setitem__(0, t)
        return reads

    @staticmethod
    def end(p):
        """Clean-up of a launcher the test started: killed if it still runs, and always waited for. A kill alone leaves the
        process unreaped (a case that failed before its own p.wait, e.g. "claude did not start" under load), and the
        strict runner then reports it as a leaked subprocess."""
        if p.poll() is None:
            p.kill()
        p.wait()

    def status(self):
        code, out, err = self.run_round("status", self.file, "--json")
        self.assertEqual(code, 0, out + err)
        row = json.loads(out)["lanes"][0]
        return row["headless"], out

    def test_status_with_a_headless_that_is_not_a_table_in_round_toml_shows_the_default_and_says_so(self):
        for bad in ("headless = 5\n", 'headless = "x"\n', "headless = [1]\n", "headless = true\n"):
            with open(self.config, "w") as f:
                f.write(bad)
            code, out, err = self.run_round("status", self.file, "--json")
            self.assertEqual(code, 0, bad + out + err)
            self.assertNotIn("Traceback", err)
            row = json.loads(out)["lanes"][0]
            self.assertIn("[headless]", row["quiet_problem"], bad)
            code, out, err = self.run_round("status", self.file)
            self.assertEqual(code, 0, bad + out + err)
            self.assertNotIn("Traceback", err)

    def test_status_shows_the_run_a_pause_and_the_end(self):
        self.behave(hold="go", err="claude started")
        p, beat = self.start("--timeout", "100")
        with open(beat) as f:
            rec = json.load(f)
        self.assertEqual((rec["timeout_s"], rec["grace_s"], rec["ended_at"], rec["format"]),
                         (100.0, 30.0, None, "pai-headless-beat/1"))
        self.assertTrue(rec["err"].endswith(".err") and rec["output"].endswith(".jsonl"))
        moved, _ = self.settled(rec)
        self.assertGreater(moved, rec["started_at"])  # the stand-in's writes come after the start the record gives
        # 1 s after claude last wrote: not quiet, and the times count from the run's start
        reads = self.clock(moved + 1.0)
        h, _ = self.status()
        b = h["beat"]
        self.assertTrue(h["running"] and b["ok"], b)
        self.assertEqual(reads, [moved + 1.0])  # the status read the heartbeat once, on the test's clock
        self.assertEqual(b["elapsed_s"], round(moved + 1.0 - rec["started_at"], 1))
        self.assertEqual(b["remaining_s"], round(100 - (moved + 1.0 - rec["started_at"]), 1))
        self.assertFalse(b["quiet"])  # claude wrote to its .err a moment ago
        self.assertEqual(b["last_activity_s"], 1.0)
        self.assertTrue(b["last_activity_s"] <= b["elapsed_s"] and b["last_activity_in"], b)
        # a pause: nothing moves for longer than quiet_after_s (2 s here)
        self.set_clock(moved + 2.6)
        h, _ = self.status()
        b = h["beat"]
        self.assertTrue(b["quiet"], b)
        self.assertEqual(reads[-1], moved + 2.6)  # read on the test's clock, as above
        self.assertEqual(b["last_activity_s"], 2.6)  # the clock is set, so the pause is exact (it was >= 2.0)
        self.assertLessEqual(b["last_activity_s"], b["elapsed_s"] + 0.1)
        code, out, err = self.run_round("status", self.file)
        self.assertIn("QUIET ", out)
        self.assertIn("of --timeout left", out)
        # the lane writes into its handoff folder: that is activity, and the QUIET mark goes
        handoff = self.lane()["handoff_dir"]
        os.makedirs(handoff, exist_ok=True)
        with open(os.path.join(handoff, "STATUS.md"), "w") as f:
            f.write("doing\n")
        self.set_clock(os.stat(os.path.join(handoff, "STATUS.md")).st_mtime + 0.5)
        h, _ = self.status()
        self.assertFalse(h["beat"]["quiet"], h["beat"])
        self.assertEqual(h["beat"]["last_activity_in"], "STATUS.md")
        # the end
        self.release()
        p.wait(timeout=WAIT_S)
        h, out = self.status()
        self.assertFalse(h["running"])
        self.assertIsNone(h["beat"])
        code, text, err = self.run_round("status", self.file)
        self.assertNotIn("QUIET", text)
        self.assertNotIn("of --timeout left", text)
        with open(beat) as f:
            self.assertIsNotNone(json.load(f)["ended_at"])

    def test_status_does_not_stop_a_quiet_run(self):
        self.behave(hold="go", err="claude started")
        p, beat = self.start("--timeout", "100")
        with open(beat) as f:
            self.settled(json.load(f))
        # the real clock here: the status says QUIET once quiet_after_s (2 s) has gone by with nothing moving
        self.until(lambda: self.status()[0]["beat"]["quiet"], "status never said QUIET")
        for _ in range(3):
            self.assertTrue(self.status()[0]["beat"]["quiet"])
        self.assertIsNone(p.poll(), "status ended the run")
        self.release()
        p.wait(timeout=WAIT_S)
        self.assertEqual(p.returncode, 0)

    def test_status_watch_reads_the_threshold_from_the_config_it_was_given(self):
        other = os.path.join(self.tmp, "other.toml")
        with open(other, "w") as f:
            f.write("[headless]\nquiet_after_s = 7\n")
        seen = []
        real = round_status.status

        def spy(r, *a, **k):
            seen.append(k.get("cfg"))
            return real(r, *a, **k)

        # Ctrl-C at the watch's own pause only. A patched time.sleep would also go off inside the status: subprocess's
        # wait(timeout) polls with time.sleep, so when a `git status` child had not ended at the first poll (under load)
        # the KeyboardInterrupt came from there and that child was never waited for (a leaked subprocess).
        stops = []

        def ctrl_c(seconds):
            stops.append(seconds)
            raise KeyboardInterrupt

        real_watch = rnd.status_watch

        def watch(a, out, **k):
            return real_watch(a, out, **dict(k, sleep=ctrl_c))

        with mock.patch.object(round_status, "status", spy), mock.patch.object(rnd, "status_watch", watch):
            code, out, err = self.run_round("--config", other, "status", self.file, "--watch", "1")
        self.assertEqual(code, 0, out + err)
        self.assertEqual(stops, [1.0], "the watch did not end at its own pause")
        self.assertTrue(seen, "the watch never looked at the status")
        self.assertEqual([(c or {}).get("headless", {}).get("quiet_after_s") for c in seen], [7] * len(seen))

    def test_a_record_that_is_gone_or_broken_while_the_run_goes(self):
        self.behave(hold="go", err="x")
        p, beat = self.start()
        for text in (None, "{broken"):
            if text is None:
                os.remove(beat)
            else:
                with open(beat, "w") as f:
                    f.write(text)
            h, _ = self.status()
            self.assertTrue(h["running"])
            self.assertFalse(h["beat"]["ok"])
            self.assertIn(beat, h["beat"]["problem"])
            code, out, err = self.run_round("status", self.file)
            self.assertEqual(code, 0)
            self.assertIn("heartbeat unknown", out)
        self.release()
        p.wait(timeout=WAIT_S)
        self.assertEqual(p.returncode, 0)

    def test_a_record_that_cannot_be_written_does_not_stop_the_run(self):
        self.behave(sleep=0)
        os.makedirs(round_headless.beat_path(self.lane()))  # a folder where the record goes
        code, out, err = self.run_round("launch", "alpha", "--round-file", self.file, "--headless", "--max-budget-usd", "1", "--write")
        self.assertEqual(code, 0, out + err)
        self.assertIn("NOT WRITTEN", out)
        self.assertEqual(self.lane()["headless"]["runs"], 1)

    def test_a_timeout_marks_the_record_ended(self):
        self.behave(sleep=30, err="x")
        code, out, err = self.run_round("launch", "alpha", "--round-file", self.file, "--headless", "--max-budget-usd", "1",
                                        "--timeout", "1", "--write")
        self.assertEqual(code, 1, out + err)
        with open(round_headless.beat_path(self.lane())) as f:
            rec = json.load(f)
        self.assertIsNotNone(rec["ended_at"])
        self.assertTrue(rec["ended_by"].startswith("timeout"), rec)
        self.assertFalse(self.status()[0]["running"])


if __name__ == "__main__":
    unittest.main()
