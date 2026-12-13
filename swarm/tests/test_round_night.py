"""pai round night: one read-only summary of every round of a night. Synthetic vaults only (no git, no model, no tmux):
rounds are written by hand into a temporary vault, with the head of a REVIEW.md in each of the forms the reviewers used."""
import datetime
import io
import json
import os
import shutil
import stat
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.dirname(HERE))
import round as rnd  # noqa: E402
import round_night as rn  # noqa: E402

# the first lines of real REVIEW.md files (one form each); the line the summary must quote is the second element
HEADS = {
    "heading-then-bullet": ("# 复核 flh-say（SayButton）\n\n## 结论\n- **flh-say 线：能进 PR。** blocker 0，major 0，minor 3。任务书都做到。\n- 总计：blocker 0 / major 0\n",
                            "- **flh-say 线：能进 PR。** blocker 0，major 0，minor 3。任务书都做到。"),
    "heading-blank-bold": ("# REVIEW：revlanes\n\n## 结论\n\n**修完 major 后可合（ship after fixes）。** blocker 0 条，major 1 条，minor 3 条，nit 2 条。\n",
                           "**修完 major 后可合（ship after fixes）。** blocker 0 条，major 1 条，minor 3 条，nit 2 条。"),
    "bold-line": ("# 复核 flh-sayvoc（审查人：flh-sayvocrev）\n\n**结论：1 个 major，0 个 blocker，2 个 minor。修掉 major 后可以合。**\n",
                  "**结论：1 个 major，0 个 blocker，2 个 minor。修掉 major 后可以合。**"),
    "english": ("# REVIEW: PAI night, final review\n\n**Verdict: 0 blocker, 2 major, 5 minor. It can go in once the patch is applied.**\n",
                "**Verdict: 0 blocker, 2 major, 5 minor. It can go in once the patch is applied.**"),
    "inline": ("# REVIEW: 3 commits\n\n范围：只读复核。\n结论先说：**blocker 0 条，major 4 条，minor 10 条。** 没有一条让现有行为变坏。\n",
               "结论先说：**blocker 0 条，major 4 条，minor 10 条。** 没有一条让现有行为变坏。"),
    "clean": ("# 复核 flh-codes2\n\n## 结论\n- blocker 0 · major 0 · minor 3。**可以合。** 没有补丁。\n",
              "- blocker 0 · major 0 · minor 3。**可以合。** 没有补丁。"),
    "slashes": ("# 复核 flh-browser3\n\n**结论：blocker 0 / major 0 / minor 5。** 可以合。\n",
                "**结论：blocker 0 / major 0 / minor 5。** 可以合。"),
    "blocker": ("# 复核 flh-savedict\n\n**结论：1 blocker、0 major、2 minor。带上补丁后可合；不带则不可合。**\n",
                "**结论：1 blocker、0 major、2 minor。带上补丁后可合；不带则不可合。**"),
    "no-counts": ("# 复核 x\n\n## Conclusion\nship it after the rename.\n", "ship it after the rename."),
}
NO_LINE = "# 复核 y\n\n范围：只读。\n\n- 发现一：略\n"


def write(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)


class Conclusion(unittest.TestCase):
    def test_every_form_quotes_its_line_as_written(self):
        for name, (text, want) in HEADS.items():
            with self.subTest(name):
                self.assertEqual(rn.conclusion_line(text), want)

    def test_no_conclusion_says_so(self):
        self.assertIsNone(rn.conclusion_line(NO_LINE))
        self.assertIsNone(rn.conclusion_line(""))

    def test_only_a_line_that_says_blocker_or_major_nonzero_is_flagged(self):
        flagged = {n for n, (_, want) in HEADS.items() if rn.has_blocker_or_major(want)}
        self.assertEqual(flagged, {"heading-blank-bold", "bold-line", "english", "inline", "blocker"})


class Night(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.vault = os.path.join(self.tmp, "vault")
        self.inbox = os.path.join(self.vault, "Agent Inbox")
        os.makedirs(self.inbox)
        self.cfg = {}

    def lane(self, rid, name, state="done", cost=None, unknown=0, review_of=None, patches=0, proposals=0, review=None):
        """One lane of round `rid`: state is done, nodone, failed, killed or never; `review` is the text of its REVIEW.md."""
        h = os.path.join(self.inbox, rid, name)
        w = os.path.join(self.tmp, "work", rid, name)
        os.makedirs(h, exist_ok=True)
        os.makedirs(w, exist_ok=True)
        ln = {"name": name, "handoff_dir": h, "work_dir": w, "events": [], "queue": None, "def": {}}
        if review_of:
            ln["def"]["review_of"] = {"lane": review_of, "items": "X-001"}
        if state != "never":
            ln["events"].append({"kind": "headless-start"})
            if state != "killed":
                ln["events"].append({"kind": "headless", "exit": 1 if state == "failed" else 0, "cost_usd": cost})
            ln["headless"] = {"unknown_cost_runs": unknown, "runs": 1}
        if state in ("done", "failed"):
            write(os.path.join(h, "DONE"), "2026-12-13T06:00:00\n")
        if cost:
            write(os.path.join(w, "usage.jsonl"), json.dumps({"total_cost_usd": cost}) + "\n")
        for i in range(patches):
            write(os.path.join(h, "patches", "%d.patch" % (i + 1)), "x\n")
        for i in range(proposals):
            write(os.path.join(h, "proposals", "p%d.patch" % (i + 1)), "x\n")
        if review is not None:
            write(os.path.join(h, "REVIEW.md"), review)
        return ln

    def round(self, rid, lanes, project="pai", created="2026-12-13T10:00:00Z", write_file=True):
        r = {"format": "pai-round", "version": 1, "round": rid, "project": project, "created": created, "status": "open",
             "state_dir": os.path.join(self.inbox, rid), "lanes": lanes}
        if write_file:
            write(os.path.join(self.inbox, rid, "ROUND.json"), json.dumps(r))
        return r

    def run_night(self, *args, today="2026-12-13"):
        out, err = io.StringIO(), io.StringIO()
        old = sys.stderr
        sys.stderr = err
        try:
            a = rnd.parser().parse_args(["night", "--vault", self.vault, *args])
            code = rn.main(a, self.cfg, out, today=datetime.date.fromisoformat(today))
        finally:
            sys.stderr = old
        return code, out.getvalue(), err.getvalue()

    def two_rounds(self):
        self.round("PAIR1-20261213", [
            self.lane("PAIR1-20261213", "alpha", cost=1.5, patches=2),
            self.lane("PAIR1-20261213", "alpharev", cost=0.5, review_of="alpha", proposals=1, review=HEADS["heading-blank-bold"][0]),
            self.lane("PAIR1-20261213", "beta", cost=2.0, patches=1),
        ])
        self.round("FLHR2-20261213", [
            self.lane("FLHR2-20261213", "gamma", cost=1.0),
            self.lane("FLHR2-20261213", "gammarev", cost=0.25, review=HEADS["clean"][0]),
        ], project="flh")

    def test_table_by_project_one_row_per_lane(self):
        self.two_rounds()
        code, out, _ = self.run_night()
        self.assertEqual(code, 0, out)
        self.assertLess(out.index("## flh"), out.index("## pai"))
        row = [x for x in out.splitlines() if x.startswith("| PAIR1-20261213 | alpha |")][0]
        self.assertIn(HEADS["heading-blank-bold"][1], row)
        self.assertIn("alpharev: done", row)
        self.assertIn("patches 2", row)
        self.assertIn("review proposals 1", row)
        self.assertIn("1.5000", row)
        gamma = [x for x in out.splitlines() if x.startswith("| FLHR2-20261213 | gamma |")][0]
        self.assertIn("| none |", gamma)
        self.assertFalse([x for x in out.splitlines() if x.startswith("| PAIR1-20261213 | alpharev |")])  # no row of its own

    def test_review_without_a_lane_in_the_round_is_a_row_of_its_own(self):
        self.round("PAIR1-20261213", [self.lane("PAIR1-20261213", "selfrev", review=HEADS["english"][0])])
        code, out, _ = self.run_night()
        self.assertEqual(code, 0, out)
        self.assertIn(HEADS["english"][1], [x for x in out.splitlines() if x.startswith("| PAIR1-20261213 | selfrev |")][0])

    def test_unfinished_section_and_totals(self):
        self.two_rounds()
        self.round("PAIR3-20261213", [
            self.lane("PAIR3-20261213", "delta", state="failed", cost=1.0),
            self.lane("PAIR3-20261213", "epsilon", state="nodone"),
            self.lane("PAIR3-20261213", "zeta", state="killed"),
            self.lane("PAIR3-20261213", "eta", state="never"),
        ])
        code, out, _ = self.run_night()
        self.assertEqual(code, 0, out)
        un = out.split("## Not finished")[1].split("## Totals")[0]
        for what in ("delta", "epsilon", "zeta", "eta"):
            self.assertIn(what, un)
        self.assertIn("beta", un)  # done, and nobody reviewed it
        self.assertIn("alpha", un)  # reviewed, and the review says major: only its own sentence
        self.assertIn(HEADS["heading-blank-bold"][1], un)
        self.assertNotIn("gamma (", un)  # reviewed clean: not listed
        tot = out.split("## Totals")[1]
        self.assertIn("rounds: 3", tot)
        self.assertIn("lanes: 9", tot)
        self.assertIn("known cost: 6.2500 USD", tot)
        self.assertIn("runs of unknown cost: 0", tot)

    def test_unknown_cost_is_counted_not_guessed(self):
        self.round("PAIR1-20261213", [self.lane("PAIR1-20261213", "alpha", cost=1.0, unknown=2)])
        _, out, _ = self.run_night()
        self.assertIn("runs of unknown cost: 2", out)
        self.assertIn("2 run(s) of unknown cost", [x for x in out.splitlines() if x.startswith("| PAIR1-20261213 | alpha |")][0])
        self.assertIn("known cost: 1.0000 USD", out)

    def test_same_numbers_as_the_report_functions(self):
        import round_collect
        import round_wait
        r = self.round("PAIR1-20261213", [self.lane("PAIR1-20261213", "alpha", cost=1.25, unknown=1),
                                           self.lane("PAIR1-20261213", "killed1", state="killed")])
        total, unknown = round_collect.round_total(r, self.cfg)
        _, out, _ = self.run_night()
        self.assertIn("known cost: %.4f USD" % total, out)
        self.assertIn("runs of unknown cost: %d" % unknown, out)
        self.assertEqual(round_wait.hl_state(r["lanes"][1])["state"], "killed")
        self.assertIn("killed1", out.split("## Not finished")[1])

    def test_since_and_default_window(self):
        self.round("OLD-20261201", [self.lane("OLD-20261201", "a")], created="2026-12-01T10:00:00Z")
        self.round("YEST-20261212", [self.lane("YEST-20261212", "b")], created="2026-12-12T15:00:00Z")
        self.round("TODAY-20261213", [self.lane("TODAY-20261213", "c")])
        _, out, _ = self.run_night()
        self.assertNotIn("OLD-20261201", out)
        self.assertIn("YEST-20261212", out)
        self.assertIn("TODAY-20261213", out)
        _, out, _ = self.run_night("--since", "2026-12-13")
        self.assertNotIn("YEST-20261212", out)
        _, out, _ = self.run_night("--since", "2026-12-01")
        self.assertIn("OLD-20261201", out)

    def test_named_rounds_ignore_since(self):
        self.round("OLD-20261201", [self.lane("OLD-20261201", "a")], created="2026-12-01T10:00:00Z")
        self.round("TODAY-20261213", [self.lane("TODAY-20261213", "c")])
        code, out, _ = self.run_night("OLD-20261201")  # a bare round name is looked for under <vault>/Agent Inbox
        self.assertEqual(code, 0, out)  # a name that was not found would be a "Could not be read" line and exit 1
        self.assertIn("| OLD-20261201 | a |", out)
        self.assertNotIn("TODAY-20261213", out)
        code, out2, _ = self.run_night(os.path.join(self.inbox, "TODAY-20261213", "ROUND.json"))
        self.assertEqual(code, 0, out2)
        self.assertIn("| TODAY-20261213 | c |", out2)
        code, out3, _ = self.run_night(os.path.join(self.inbox, "TODAY-20261213"))  # a state folder
        self.assertEqual(code, 0, out3)
        self.assertIn("| TODAY-20261213 | c |", out3)

    def test_unknown_round_name_is_one_line_and_exit_1(self):
        self.round("TODAY-20261213", [self.lane("TODAY-20261213", "c")])
        code, out, _ = self.run_night("NO-SUCH-20261213")
        self.assertEqual(code, 1)
        self.assertIn("NO-SUCH-20261213", out.split("## Could not be read")[1])

    def test_the_same_round_named_twice_is_counted_once(self):
        self.round("TODAY-20261213", [self.lane("TODAY-20261213", "c", cost=1.0)])
        _, out, _ = self.run_night("TODAY-20261213", os.path.join(self.inbox, "TODAY-20261213", "ROUND.json"))
        self.assertIn("rounds: 1", out)
        self.assertIn("known cost: 1.0000 USD", out)

    def test_a_label_alone_is_not_the_conclusion(self):
        self.assertEqual(rn.conclusion_line("# r\n\n**结论**\n\n可以合。blocker 0，major 2\n"), "可以合。blocker 0，major 2")
        self.assertEqual(rn.conclusion_line("# r\n\n结论：\n- 能合\n"), "- 能合")
        self.assertIsNone(rn.conclusion_line("# r\n\n**结论**\n"))

    def test_a_heading_that_carries_the_verdict_is_the_line(self):
        self.assertEqual(rn.conclusion_line("# r\n## 结论（可以合）\nblocker 0\n"), "## 结论（可以合）")
        self.assertEqual(rn.conclusion_line("# r\n### Verdict: ship\nx\n"), "### Verdict: ship")
        self.assertEqual(rn.conclusion_line("# r\n## 结论 ##\n- ok\n"), "- ok")

    def test_a_conclusion_heading_wins_over_an_earlier_mention(self):
        self.assertEqual(rn.conclusion_line("# r\n范围见文末结论。\n\n## 结论\n- blocker 0, major 3\n"), "- blocker 0, major 3")

    def test_counts_written_as_lists_or_plurals_are_flagged(self):
        for line in ("**结论**：blocker / major / minor：0 / 1 / 3。", "Verdict: blocker/major/minor = 0/2/1",
                     "Verdict: 2 blockers, 0 majors", "Verdict: blockers 2", "verdict: blocker=1 major=0"):
            with self.subTest(line):
                self.assertTrue(rn.has_blocker_or_major(line))
        for line in ("**结论**：blocker / major / minor：0 / 0 / 3。", "Verdict: 0 blockers, 0 majors, 3 minors",
                     "结论：没有 blocker，没有 major", "结论：minor 2 / major 0"):
            with self.subTest(line):
                self.assertFalse(rn.has_blocker_or_major(line))

    def test_no_review_text_found(self):
        self.round("PAIR1-20261213", [self.lane("PAIR1-20261213", "alpha"),
                                      self.lane("PAIR1-20261213", "alpharev", review_of="alpha", review=NO_LINE)])
        code, out, _ = self.run_night()
        self.assertEqual(code, 0)
        self.assertIn("没找到结论行", out)

    def test_review_lane_without_review_file(self):
        self.round("PAIR1-20261213", [self.lane("PAIR1-20261213", "alpha"),
                                      self.lane("PAIR1-20261213", "alpharev", review_of="alpha")])
        _, out, _ = self.run_night()
        self.assertIn("no REVIEW.md", out)
        self.assertIn("alpha", out.split("## Not finished")[1])

    def test_pipe_in_a_conclusion_does_not_add_a_column(self):
        self.round("PAIR1-20261213", [self.lane("PAIR1-20261213", "alpha"),
                                      self.lane("PAIR1-20261213", "alpharev", review_of="alpha", review="# r\n\n**结论：a | b，blocker 0。**\n")])
        _, out, _ = self.run_night()
        row = [x for x in out.splitlines() if x.startswith("| PAIR1-20261213 | alpha |")][0]
        self.assertIn("a \\| b", row)
        self.assertEqual(row.replace("\\|", "").count("|"), out.splitlines()[[i for i, x in enumerate(out.splitlines()) if x.startswith("| Round")][0]].count("|"))

    def test_broken_round_is_one_line_and_exit_1(self):
        self.two_rounds()
        write(os.path.join(self.inbox, "BAD-20261213", "ROUND.json"), "{not json")
        write(os.path.join(self.inbox, "NOFMT-20261213", "ROUND.json"), json.dumps({"hello": 1}))
        code, out, _ = self.run_night()
        self.assertEqual(code, 1)
        self.assertIn("BAD-20261213: cannot read", out)
        self.assertIn("NOFMT-20261213", out)
        self.assertIn("rounds: 2", out)  # the rest as usual
        self.assertIn("| PAIR1-20261213 | alpha |", out)

    @unittest.skipIf(os.name != "posix" or os.geteuid() == 0, "permissions need a normal posix user")
    def test_unreadable_review_file_is_a_line_not_a_crash(self):
        self.round("PAIR1-20261213", [self.lane("PAIR1-20261213", "alpha"),
                                      self.lane("PAIR1-20261213", "alpharev", review_of="alpha", review="# r\n\n**结论：ok**\n")])
        p = os.path.join(self.inbox, "PAIR1-20261213", "alpharev", "REVIEW.md")
        os.chmod(p, 0)
        self.addCleanup(os.chmod, p, stat.S_IRUSR | stat.S_IWUSR)
        code, out, _ = self.run_night()
        self.assertEqual(code, 1)
        self.assertIn("cannot read", out)
        self.assertIn("| PAIR1-20261213 | alpha |", out)

    def test_missing_lane_folder_is_not_a_crash(self):
        r = self.round("PAIR1-20261213", [self.lane("PAIR1-20261213", "alpha")])
        shutil.rmtree(r["lanes"][0]["handoff_dir"])
        code, out, _ = self.run_night()
        self.assertEqual(code, 0, out)
        self.assertIn("alpha", out)
        self.assertIn("alpha", out.split("## Not finished")[1])  # no DONE any more

    def test_json_is_the_same_facts(self):
        self.two_rounds()
        code, out, _ = self.run_night("--json")
        self.assertEqual(code, 0)
        d = json.loads(out)
        self.assertEqual(d["totals"]["rounds"], 2)
        self.assertEqual(d["totals"]["lanes"], 5)
        rows = [x for rd in d["rounds"] for x in rd["rows"]]
        alpha = [x for x in rows if x["lane"] == "alpha"][0]
        self.assertEqual(alpha["review_conclusion"], HEADS["heading-blank-bold"][1])
        self.assertEqual(alpha["review_lane"], "alpharev")

    def test_nothing_is_written(self):
        self.two_rounds()
        before = sorted((os.path.join(d, f), os.stat(os.path.join(d, f)).st_mtime_ns) for d, _, fs in os.walk(self.tmp) for f in fs)
        self.run_night()
        self.run_night("--json")
        after = sorted((os.path.join(d, f), os.stat(os.path.join(d, f)).st_mtime_ns) for d, _, fs in os.walk(self.tmp) for f in fs)
        self.assertEqual(before, after)

    def test_no_rounds_in_the_window(self):
        code, out, _ = self.run_night()
        self.assertEqual(code, 0)
        self.assertIn("no round", out)
        self.assertIn("rounds: 0", out)

    def test_bad_since_is_a_usage_error(self):
        with self.assertRaises(rnd.RoundError):
            self.run_night("--since", "yesterday")


if __name__ == "__main__":
    unittest.main()
