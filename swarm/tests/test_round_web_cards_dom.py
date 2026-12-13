"""pai round web cards, behaviour (review of PAIR26 webcards): round.js is run by node on an inert page and the rows it builds are
read back, so a test goes red when a label, a fold, a state word or a breakpoint is wrong, not only when a word is missing from
the source. Needs node; the CSS/HTML cross-checks run everywhere."""
import json
import os
import re
import shutil
import subprocess
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
STATIC = os.path.join(os.path.dirname(HERE), "mdserver", "static")


def static(name):
    with open(os.path.join(STATIC, name), encoding="utf-8") as f:
        return f.read()


PAGE = r"""
const fs = require("fs");
const code = fs.readFileSync(process.argv[1], "utf8");
const wide = process.argv[2] === "wide";
const queries = [];
function mk(tag) {
  const e = { tag, hidden: false, t: "", attrs: {}, kids: [], cl: [], open: false,
    set textContent(v) { this.t = v; if (v === "") this.kids = []; }, get textContent() { return this.t; },
    appendChild(c) { this.kids.push(c); return c; }, setAttribute(k, v) { this.attrs[k] = v; }, addEventListener() {},
    classList: { add: (...a) => e.cl.push(...a) }, querySelector() { return e.tb || (e.tb = mk("tbody")); } };
  return e;
}
const els = {};
const details = [], listeners = [];
const mq = { matches: !wide, addEventListener: (n, f) => listeners.push(f) };
global.document = { getElementById: (id) => els[id] || (els[id] = mk(id)),
  createElement: (t) => { const e = mk(t); if (t === "details") details.push(e); return e; },
  querySelectorAll: (q) => (q === "details.fold" ? details : []) };
global.window = { matchMedia: (q) => { queries.push(q); return mq; } };
const LONG = "x".repeat(300);
const hl = (s, done, last) => ({ running: s === "running", runs: 2, usd: 0.5, unknown_cost_runs: 0, last_exit: 0, beat: null, done, hl: s,
  last: last === undefined ? { at: "t", exit: 0, cost_usd: 0.25, failed: false, reason: { text: LONG, login: false },
    refused: { guard: 1, permission: 0, classifier: 0, builtin: 0, first: ["a"] }, refused_total: 1 } : last });
const lanes = ["alpha", "béta ünï’s", "gamma", "delta", "eps", ""].map((n) => ({ name: n, tmux_target: "w:" + n, session_name: "s " + n, branch: "b/" + n }));
const rows = [
  { lane: "alpha", state: "no-window", headless: hl("done", true) },
  { lane: "béta ünï’s", state: "no-window", headless: hl("no-done", false) },
  { lane: "gamma", state: "no-window", headless: hl("failed", false) },
  { lane: "delta", state: "no-window", headless: hl("some-future-state", false, null) },
  { lane: "eps", state: "no-window", headless: { error: "unreadable" } },
  { lane: "", state: "running", window: "w:x", headless: null },
];
const board = { lanes, pause: null, round: {}, decisions: [],
  collect: { lanes: [{ lane: "alpha", checkpoint: "cp-A", sums: "MISMATCH", items: 0, jev_verdict: null, note: LONG }] } };
const status = { pause: null, lanes: rows, headless: { usd: 1, headless_usd: 1, runs: 2, running: 0 } };
global.fetch = async (p) => ({ ok: true, status: 200, json: async () => (p.includes("board") ? board : status) });
const flat = (e) => ({ cl: e.cl, label: e.attrs["data-label"], role: e.attrs.role, text: e.t,
  folds: e.kids.filter((k) => k.tag === "details").map((d) => ({ open: d.open, summary: d.kids[0].t, body: d.kids[1].t })) });
new Function(code)();
(async () => {
  const st = () => document.getElementById("state").t;
  for (let i = 0; i < 200 && !st().startsWith("updated") && !document.getElementById("error").t; i++) await new Promise((r) => setTimeout(r, 5));
  const out = { queries, error: document.getElementById("error").t, tables: {} };
  for (const id of ["lanes", "headless", "collect"]) {
    out.tables[id] = document.getElementById(id).tb.kids.map((tr) => ({ role: tr.attrs.role, cl: tr.cl, cells: tr.kids.map(flat) }));
  }
  mq.matches = !mq.matches; listeners.forEach((f) => f());
  out.afterResize = { open: details.length && details.every((d) => d.open === !mq.matches), count: details.length };
  console.log(JSON.stringify(out));
})();
"""

ROUND_JS = os.path.join(STATIC, "round.js")


def header(table_id):
    html = static("round.html")
    m = re.search(r'<table id="%s".*?<thead.*?</thead>' % table_id, html, re.S)
    return re.findall(r"<th[^>]*>([^<]*)</th>", m.group(0))


@unittest.skipUnless(shutil.which("node"), "needs node")
class Rows(unittest.TestCase):
    @classmethod
    def run_page(cls, mode):
        p = subprocess.run(["node", "-e", PAGE, "--", ROUND_JS, mode], capture_output=True, text=True, timeout=60)
        assert p.returncode == 0, p.stderr
        return json.loads(p.stdout)

    @classmethod
    def setUpClass(cls):
        cls.narrow = cls.run_page("narrow")
        cls.wide = cls.run_page("wide")

    def test_no_error(self):
        self.assertEqual(self.narrow["error"], "")
        self.assertEqual(self.wide["error"], "")

    def test_every_cell_is_named_by_its_column_header(self):
        for tid, skip_rows in (("lanes", ()), ("headless", (4,)), ("collect", ())):
            for i, tr in enumerate(self.narrow["tables"][tid]):
                if i in skip_rows:
                    continue
                labels = [c["label"] for c in tr["cells"]]
                self.assertEqual(labels, header(tid), "%s row %d" % (tid, i))
                self.assertTrue(all(c["role"] == "cell" for c in tr["cells"]))
                self.assertEqual(tr["role"], "row")

    def test_the_css_breakpoint_is_the_one_js_asks(self):
        css = static("round.css")
        m = re.search(r"\(max-width:\s*(\d+)px\)", static("round.js"))
        self.assertIn(m.group(1), self.narrow["queries"][0])
        self.assertIn("@media (max-width: %spx)" % m.group(1), css)
        self.assertIn("@media (min-width: %dpx)" % (int(m.group(1)) + 1), css)

    def test_folds_are_open_on_wide_and_closed_on_a_phone(self):
        for mode, want in (("narrow", False), ("wide", True)):
            seen = 0
            for tid in ("lanes", "headless", "collect"):
                for tr in getattr(self, mode)["tables"][tid]:
                    for c in tr["cells"]:
                        for f in c["folds"]:
                            seen += 1
                            self.assertEqual(f["open"], want, (mode, tid, c["label"]))
            self.assertGreater(seen, 10)

    def test_crossing_the_breakpoint_reopens_or_closes_every_fold(self):
        for out in (self.narrow, self.wide):
            self.assertTrue(out["afterResize"]["open"])
            self.assertGreater(out["afterResize"]["count"], 10)

    def test_folded_text_is_complete_and_the_summary_names_it(self):
        row = self.narrow["tables"]["headless"][0]["cells"]
        refused, said = row[6], row[7]
        self.assertEqual(refused["label"], "被拒的调用")
        self.assertEqual(refused["folds"][0]["summary"], "被拒的调用：1")
        self.assertEqual(said["folds"][0]["summary"], "claude 的原话")
        self.assertEqual(said["folds"][0]["body"], "x" * 300)

    def test_state_words_and_which_cards_are_marked(self):
        hs = self.narrow["tables"]["headless"]
        words = [r["cells"][1]["text"] for r in hs[:4]]
        self.assertEqual(words, ["已交", "⚠ 跑完了，但没有 DONE", "⚠ 失败", "-"])  # a state the page does not know: shown as "-", no crash
        self.assertEqual([("attn" in r["cl"]) for r in hs[:4]], [False, True, True, False])
        ls = self.narrow["tables"]["lanes"]
        self.assertTrue(ls[0]["cells"][1]["text"].endswith(" · 已交"))
        self.assertTrue(ls[1]["cells"][1]["text"].endswith(" · ⚠ 跑完了，但没有 DONE"))
        self.assertIn("attn", ls[1]["cl"])
        self.assertNotIn(" · ", ls[5]["cells"][1]["text"])  # a lane without a headless record: no word

    def test_done_cell_says_so_and_a_missing_done_is_marked(self):
        hs = self.narrow["tables"]["headless"]
        self.assertEqual((hs[0]["cells"][8]["text"], hs[0]["cells"][8]["cl"]), ("在", []))
        self.assertEqual((hs[1]["cells"][8]["text"], hs[1]["cells"][8]["cl"]), ("不在", ["disagrees"]))

    def test_a_unreadable_record_and_an_empty_lane_name_do_not_break_the_page(self):
        hs = self.narrow["tables"]["headless"]
        self.assertEqual(len(hs[4]["cells"]), 2)
        self.assertEqual(hs[4]["cells"][1]["label"], "记录")
        self.assertEqual(len(self.narrow["tables"]["lanes"][5]["cells"]), 8)


class Css(unittest.TestCase):
    """The nth-child numbers in round.css must point at the columns they say they do."""

    def css(self):
        return static("round.css").split("@media (max-width: 640px)")[1]

    def test_order_rules_point_at_the_right_columns(self):
        css = self.css()
        h, l = header("headless"), header("lanes")
        for n, name in ((9, "DONE"), (6, "上一次"), (5, "累计花费"), (3, "现在"), (4, "运行次数")):
            self.assertEqual(h[n - 1], name)
            self.assertRegex(css, r"#headless td:nth-child\(%d\) \{ order: \d" % n)
        for n, name in ((5, "checkpoint"), (6, "queue")):
            self.assertEqual(l[n - 1], name)
            self.assertRegex(css, r"#lanes td:nth-child\(%d\) \{ order: \d" % n)
        self.assertEqual(header("collect")[2], "SHA256SUMS")

    def test_summary_is_hidden_only_on_wide_screens(self):
        css = static("round.css")
        self.assertIn("@media (min-width: 641px) { details.fold > summary { display: none; } }", css)
        self.assertIn("details.fold > summary { display: list-item;", self.css())

    def test_only_the_state_columns_lose_their_label(self):
        css = self.css()
        self.assertEqual(header("lanes")[1], "状态")
        self.assertEqual(header("headless")[1], "结果")
        self.assertIn("#lanes td:nth-child(2)::before, #headless td:nth-child(2)::before { content: none; }", css)
        self.assertNotIn(".round-main tbody td:nth-child(2)", css)  # the check table's checkpoint keeps its name


if __name__ == "__main__":
    unittest.main()
