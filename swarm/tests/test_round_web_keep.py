"""pai round web keeps what you opened over a refresh and shows the usage limits (PAIR28 webkeep, W1..W4).

round.js is run by node on an inert page (the same way test_round_web_cards_dom does it), the page is driven step by step
(open a fold, refresh, focus, cross the breakpoint) and what it holds is read back; a test goes red when the behaviour is
wrong, not when a word is missing from the source. Needs node for the page tests; the server tests run everywhere."""
import json
import os
import shutil
import subprocess
import sys
import time
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.dirname(HERE))
import round_budget  # noqa: E402
from test_round_web_headless import Fixture  # noqa: E402

STATIC = os.path.join(os.path.dirname(HERE), "mdserver", "static")
ROUND_JS = os.path.join(STATIC, "round.js")

DRIVER = r"""
const fs = require("fs");
const code = fs.readFileSync(process.argv[1], "utf8");
const steps = JSON.parse(process.argv[2]);
const els = {}, details = [], listeners = [], clicks = [], touched = [];
let wide = process.argv[3] === "wide";
const mq = { get matches() { return !wide; }, addEventListener: (n, f) => listeners.push(f) };
function mk(tag) {
  const e = { tag, hidden: false, t: "", attrs: {}, kids: [], cl: [], open: false, parentNode: null,
    set textContent(v) { this.t = v; if (v === "") this.kids = []; }, get textContent() { return this.t; },
    appendChild(c) { this.kids.push(c); c.parentNode = this; return c; }, setAttribute(k, v) { this.attrs[k] = v; },
    addEventListener(n, f) { if (n === "click") clicks.push([this, f]); },
    classList: { add: (...a) => e.cl.push(...a) }, querySelector() { return e.tb || (e.tb = mk("tbody")); },
    get firstChild() { return e.kids[0] || null; }, focus() { document.activeElement = e; } };
  return e;
}
global.document = { activeElement: null, getElementById: (id) => els[id] || (els[id] = mk(id)),
  createElement: (t) => { const e = mk(t); if (t === "details") details.push(e); return e; },
  // like a browser, only the elements still in the page: every ancestor still lists its child
  querySelectorAll: (q) => (q === "details.fold" ? details.filter(live) : []) };
function live(e) { let c = e; while (c.parentNode) { if (!c.parentNode.kids.includes(c)) return false; c = c.parentNode; } return c.tag === "tbody" && Object.values(els).some((x) => x.tb === c); }
global.window = { matchMedia: () => mq };
for (const n of ["localStorage", "sessionStorage", "indexedDB", "caches"]) Object.defineProperty(global, n, { get() { touched.push(n); throw new Error(n); } });
Object.defineProperty(document, "cookie", { get() { touched.push("cookie"); return ""; }, set() { touched.push("cookie"); } });
let status = null;
global.fetch = async (p) => ({ ok: true, status: 200, json: async () => (p.includes("board") ? BOARD : status) });
const LONG = "x".repeat(300);
const lanes = ["alpha", "beta", "gamma"].map((n) => ({ name: n, tmux_target: "w:" + n, session_name: "s " + n, branch: "b/" + n }));
const BOARD = { lanes, pause: null, round: {}, decisions: [], collect: { lanes: [{ lane: "alpha", checkpoint: "cp-A", sums: "ok", items: 1, jev_verdict: "ok", note: LONG }] } };
const hl = () => ({ running: false, runs: 1, usd: 0.5, unknown_cost_runs: 0, last_exit: 0, beat: null, done: true, hl: "done",
  last: { at: "t", exit: 0, cost_usd: 0.25, failed: false, reason: { text: LONG, login: false },
    refused: { guard: 1, permission: 0, classifier: 0, builtin: 0, first: ["a"] }, refused_total: 1 } });
function mkStatus(names, quota) {
  const s = { pause: null, lanes: names.map((n) => ({ lane: n, state: "no-window", worktree: "/opt/wt/" + n, window: "w:" + n, headless: hl() })),
    headless: { usd: 1, headless_usd: 1, runs: 2, running: 0 } };
  if (quota !== undefined) s.quota_text = quota;
  return s;
}
function keyOf(d) {
  const td = d.parentNode, tr = td.parentNode, tb = tr.parentNode;
  const table = Object.keys(els).find((k) => els[k].tb === tb);
  return [table, tr.kids[0].t, td.attrs["data-label"]].join("|");
}
const folds = () => document.querySelectorAll("details.fold");
const find = (k) => folds().find((d) => keyOf(d) === k);
const snap = () => ({ open: Object.fromEntries(folds().map((d) => [keyOf(d), d.open])),
  // a removed element holds no focus (a browser moves it to the body)
  focus: document.activeElement && document.activeElement.tag === "summary" && folds().includes(document.activeElement.parentNode) ? keyOf(document.activeElement.parentNode) : null,
  quota: { hidden: els.quota ? els.quota.hidden : null, text: els.quota ? els.quota.t : null },
  error: document.getElementById("error").t, touched: touched.slice() });
const wait = async () => { for (let i = 0; i < 400; i++) { const s = document.getElementById("state").t; if ((s.startsWith("updated") || document.getElementById("error").t) && !s.endsWith("…")) return; await new Promise((r) => setTimeout(r, 3)); } };
new Function(code)();
(async () => {
  const out = [];
  for (const st of steps) {
    if (st.op === "status") status = mkStatus(st.lanes, st.quota);
    else if (st.op === "wait") await wait();
    else if (st.op === "refresh") { document.getElementById("state").t = ""; clicks.find((c) => c[0] === els.refresh)[1](); await wait(); }
    else if (st.op === "open") find(st.key).open = st.value;
    else if (st.op === "focus") find(st.key).kids[0].focus();
    else if (st.op === "blur") document.activeElement = null;
    else if (st.op === "resize") { wide = st.wide; listeners.forEach((f) => f()); }
    else if (st.op === "snap") out.push(snap());
  }
  console.log(JSON.stringify(out));
})();
"""


def drive(steps, mode="narrow"):
    p = subprocess.run(["node", "-e", DRIVER, "--", ROUND_JS, json.dumps(steps), mode], capture_output=True, text=True, timeout=60)
    assert p.returncode == 0, p.stderr
    return json.loads(p.stdout)


A, B, C = "alpha", "beta", "gamma"
ORIG = "headless|%s|claude 的原话"
START = [{"op": "status", "lanes": [A, B, C]}, {"op": "wait"}]
SNAP = {"op": "snap"}
REFRESH = {"op": "refresh"}


@unittest.skipUnless(shutil.which("node"), "needs node")
class Keep(unittest.TestCase):
    def test_a_fold_opened_on_a_phone_stays_open_and_the_others_stay_closed(self):
        k = ORIG % B
        s = drive(START + [SNAP, {"op": "open", "key": k, "value": True}, REFRESH, SNAP])
        self.assertFalse(any(s[0]["open"].values()))
        self.assertTrue(s[1]["open"][k])
        self.assertEqual([x for x, v in s[1]["open"].items() if v], [k])
        self.assertEqual(set(s[1]["open"]), set(s[0]["open"]))

    def test_a_fold_closed_on_a_wide_screen_stays_closed(self):
        k = ORIG % A
        s = drive(START + [SNAP, {"op": "open", "key": k, "value": False}, REFRESH, REFRESH, SNAP], "wide")
        self.assertTrue(all(v for x, v in s[0]["open"].items()))
        self.assertEqual([x for x, v in s[1]["open"].items() if not v], [k])

    def test_the_key_is_table_lane_and_column(self):
        # the same column of another lane, and another column of the same lane, are not touched
        k = "lanes|%s|worktree" % A
        s = drive(START + [{"op": "open", "key": k, "value": True}, REFRESH, SNAP])
        self.assertEqual([x for x, v in s[0]["open"].items() if v], [k])

    def test_a_lane_that_is_gone_loses_its_record(self):
        k = ORIG % B
        s = drive(START + [{"op": "open", "key": k, "value": True},
                           {"op": "status", "lanes": [A, C]}, REFRESH, SNAP,
                           {"op": "status", "lanes": [A, B, C]}, REFRESH, SNAP])
        self.assertNotIn(k, s[0]["open"])
        self.assertFalse(s[1]["open"][k], "a lane that comes back starts from the default again")

    def test_keyboard_focus_on_a_summary_returns_to_the_same_summary(self):
        k = "headless|%s|被拒的调用" % C
        s = drive(START + [{"op": "focus", "key": k}, SNAP, REFRESH, SNAP, REFRESH, SNAP])
        self.assertEqual(s[0]["focus"], k)
        self.assertEqual(s[1]["focus"], k)
        self.assertEqual(s[2]["focus"], k)

    def test_focus_elsewhere_is_not_moved_to_a_summary(self):
        s = drive(START + [{"op": "focus", "key": ORIG % A}, {"op": "blur"}, REFRESH, SNAP])
        self.assertIsNone(s[0]["focus"])

    def test_crossing_the_breakpoint_resets_every_fold_as_before(self):
        k = ORIG % B
        s = drive(START + [{"op": "open", "key": k, "value": True}, {"op": "resize", "wide": True}, SNAP,
                           {"op": "resize", "wide": False}, SNAP, REFRESH, SNAP])
        self.assertTrue(all(s[0]["open"].values()))
        self.assertFalse(any(s[1]["open"].values()))
        self.assertFalse(any(s[2]["open"].values()), "what was opened before the crossing is not brought back")

    def test_nothing_is_written_to_browser_storage(self):
        s = drive(START + [{"op": "open", "key": ORIG % A, "value": True}, {"op": "focus", "key": ORIG % A}, REFRESH, SNAP])
        self.assertEqual(s[0]["touched"], [])
        self.assertEqual(s[0]["error"], "")


@unittest.skipUnless(shutil.which("node"), "needs node")
class QuotaLine(unittest.TestCase):
    LINE = ("  quota    5 h 32% (resets 2026-12-13 12:00 UTC), week 13% (resets 2026-12-14 07:00 UTC); read 2026-12-13 07:00 UTC "
            "from lane alpha; claude's figure for the whole account, not this round's use")

    def test_the_server_text_is_shown_as_it_is_and_gone_when_the_reading_is_gone(self):
        s = drive([{"op": "status", "lanes": [A], "quota": self.LINE}, {"op": "wait"}, SNAP,
                   {"op": "status", "lanes": [A], "quota": None}, REFRESH, SNAP,
                   {"op": "status", "lanes": [A], "quota": self.LINE}, REFRESH, SNAP,
                   {"op": "status", "lanes": [A]}, REFRESH, SNAP])  # an old server: no key at all
        self.assertFalse(s[0]["quota"]["hidden"])
        self.assertEqual(s[0]["quota"]["text"], self.LINE.strip())
        self.assertTrue(s[1]["quota"]["hidden"])
        self.assertEqual(s[1]["quota"]["text"], "")
        self.assertEqual(s[2]["quota"]["text"], self.LINE.strip())
        self.assertTrue(s[3]["quota"]["hidden"])
        self.assertEqual(s[3]["error"], "")

    def test_the_line_is_above_the_headless_section_and_nothing_is_loaded(self):
        with open(os.path.join(STATIC, "round.html"), encoding="utf-8") as f:
            html = f.read()
        self.assertIn('id="quota"', html)
        self.assertLess(html.index('id="quota"'), html.index('id="headless-section"'))
        self.assertNotIn("http://", html.replace("http://www.w3.org", ""))


class Server(Fixture):
    def reading(self, five=0.32, week=0.13, resets=None):
        a = self.r["lanes"][0]
        resets = resets or int(time.time()) + 3600
        info = {"status": "allowed", "unifiedWindows": {"five_hour": {"utilization": five, "resetsAt": resets},
                                                         "seven_day": {"utilization": week, "resetsAt": resets + 86400}}}
        os.makedirs(os.path.join(a["work_dir"], "headless"), exist_ok=True)
        with open(os.path.join(a["work_dir"], "headless", "20261213T000000Z-1.jsonl"), "w") as f:
            f.write(json.dumps({"type": "rate_limit_event", "rate_limit_info": info}) + "\n")

    def test_no_reading_no_text_and_the_old_keys_are_as_before(self):
        s = self.status()
        self.assertIsNone(s["quota_text"])
        self.assertEqual(set(s) - {"quota_text"}, {"pause", "lanes", "headless"})

    def test_the_text_is_what_pai_round_status_prints_and_comes_from_the_same_function(self):
        self.reading()
        s = self.status()
        want = round_budget.quota_line(round_budget.quota_latest(self.r))
        self.assertEqual(s["quota_text"], want)
        self.assertIn("claude's figure for the whole account, not this round's use", s["quota_text"])
        import round_status
        self.assertIn(want, round_status.render(self.r, round_status.status(self.r, cfg={})))
        self.assertEqual(set(s) - {"quota_text"}, {"pause", "lanes", "headless"})

    def test_an_expired_window_says_so_like_the_command_line(self):
        self.reading(resets=1700000000)
        self.assertIn("expired, not the current value", self.status()["quota_text"])

    def test_a_reading_that_cannot_be_read_costs_the_line_not_the_page(self):
        from unittest import mock
        self.reading()
        with mock.patch.object(round_budget, "quota_latest", side_effect=RuntimeError("boom")):
            s = self.status()
        self.assertIsNone(s["quota_text"])
        self.assertEqual(len(s["lanes"]), len(self.r["lanes"]))


if __name__ == "__main__":
    unittest.main()
