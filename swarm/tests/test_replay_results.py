"""Z3 (NIGHT-20261207): PAI's headless bookkeeping against 551 real `claude -p` runs.

The fixture is what a runner kept of real runs (structure and numbers only; see fixtures/claude_results/README.md).
Until now run_cost, result_in and the failure test were only tried on output a test invented. Every run here goes
through round_headless.result_in / run_failed / record, with no claude and no git."""
import collections
import gzip
import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
FIXTURE = os.path.join(HERE, "fixtures", "claude_results", "night-runs.jsonl.gz")
sys.path.insert(0, os.path.dirname(HERE))
_spec = importlib.util.spec_from_file_location("replay_results", os.path.join(ROOT, "tools", "replay_results.py"))
rr = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(rr)
import round_headless as rh  # noqa: E402

_CACHE = {}


def runs():
    if "runs" not in _CACHE:
        _CACHE["runs"] = rr.load(FIXTURE)
    return _CACHE["runs"]


def replayed():
    if "done" not in _CACHE:
        with tempfile.TemporaryDirectory(prefix="pai-replay-test-") as d:
            _CACHE["done"], _CACHE["lane"] = rr.replay(runs(), d)
    return _CACHE["done"], _CACHE["lane"]


@unittest.skipIf(os.name == "nt", "record() uses POSIX file locks")
class RealRuns(unittest.TestCase):
    def test_the_fixture_is_what_the_readme_says(self):
        rs = runs()
        self.assertEqual(len(rs), 551)
        self.assertEqual([r["run"] for r in rs], ["r%03d" % i for i in range(1, 552)])
        self.assertLess(os.path.getsize(FIXTURE), 60000)
        for r in rs:  # no text, no paths: only structure and numbers
            for x in r["results"]:
                self.assertNotIn("result", x)
                self.assertRegex(x["session"], r"^s\d{3}$")
        self.assertNotIn(os.sep + "home" + os.sep, gzip.open(FIXTURE, "rt").read())

    def test_the_counts_are_the_ones_counted_by_hand(self):
        done, _ = replayed()
        c = collections.Counter()
        for d in done:
            c["ok"] += not d["failed"]
            c["is_error"] += d["failed"] and d["is_error"]
            c["killed_with_result"] += d["failed"] and d["has_result"] and not d["is_error"]
            c["no_result"] += not d["has_result"]
        self.assertEqual(len(done), 551)
        self.assertEqual(c["no_result"], 5)
        self.assertEqual(c["is_error"], 59)
        self.assertEqual(c["killed_with_result"], 6)
        self.assertEqual(c["ok"], 481)
        # 487 runs ended in a result that is success and not an error: the 481 and the 6 that were stopped
        # (exit 143 or none) after claude had already printed one
        self.assertEqual(sum(1 for d in done if d["has_result"] and d["subtype"] == "success" and not d["is_error"]), 487)

    def test_success_with_is_error_counts_as_a_failure(self):
        done, _ = replayed()
        errs = [d for d in done if d["is_error"]]
        self.assertEqual(len(errs), 59)
        for d in errs:
            self.assertEqual(d["subtype"], "success")
            self.assertTrue(d["failed"], d["run"])
        self.assertTrue(rh.run_failed(None, 0, {"subtype": "success", "is_error": True}))
        self.assertFalse(rh.run_failed(None, 0, {"subtype": "success", "is_error": False}))

    def test_a_run_without_a_result_or_with_a_nonzero_exit_failed_and_has_no_cost(self):
        done, _ = replayed()
        for d in done:
            if not d["has_result"]:
                self.assertTrue(d["failed"], d["run"])
                self.assertIsNone(d["cost"], d["run"])
            if d["exit"] != 0:
                self.assertTrue(d["failed"], d["run"])
        self.assertEqual(sum(d["cost"] is None for d in done), 5)
        # none of the 5 exited 0, so the fixture cannot show that a clean exit with no result is a failure: say it here
        self.assertTrue(all(d["exit"] != 0 for d in done if not d["has_result"]))
        with tempfile.TemporaryDirectory(prefix="pai-replay-test-") as folder:
            (d,), lane = rr.replay([{"run": "x", "exit": 0, "last_event_type": "assistant", "results": []}], folder)
        self.assertTrue(d["failed"])
        self.assertIsNone(d["cost"])
        self.assertEqual(lane["unknown_cost_runs"], 1)

    def test_the_last_result_line_of_a_run_is_the_one_read(self):
        done, _ = replayed()
        multi = [(r, d) for r, d in zip(runs(), done) if len(r["results"]) > 1]
        self.assertEqual(len(multi), 61)
        for r, d in multi:
            last = r["results"][-1]
            self.assertEqual(d["reported"], float(last["total_cost_usd"]), r["run"])
            self.assertEqual(d["is_error"], bool(last["is_error"]), r["run"])
            self.assertEqual(d["session"], last["session"], r["run"])
        # and it matters: in some run an earlier line says something different
        self.assertTrue(any(r["results"][0]["total_cost_usd"] != r["results"][-1]["total_cost_usd"] for r, _ in multi))

    def test_a_resumed_session_costs_add_up_to_the_last_total_claude_reported(self):
        done, _ = replayed()
        by = collections.OrderedDict()
        for d in done:
            if d["session"]:
                by.setdefault(d["session"], []).append(d)
        resumed = {s: ds for s, ds in by.items() if len(ds) > 1}
        self.assertEqual(len(by), 522)
        self.assertEqual(len(resumed), 13)
        # the totals as the fixture has them, read without PAI
        want = {}
        for r in runs():
            for x in r["results"]:
                want[x["session"]] = x["total_cost_usd"]
        for s, ds in resumed.items():
            self.assertGreaterEqual(len(ds), 2)
            self.assertAlmostEqual(sum(d["cost"] for d in ds), want[s], delta=1e-5, msg=s)
            # each later run cost less than the session's total so far: it was not counted twice
            for d in ds[1:]:
                self.assertLess(d["cost"], d["reported"] + 1e-9, s)
            self.assertGreater(sum(d["cost"] for d in ds), max(d["cost"] for d in ds), s)

    def test_the_lane_total_is_the_sum_of_every_session_s_last_total(self):
        done, lane = replayed()
        last = {}
        for r in runs():
            for x in r["results"]:
                last[x["session"]] = x["total_cost_usd"]
        # each run's cost is rounded to 6 places: 551 runs can differ by up to 551 * 5e-7
        self.assertAlmostEqual(lane["usd"], sum(last.values()), delta=3e-4)
        self.assertEqual(lane["runs"], 551)
        self.assertEqual(lane["unknown_cost_runs"], 5)
        self.assertEqual(lane["last_exit"], -9)

    def test_an_int_total_cost_is_read_like_a_float(self):
        ints = [(r, x) for r in runs() for x in r["results"] if isinstance(x["total_cost_usd"], int)]
        self.assertEqual(len(ints), 37)
        for r, x in ints:  # each of those lines on its own, as the only line of a run
            run = {"run": r["run"], "exit": 0, "results": [x]}
            with tempfile.TemporaryDirectory(prefix="pai-replay-test-") as d:
                (done,), lane = rr.replay([run], d)
            self.assertEqual(done["reported"], 0.0)
            self.assertEqual(done["cost"], 0.0, r["run"])
            self.assertEqual(lane["unknown_cost_runs"], 0)
        synthetic = [{"run": "a", "exit": 0, "results": [{"type": "result", "subtype": "success", "is_error": False,
                                                          "session": "x", "total_cost_usd": 3}]},
                     {"run": "b", "exit": 0, "results": [{"type": "result", "subtype": "success", "is_error": False,
                                                          "session": "x", "total_cost_usd": 5}]}]
        with tempfile.TemporaryDirectory(prefix="pai-replay-test-") as d:
            done, lane = rr.replay(synthetic, d)
        self.assertEqual([x["cost"] for x in done], [3.0, 2.0])
        self.assertEqual(lane["usd"], 5.0)


class ShapesTheFixtureDoesNotHave(unittest.TestCase):
    """PAIR11 W5: the 551 runs never show these shapes, so a change to the helpers here went unseen by the tests
    above (replay review R2: the five mutations that survived them). Each test below is the one that sees one."""

    def ok(self, **kw):
        return dict({"type": "result", "subtype": "success", "is_error": False, "session_id": "s"}, **kw)

    def test_a_run_that_was_stopped_failed_even_with_a_clean_exit_and_a_good_result(self):
        # replay always passes why=None; launch passes the reason it stopped the run (a timeout, a pause)
        res = self.ok(total_cost_usd=0.5)
        self.assertFalse(rh.run_failed(None, 0, res))
        self.assertTrue(rh.run_failed("timeout", 0, res))
        self.assertTrue(rh.run_failed("paused", 0, res))

    def test_an_older_cost_usd_field_is_read_when_total_cost_usd_is_missing(self):
        self.assertEqual(rh.reported_cost({"type": "result", "cost_usd": 0.25}), 0.25)
        self.assertEqual(rh.reported_cost({"type": "result", "cost_usd": 0}), 0.0)
        self.assertEqual(rh.reported_cost({"type": "result", "total_cost_usd": 0.5, "cost_usd": 0.1}), 0.5)  # total first
        self.assertIsNone(rh.reported_cost({"type": "result"}))

    def test_a_total_below_what_the_session_had_is_taken_as_this_run_s_own(self):
        # the fixture's sessions only grow; a smaller total (claude started the count over) is not a negative cost
        prev = {"sessions": {"s": 2.0}}
        self.assertEqual(rh.run_cost(prev, "s", 0.5), 0.5)
        self.assertEqual(rh.run_cost(prev, "s", 2.75), 0.75)
        self.assertEqual(rh.run_cost(prev, "s", 2.0), 0.0)
        self.assertEqual(rh.run_cost(prev, "other", 0.5), 0.5)
        self.assertIsNone(rh.run_cost(prev, "s", None))

    def test_a_bool_is_not_a_cost(self):
        for v in (True, False):
            with self.subTest(total_cost_usd=v):
                self.assertIsNone(rh.reported_cost(self.ok(total_cost_usd=v)))
                self.assertIsNone(rh.reported_cost({"type": "result", "cost_usd": v}))
        self.assertEqual(rh.reported_cost(self.ok(total_cost_usd=1)), 1.0)  # an int is a number; a bool is not

    def test_a_result_line_without_a_cost_is_still_the_result(self):
        # a result that says nothing of cost (an error result) is the run's result: never skipped for an older line
        bare = self.ok(subtype="error_during_execution", is_error=True)
        self.assertEqual(rh.result_in(json.dumps(bare)), bare)
        stream = "\n".join([json.dumps({"type": "system", "subtype": "init"}), json.dumps(self.ok(total_cost_usd=0.3)),
                            json.dumps({"type": "assistant", "message": {"content": []}}), json.dumps(bare)])
        got = rh.result_in(stream)
        self.assertEqual(got, bare)
        self.assertTrue(rh.run_failed(None, 0, got))
        self.assertIsNone(rh.reported_cost(got))  # a run of unknown cost, not the earlier line's 0.3
        self.assertIsNone(rh.result_in(json.dumps({"type": "system", "subtype": "init"})))


@unittest.skipIf(os.name == "nt", "record() uses POSIX file locks")
class ScoreCard(unittest.TestCase):
    def run_tool(self, *args):
        env = {k: v for k, v in os.environ.items() if k not in ("PYTHONPATH",)}
        return subprocess.run([sys.executable, "-B", os.path.join(ROOT, "tools", "replay_results.py"), *args],
                              capture_output=True, text=True, env=env, timeout=120)

    def test_the_card_has_the_counts(self):
        p = self.run_tool(FIXTURE, "--json")
        self.assertEqual(p.returncode, 0, p.stderr)
        sc = json.loads(p.stdout)
        c = sc["counts"]
        self.assertEqual((c["runs"], c["ok"], c["failed"], c["no_result"]), (551, 481, 70, 5))
        self.assertEqual((c["failed_is_error"], c["failed_exit_nonzero_with_result"], c["failed_no_result"]), (59, 6, 5))
        self.assertEqual(c["subtype_success_not_error"], 487)
        self.assertEqual((c["sessions"], c["sessions_resumed"], c["sessions_resumed_that_add_up"]), (522, 13, 13))
        self.assertEqual(sc["mismatch"], [])
        text = self.run_tool(FIXTURE)
        self.assertEqual(text.returncode, 0, text.stderr)
        self.assertIn("551", text.stdout)
        self.assertIn("whose recorded costs add up", text.stdout)

    def test_a_plain_jsonl_gives_the_same_card(self):
        with tempfile.TemporaryDirectory(prefix="pai-replay-test-") as d:
            plain = os.path.join(d, "runs.jsonl")
            with gzip.open(FIXTURE, "rt") as f, open(plain, "w") as g:
                g.write(f.read())
            a, b = self.run_tool(FIXTURE, "--json"), self.run_tool(plain, "--json")
        self.assertEqual(a.stdout, b.stdout)

    def test_an_unreadable_or_bad_file_is_exit_2_not_a_traceback(self):
        with tempfile.TemporaryDirectory(prefix="pai-replay-test-") as d:
            bad = os.path.join(d, "bad.jsonl")
            with open(bad, "w") as f:
                f.write("not json\n")
            for path in (bad, os.path.join(d, "missing.jsonl")):
                p = self.run_tool(path)
                self.assertEqual(p.returncode, 2, p.stderr)
                self.assertNotIn("Traceback", p.stderr)

    def test_the_card_says_so_when_a_session_does_not_add_up(self):
        # a stand-in whose run_cost forgets the earlier runs of a session: the card must go red, with the session named
        orig = rh.run_cost
        rh.run_cost = lambda previous, session, reported: reported
        try:
            sc = rr.card(runs())
        finally:
            rh.run_cost = orig
        self.assertEqual(len(sc["mismatch"]), 13)
        self.assertEqual(sc["counts"]["sessions_resumed_that_add_up"], 0)


if __name__ == "__main__":
    unittest.main()
