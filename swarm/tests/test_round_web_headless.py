"""pai round web shows the headless runs (W1..W4 of PAIR20 webheadless). The page reads the same functions as
`pai round status` and `pai round wait`, never starts or stops anything, and never fails on a bad record."""
import http.client
import json
import os
import shutil
import sys
import tempfile
import threading
import time
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.dirname(HERE))
import round_headless as rh  # noqa: E402
import round_status as rs  # noqa: E402
import round_web  # noqa: E402
from test_round_board import make_round  # noqa: E402


def ev(**kw):
    return dict({"kind": "headless", "at": "2026-12-13T00:10:00Z", "exit": 0, "cost_usd": 0.5, "output": "/nonexistent/o.json"}, **kw)


class Fixture(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        os.environ["PAI_ROUND_TMUX_SOCKET"] = os.path.join(self.tmp, "no-tmux")
        self.addCleanup(os.environ.pop, "PAI_ROUND_TMUX_SOCKET", None)
        self.r = make_round(self.tmp)
        for ln in self.r["lanes"]:
            os.makedirs(ln["work_dir"])
            os.makedirs(ln["handoff_dir"])
        self.file = os.path.join(self.r["state_dir"], "ROUND.json")

    def write(self):
        with open(self.file, "w", encoding="utf-8") as f:
            json.dump(self.r, f)

    def board(self, cfg=None):
        self.write()
        return round_web.Board(self.file, cfg={} if cfg is None else cfg)

    def status(self, cfg=None):
        return self.board(cfg).status({}, "sid")

    def lane(self, name="alpha"):
        return next(x for x in self.status()["lanes"] if x["lane"] == name)


class Data(Fixture):
    def test_no_headless_run_is_as_before(self):
        s = self.status()
        self.assertIsNone(s["headless"])
        for x in s["lanes"]:
            self.assertIsNone(x["headless"])

    def test_ended_lane_shows_runs_cost_exit_refusals_reason_login_done(self):
        a = self.r["lanes"][0]
        a["headless"] = {"runs": 3, "usd": 1.25, "unknown_cost_runs": 1, "last_exit": 1}
        a["events"] = [ev(), ev(exit=1, cost_usd=None, stopped=None,
                              reason={"text": "Invalid API key", "login": True},
                              refused={"guard": 2, "permission": 1, "classifier": 0, "builtin": 1, "first": ["guard: no push"]})]
        open(os.path.join(a["handoff_dir"], "DONE"), "w").close()
        h = self.lane()["headless"]
        self.assertFalse(h["running"])
        self.assertEqual((h["runs"], h["usd"], h["unknown_cost_runs"], h["last_exit"]), (3, 1.25, 1, 1))
        self.assertEqual(h["last"]["reason"], {"text": "Invalid API key", "login": True})
        self.assertEqual(h["last"]["refused_total"], 4)
        self.assertEqual(h["last"]["refused"]["first"], ["guard: no push"])
        self.assertTrue(h["done"])
        self.assertIsNone(h["beat"])
        self.assertIsNone(self.lane("beta")["headless"])

    def test_round_total_and_budget_line(self):
        self.r["lanes"][0]["headless"] = {"runs": 1, "usd": 1.25, "unknown_cost_runs": 0, "last_exit": 0}
        self.r["lanes"][1]["headless"] = {"runs": 2, "usd": 0.75, "unknown_cost_runs": 2, "last_exit": 0}
        t = self.status({"budget": {"pause_at_usd": 5}})["headless"]
        self.assertEqual((t["headless_usd"], t["unknown_cost_runs"], t["runs"], t["pause_at_usd"], t["pause_problem"]), (2.0, 2, 3, 5.0, None))
        t = self.status({"budget": {"pause_at_usd": "lots"}})["headless"]
        self.assertIsNone(t["pause_at_usd"])
        self.assertIn("ignored", t["pause_problem"])
        self.assertIsNone(self.status()["headless"]["pause_at_usd"])

    def test_round_total_is_the_one_the_budget_line_counts(self):
        """The page's total and its "over" are round_collect.round_total (headless, rc and jev spending of every lane),
        not the sum of the headless summaries: the round pauses on that number."""
        import round_collect
        a = self.r["lanes"][0]
        a["headless"] = {"runs": 1, "usd": 1.0, "unknown_cost_runs": 0, "last_exit": 0}
        with open(os.path.join(a["work_dir"], "usage.jsonl"), "w") as f:
            f.write(json.dumps({"total_cost_usd": 3.0}) + "\n")
        cfg = {"budget": {"pause_at_usd": 2}}
        t = self.status(cfg)["headless"]
        self.write()
        self.assertEqual(t["usd"], round_collect.round_total(dict(self.r, _path=self.file), cfg)[0])
        self.assertEqual((t["usd"], t["headless_usd"], t["over"]), (3.0, 1.0, True))
        self.assertFalse(self.status({"budget": {"pause_at_usd": 4}})["headless"]["over"])

    def test_done_needs_the_lanes_own_handoff_dir(self):
        a = self.r["lanes"][0]
        a["headless"] = {"runs": 1, "usd": 0.1, "unknown_cost_runs": 0, "last_exit": 0}
        del a["handoff_dir"]
        open("DONE", "w").close()  # the working directory of the test run, which a relative path would find
        self.addCleanup(os.remove, "DONE")
        self.assertFalse(self.lane()["headless"]["done"])

    def test_exit_true_is_not_exit_1(self):
        a = self.r["lanes"][0]
        a["headless"] = {"runs": 1, "usd": 0.1, "unknown_cost_runs": 0, "last_exit": 0}
        a["events"] = [{"kind": "headless", "exit": True}]
        self.assertIsNone(self.lane()["headless"]["last"]["exit"])

    def test_running_lane_beat_quiet_and_parity_with_round_status(self):
        a = self.r["lanes"][0]
        a["headless"] = {"runs": 1, "usd": 0.2, "unknown_cost_runs": 0, "last_exit": 0}
        lk = rh.lock(a)
        self.addCleanup(lk.close)
        t0 = time.time() - 2000
        self.assertIsNone(rh.write_beat(a, {"run_id": "alpha/r", "started_at": t0, "timeout_s": 7200, "grace_s": 30,
                                            "output": os.path.join(a["work_dir"], "o"), "err": os.path.join(a["work_dir"], "e"),
                                            "ended_at": None}))
        os.utime(a["handoff_dir"], (t0, t0))
        h = self.lane()["headless"]
        self.assertTrue(h["running"])
        self.assertTrue(h["beat"]["ok"])
        self.assertTrue(h["beat"]["quiet"])
        self.assertGreaterEqual(h["beat"]["last_activity_s"], 1999)
        # the page says what `pai round status` says, from the same rows
        self.write()
        import rc
        r = dict(self.r, _path=self.file)
        rows = rs.status(r, tmux=rc.Tmux(os.environ["PAI_ROUND_TMUX_SOCKET"]), cfg={})
        text = rs.render(r, rows)
        self.assertIn(h["line"], text)
        self.assertIn(h["beat"]["text"], text)
        self.assertIn("QUIET", h["beat"]["text"])

    def test_bad_missing_and_old_records_do_not_break_the_page(self):
        a, b = self.r["lanes"]
        a["headless"] = "five"
        a["events"] = "nope"
        b["headless"] = {"runs": "x", "usd": None, "last_exit": [1]}
        b["events"] = [3, None, {"kind": "headless"}, {"kind": "headless", "reason": "text", "refused": [1], "cost_usd": "x"},
                       {"kind": "headless", "reason": {"text": 5, "login": "y"}, "refused": {"guard": "z", "first": 7}}]
        with open(os.path.join(b["work_dir"], "headless.beat.json"), "w") as f:
            f.write("{not json")
        open(os.path.join(b["work_dir"], "headless.lock"), "w").close()
        s = self.status()
        json.dumps(s)
        self.assertEqual(len(s["lanes"]), 2)

    def test_old_run_record_without_reason_or_refused(self):
        a = self.r["lanes"][0]
        a["headless"] = {"runs": 1, "usd": 0.1, "unknown_cost_runs": 0, "last_exit": 0}
        a["events"] = [{"kind": "headless", "exit": 0}]
        h = self.lane()["headless"]
        self.assertIsNone(h["last"]["reason"])
        self.assertEqual(h["last"]["refused_total"], 0)


class ShownState(Fixture):
    """W2: a lane with a headless record has no tmux window by design; the page does not show that in red."""

    def shown(self, name="alpha"):
        x = self.lane(name)
        return x["state"], x["shown_state"], x["shown_class"]

    def test_headless_lane_without_window_is_neutral_not_no_window(self):
        a = self.r["lanes"][0]
        a["headless"] = {"runs": 1, "usd": 0.1, "unknown_cost_runs": 0, "last_exit": 0}
        self.assertEqual(self.shown(), ("no-window", "headless: ended", "headless-ended"))  # status row unchanged

    def test_running_headless_lane(self):
        a = self.r["lanes"][0]
        a["headless"] = {"runs": 1, "usd": 0.1, "unknown_cost_runs": 0, "last_exit": 0}
        lk = rh.lock(a)
        self.addCleanup(lk.close)
        self.assertEqual(self.shown(), ("no-window", "headless: running", "headless-running"))

    def test_lane_that_should_have_a_window_stays_red(self):
        self.assertEqual(self.shown("beta"), ("no-window", "no-window", "state-no-window"))

    def test_only_no_window_is_replaced(self):
        for st in ("exited", "running", "idle"):
            self.assertEqual(round_web.shown_state({"state": st, "headless": {"running": False}}, None), (st, "state-" + st))

    def test_status_fields_of_pai_round_status_are_untouched(self):
        a = self.r["lanes"][0]
        a["headless"] = {"runs": 1, "usd": 0.1, "unknown_cost_runs": 0, "last_exit": 0}
        self.write()
        import rc
        r = dict(self.r, _path=self.file)
        row = rs.status(r, tmux=rc.Tmux(os.environ["PAI_ROUND_TMUX_SOCKET"]), cfg={})[0]
        self.assertEqual(row["state"], "no-window")
        self.assertNotIn("shown_state", row)


class Web(Fixture):
    def serve(self):
        self.write()
        self.httpd, self.app = round_web.serve(self.file, 0, "tok-" + "x" * 20, cfg={})
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()
        self.addCleanup(self.httpd.server_close)
        self.addCleanup(self.httpd.shutdown)
        self.port = self.httpd.server_address[1]

    def get(self, path, cookie=None):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        try:
            h = {"Host": "127.0.0.1:%d" % self.port}
            if cookie:
                h["Cookie"] = cookie
            c.request("GET", path, headers=h)
            r = c.getresponse()
            return r.status, dict(r.getheaders()), r.read()
        finally:
            c.close()

    def test_hostile_text_travels_as_json_and_the_page_has_no_action(self):
        a = self.r["lanes"][0]
        evil = "</script><script>alert(1)</script>\"'<img src=x onerror=alert(2)>" + "A" * 100000
        a["headless"] = {"runs": 1, "usd": 0.1, "unknown_cost_runs": 0, "last_exit": 1}
        a["events"] = [ev(exit=1, reason={"text": evil, "login": False},
                          refused={"guard": 1, "permission": 0, "classifier": 0, "first": [evil]})]
        self.serve()
        cookie = self.get("/open?t=tok-" + "x" * 20)[1]["Set-Cookie"].split(";")[0]
        code, h, body = self.get("/api/round/status", cookie)
        self.assertEqual(code, 200)
        self.assertEqual(h["Content-Type"].split(";")[0], "application/json")
        text = json.loads(body)["lanes"][0]["headless"]["last"]["reason"]["text"]
        self.assertTrue(text.startswith("</script>"))
        self.assertLessEqual(len(text), 1000)  # cut for the page
        page = self.get("/", cookie)[2]
        self.assertNotIn(b"<form", page)
        self.assertNotIn(b"<button", page.replace(b'<button type="button" id="refresh">', b""))
        js = self.get("/static/round.js")[2].decode()
        for bad in ("innerHTML", "insertAdjacentHTML", "outerHTML", "document.write", "POST", "method:"):
            self.assertNotIn(bad, js)
        self.assertIn("headless", js)
        self.assertIn("shown_state", js)
        css = self.get("/static/round.css")[2].decode()
        self.assertIn("@media (max-width: 760px)", css)
        self.assertIn("minmax(0, 1fr)", css)
        self.assertIn(b'name="viewport"', page)

    def test_the_headless_state_classes_have_a_neutral_style(self):
        """The page puts shown_class on the state cell: `headless-running` / `headless-ended` must be styled, and not in the
        colours of a fault (--del red, --signal yellow) that the `no-window` rule uses."""
        self.serve()
        cookie = self.get("/open?t=tok-" + "x" * 20)[1]["Set-Cookie"].split(";")[0]
        css = self.get("/static/round.css", cookie)[2].decode()
        for cls in ("headless-running", "headless-ended"):
            rules = [line for line in css.splitlines() if "td." + cls + " " in line]
            self.assertEqual(len(rules), 1, cls)
            self.assertNotIn("--del", rules[0])
            self.assertNotIn("--signal", rules[0])
        self.assertIn("td.state-no-window", css)


if __name__ == "__main__":
    unittest.main()
